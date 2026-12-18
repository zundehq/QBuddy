"""Get started's server part, with a stand-in for `qbuddy` and no Jupyter: what `qbuddy doctor --json` says, passed
on, or why it could not be asked; the sandbox's build, one at a time, with its last lines and what it came to; and
the tour, copied into the folder JupyterLab serves once, and kept as the developer changes it.

    python3 -I editors/jupyterlab/tests/test_machine.py
"""

import json
import os
import shlex
import shutil
import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

from qbuddy_jupyterlab import machine  # noqa: E402

# A stand-in for `qbuddy`: `doctor --json` says what DOCTOR in its folder holds, or garbage if that is not JSON;
# `image build` prints a line, waits until GO is in its folder, prints another, and ends as FAIL says.
STAND_IN = r'''#!/usr/bin/env python3
import os, sys, time
here = os.path.dirname(os.path.abspath(__file__))
args = sys.argv[1:]
if args == ["doctor", "--json"]:
    print(open(os.path.join(here, "DOCTOR")).read()); sys.exit(1)
if args == ["image", "build"]:
    print("STEP 1/9: FROM python", flush=True)
    while not os.path.exists(os.path.join(here, "GO")):
        time.sleep(0.05)
    print("", flush=True)
    print("STEP 9/9: COPY worker", flush=True)
    sys.exit(1 if os.path.exists(os.path.join(here, "FAIL")) else 0)
sys.exit(2)
'''
SAID = {"checks": [{"group": "readings", "name": "podman", "ok": False, "said": "Podman is not installed",
                    "fix": "sudo apt install -y podman"}],
        "ready": {"readings": False, "cards": False, "jobs": False}}


