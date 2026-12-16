"""python -I -m qbuddy_worker.builder ROOT [--slow]

The program builder. It runs the developer's code once for each change and
writes down each program the code would send to IBM, without sending it; the
fast analysers then read each program from its bytes. protocol.md, beside
this file, says what it reads and answers.

Started with --slow, it is the builder that checks proposals: it builds the
code with a proposed edit, in a copy of the project, and compares the
program the edit makes with the one the code makes now, with the slow
analysers. It is a process of its own, so that a slow comparison never holds
up a save.

This process imports Qiskit and qiskit-ibm-runtime once, and then never
computes anything with them: each build and each analysis is done in a
process of its own, forked from this one, with nothing in it from the last.
A build that runs too long, or an analyser that does, is killed, and this
process goes on. The developer's code never runs here.
"""

import os

# Set before NumPy and Qiskit are imported: no thread of NumPy's and no pool
# of Qiskit's processes, so that this process stays one thread and can fork.
os.environ["OPENBLAS_NUM_THREADS"] = "1"
os.environ["OMP_NUM_THREADS"] = "1"
os.environ["QISKIT_PARALLEL"] = "FALSE"

import base64  # noqa: E402
import binascii  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
import resource  # noqa: E402
import select  # noqa: E402
import shutil  # noqa: E402
import signal  # noqa: E402
import sys  # noqa: E402
import tempfile  # noqa: E402
import time  # noqa: E402
import traceback  # noqa: E402
import warnings  # noqa: E402
from collections import OrderedDict  # noqa: E402

from . import PROTOCOL  # noqa: E402
from .paths import where  # noqa: E402

BUILDER_PROTOCOL = 2
# What a build may print, in all. Past it, a write fails in the build.
MOST_OUTPUT_BYTES = 16 * 1024 * 1024
# The end of what a build printed that is said with it.
OUTPUT_TAIL = 2000
# Programs held for analysis, the newest kept.
HELD_PROGRAMS = 32
# Warnings said for one build, the first kept.
MOST_WARNINGS = 30
DEFAULT_TIME_LIMIT = 30
# The most bytes an edited file may have.
MOST_EDITED_BYTES = 32 * 1024 * 1024
MOST_TIME_LIMIT = 600
# How long reading one job's results may take.
RESULTS_TIME_LIMIT = 60
PREDICT_TIME_LIMIT = 60
RANK_TIME_LIMIT = 120
MOST_RANKED_DEVICES = 6
MOST_FIGURES_BYTES = 8 << 20
MOST_FIGURES_HELD = 16


