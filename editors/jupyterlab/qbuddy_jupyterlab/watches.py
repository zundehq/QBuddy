"""QBuddy's watches, for JupyterLab: one `qbuddy watch` for each project a notebook or file of it is open from.

It runs in the Jupyter server's process and imports nothing of Jupyter's, so that it is tested with no Jupyter.

- A project is the nearest folder, at or above an open file and inside the folder JupyterLab serves, with a
  `qbuddy.toml`, as VS Code's extension watches a folder of the workspace with one.
- `qbuddy` is, in order: c.QBuddy.command, QBUDDY_COMMAND, the QBuddy that came with this package (launcher.py), or
  the one on the server's PATH.
- The watch is started as VS Code starts it: `qbuddy watch FOLDER`, with `--hardware` if the developer turned hardware
  on, with QBUDDY_EDITOR=jupyterlab, and with QBUDDY_TELEMETRY=off if they turned QBuddy's telemetry off.
- Its events are kept in order, numbered, for each page to read from where it is, as long as it is open.
- A line to the watch is one of the answers it takes, checked here first.
- **It stops** when the developer stops it, when no page has asked about it for IDLE_S, and when the Jupyter server
  stops. A watch started by an editor also stops by itself when its standard input closes, so one is never left
  behind a server that ended without stopping it. A watch can ask for cards by itself, which cost money: none is kept
  running with no page to show them.
"""

import asyncio
import collections
import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time

from . import launcher

FILE = "qbuddy.toml"
IDLE_S = 600                 # a watch no page has asked about for this long is stopped
MOST_EVENTS = 20000          # the events kept for a page that opens later; the oldest go first
STOP_WAIT_S = 100            # a watch asked to stop is killed if it has not stopped by then: it lets a session
                             # under way in zunde's sandbox end, for at most 60 s, then takes its sandbox down
COMMAND_WAIT_S = 30          # `qbuddy jobs`, `qbuddy accuracy` and `qbuddy cards` must answer within this
NAME = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")
DOLLARS = re.compile(r"^\d{1,3}(\.\d{1,2})?$")
GOAL_DIGEST = re.compile(r"^([0-9a-f]{64}|none)$")
CARD_ANSWERS = ("yes", "no", "dismiss", "undo")
JOB_ANSWERS = ("yes", "no")
COMMAND_VARIABLE = "QBUDDY_COMMAND"


class WatchError(Exception):
    """A request QBuddy refuses: the words say why."""


def project_of(root_dir, path):
    """The project PATH, a path from ROOT_DIR as JupyterLab names it, is in: (its folder, its path from ROOT_DIR, '' for
    ROOT_DIR itself), or None if no folder at or above it inside ROOT_DIR has a qbuddy.toml."""
    if not isinstance(path, str) or path.startswith(("/", "\\")) or "\0" in path or len(path) > 4096:
        raise WatchError("the path is not one inside the folder JupyterLab serves")
    root = os.path.realpath(root_dir)
    full = os.path.realpath(os.path.join(root, path))
    if full != root and not full.startswith(root + os.sep):
        raise WatchError("the path is not one inside the folder JupyterLab serves")
    folder = full if os.path.isdir(full) else os.path.dirname(full)
    while True:
        if os.path.isfile(os.path.join(folder, FILE)):
            relative = "" if folder == root else os.path.relpath(folder, root).replace(os.sep, "/")
            return folder, relative
        if folder == root:
            return None
        folder = os.path.dirname(folder)


def line_for(said):
    """The line written to the watch for one of the developer's answers, as the page sent it; WatchError if it is not
    one the watch takes."""
    if not isinstance(said, dict):
        raise WatchError("not an answer QBuddy takes")
    if "answer" in said:
        word = said.get("answer")
        for key, words in (("card", CARD_ANSWERS), ("job", JOB_ANSWERS)):
            name = said.get(key)
            if name is not None:
                if word not in words or not isinstance(name, str) or not NAME.match(name):
                    raise WatchError("not an answer QBuddy takes")
                return json.dumps({"answer": word, key: name}) + "\n"
        raise WatchError("an answer names a card or a job")
    if said.get("command") in ("devices", "rank") and set(said) == {"command"}:
        return json.dumps({"command": said["command"]}) + "\n"
    if said.get("command") == "run":
        program = said.get("program")
        if not isinstance(program, str) or not NAME.match(program):
            raise WatchError("a job is asked for by its program's digest")
        return json.dumps({"command": "run", "program": program}) + "\n"
    raise WatchError("not an answer QBuddy takes")