class GettingStarted(unittest.TestCase):
    def setUp(self):
        self.served = Path(tempfile.mkdtemp(prefix="qbuddy-served-"))
        self.bin = Path(tempfile.mkdtemp(prefix="qbuddy-command-"))
        self.addCleanup(shutil.rmtree, self.served, True)
        self.addCleanup(shutil.rmtree, self.bin, True)
        command = self.bin / "qbuddy"
        command.write_text(STAND_IN)
        command.chmod(0o755)
        (self.bin / "DOCTOR").write_text(json.dumps(SAID))
        self.command = [str(command)]
        self.machine = machine.Machine(str(self.served), lambda: self.command)

    def finished(self, wait=10):
        deadline = time.monotonic() + wait
        while self.machine.build.now()["state"] == "building":
            self.assertLess(time.monotonic(), deadline, "the build did not end")
            time.sleep(0.05)
        return self.machine.build.now()

    def test_what_doctor_says_is_passed_on_with_the_tour_and_the_build(self):
        said = self.machine.doctor()
        self.assertEqual(said["checks"], SAID["checks"])
        self.assertEqual(said["ready"], SAID["ready"])
        self.assertIs(said["tour"], False)
        self.assertEqual(said["build"], {"state": "idle", "lines": [], "run": 0})

    def test_a_terminal_is_told_how_to_run_the_qbuddy_pip_installed_beside_the_servers_python(self):
        bin_ = self.served / "an env" / "bin"
        bin_.mkdir(parents=True)
        python = str(bin_ / "python")
        # pip installed none (the package used from a checkout): the page shows the command to run instead.
        self.assertIsNone(machine.terminal_command(python=python))
        (bin_ / "qbuddy").write_text("#!/bin/sh\n")
        os.chmod(bin_ / "qbuddy", 0o755)
        # Not the one a terminal finds: its whole path, as a shell takes it. The one a terminal finds: by its name.
        with unittest.mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):
            self.assertEqual(machine.terminal_command(python=python), shlex.quote(str(bin_ / "qbuddy")))
            self.assertEqual(shlex.split(machine.terminal_command(python=python)), [str(bin_ / "qbuddy")])
        with unittest.mock.patch.dict(os.environ, {"PATH": f"{bin_}:/usr/bin:/bin"}):
            self.assertEqual(machine.terminal_command(python=python), "qbuddy")
            # The QBuddy that came with the package, named as the server runs it, is still typed by its name.
            self.assertEqual(machine.terminal_command(machine.launcher.command(), python=python), "qbuddy")

    def test_a_terminal_runs_the_qbuddy_the_server_was_told_to_use(self):
        # c.QBuddy.command or QBUDDY_COMMAND: what is set up in the terminal is what the server's watches use.
        told = ["/opt/my qbuddy/bin/qbuddy", "--state", "it's"]
        self.assertEqual(shlex.split(machine.terminal_command(told)), told)
        self.assertEqual(shlex.split(self.machine.doctor()["qbuddy"]), self.machine.command())

    def test_a_doctor_that_cannot_be_asked_says_why(self):
        (self.bin / "DOCTOR").write_text("Traceback: something broke")
        said = self.machine.doctor()
        self.assertEqual(said["checks"], [])
        self.assertIn("something broke", said["why"])
        self.command = [str(self.served / "no-such-qbuddy")]
        said = self.machine.doctor()
        self.assertEqual(said["checks"], [])
        self.assertIn("could not be started", said["why"])
        with unittest.mock.patch.object(machine, "DOCTOR_WAIT_S", 0.01), \
                unittest.mock.patch.object(machine.subprocess, "run",
                                           side_effect=machine.subprocess.TimeoutExpired("qbuddy", 0.01)):
            self.assertIn("did not answer", self.machine.doctor()["why"])

    def test_the_build_runs_once_at_a_time_and_keeps_its_last_lines(self):
        first = self.machine.start_build()
        self.assertEqual(first["state"], "building")
        self.assertEqual(self.machine.start_build()["run"], 1, "a second build while one is under way")
        deadline = time.monotonic() + 10
        while not self.machine.build.now()["lines"]:
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.05)
        self.assertEqual(self.machine.doctor()["build"]["state"], "building")
        (self.bin / "GO").write_text("")
        said = self.finished()
        self.assertEqual(said, {"state": "built", "lines": ["STEP 1/9: FROM python", "STEP 9/9: COPY worker"],
                                "run": 1})
        (self.bin / "FAIL").write_text("")
        self.machine.start_build()
        self.assertEqual(self.finished()["state"], "failed")
        self.assertEqual(self.machine.build.now()["run"], 2)

    def test_a_build_that_cannot_be_started_has_failed_and_says_why(self):
        self.command = [str(self.served / "no-such-qbuddy")]
        said = self.machine.start_build()
        self.assertEqual(said["state"], "failed")
        self.assertIn("could not be started", said["lines"][-1])

    def test_the_tour_is_copied_once_and_kept_as_the_developer_changes_it(self):
        found = self.machine.tour()
        self.assertEqual(found, {"path": "qbuddy-tour/3_no_measurement.ipynb", "copied": True})
        tour = self.served / "qbuddy-tour"
        original = HERE.parents[1] / "tour"
        self.assertEqual(sorted(p.name for p in tour.iterdir()), sorted(p.name for p in original.iterdir()
                                                                         if p.name != "__pycache__"))
        (tour / "3_no_measurement.ipynb").write_text("changed by the developer")
        self.assertEqual(self.machine.tour(), {"path": "qbuddy-tour/3_no_measurement.ipynb", "copied": False})
        self.assertEqual((tour / "3_no_measurement.ipynb").read_text(), "changed by the developer")
        self.assertIs(self.machine.doctor()["tour"], True)

    def test_no_tour_without_the_qbuddy_that_came_with_the_package(self):
        with unittest.mock.patch.object(machine.launcher, "root", return_value=None):
            with self.assertRaises(machine.TourError):
                self.machine.tour()
        self.assertFalse(os.path.exists(self.served / "qbuddy-tour"))


if __name__ == "__main__":
    unittest.main()
