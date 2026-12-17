"""qbuddy watch PROJECT: keeps QBuddy's sandbox in step with a project, builds its programs, and prints what is read.

It makes the project's sandbox, sends the project's files in, starts the
worker and the program builder, and then looks at the project every
`interval` seconds. A file that changed is sent once it has held still for
one look, so that a save is not read half written. A file that is gone is
removed from the sandbox. After each change to the code or to the goal
(qbuddy.toml), every file the goal names is built again and its programs
read (programs.py). With cards asked for, a finding that matters becomes a
card, through zunde (cards.py); a card's edit is checked in the sandbox by a
third process, the builder that checks proposals (proposals.py). With
hardware, a program can be run on IBM's device as a job, through zunde and
the execution adapter (jobs.py).

Every event is printed on standard output as one JSON line; what is for a
person goes to standard error. The developer's words are read on standard
input, one a line: `yes NAME` or `no NAME` to a card's proposal or to a job,
`dismiss CARD` to put a card away, `undo CARD` to have QBuddy put a file
back as it was before the card's edit, `run ENTRY [SECONDS]` to be offered
a job, `look JOB` to ask IBM about one;
or the same as JSON, such as {"answer": "yes", "card": NAME}. Ctrl-C,
SIGTERM, or SIGHUP when the terminal closes, takes everything down. A session
under way in zunde's sandbox, such as a card being written, is first let end,
for at most SESSION_WAIT_S, so that what it spends is counted whole; Ctrl-C
again stops at once.
"""

import faulthandler
import hashlib
import json
import os
import queue
import secrets
import shutil
import signal
import sys
import tempfile
import threading
import time

from . import cards as carding
from . import goal as goals
from . import events, image, openshell, operator, programs, project, proposals, zunde
from . import jobs as jobbing
from . import state as states
from . import telemetry
from .record import Record

LIFETIME_SECONDS = 24 * 3600
FOLDER_IN_SANDBOX = "/workspace"
ROOT_IN_SANDBOX = "/workspace/project"
WAIT_FOR_THE_WORKER = 60
WAIT_FOR_AN_ANSWER = 30
SESSION_WAIT_S = 60          # a watch asked to stop waits this long for a session under way in zunde's sandbox to end
LONGEST_ANSWER = 64 * 1024 * 1024  # characters in one line from the sandbox: a longer one ends the worker or builder
# What asks a watch to stop. zunde's gateway, its session runner and QBuddy's model bridge run in process groups of
# their own, so that Ctrl-C does not reach them before a session under way has ended: so a terminal closing, which
# signals the watch's group alone, must stop the watch, which takes them down, and not leave them running.
STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


class WorkerEnded(Exception):
    pass


def sandbox_name(root):
    return "qbuddy-" + hashlib.sha256(os.path.realpath(root).encode()).hexdigest()[:12]


# Telemetry for this watch, once it has begun: it sees each event and keeps what its schema allows (telemetry.py).
observer = None


# Where the watch is on the concept's spine: the project, the experiment (its goal) and the code (events.py).
spine = {}


def emit(event):
    event = events.stamp(event, spine)
    sys.stdout.write(json.dumps(event, separators=(",", ":")) + "\n")
    sys.stdout.flush()
    if observer is not None:
        observer.observe(event)


def tell(text):
    sys.stderr.write(f"qbuddy: {text}\n")
    sys.stderr.flush()


def _ms(since):
    return round((time.monotonic() - since) * 1000, 1)