def say(message):
    sys.stdout.write(json.dumps(message, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def threads():
    return len(os.listdir("/proc/self/task"))


# ---------------------------------------------------------------- one build


def _warning(record, root):
    from .standins import here

    place = here(os.path.realpath(root), str(record.filename), record.lineno)
    return {"category": record.category.__name__, "message": str(record.message)[:300], "where": place}


def _sent(program):
    """A program as the child sends it to the builder: its bytes, and its PUBs' if they were written down, as base64."""
    sent = dict(program, data=base64.b64encode(program["data"]).decode("ascii"))
    given = program.get("pubs") or {}
    sent["pubs"] = base64.b64encode(given["data"]).decode("ascii") if given.get("data") else None
    if given.get("why"):
        sent["pubs_why"] = given["why"]
    return sent


def _build_in_child(root, full, device, write):
    """In the forked process: runs the developer's code, then writes what it found to `write` and ends."""
    from . import standins

    began = time.monotonic()
    caught = []

    def keep(message, category, filename, lineno, file=None, line=None):
        if len(caught) < MOST_WARNINGS:
            caught.append(warnings.WarningMessage(message, category, filename, lineno))

    warnings.simplefilter("always")
    warnings.showwarning = keep
    build = standins.Build(root, device)
    standins.put_in_place(build)
    said = {"how": "ended"}
    try:
        standins.run_entry(full)
    except standins.Held as held:
        frames = standins.stack_in_project(root, held)
        said = {"how": "held", "where": frames[-1] if frames else None}
    except SystemExit as ended:
        if ended.code not in (None, 0):
            said = {"how": "failed", "error": f"SystemExit: {ended.code!r}"[:500],
                    "frames": standins.stack_in_project(root, ended)}
    except BaseException as error:  # whatever the code raised is a result of the build
        said = {"how": "failed", "error": f"{type(error).__name__}: {error}"[:500],
                "frames": standins.stack_in_project(root, error)}
    said["programs"] = [_sent(program) for program in build.programs]
    said["legacy"] = build.legacy
    said["unknown_devices"] = build.unknown_devices
    seen = set()
    said["warnings"] = []
    for record in caught:
        warning = _warning(record, root)
        key = (warning["category"], warning["message"], warning["where"])
        if key not in seen:
            seen.add(key)
            said["warnings"].append(warning)
    said["ran_ms"] = round((time.monotonic() - began) * 1000, 1)
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except (OSError, ValueError):
            pass
    data = json.dumps(said, separators=(",", ":")).encode()
    view = memoryview(data)
    while view:
        view = view[os.write(write, view):]


def _edited_copy(root, tree, path, before, data):
    """In the forked process: copies the project into TREE and writes the edit there. Returns the copy's root, or why not."""
    copy = os.path.join(tree, "project")
    shutil.copytree(root, copy, symlinks=True)
    target = os.path.join(copy, path)
    try:
        with open(target, "rb") as file:
            found = hashlib.sha256(file.read()).hexdigest()
    except OSError as error:
        return None, f"the file the edit is for cannot be read: {error.strerror}"
    if found != before:
        return None, "the file in the sandbox is not the one the edit was made on"
    with open(target, "wb") as file:
        file.write(data)
    return copy, None


def _build_edited_in_child(root, tree, entry, path, before, data, device, write):
    copy, why = _edited_copy(root, tree, path, before, data)
    if copy is None:
        said = json.dumps({"how": "not_applied", "why": why, "programs": [], "legacy": [], "unknown_devices": [],
                           "warnings": []}).encode()
        view = memoryview(said)
        while view:
            view = view[os.write(write, view):]
        return
    os.chdir(copy)
    _build_in_child(copy, os.path.join(copy, entry), device, write)


def _become_a_child(output_path):
    """What every forked process does first: a group of its own, first to go when memory runs out, its output to a file."""
    os.setsid()
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    try:
        with open("/proc/self/oom_score_adj", "w") as file:
            file.write("1000")
    except OSError:
        pass
    resource.setrlimit(resource.RLIMIT_FSIZE, (MOST_OUTPUT_BYTES, MOST_OUTPUT_BYTES))
    null = os.open(os.devnull, os.O_RDONLY)
    os.dup2(null, 0)
    out = os.open(output_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.dup2(out, 1)
    os.dup2(out, 2)


def _end_group(pid):
    try:
        os.killpg(pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def _reap(pid, deadline):
    """Waits for the child until the deadline, then kills its group. Returns its wait status, or None if it was killed."""
    while True:
        done, status = os.waitpid(pid, os.WNOHANG)
        if done:
            _end_group(pid)  # what it started and left behind
            return status
        if time.monotonic() >= deadline:
            _end_group(pid)
            os.waitpid(pid, 0)
            return None
        time.sleep(0.005)


def _tail(path):
    try:
        with open(path, "rb") as file:
            file.seek(0, os.SEEK_END)
            size = file.tell()
            file.seek(max(0, size - OUTPUT_TAIL))
            return file.read().decode("utf-8", "replace"), size
    except OSError:
        return "", 0
    finally:
        try:
            os.remove(path)
        except OSError:
            pass


class NotCarried(Exception):
    """The bytes a request was to carry could not be had."""


class Builder:
    def __init__(self, root, slow=False):
        self.root = root
        self.slow = slow
        # Where the host uploads what is too large for this process's standard input: OpenShell streams at most
        # 4 MiB into it, in all (decision 0018). Beside the project, never in it.
        self.inbox = os.path.join(os.path.dirname(os.path.abspath(root)), "inbox")
        self.held = OrderedDict()  # program digest -> its bytes
        self.given = {}  # program digest -> the bytes of the PUBs it was made from (pubs.py), while it is held
        self.figures = OrderedDict()  # figures digest -> (device, what IBM reported, decoded)

    def _keep(self, digest, data, pubs=None):
        self.held[digest] = data
        self.held.move_to_end(digest)
        if pubs is not None:
            self.given[digest] = pubs
        while len(self.held) > HELD_PROGRAMS:
            gone, _ = self.held.popitem(last=False)
            self.given.pop(gone, None)

    def build(self, request):
        from . import envelope

        entry = request.get("entry")
        full = where(self.root, entry)
        if full is None or not os.path.isfile(full) or not entry.endswith((".py", ".ipynb")):
            return {"kind": "refused", "id": request.get("id"), "why": "the entry is not a Python file or notebook under the project"}
        device = request.get("device")
        limit = request.get("time_limit", DEFAULT_TIME_LIMIT)
        if not isinstance(limit, int) or not 1 <= limit <= MOST_TIME_LIMIT:
            return {"kind": "refused", "id": request.get("id"), "why": f"time_limit is a whole number of seconds from 1 to {MOST_TIME_LIMIT}"}
        edit = request.get("edit")
        tree = None
        if edit is not None:
            refused = self._check_edit(edit)
            if refused is not None:
                return {"kind": "refused", "id": request.get("id"), "why": refused}
            data = base64.b64decode(edit["data"])
            tree = tempfile.mkdtemp(prefix="qbuddy-proposal-", dir="/tmp")
        output = f"/tmp/qbuddy-build-{os.getpid()}-{time.monotonic_ns()}.out"
        began = time.monotonic()
        read, write = os.pipe()
        pid = os.fork()
        if pid == 0:
            try:
                os.close(read)
                _become_a_child(output)
                if tree is None:
                    _build_in_child(self.root, full, device, write)
                else:
                    _build_edited_in_child(self.root, tree, entry, edit["path"], edit["sha256"], data, device, write)
            finally:
                os._exit(0)
        os.close(write)
        deadline = began + limit
        chunks = []
        too_long = False
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                too_long = True
                break
            ready, _, _ = select.select([read], [], [], left)
            if not ready:
                continue
            chunk = os.read(read, 1 << 20)
            if not chunk:
                break
            chunks.append(chunk)
        os.close(read)
        status = _reap(pid, time.monotonic() + (0 if too_long else 5))
        if tree is not None:
            shutil.rmtree(tree, ignore_errors=True)
        printed, printed_bytes = _tail(output)
        answer = {"kind": "built", "id": request.get("id"), "entry": entry, "device": device,
                  "took_ms": round((time.monotonic() - began) * 1000, 1),
                  "printed": printed, "printed_bytes": printed_bytes}
        if edit is not None:
            answer["edit"] = {"path": edit["path"], "before": edit["sha256"],
                              "after": hashlib.sha256(data).hexdigest()}
        if too_long:
            return answer | {"how": "too_long", "why": f"the build took longer than {limit} s and was stopped",
                             "programs": []}
        try:
            said = json.loads(b"".join(chunks))
        except ValueError:
            why = "the build ended without saying what it found"
            if status is not None and os.WIFSIGNALED(status):
                why += f": it was ended by signal {os.WTERMSIG(status)}"
            elif status is not None and os.WIFEXITED(status):
                why += f": the process ended with {os.WEXITSTATUS(status)}"
            return answer | {"how": "killed", "why": why, "programs": []}
        answer |= said
        for program in answer["programs"]:
            made = base64.b64decode(program["data"])
            program["sha256"] = envelope.digest(made)
            program["bytes"] = len(made)
            given = base64.b64decode(program["pubs"]) if program.get("pubs") else None
            program["pubs_sha256"] = None if given is None else envelope.digest(given)
            self._keep(program["sha256"], made, given)
        return answer

    def _check_edit(self, edit):
        """Why an edit cannot be built, or None."""
        if not isinstance(edit, dict) or set(edit) != {"path", "sha256", "data"}:
            return "an edit is {path, sha256, data}"
        path = edit["path"]
        full = where(self.root, path) if isinstance(path, str) else None
        if full is None or not os.path.isfile(full):
            return "the edit's file is not a file under the project"
        if not isinstance(edit["sha256"], str) or len(edit["sha256"]) != 64:
            return "the edit's sha256 is the digest of the file it was made on"
        try:
            data = base64.b64decode(edit["data"], validate=True)
        except (binascii.Error, TypeError, ValueError):
            return "the edit's data is not base64"
        if len(data) > MOST_EDITED_BYTES:
            return f"the edited file is larger than {MOST_EDITED_BYTES} bytes"
        return None

    def carried(self, request, most=None):
        """The bytes a request carries: base64 in `data`, or a file the host uploaded into the inbox, named by its
        SHA-256 in `file`, which is read once and removed. NotCarried says why there are none."""
        if "file" in request:
            name = request.get("file")
            if not isinstance(name, str) or len(name) != 64 or any(c not in "0123456789abcdef" for c in name):
                raise NotCarried("the file is not named by a SHA-256")
            path = os.path.join(self.inbox, name)
            try:
                size = os.stat(path).st_size
            except OSError:
                raise NotCarried("no such file was uploaded") from None
            if most is not None and size > most:
                raise NotCarried(f"the file is larger than {most} bytes")
            with open(path, "rb") as file:
                data = file.read()
            try:
                os.remove(path)
            except OSError:
                pass
            if hashlib.sha256(data).hexdigest() != name:
                raise NotCarried("the file is not of the digest it is named by")
            return data
        try:
            data = base64.b64decode(request.get("data") or "", validate=True)
        except (binascii.Error, TypeError, ValueError):
            raise NotCarried("the data is not base64") from None
        if most is not None and len(data) > most:
            raise NotCarried(f"the data is larger than {most} bytes")
        return data

    def hold(self, request):
        """Keeps a program's bytes, sent by the host, to be compared; and the PUBs it was made from, if sent
        ("pubs", base64, of the digest "pubs_sha256")."""
        from . import envelope
        from . import pubs as pubs_module

        try:
            data = self.carried(request)
        except NotCarried as why:
            return {"kind": "refused", "id": request.get("id"), "why": str(why)}
        digest = envelope.digest(data)
        if digest != request.get("sha256"):
            return {"kind": "refused", "id": request.get("id"), "why": "the bytes are not of the digest named"}
        given = None
        if request.get("pubs") is not None:
            try:
                given = base64.b64decode(request["pubs"], validate=True)
            except (TypeError, ValueError):
                return {"kind": "refused", "id": request.get("id"), "why": "the PUBs are not base64"}
            if len(given) > pubs_module.MOST_BYTES or hashlib.sha256(given).hexdigest() != request.get("pubs_sha256"):
                return {"kind": "refused", "id": request.get("id"), "why": "the PUBs are not of the digest named"}
        self._keep(digest, data, given)
        return {"kind": "held", "id": request.get("id"), "sha256": digest, "pubs": given is not None}

    # ------------------------------------------------------------ figures

    def hold_figures(self, request):
        """Keeps the figures IBM reports for a device, as `GET /backends/NAME/properties` answered, sent by the host."""
        about = {"id": request.get("id"), "sha256": request.get("sha256"), "device": request.get("device")}
        try:
            data = self.carried(request, MOST_FIGURES_BYTES)
        except NotCarried as why:
            return {**about, "kind": "refused", "why": str(why)}
        if hashlib.sha256(data).hexdigest() != request.get("sha256"):
            return {**about, "kind": "refused", "why": "the figures are not of the digest named"}
        try:
            figures = json.loads(data)
        except ValueError:
            return {**about, "kind": "refused", "why": "the figures are not JSON"}
        if not (isinstance(figures, dict) and isinstance(figures.get("qubits"), list)
                and isinstance(figures.get("gates"), list) and isinstance(figures.get("last_update_date"), str)):
            return {**about, "kind": "refused", "why": "the figures are not a device's properties"}
        self.figures[request["sha256"]] = (request.get("device"), figures)
        while len(self.figures) > MOST_FIGURES_HELD:
            self.figures.popitem(last=False)
        return {**about, "kind": "figures", "last_update_date": figures["last_update_date"],
                "qubits": len(figures["qubits"])}

    def predict(self, request):
        """Predicts a held program's outcomes under held figures, in a forked process, in its time limit."""
        from . import analysers
        from .analysers import outcomes

        about = {"kind": "predicted", "id": request.get("id"), "sha256": request.get("sha256"),
                 "figures": request.get("figures")}
        program_data = self.held.get(request.get("sha256"))
        if program_data is None:
            return {**about, "kind": "refused", "why": "no program of that digest is held: hold it first"}
        if request.get("figures") not in self.figures:
            return {**about, "kind": "refused", "why": "no figures of that digest are held: send them first"}
        device, figures = self.figures[request["figures"]]
        if request.get("device") != device:
            return {**about, "kind": "refused", "why": f"the figures are {device}'s, not {request.get('device')}'s"}

        def work(write):
            from . import standins

            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    program = analysers.Program(program_data, device, request.get("goal_device"))
                    target = standins.reported_target(device, figures)
                    said = outcomes.analyse(program, target, {"sha256": request["figures"],
                                                              "last_update_date": figures["last_update_date"]})
                answer = {"identity": program.identity, "reading": said["reading"]}
            except Exception as error:  # a fault in predicting is the prediction's, said
                answer = {"failed": f"{type(error).__name__}: {str(error)[:300]}"}
            line = (json.dumps(answer, separators=(",", ":")) + "\n").encode()
            view = memoryview(line)
            while view:
                view = view[os.write(write, view):]

        began = time.monotonic()
        said = self._once(work, PREDICT_TIME_LIMIT)
        return {**about, "version": outcomes.VERSION, "took_ms": round((time.monotonic() - began) * 1000, 1),
                **said}

    # ------------------------------------------------------------ ranking

    def rank(self, request):
        """Figures a held program on each device whose held figures the request names, compiled the same way for
        each, in a forked process, in its time limit (decision 0026)."""
        from . import analysers, ranking

        about = {"kind": "ranked", "id": request.get("id"), "sha256": request.get("sha256")}
        program_data = self.held.get(request.get("sha256"))
        if program_data is None:
            return {**about, "kind": "refused", "why": "no program of that digest is held: hold it first"}
        named = request.get("devices")
        if not isinstance(named, dict) or not 0 < len(named) <= MOST_RANKED_DEVICES:
            return {**about, "kind": "refused",
                    "why": f"name from 1 to {MOST_RANKED_DEVICES} devices, each with the digest of its figures"}
        for device, figures in named.items():
            if figures not in self.figures:
                return {**about, "kind": "refused", "why": f"no figures of that digest are held for {device}: "
                                                           "send them first"}
            if self.figures[figures][0] != device:
                return {**about, "kind": "refused", "why": f"the figures are {self.figures[figures][0]}'s, "
                                                           f"not {device}'s"}

        def work(write):
            from . import standins

            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    program = analysers.Program(program_data, request.get("device"), None,
                                                given=self.given.get(request["sha256"]))
                    targets, unknown = {}, {}
                    for device, figures in named.items():
                        target = standins.reported_target(device, self.figures[figures][1])
                        if target is None:
                            unknown[device] = {"why": "QBuddy knows no layout of it: qiskit-ibm-runtime has no fake "
                                                      "of it"}
                        else:
                            targets[device] = target
                    said = ranking.rank(program, targets)
                    said["devices"].update(unknown)
                answer = {"identity": program.identity, **said}
            except Exception as error:  # a fault in ranking is the ranking's, said
                answer = {"failed": f"{type(error).__name__}: {str(error)[:300]}"}
            line = (json.dumps(answer, separators=(",", ":")) + "\n").encode()
            view = memoryview(line)
            while view:
                view = view[os.write(write, view):]

        began = time.monotonic()
        said = self._once(work, RANK_TIME_LIMIT)
        return {**about, "version": ranking.VERSION, "took_ms": round((time.monotonic() - began) * 1000, 1), **said}

    # ------------------------------------------------------------ results

    def results(self, request):
        """Reads a job's results against the held program they are of, in a forked process, in its time limit."""
        from . import results

        about = {"kind": "results", "id": request.get("id"), "sha256": request.get("sha256"),
                 "result": request.get("result")}
        try:
            data = self.carried(request)
        except NotCarried as why:
            return {**about, "kind": "refused", "why": str(why)}
        program = self.held.get(request.get("sha256"))
        if program is None:
            return {**about, "kind": "refused", "why": "no program of that digest is held: hold it first"}
        if hashlib.sha256(data).hexdigest() != request.get("result"):
            return {**about, "kind": "refused", "why": "the results are not of the digest named"}

        def work(write):
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    answer = results.read(program, data)
            except results.NotRead as reason:
                answer = {"failed": str(reason)}
            except Exception as error:  # a fault in reading is the reading's, said
                answer = {"failed": f"{type(error).__name__}: {str(error)[:300]}"}
            line = (json.dumps(answer, separators=(",", ":")) + "\n").encode()
            view = memoryview(line)
            while view:
                view = view[os.write(write, view):]

        began = time.monotonic()
        said = self._once(work, RESULTS_TIME_LIMIT)
        return {**about, "version": results.VERSION, "took_ms": round((time.monotonic() - began) * 1000, 1), **said}

    def _once(self, work, limit):
        """Runs WORK(write) in a forked process that writes one JSON line; its answer, or why there is none."""
        output = f"/tmp/qbuddy-once-{os.getpid()}-{time.monotonic_ns()}.out"
        read, write = os.pipe()
        pid = os.fork()
        if pid == 0:
            try:
                os.close(read)
                _become_a_child(output)
                work(write)
            except BaseException:
                traceback.print_exc()
            finally:
                os._exit(0)
        os.close(write)
        deadline = time.monotonic() + limit
        buffer, ended = b"", False
        while b"\n" not in buffer:
            ready, _, _ = select.select([read], [], [], max(0.0, deadline - time.monotonic()))
            if not ready:
                break
            chunk = os.read(read, 1 << 20)
            if not chunk:
                ended = True
                break
            buffer += chunk
        os.close(read)
        _reap(pid, time.monotonic() + (5 if ended or b"\n" in buffer else 0))
        printed, _ = _tail(output)
        if b"\n" in buffer:
            return json.loads(buffer.split(b"\n", 1)[0])
        if ended:
            return {"failed": "it ended without an answer" + (f": {printed[-300:]}" if printed else "")}
        return {"failed": f"it took longer than {limit} s and was stopped"}

    # ------------------------------------------------------------ analysis

    def analyse(self, request):
        """Reads one held program with each fast analyser, each in its time limit. Says one line per analyser."""
        from . import analysers

        digest = request.get("sha256")
        data = self.held.get(digest)
        if data is None:
            say({"kind": "refused", "id": request.get("id"), "sha256": digest,
                 "why": "no program of that digest is held: build it again"})
            return
        context = {"device": request.get("device"), "goal_device": request.get("goal_device"),
                   "known": set(request.get("known") or []), "pubs": self.given.get(digest),
                   "goal": request.get("goal"), "goal_key": request.get("goal_key"),
                   "calibration_id": request.get("calibration_id")}
        self._watch(request, lambda names, write: analysers.run(data, context, names, write),
                    [analyser.NAME for analyser in analysers.ALL], analysers.BY_NAME,
                    ("program", "reading", "analysed"), {"sha256": digest})

    def compare(self, request):
        """Compares two held programs with each slow analyser, each in its time limit. Says one line per analyser."""
        from . import slow

        if not self.slow:
            say({"kind": "refused", "id": request.get("id"), "why": "this builder was started without --slow"})
            return
        before = self.held.get(request.get("before"))
        after = self.held.get(request.get("after"))
        if before is None or after is None:
            say({"kind": "refused", "id": request.get("id"), "before": request.get("before"),
                 "after": request.get("after"), "why": "both programs must be held: hold or build them first"})
            return
        context = {"device_before": request.get("device_before"), "device_after": request.get("device_after"),
                   "goal_device": request.get("goal_device"), "goal": request.get("goal"),
                   "pubs_before": self.given.get(request.get("before")),
                   "pubs_after": self.given.get(request.get("after"))}
        self._watch(request, lambda names, write: slow.run(before, after, context, names, write),
                    [analyser.NAME for analyser in slow.ALL], slow.BY_NAME,
                    ("pair", "comparison", "compared"), {"before": request["before"], "after": request["after"]})

    def _watch(self, request, work, names, by_name, kinds, about):
        """Runs analysers in forked processes, each in its time limit. One that fails or overruns is said, and the rest go on in a new process."""
        first_kind, step_kind, done_kind = kinds
        left = list(names)
        told_first = False
        while left:
            pid, read, output = self._fork(work, left)
            current, deadline = None, time.monotonic() + 60  # until the first analyser starts
            buffer = b""
            ended = False
            while not ended:
                timeout = max(0.0, deadline - time.monotonic())
                ready, _, _ = select.select([read], [], [], timeout)
                if not ready:
                    break  # the current analyser, or the decoding, took too long
                chunk = os.read(read, 1 << 20)
                if not chunk:
                    ended = True
                    break
                buffer += chunk
                while b"\n" in buffer:
                    line, buffer = buffer.split(b"\n", 1)
                    message = json.loads(line)
                    kind = message.get("kind")
                    if kind == "starting":
                        current = message["analyser"]
                        deadline = time.monotonic() + message["limit"]
                        continue
                    if kind == first_kind:
                        if told_first:
                            continue
                        told_first = True
                    if kind == step_kind:
                        left.remove(message["analyser"])
                        current = None
                    if kind == done_kind:
                        left = []
                    message["id"] = request.get("id")
                    say(message)
            os.close(read)
            _reap(pid, time.monotonic() + (5 if ended else 0))
            printed, _ = _tail(output)
            if not left:
                break
            failed = current or "decoding"
            why = ("took longer than its time limit and was stopped" if not ended
                   else "ended without an answer" + (f": {printed[-300:]}" if printed else ""))
            if failed == "decoding":
                say({"kind": done_kind, "id": request.get("id"), **about,
                     "failed": f"the program could not be read: {why}"})
                return
            message = {"kind": step_kind, "id": request.get("id"), **about, "analyser": failed,
                       "version": by_name[failed].VERSION, "failed": why, "findings": []}
            if step_kind == "comparison":
                message["evidence"] = {"strength": "not shown", "says": f"The {failed} analyser {why}."}
            say(message)
            left.remove(failed)
            if not left:
                say({"kind": done_kind, "id": request.get("id"), **about})

    def _fork(self, work, names):
        output = f"/tmp/qbuddy-analysis-{os.getpid()}-{time.monotonic_ns()}.out"
        read, write = os.pipe()
        pid = os.fork()
        if pid == 0:
            try:
                os.close(read)
                _become_a_child(output)
                work(names, write)
            except BaseException:
                traceback.print_exc()
            finally:
                os._exit(0)
        os.close(write)
        return pid, read, output


def main():
    if len(sys.argv) not in (2, 3) or (len(sys.argv) == 3 and sys.argv[2] != "--slow"):
        sys.stderr.write("usage: python -I -m qbuddy_worker.builder ROOT [--slow]\n")
        return 2
    root = sys.argv[1]
    checks_proposals = len(sys.argv) == 3
    began = time.monotonic()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        # Everything a build or an analysis imports, once, here: each process
        # forked from this one has it already.
        import qiskit
        import qiskit_ibm_runtime
        import qiskit_ibm_runtime.fake_provider  # noqa: F401
        import qiskit_aer  # noqa: F401
        import qiskit_aer.noise  # noqa: F401
        from qiskit_ibm_runtime.quantum_program import params_converters  # noqa: F401
        from qiskit_ibm_runtime.decoders.executor import decoder  # noqa: F401
        from qiskit_ibm_runtime.decoders.executor_sampler import decoder as _  # noqa: F401

        from . import analysers, envelope, results, slow, standins  # noqa: F401
        analysers.import_all()
        if checks_proposals:
            slow.import_all()
    say({"kind": "ready", "protocol": BUILDER_PROTOCOL, "worker_protocol": PROTOCOL,
         "python": sys.version.split()[0], "qiskit": qiskit.__version__,
         "qiskit_ibm_runtime": qiskit_ibm_runtime.__version__,
         "analysers": [{"name": analyser.NAME, "version": analyser.VERSION, "limit": analyser.TIME_LIMIT}
                       | ({"reads_goal": True} if getattr(analyser, "READS_GOAL", False) else {})
                       for analyser in analysers.ALL],
         "slow_analysers": [{"name": analyser.NAME, "version": analyser.VERSION, "limit": analyser.TIME_LIMIT}
                            for analyser in slow.ALL],
         "threads": threads(), "import_ms": round((time.monotonic() - began) * 1000), "root": root})
    builder = Builder(root, slow=checks_proposals)
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            request = json.loads(line)
            if not isinstance(request, dict):
                raise ValueError("not an object")
        except ValueError:
            say({"kind": "refused", "why": "the request is not a JSON object"})
            continue
        op = request.get("op")
        if op == "build":
            say(builder.build(request))
        elif op == "analyse":
            builder.analyse(request)
        elif op == "hold":
            say(builder.hold(request))
        elif op == "compare":
            builder.compare(request)
        elif op == "results":
            say(builder.results(request))
        elif op == "figures":
            say(builder.hold_figures(request))
        elif op == "predict":
            say(builder.predict(request))
        elif op == "rank":
            say(builder.rank(request))
        elif op == "ping":
            say({"kind": "pong", "id": request.get("id"), "threads": threads()})
        else:
            say({"kind": "refused", "id": request.get("id"), "why": f"no such request: {op!r}"[:200]})
    return 0


if __name__ == "__main__":
    sys.exit(main())
