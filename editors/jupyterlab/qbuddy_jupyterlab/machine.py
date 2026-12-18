"""Getting QBuddy going on the machine the Jupyter server runs on, for Get started in QBuddy's panel: what
`qbuddy doctor --json` says, the sandbox's image built by `qbuddy image build`, and QBuddy's tour copied into the
folder JupyterLab serves. Like watches.py, it imports nothing of Jupyter's.

Podman and OpenShell are installed with sudo, so not from here: the page types the command into a terminal of
JupyterLab's, where the developer reads it, presses Enter and gives their password, as VS Code's walkthrough does.
"""

import collections
import json
import os
import shlex
import shutil
import subprocess
import sys
import threading

from . import launcher

DOCTOR_WAIT_S = 60       # `qbuddy doctor` answers in well under a second; one that does not has hung
TOUR = "qbuddy-tour"     # where the tour is copied, in the folder JupyterLab serves
FIRST_LESSON = "3_no_measurement.ipynb"   # the lesson opened first: a notebook, with a slip QBuddy marks
LINES_KEPT = 40


def terminal_command(command=None, python=None):
    """What to type in a terminal of this server's to run the QBuddy the server runs, for a set-up command that asks
    its questions there, written as a shell takes it. For the QBuddy that came with this package: `qbuddy`, when that
    is the command pip installed beside this server's Python; else that command's whole path; None if pip installed
    none (the package used from a checkout). For another QBuddy the server was told to use (c.QBuddy.command or
    QBUDDY_COMMAND), that one: what is set up is then what the server's watches use."""
    if command is not None and list(command) != launcher.command():
        return shlex.join(command)
    mine = os.path.join(os.path.dirname(python or sys.executable), "qbuddy")
    if not os.path.isfile(mine):
        return None
    found = shutil.which("qbuddy")
    return "qbuddy" if found and os.path.realpath(found) == os.path.realpath(mine) else shlex.quote(mine)


class Build:
    """One `qbuddy image build` at a time, and the last lines it printed."""

    def __init__(self):
        self.lock = threading.Lock()
        self.state = "idle"      # idle, building, built or failed
        self.lines = collections.deque(maxlen=LINES_KEPT)
        self.runs = 0

    def start(self, command):
        """Starts the build, unless one is under way. What it says now."""
        with self.lock:
            if self.state == "building":
                return self.said()
            self.state = "building"
            self.lines.clear()
            self.runs += 1
        try:
            process = subprocess.Popen([*command, "image", "build"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                       stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                                       bufsize=1)
        except OSError as error:
            with self.lock:
                self.lines.append(f"{command[0]} could not be started ({error.strerror or error})")
                self.state = "failed"
                return self.said()
        threading.Thread(target=self._read, args=(process,), name="qbuddy-image-build", daemon=True).start()
        with self.lock:
            return self.said()

    def _read(self, process):
        for line in process.stdout:
            line = line.rstrip()
            if line:
                with self.lock:
                    self.lines.append(line)
        ended = process.wait()
        with self.lock:
            self.state = "built" if ended == 0 else "failed"

    def said(self):
        return {"state": self.state, "lines": list(self.lines), "run": self.runs}

    def now(self):
        with self.lock:
            return self.said()


class Machine:
    """What Get started asks the server for."""

    def __init__(self, root_dir, command):
        self.root_dir = os.path.realpath(os.path.expanduser(root_dir))
        self.command = command   # a function giving the command that runs QBuddy, as a list
        self.build = Build()

    def doctor(self):
        """What `qbuddy doctor --json` says of the machine, and whether the tour is where JupyterLab serves it."""
        command = self.command()
        try:
            done = subprocess.run([*command, "doctor", "--json"], capture_output=True, text=True,
                                  timeout=DOCTOR_WAIT_S, stdin=subprocess.DEVNULL)
            said = json.loads(done.stdout)
            if not isinstance(said, dict) or not isinstance(said.get("checks"), list):
                raise ValueError("not what qbuddy doctor says")
        except OSError as error:
            said = {"checks": [], "why": f"{command[0]} could not be started ({error.strerror or error})"}
        except subprocess.TimeoutExpired:
            said = {"checks": [], "why": f"qbuddy doctor did not answer within {DOCTOR_WAIT_S} s"}
        except ValueError:
            said = {"checks": [], "why": ((done.stderr or done.stdout).strip()[-500:]
                                          or f"qbuddy doctor ended with {done.returncode}")}
        said["tour"] = os.path.isdir(os.path.join(self.root_dir, TOUR))
        said["build"] = self.build.now()
        said["qbuddy"] = terminal_command(command)
        return said

    def start_build(self):
        return self.build.start(self.command())

    def tour(self):
        """The tour, copied into the folder JupyterLab serves unless it is there already, where it is kept as the
        developer changes it. The lesson to open, by its path from that folder."""
        found = launcher.root()
        if found is None or not (found / "tour").is_dir():
            raise TourError("QBuddy's tour did not come with this qbuddy-jupyterlab: install it from PyPI again")
        target = os.path.join(self.root_dir, TOUR)
        copied = False
        if not os.path.exists(target):
            shutil.copytree(found / "tour", target, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
            copied = True
        lesson = f"{TOUR}/{FIRST_LESSON}"
        return {"path": lesson if os.path.isfile(os.path.join(self.root_dir, lesson)) else TOUR, "copied": copied}


class TourError(Exception):
    """Why the tour cannot be opened."""