class Worker:
    """A program in the sandbox, the worker or the builder, spoken to in JSON lines."""

    def __init__(self, process, label="worker"):
        self.process = process
        self.label = label
        self.sent_bytes = 0   # into its standard input, which OpenShell caps at 4 MiB over the process's life
        self.answers = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self._read_errors, daemon=True).start()

    def _read(self):
        # What the sandbox says is what the developer's code lets it say: a line is not read past LONGEST_ANSWER, so
        # that no project can fill the host's memory through it.
        while True:
            line = self.process.stdout.readline(LONGEST_ANSWER + 1)
            if not line:
                break
            if len(line) > LONGEST_ANSWER:
                tell(f"the {self.label} said a line longer than {LONGEST_ANSWER // (1024 * 1024)} MiB; it is not read")
                break
            try:
                self.answers.put(json.loads(line))
            except ValueError:
                self.answers.put({"kind": "unreadable", "line": line[:200]})
        self.answers.put(None)

    def _read_errors(self):
        for line in self.process.stderr:
            tell(f"{self.label}: " + line.rstrip()[:500])

    def ask(self, request):
        line = json.dumps(request, separators=(",", ":")) + "\n"
        self.sent_bytes += len(line.encode())
        try:
            self.process.stdin.write(line)
            self.process.stdin.flush()
        except (BrokenPipeError, ValueError):
            raise WorkerEnded(f"the {self.label} no longer takes requests") from None

    def answer(self, wait=WAIT_FOR_AN_ANSWER):
        try:
            said = self.answers.get(timeout=wait)
        except queue.Empty:
            raise WorkerEnded(f"the {self.label} did not answer within {wait} s") from None
        if said is None:
            raise WorkerEnded(f"the {self.label} ended")
        return said

    def stop(self):
        try:
            self.process.stdin.close()
        except (BrokenPipeError, ValueError, OSError):
            pass
        try:
            self.process.wait(timeout=5)
        except Exception:
            self.process.kill()


class Watch:
    def __init__(self, root, interval):
        self.root = root
        self.interval = interval
        self.sent = {}           # path -> stat when last sent
        self.sent_digest = {}    # path -> digest of the bytes last sent
        self.waiting = {}        # path -> (stat, first noticed) of a change not yet held still
        self.withheld = {}       # path -> why, as last said
        self.unreadable = {}     # path -> stat of a file that could not be read, until it changes

    def report_withheld(self, scan):
        for path, why in sorted(scan.withheld.items()):
            if self.withheld.get(path) != why:
                emit({"event": "withheld", "path": path, "why": why})
        self.withheld = dict(scan.withheld)

    def send(self, name, worker, paths, noticed):
        """Sends these files and asks the worker to read each; prints each answer."""
        folder = tempfile.mkdtemp(prefix="qbuddy-send-")
        try:
            digests = project.stage(self.root, paths, folder)
            # A file whose bytes are what was sent last time (it was only
            # touched) is not sent again, and not read again.
            fresh = [path for path in digests if self.sent_digest.get(path) != digests[path]]
            for path in digests:
                if path not in fresh:
                    os.remove(os.path.join(folder, "project", *path.split("/")))
            if fresh:
                began = time.monotonic()
                openshell.upload(name, os.path.join(folder, "project"), FOLDER_IN_SANDBOX + "/")
                upload_ms = _ms(began)
        finally:
            project.remove_stage(folder)
        for path in fresh:
            worker.ask({"op": "seen", "path": path, "sha256": digests[path]})
        for path in fresh:
            said = worker.answer()
            emit({"event": "reading", **said, "upload_ms": upload_ms,
                  "noticed_to_reading_ms": _ms(noticed.get(path, began))})
        for path in digests:
            self.sent_digest[path] = digests[path]
        return set(digests), set(fresh)

    def remove(self, worker, paths):
        for path in paths:
            worker.ask({"op": "gone", "path": path})
        for path in paths:
            said = worker.answer()
            emit({"event": "gone", **said})
            self.sent.pop(path, None)
            self.sent_digest.pop(path, None)

    def look(self, name, worker):
        """One look at the project: sends what has changed and held still, removes what has gone.

        Returns the paths whose bytes changed or that are gone, and when the first of those changes was noticed.
        """
        scan = project.scan(self.root)
        self.report_withheld(scan)
        now = time.monotonic()
        ready, noticed = [], {}
        for path, seen in scan.files.items():
            if self.sent.get(path) == seen or self.unreadable.get(path) == seen:
                self.waiting.pop(path, None)
                continue
            waited = self.waiting.get(path)
            if waited and waited[0] == seen:
                ready.append(path)
                noticed[path] = waited[1]
            else:
                self.waiting[path] = (seen, waited[1] if waited else now)
        changed, first = set(), None
        if ready:
            sent, fresh = self.send(name, worker, sorted(ready), noticed)
            changed |= fresh
            first = min((noticed[path] for path in fresh), default=None)
            for path in ready:
                self.waiting.pop(path, None)
                if path in sent:
                    self.sent[path] = scan.files[path]
                    self.unreadable.pop(path, None)
                else:
                    self.unreadable[path] = scan.files[path]
                    emit({"event": "withheld", "path": path, "why": "it could not be read"})
        gone = sorted(path for path in self.sent if path not in scan.files)
        for path in list(self.waiting):
            if path not in scan.files:
                self.waiting.pop(path)
        if gone:
            self.remove(worker, gone)
            changed |= set(gone)
            first = first or now
        return changed, first