def json_lines(text):
    found = []
    for line in (text or "").splitlines():
        try:
            found.append(json.loads(line))
        except ValueError:
            continue
    return found


class Watch:
    """One `qbuddy watch` of one project, and the events it has printed."""

    def __init__(self, command, folder, project, hardware, telemetry, run):
        self.command = command           # a list: the command, and what it is given before QBuddy's own arguments
        self.folder = folder
        self.project = project
        self.hardware = hardware
        self.telemetry = telemetry
        self.run = run                   # this watch's number in the server: a page that saw another starts again
        self.lock = threading.Lock()
        self.events = collections.deque()
        self.first = 0                   # the number of the oldest event kept
        self.next = 0                    # the number the next event will have
        self.state = "starting"          # starting, running or ended
        self.ended_by = None             # failed, stopped (by the developer), idle or restart
        self.why = None
        self.said = collections.deque(maxlen=50)   # what it wrote last to its standard error
        self.waiters = []
        self.polled = time.monotonic()
        self.process = None
        self.stopping = None             # once it is asked to stop: the thread that ends when it has

    def start(self):
        with self.lock:
            if self.state == "ended":    # stopped while it waited for the watch before it to end: it is not started
                return
        args = [*self.command, "watch", self.folder] + (["--hardware"] if self.hardware else [])
        env = dict(os.environ, QBUDDY_EDITOR="jupyterlab")
        if not self.telemetry:
            env["QBUDDY_TELEMETRY"] = "off"
        try:
            self.process = subprocess.Popen(args, cwd=self.folder, env=env, stdin=subprocess.PIPE,
                                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                            encoding="utf-8", errors="replace", bufsize=1)
        except OSError as error:
            self._end("failed", f"{self.command[0]} could not be started ({error.strerror or error}). Set "
                                f"{COMMAND_VARIABLE}, or c.QBuddy.command, to the qbuddy command, such as "
                                "~/qbuddy/bin/qbuddy.")
            return
        with self.lock:
            self.state = "running"
        threading.Thread(target=self._read_errors, name=f"qbuddy-stderr {self.project}", daemon=True).start()
        threading.Thread(target=self._read, name=f"qbuddy-events {self.project}", daemon=True).start()

    def _read(self):
        for line in self.process.stdout:
            line = line.strip()
            if not line:
                continue
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict):
                self._keep(event)
        self.process.stdout.close()
        code = self.process.wait()
        with self.lock:
            try:
                self.process.stdin.close()
            except (OSError, ValueError):
                pass
        with self.lock:
            by = self.ended_by
        if by is None:
            # It ended before it was asked to: what it said last is why, such as a folder watched already.
            said = self.said[-1] if self.said else ""
            if code:
                self._end("failed", said.removeprefix("qbuddy: ") or f"qbuddy watch ended with {code}")
            else:
                self._end("stopped", "the watch ended")
        else:
            self._end(by, self.why)

    def _read_errors(self):
        for line in self.process.stderr:
            line = line.strip()
            if line:
                self.said.append(line)
        self.process.stderr.close()

    def _keep(self, event):
        with self.lock:
            self.events.append(event)
            self.next += 1
            while len(self.events) > MOST_EVENTS:
                self.events.popleft()
                self.first += 1
            self._wake()

    def _end(self, by, why):
        with self.lock:
            self.state = "ended"
            self.ended_by = by
            self.why = why
            self._wake()

    def _wake(self):
        waiting, self.waiters = self.waiters, []
        for loop, future in waiting:
            loop.call_soon_threadsafe(lambda f=future: f.done() or f.set_result(None))

    async def wait(self, after, most_s):
        """Returns once there is an event numbered AFTER or later, or the watch has ended, or MOST_S has passed."""
        self.polled = time.monotonic()
        with self.lock:
            if self.next > after or self.state == "ended":
                return
            loop = asyncio.get_running_loop()
            future = loop.create_future()
            self.waiters.append((loop, future))
        try:
            await asyncio.wait_for(future, most_s)
        except asyncio.TimeoutError:
            pass
        finally:
            self.polled = time.monotonic()

    def since(self, after):
        """The events numbered AFTER and later that are still kept, and how the watch stands."""
        with self.lock:
            start = max(after, self.first)
            events = list(self.events)[start - self.first:] if start < self.next else []
            return {"project": self.project, "run": self.run, "first": self.first, "from": start, "next": self.next,
                    "events": events, "state": self.state, "ended_by": self.ended_by, "why": self.why,
                    "hardware": self.hardware}

    def send(self, line):
        with self.lock:
            if self.state != "running" or self.process is None or self.process.stdin is None:
                return False
            try:
                self.process.stdin.write(line)
                self.process.stdin.flush()
            except (OSError, ValueError):
                return False
            return True

    def stop(self, by="stopped", why=None):
        """Asks the watch to stop: its standard input is closed, and it is sent SIGTERM; it is killed if it has not
        stopped within STOP_WAIT_S. Returns a thread that ends when it has. Asked a second time, it is not signalled
        again: a watch takes a second SIGTERM as "stop now", which cuts short the session it was letting end."""
        with self.lock:
            if self.ended_by is None:
                self.ended_by = by
                self.why = why
            process = self.process
            if process is not None and self.stopping is not None:
                return self.stopping
            if process is not None:
                def wait():
                    try:
                        process.wait(STOP_WAIT_S)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()

                self.stopping = waiting = threading.Thread(target=wait, daemon=True)
                waiting.start()
        if process is None:
            self._end(by, why)
            return None
        try:
            process.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            process.send_signal(signal.SIGTERM)
        except OSError:
            pass
        return waiting