def is_code(path):
    return path.endswith((".py", ".ipynb")) or path == goals.FILE


class Goals:
    """The goal as last read, said when it changes."""

    def __init__(self, root):
        self.root = root
        self.said = None
        self.goal = None

    def read(self):
        goal, problems = goals.read(self.root)
        try:
            with open(os.path.join(self.root, goals.FILE), "rb") as file:
                spine["experiment"] = hashlib.sha256(file.read()).hexdigest()
        except OSError:
            spine["experiment"] = None
        now = {"found": goal is not None or bool(problems), "problems": problems,
               "goal": None if goal is None else goal.as_dict()}
        if now != self.said:
            emit({"event": "goal", **now})
            if problems:
                tell(f"{goals.FILE}: " + "; ".join(problems))
            elif goal is None:
                tell(f"there is no {goals.FILE}, so no program is built: it names the device and the files to run")
            self.said = now
        self.goal = goal
        return goal


def watch(root, interval=0.2, cpu="2", memory="4Gi", cards=0, model=None,
          model_provider=None, hardware=False, no_cards=False):
    root = os.path.realpath(root)
    spine.clear()
    spine["project"] = root
    if not os.path.isdir(root):
        tell(f"{root} is not a folder")
        return 2
    openshell.check_release()
    wanted = image.name()
    if not image.exists(wanted):
        tell(f"the sandbox image {wanted} is not built; build it with: qbuddy image build")
        return 2
    name = sandbox_name(root)
    # One watch of a folder at a time: an editor starts one by itself, and a second would take the first's sandbox
    # down. The lock goes when this process does, however it ends; only then is a sandbox left over.
    held = states.hold(name)
    if held is None:
        tell(f"{root} is watched already, by another qbuddy watch; stop that one first")
        return 2
    if openshell.exists(name):
        tell(f"the sandbox {name} is left from an earlier run; taking it down")
        openshell.delete(name)
    global observer
    observer = telemetry.Telemetry(editor=os.environ.get("QBUDDY_EDITOR"))

    stopping, stop_now = threading.Event(), threading.Event()
    previous = {s: signal.signal(s, stopper(stopping, stop_now)) for s in STOP_SIGNALS}
    # `kill -USR1` prints every thread's stack to standard error: once, on 14 December 2026, a watch did not stop
    # on SIGTERM, and it could not be seen where it waited (decision 0013, notes).
    faulthandler.register(signal.SIGUSR1, all_threads=True)
    worker = builder = checker = companion = jobs = gateway = None
    record = Record()
    began = time.monotonic()
    try:
        # --no-cards: no card is asked for and no model called, whatever the daily limit; the card service runs
        # only to write the edits of cards written before, on a yes.
        daily = None if no_cards else carding.daily_limit(record.folder)
        cards = 0 if no_cards else cards
        if cards or daily or hardware or no_cards:
            # Cards and jobs need keys, settings and zunde; reading the programs needs none of them. A part that cannot
            # start is off in this watch, with why, and the programs are read all the same.
            off = {}
            keys = jobbing.kept_keys(record.folder)
            if no_cards:
                for credential in carding.CREDENTIALS.values():
                    keys.pop(credential, None)
            contracts, policies, vault, provider, wait = {}, {}, dict(keys), None, None
            if cards or daily or no_cards:
                # With a daily limit set, every finding that matters is asked for, while the day's cards cost less.
                companion = carding.Cards(record, root, model=model, most=cards or None, model_provider=model_provider,
                                          daily_usd=daily, asking=not no_cards)
                try:
                    more, rules, credentials, provider = companion.prepare(keys)
                except zunde.ZundeError as error:
                    if no_cards:
                        raise
                    companion.close()
                    off["cards"] = str(error)
                    # Not asking: a card written before can still be answered, and its edit written.
                    companion = carding.Cards(record, root, model=model, model_provider=model_provider, asking=False)
                    more, rules, credentials, provider = companion.prepare(keys)
                contracts |= more
                policies |= rules
                vault |= credentials
            if hardware:
                jobs = jobbing.Jobs(record, root)
                try:
                    more, rules, credentials = jobs.prepare(keys)
                except zunde.ZundeError as error:
                    jobs.close()
                    jobs = None
                    off["hardware"] = str(error)
                else:
                    contracts |= more
                    policies |= rules
                    vault |= credentials
                    wait = jobbing.OUTSIDE_WAIT_MS
            if companion is not None or jobs is not None:
                if provider is None:
                    # zunde's session runner runs no session without a model door, even one whose policy grants no
                    # model call. The door is started as for cards; with no key kept, its credential is a stand-in
                    # that is never sent, since no policy of this run grants a model call.
                    provider = carding.model_provider_text()
                    vault.setdefault("model_key", "unused-" + secrets.token_hex(16))
                try:
                    gateway = operator.Operator(os.path.join(record.folder, "zunde"), contracts, policies, vault,
                                                provider, wait)
                    port = gateway.start()
                except zunde.ZundeError as error:
                    if gateway is not None:
                        try:
                            gateway.close()
                        except Exception:  # a gateway that did not start is taken down as far as it went
                            pass
                    gateway = None
                    if companion is not None:
                        companion.close()
                        companion = None
                        off.setdefault("cards", str(error))
                    if jobs is not None:
                        jobs.close()
                        jobs = None
                        off.setdefault("hardware", str(error))
            if gateway is not None:
                for part in (companion, jobs):
                    if part is not None:
                        part.attach(gateway)
            if companion is not None:
                companion.written_edits()
            if "cards" in off:
                emit({"event": "cards", "most": 0, "daily_usd": None, "asking": False, "off": off["cards"],
                      "since_start_ms": _ms(began)})
                tell(f"cards are off in this watch: {off['cards']}. The programs are read all the same")
            elif companion is not None and no_cards:
                emit({"event": "cards", "most": 0, "daily_usd": None, "asking": False, "gateway_port": port,
                      "card_service_port": companion.service.port, "since_start_ms": _ms(began)})
                tell("cards are off in this watch: none is asked for and no model is called; a card written before "
                     "can still be answered, and its edit written, at no cost")
            elif companion is not None:
                spent = record.spent_since(carding.day_began())
                paid = companion.payee()
                emit({"event": "cards", "most": cards or None, "daily_usd": daily,
                      "spent_today_usd": round(spent, 4), "model": companion.model, "provider": paid,
                      "gateway_port": port,
                      "card_service_port": companion.service.port, "since_start_ms": _ms(began)})
                said = ([f"up to ${daily:.2f} a day, ${spent:.2f} spent today"] if daily else []) + \
                    ([f"at most {cards} in this watch"] if cards else [])
                tell(f"cards are on: {'; '.join(said)}. {carding.who_is_paid(paid)}")
            if jobs is not None:
                emit({"event": "hardware", "gateway_port": port, "adapter_port": jobs.port,
                      "instance": jobs.settings.get("instance"), "window": jobs.window(),
                      "since_start_ms": _ms(began)})
                tell("hardware is on: a job is sent to IBM only after your yes, and uses QPU time from your own IBM "
                     "plan; QBuddy itself charges nothing")
            elif "hardware" in off:
                emit({"event": "hardware", "off": off["hardware"], "since_start_ms": _ms(began)})
                tell(f"hardware is off in this watch: {off['hardware']}. The programs are read all the same")
        openshell.create(name, wanted, LIFETIME_SECONDS, cpu=cpu, memory=memory)
        emit({"event": "sandbox", "name": name, "image": wanted, "cpu": cpu, "memory": memory,
              "ready_ms": _ms(began)})
        worker = Worker(openshell.start(name, ["python", "-I", "-m", "qbuddy_worker", ROOT_IN_SANDBOX]))
        builder = Worker(openshell.start(name, ["python", "-I", "-m", "qbuddy_worker.builder", ROOT_IN_SANDBOX]),
                         "builder")
        state = Watch(root, interval)
        goal_state = Goals(root)

        def card_for(finding, program, others):
            if companion is not None and goal_state.goal is not None:
                companion.ask(finding, program, goal_state.goal.as_dict(), others)

        checks = None
        if companion is not None:
            checker = Worker(openshell.start(name, ["python", "-I", "-m", "qbuddy_worker.builder", ROOT_IN_SANDBOX,
                                                    "--slow"]), "checker")
            checks = proposals.Proposals(root, checker, record, emit, lambda: dict(state.sent_digest),
                                         lambda: goal_state.goal)

        def program_read(meta, identity):
            if checks is not None:
                checks.program_built(meta, identity)

        built = programs.Programs(root, builder, record, emit, card_for, program_read,
                                  jobs.void if jobs is not None else None,
                                  jobs.measured if jobs is not None else None,
                                  jobs.analysed if jobs is not None else None,
                                  jobs.predicted if jobs is not None else None,
                                  lambda digest, data: to_inbox(name, digest, data))
        if jobs is not None:
            jobs.programs = built
        # A watch an editor started stops when its standard input closes: when the editor has gone, however it
        # went, so that no watch and no sandbox is left behind it.
        editor = os.environ.get("QBUDDY_EDITOR")

        def editor_gone():
            tell("standard input closed: the editor that started this watch has gone; stopping")
            stopping.set()

        answers = _answers(editor_gone if editor else None) if gateway is not None or editor else None
        scan = project.scan(root)
        state.report_withheld(scan)
        first = time.monotonic()
        ready = worker.answer(WAIT_FOR_THE_WORKER)
        if ready.get("kind") != "ready":
            raise WorkerEnded(f"the worker began with {ready!r}")
        emit({"event": "ready", **{k: v for k, v in ready.items() if k != "kind"}, "since_start_ms": _ms(began)})
        if scan.files:
            sent, _ = state.send(name, worker, sorted(scan.files), {path: first for path in scan.files})
            for path in sent:
                state.sent[path] = scan.files[path]
        emit({"event": "watching", "root": root, "files": len(state.sent), "since_start_ms": _ms(began)})
        tell(f"watching {root}; Ctrl-C stops and takes the sandbox down")
        spine["code_version"] = programs.code_version(state.sent_digest)
        built.changed(goal_state.read(), spine["code_version"], first, state.sent_digest)
        next_look = time.monotonic() + interval
        while not stopping.is_set():
            # The builder's answers are taken as they come; the project is
            # looked at once every interval.
            built.poll(wait=max(0.0, next_look - time.monotonic()))
            if companion is not None:
                checks.poll()
                while not companion.written.empty():
                    checks.check(companion.written.get())
                while not companion.events.empty():
                    emit(companion.events.get())
            if jobs is not None:
                jobs.poll()
                while not jobs.figures_ready.empty():
                    built.hold_figures(*jobs.figures_ready.get())
                if built.idle():
                    # A completed job's results are read when the builder has nothing else to do.
                    reading = jobs.next_to_read()
                    if reading is not None:
                        built.read_results(*reading)
                while not jobs.events.empty():
                    emit(jobs.events.get())
                # After what the jobs service said, so that a ranking is said to be asked for before it is said.
                ready = jobs.rank_ready()
                if ready is not None:
                    built.rank(*ready)
            while answers is not None and not answers.empty():
                _answer(record, companion, jobs, answers.get())
            if stopping.is_set() or time.monotonic() < next_look:
                continue
            changed, noticed = state.look(name, worker)
            next_look = time.monotonic() + interval
            if any(is_code(path) for path in changed):
                spine["code_version"] = programs.code_version(state.sent_digest)
                built.changed(goal_state.read(), spine["code_version"], noticed, state.sent_digest)
        return 0
    except (openshell.SandboxError, project.ProjectError, WorkerEnded, programs.BuilderEnded,
            zunde.ZundeError) as error:
        tell(str(error))
        emit({"event": "failed", "why": str(error)})
        return 1
    finally:
        if gateway is not None:
            try:
                let_the_session_end(gateway, (companion, jobs), stop_now)
            except Exception:  # whatever became of the wait, the gateway is taken down
                pass
            gateway.close()
        for part in (companion, jobs):
            if part is not None:
                part.close()
                while not part.events.empty():
                    emit(part.events.get())
        for speaker in (checker, builder, worker):
            if speaker is not None:
                speaker.stop()
        try:
            openshell.delete(name)
            taken_down = True
        except openshell.SandboxError as error:
            tell(str(error))
            taken_down = False
        emit({"event": "stopped", "sandbox": name, "taken_down": taken_down,
              "stdin_bytes": {speaker.label: speaker.sent_bytes for speaker in (worker, builder, checker)
                              if speaker is not None}})
        record.close()
        for s, handler in previous.items():
            signal.signal(s, handler)


def stopper(stopping, stop_now):
    """The handler of Ctrl-C and SIGTERM. The first asks the watch to stop, which lets a session under way end; a
    second asks it to stop now. Standard input closing asks only the first."""
    signals = []

    def stop(signum, frame):
        signals.append(signum)
        stopping.set()
        if len(signals) > 1:
            stop_now.set()

    return stop


def let_the_session_end(gateway, parts, stop_now):
    """Holds the gateway's queue, so that nothing more begins, and waits for the session under way to end, for at most
    SESSION_WAIT_S or until STOP_NOW: zunde counts a model call it did not hear the end of at the most it could cost.
    What the PARTS say meanwhile, such as a card written, is printed."""
    under_way = gateway.hold()
    if under_way is None or stop_now.is_set():
        return
    what = operator.WHAT[under_way]
    quietly(tell, f"{what} is under way in zunde's sandbox: waiting up to {SESSION_WAIT_S} s for its session to end, "
                  "so that what it spends is counted whole; Ctrl-C again stops now")
    quietly(emit, {"event": "stopping", "waiting_for": what, "most_s": SESSION_WAIT_S})
    deadline = time.monotonic() + SESSION_WAIT_S
    while not gateway.settle(max(0.0, min(0.2, deadline - time.monotonic())), stop_now):
        for part in parts:
            while part is not None and not part.events.empty():
                quietly(emit, part.events.get())
        if stop_now.is_set() or time.monotonic() >= deadline:
            quietly(tell, f"stopping now: the session of {what} is cut off, and zunde counts a model call it did not "
                          "hear the end of at the most it could cost")
            return