class Watches:
    """Every watch the Jupyter server runs, by project."""

    def __init__(self, root_dir, command=None):
        self.root_dir = os.path.realpath(os.path.expanduser(root_dir))
        self.chosen = command
        self.lock = threading.Lock()
        self.watches = {}
        self.runs = 0

    def command(self):
        """The command that runs QBuddy, as a list."""
        named = self.chosen or os.environ.get(COMMAND_VARIABLE)
        if named:
            return [named]
        return launcher.command() or [shutil.which("qbuddy") or "qbuddy"]

    def ensure(self, path, hardware, telemetry, again=False):
        """The watch of the project PATH is in, started if it is not running: with HARDWARE and TELEMETRY as the
        developer set them, and again after the developer stopped it, or it failed, only if AGAIN. None if PATH is in
        no project."""
        found = project_of(self.root_dir, path)
        if found is None:
            return None
        folder, project = found
        hardware, telemetry = bool(hardware), bool(telemetry)
        with self.lock:
            watch = self.watches.get(project)
            # A watch asked to stop that has not ended yet is over all the same: it is not the one to go on with. A
            # page that stops QBuddy and starts it again at once (QBuddy: Restart, or cards just set up) asks while
            # the old watch is still taking its sandbox down, and is given a new one, started once the old has ended.
            over = watch is not None and (watch.state == "ended" or watch.ended_by is not None)
            if watch is not None and not over and (watch.hardware, watch.telemetry) == (hardware, telemetry):
                return watch.since(watch.next) | {"started": False}
            if over and watch.ended_by in ("failed", "stopped") and not again:
                return watch.since(watch.next) | {"started": False}
            old = watch
            self.runs += 1
            watch = Watch(self.command(), folder, project, hardware, telemetry, self.runs)
            self.watches[project] = watch
        if old is not None and old.state != "ended":
            stopping = old.stop("restart", "started again with other settings")
            if stopping is not None:
                stopping.join(STOP_WAIT_S + 5)
        watch.start()
        return watch.since(0) | {"started": True}

    def get(self, project):
        with self.lock:
            return self.watches.get(project) if isinstance(project, str) else None

    def say(self, project, said):
        watch = self.get(project)
        if watch is None:
            raise WatchError("QBuddy is not watching that project")
        return watch.send(line_for(said))

    def _qbuddy(self, *args):
        try:
            done = subprocess.run([*self.command(), *args], capture_output=True, text=True, timeout=COMMAND_WAIT_S,
                                  env=dict(os.environ, QBUDDY_EDITOR="jupyterlab"))
        except (OSError, subprocess.TimeoutExpired) as error:
            return None, str(error)
        return (done.stdout, None) if done.returncode == 0 else (None, (done.stderr or done.stdout).strip())

    def history(self, project):
        """What `qbuddy jobs FOLDER` and `qbuddy accuracy FOLDER` print: every job of the project, and its accuracy."""
        watch = self.get(project)
        if watch is None:
            raise WatchError("QBuddy is not watching that project")
        jobs, _ = self._qbuddy("jobs", watch.folder)
        accuracy, _ = self._qbuddy("accuracy", watch.folder)
        return {"jobs": None if jobs is None else json_lines(jobs),
                "accuracy": None if accuracy is None else json_lines(accuracy)}

    def goal(self, project):
        """What `qbuddy goal FOLDER` prints for the goal form: qbuddy.toml as written, its problems, and the program
        files of the project."""
        watch = self.get(project)
        if watch is None:
            raise WatchError("QBuddy is not watching that project")
        out, why = self._qbuddy("goal", watch.folder)
        if out is None:
            raise WatchError(f"the goal could not be read: {why}")
        return json.loads(out)

    def set_goal(self, project, changes, digest):
        """Writes the goal form's CHANGES with `qbuddy goal FOLDER --set`, if qbuddy.toml is as the form read it
        (DIGEST): (True, what the form shows now) or (False, {why, problems})."""
        watch = self.get(project)
        if watch is None:
            raise WatchError("QBuddy is not watching that project")
        if not isinstance(changes, dict) or not isinstance(digest, str) or not GOAL_DIGEST.match(digest):
            raise WatchError("a goal is written as changes, with the digest of the file the form read")
        try:
            done = subprocess.run([*self.command(), "goal", watch.folder, "--set", json.dumps(changes), "--digest", digest],
                                  capture_output=True, text=True, timeout=COMMAND_WAIT_S,
                                  env=dict(os.environ, QBUDDY_EDITOR="jupyterlab"))
        except (OSError, subprocess.TimeoutExpired) as error:
            raise WatchError(f"the goal was not written: {error}") from None
        try:
            said = json.loads(done.stdout)
        except ValueError:
            raise WatchError(f"the goal was not written: {(done.stderr or done.stdout).strip()}") from None
        return done.returncode == 0 and said.get("written") is not False, said

    def set_limit(self, dollars):
        """Sets the most that cards may cost each day, with `qbuddy cards --daily-usd`, and stops every watch to start
        again with it. Returns what `qbuddy cards` answered."""
        if not isinstance(dollars, str) or not DOLLARS.match(dollars.strip()) or float(dollars) > 100:
            raise WatchError("a number of dollars from 0 to 100, such as 1.00")
        out, why = self._qbuddy("cards", "--daily-usd", dollars.strip())
        if out is None:
            raise WatchError(f"the limit was not set: {why}")
        self.stop_all("restart", "started again with the new limit")
        try:
            return json.loads(out)
        except ValueError:
            return {"said": out.strip()}

    def stop(self, project, by="stopped", why="stopped by the developer"):
        watch = self.get(project)
        return watch.stop(by, why) if watch is not None and watch.state != "ended" else None

    def stop_all(self, by="stopped", why="stopped by the developer", wait=False):
        with self.lock:
            running = [w for w in self.watches.values() if w.state != "ended"]
        stopping = [w.stop(by, why) for w in running]
        if wait:
            for thread in stopping:
                if thread is not None:
                    thread.join(STOP_WAIT_S + 5)

    def stop_idle(self, now=None):
        """Stops each watch no page has asked about for IDLE_S."""
        now = time.monotonic() if now is None else now
        with self.lock:
            idle = [w for w in self.watches.values() if w.state != "ended" and now - w.polled > IDLE_S]
        for watch in idle:
            watch.stop("idle", f"no page had asked about it for {IDLE_S // 60} minutes")