def quietly(say, what):
    """Says WHAT with SAY, emit or tell, unless no one is left to hear it: the editor or the terminal that started the
    watch has gone. The session is waited for all the same."""
    try:
        say(what)
    except (OSError, ValueError):
        pass


def to_inbox(name, digest, data):
    """Uploads DATA into the sandbox's inbox, beside the project, as a file named DIGEST, for the builder to read once."""
    folder = tempfile.mkdtemp(prefix="qbuddy-inbox-")
    try:
        os.mkdir(os.path.join(folder, "inbox"), 0o700)
        with open(os.path.join(folder, "inbox", digest), "wb") as file:
            file.write(data)
        openshell.upload(name, os.path.join(folder, "inbox"), FOLDER_IN_SANDBOX + "/")
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _answers(ended=None):
    """The developer's words, read on standard input by a thread of their own: a queue of word lists. ENDED is
    called when standard input closes."""
    found = queue.Queue()

    def read():
        try:
            for line in sys.stdin:
                line = line.strip()
                if not line:
                    continue
                try:
                    said = json.loads(line)
                    if "answer" in said:
                        words = [said.get("answer"), said.get("card") or said.get("job")]
                    else:
                        words = [said.get("command"), said.get("entry") or said.get("job") or said.get("program")]
                        if said.get("ceiling_seconds") is not None:
                            words.append(str(said["ceiling_seconds"]))
                except (ValueError, AttributeError, TypeError):
                    words = line.split()
                found.put([word.lower() if index == 0 and isinstance(word, str) else word
                           for index, word in enumerate(words)])
        except (OSError, ValueError):
            pass
        if ended is not None:
            ended()

    threading.Thread(target=read, daemon=True).start()
    return found


def _answer(record, companion, jobs, words):
    """One line of the developer's: an answer to a proposal or a job, a job asked for, or a look at one."""
    word, rest = (words[0] if words else None), [w for w in words[1:] if isinstance(w, str)]
    if word in ("yes", "no") and len(rest) == 1:
        name = rest[0]
        if record.proposal(name) is not None and companion is not None:
            taken, why = companion.yes(name) if word == "yes" else companion.no(name)
            return emit({"event": "answer", "answer": word, "card": name, "taken": taken, "why": why})
        if record.job(name) is not None and jobs is not None:
            taken, why = jobs.yes(name) if word == "yes" else jobs.no(name)
            return emit({"event": "answer", "answer": word, "job": name, "taken": taken, "why": why})
        return emit({"event": "answer", "answer": word, "name": name, "taken": False,
                     "why": "no proposal or job of that name"})
    if word == "run" and jobs is not None and 1 <= len(rest) <= 2:
        ceiling = None
        if len(rest) == 2:
            if not rest[1].isdigit():
                return emit({"event": "command", "command": "run", "taken": False,
                             "why": "the ceiling is a whole number of seconds"})
            ceiling = int(rest[1])
        job, why, held = jobs.run(rest[0], ceiling)
        if held:
            return emit({"event": "command", "command": "run", "named": rest[0], "taken": True, "job": None,
                         "held": True, "why": why})
        return emit({"event": "command", "command": "run", "named": rest[0], "taken": job is not None, "job": job,
                     "why": why})
    if word == "dismiss" and companion is not None and len(rest) == 1:
        taken, why = companion.dismiss(rest[0])
        return emit({"event": "answer", "answer": "dismiss", "card": rest[0], "taken": taken, "why": why})
    if word == "undo" and companion is not None and len(rest) == 1:
        taken, why = companion.undo(rest[0])
        return emit({"event": "answer", "answer": "undo", "card": rest[0], "taken": taken, "why": why})
    if word == "look" and jobs is not None and len(rest) == 1:
        taken, why = jobs.look_now(rest[0])
        return emit({"event": "command", "command": "look", "job": rest[0], "taken": taken, "why": why})
    if word == "devices" and jobs is not None and not rest:
        taken, why = jobs.devices_now()
        return emit({"event": "command", "command": "devices", "taken": taken, "why": why})
    if word == "rank" and jobs is not None and not rest:
        taken, why = jobs.rank_now()
        return emit({"event": "command", "command": "rank", "taken": taken, "why": why})
    if word == "settle" and jobs is not None and len(rest) == 1:
        taken, why = jobs.settle_now(rest[0])
        return emit({"event": "command", "command": "settle", "job": rest[0], "taken": taken, "why": why})
    said = ("yes NAME, no NAME" + (", dismiss CARD, undo CARD" if companion is not None else "")
            + (", run ENTRY [SECONDS], look JOB, settle JOB, devices, rank" if jobs is not None else ""))
    return emit({"event": "command", "words": words, "taken": False, "why": f"a line is one of: {said}"})
