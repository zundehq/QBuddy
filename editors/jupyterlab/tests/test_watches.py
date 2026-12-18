"""The JupyterLab extension's watches, with a stand-in for `qbuddy` and no Jupyter: which project a file is in, the
watch started as VS Code starts it, its events read in order from where a page is, the answers it takes, and its
stopping, by the developer, for want of a page, and when the server stops.

    python3 -I editors/jupyterlab/tests/test_watches.py
"""

import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
os.environ["QBUDDY_TELEMETRY_ADDRESS"] = "none"  # this test's events never reach QBuddy's telemetry server

from qbuddy_jupyterlab import watches  # noqa: E402

# A stand-in for `qbuddy`: `watch FOLDER` prints what it was started with and two events, answers each line it is
# sent, and ends when its standard input closes, as a watch an editor started does; `jobs` and `accuracy` print a
# line each; `cards --daily-usd N` answers as `qbuddy cards` does. FAIL in the folder makes the watch fail.
STAND_IN = r'''#!/usr/bin/env python3
import json, os, signal, sys, time
args = sys.argv[1:]
if args[0] == "jobs":
    print(json.dumps({"job": "j1", "standing": "completed"})); print("not json"); sys.exit(0)
if args[0] == "accuracy":
    print(json.dumps({"which": "filed", "right": 3, "of": 3})); sys.exit(0)
if args[0] == "cards":
    print(json.dumps({"daily_usd": float(args[2]), "spent_today_usd": 0.1, "provider": "Anthropic"})); sys.exit(0)
if args[0] == "goal" and "--set" not in args:
    print(json.dumps({"project": args[1], "digest": "d" * 64, "written": {"goal": {"device": "ibm_fez"}}})); sys.exit(0)
if args[0] == "goal":
    changes, digest = json.loads(args[args.index("--set") + 1]), args[args.index("--digest") + 1]
    if digest != "d" * 64:
        print(json.dumps({"written": False, "why": "qbuddy.toml has changed since the form read it", "problems": []}))
        sys.exit(1)
    print(json.dumps({"written": True, "changed": sorted(changes["goal"]), "digest": "e" * 64})); sys.exit(0)
folder = args[1]
if os.path.exists(os.path.join(folder, "FAIL")):
    print("qbuddy: that folder is watched already", file=sys.stderr); sys.exit(2)
# SLOW in the folder makes it take a while to stop, as a watch that takes its sandbox down does; asked to stop a
# second time meanwhile, it leaves TWICE there and stops at once, as a watch cut short does.
slow, asked = os.path.exists(os.path.join(folder, "SLOW")), []
def stop(*a):
    asked.append(1)
    if len(asked) > 1:
        open(os.path.join(folder, "TWICE"), "w").close(); os._exit(0)
    print(json.dumps({"event": "stopped"}), flush=True)
    if slow: time.sleep(1.5)
    sys.exit(0)
signal.signal(signal.SIGTERM, stop)
def say(event): print(json.dumps(event), flush=True)
say({"event": "started", "args": args, "editor": os.environ.get("QBUDDY_EDITOR"),
     "telemetry": os.environ.get("QBUDDY_TELEMETRY")})
say({"event": "watching", "root": folder, "files": 1})
for line in sys.stdin:
    said = json.loads(line)
    say({"event": "answer", "heard": said})
say({"event": "stopped", "why": "standard input closed"})
if slow: time.sleep(1.5)
'''


class Watches(unittest.TestCase):
    def setUp(self):
        self.served = Path(tempfile.mkdtemp(prefix="qbuddy-served-"))
        self.project = self.served / "work" / "circuits"
        (self.project / "notebooks").mkdir(parents=True)
        (self.project / "qbuddy.toml").write_text('device = "ibm_fez"\n')
        (self.project / "notebooks" / "mirror.ipynb").write_text("{}")
        (self.served / "loose.py").write_text("x = 1\n")
        command = Path(tempfile.mkdtemp(prefix="qbuddy-command-")) / "qbuddy"
        command.write_text(STAND_IN)
        command.chmod(0o755)
        self.watches = watches.Watches(str(self.served), command=str(command))
        self.addCleanup(self.watches.stop_all, "stopped", "the test ended", True)

    def events(self, project, after=0, until=None, wait=10):
        watch = self.watches.get(project)
        deadline = time.monotonic() + wait
        while True:
            asyncio.run(watch.wait(after, 1))
            said = watch.since(after)
            if until is None or until(said) or time.monotonic() > deadline:
                return said

    def test_a_file_is_in_the_nearest_folder_with_a_qbuddy_toml_and_never_outside_what_jupyterlab_serves(self):
        folder, project = watches.project_of(str(self.served), "work/circuits/notebooks/mirror.ipynb")
        self.assertEqual((folder, project), (os.path.realpath(self.project), "work/circuits"))
        self.assertIsNone(watches.project_of(str(self.served), "loose.py"))
        outside = Path(tempfile.mkdtemp(prefix="qbuddy-outside-"))
        (outside / "qbuddy.toml").write_text("")
        os.symlink(outside, self.served / "link")
        for path in ("../x.py", "/etc/passwd", "link/a.py", "work/../../x.py", "a\0b"):
            with self.subTest(path=path), self.assertRaises(watches.WatchError):
                watches.project_of(str(self.served), path)

    def test_the_watch_is_started_as_vs_code_starts_it_and_its_events_are_read_from_where_a_page_is(self):
        started = self.watches.ensure("work/circuits/notebooks/mirror.ipynb", hardware=True, telemetry=False)
        self.assertEqual((started["project"], started["started"], started["run"]), ("work/circuits", True, 1))
        said = self.events("work/circuits", until=lambda s: s["next"] >= 2)
        first = said["events"][0]
        self.assertEqual(first["args"], ["watch", os.path.realpath(self.project), "--hardware"])
        self.assertEqual((first["editor"], first["telemetry"]), ("jupyterlab", "off"))
        self.assertEqual([e["event"] for e in said["events"]], ["started", "watching"])
        # A page that has read them reads on from there; another file of the project is the same watch.
        self.assertEqual(self.watches.ensure("work/circuits/bell.py", True, False)["started"], False)
        self.assertTrue(self.watches.say("work/circuits", {"answer": "yes", "card": "c" * 20}))
        later = self.events("work/circuits", after=2, until=lambda s: s["next"] >= 3)
        self.assertEqual(later["events"], [{"event": "answer", "heard": {"answer": "yes", "card": "c" * 20}}])
        self.assertEqual(later["from"], 2)

    def test_only_the_answers_the_watch_takes_are_written_to_it(self):
        for said in ({"answer": "yes", "card": "c1"}, {"answer": "undo", "card": "c1"}, {"answer": "no", "job": "j1"},
                     {"command": "run", "program": "d" * 64}, {"command": "devices"}, {"command": "rank"}):
            with self.subTest(said=said):
                self.assertEqual(json.loads(watches.line_for(said)), said)
        for said in ({"answer": "undo", "job": "j1"}, {"answer": "delete", "card": "c1"}, {"answer": "yes", "card": "c 1"},
                     {"answer": "yes", "card": "c1\n{\"command\":\"run\"}"}, {"command": "settle", "job": "j1"},
                     {"answer": "yes"}, ["yes", "c1"], {"command": "run", "program": "../x"},
                     {"command": "devices", "program": "x"}, {"command": "rank", "entry": "x"}):
            with self.subTest(said=said), self.assertRaises(watches.WatchError):
                watches.line_for(said)

    def test_other_settings_start_it_again_and_a_failed_one_starts_again_only_when_asked(self):
        self.watches.ensure("work/circuits/bell.py", hardware=False, telemetry=True)
        self.events("work/circuits", until=lambda s: s["next"] >= 2)
        again = self.watches.ensure("work/circuits/bell.py", hardware=True, telemetry=True)
        self.assertEqual((again["started"], again["run"]), (True, 2))
        (self.project / "FAIL").write_text("")
        self.watches.stop("work/circuits")
        self.events("work/circuits", until=lambda s: s["state"] == "ended")
        self.assertEqual(self.watches.ensure("work/circuits/bell.py", True, True)["run"], 2)   # stopped: not again
        self.assertEqual(self.watches.ensure("work/circuits/bell.py", True, True, again=True)["run"], 3)
        failed = self.events("work/circuits", until=lambda s: s["state"] == "ended")
        self.assertEqual((failed["ended_by"], failed["why"]), ("failed", "that folder is watched already"))
        self.assertFalse(self.watches.say("work/circuits", {"answer": "yes", "card": "c1"}))

    def test_started_again_while_it_is_still_stopping_a_new_watch_starts_once_the_old_one_has_ended(self):
        (self.project / "SLOW").write_text("")
        self.watches.ensure("work/circuits/bell.py", hardware=False, telemetry=True)
        self.events("work/circuits", until=lambda s: s["next"] >= 2)
        # As the page's Restart does, and as it does once cards are set up: stop, and at once start again.
        self.watches.stop_all()
        began = time.monotonic()
        again = self.watches.ensure("work/circuits/bell.py", False, True, again=True)
        self.assertEqual((again["started"], again["run"]), (True, 2))
        self.assertGreater(time.monotonic() - began, 1.0)     # not before the old one had ended: one watch at a time
        self.assertFalse((self.project / "TWICE").exists())   # which was asked once: a second SIGTERM cuts it short
        self.assertEqual(self.events("work/circuits", until=lambda s: s["next"] >= 2)["state"], "running")
        # Not asked for again, a watch the developer stopped stays stopped, while it is stopping too.
        self.watches.stop_all()
        stopped = self.watches.ensure("work/circuits/bell.py", False, True)
        self.assertEqual((stopped["started"], stopped["run"]), (False, 2))
        # Stopped and started again with other settings: asked to stop once all the same.
        other = self.watches.ensure("work/circuits/bell.py", True, True, again=True)
        self.assertEqual((other["started"], other["run"]), (True, 3))
        self.assertFalse((self.project / "TWICE").exists())

    def test_a_watch_stopped_before_it_was_started_is_not_started(self):
        watch = watches.Watch(self.watches.command(), str(self.project), "work/circuits", False, True, 1)
        self.assertIsNone(watch.stop("stopped", "stopped by the developer"))
        watch.start()
        self.assertIsNone(watch.process)
        self.assertEqual((watch.state, watch.ended_by), ("ended", "stopped"))

    def test_a_watch_no_page_asks_about_is_stopped(self):
        self.watches.ensure("work/circuits/bell.py", False, True)
        self.events("work/circuits", until=lambda s: s["next"] >= 2)
        self.watches.stop_idle(now=time.monotonic() + 60)
        self.assertEqual(self.watches.get("work/circuits").state, "running")
        self.watches.stop_idle(now=time.monotonic() + watches.IDLE_S + 1)
        ended = self.events("work/circuits", until=lambda s: s["state"] == "ended")
        self.assertEqual(ended["ended_by"], "idle")
        # A page that opens a file of it again starts it again.
        self.assertTrue(self.watches.ensure("work/circuits/bell.py", False, True)["started"])

    def test_closing_its_standard_input_stops_a_watch_as_when_the_server_has_gone(self):
        self.watches.ensure("work/circuits/bell.py", False, True)
        watch = self.watches.get("work/circuits")
        self.events("work/circuits", until=lambda s: s["next"] >= 2)
        watch.process.stdin.close()
        ended = self.events("work/circuits", until=lambda s: s["state"] == "ended")
        self.assertEqual(ended["events"][-1], {"event": "stopped", "why": "standard input closed"})
        self.assertEqual(ended["ended_by"], "stopped")

    def test_history_and_the_daily_limit_are_qbuddys_answers_and_a_new_limit_starts_every_watch_again(self):
        self.watches.ensure("work/circuits/bell.py", False, True)
        self.events("work/circuits", until=lambda s: s["next"] >= 2)
        history = self.watches.history("work/circuits")
        self.assertEqual(history, {"jobs": [{"job": "j1", "standing": "completed"}],
                                   "accuracy": [{"which": "filed", "right": 3, "of": 3}]})
        for wrong in ("1e3", "-1", "101", "1.234", "", None, 5):
            with self.subTest(dollars=wrong), self.assertRaises(watches.WatchError):
                self.watches.set_limit(wrong)
        said = self.watches.set_limit("2.50")
        self.assertEqual(said["daily_usd"], 2.5)
        ended = self.events("work/circuits", until=lambda s: s["state"] == "ended")
        self.assertEqual(ended["ended_by"], "restart")

    def test_the_goal_form_reads_and_writes_through_qbuddy_goal_and_a_stale_form_writes_nothing(self):
        with self.assertRaisesRegex(watches.WatchError, "not watching"):
            self.watches.goal("work/circuits")
        self.watches.ensure("work/circuits/bell.py", False, True)
        self.events("work/circuits", until=lambda s: s["next"] >= 2)
        said = self.watches.goal("work/circuits")
        self.assertEqual((said["project"], said["digest"]), (str(self.project), "d" * 64))
        self.assertEqual(self.watches.set_goal("work/circuits", {"goal": {"want": "learn"}}, "d" * 64),
                         (True, {"written": True, "changed": ["want"], "digest": "e" * 64}))
        written, answered = self.watches.set_goal("work/circuits", {"goal": {"want": "learn"}}, "f" * 64)
        self.assertFalse(written)
        self.assertIn("changed since the form read it", answered["why"])
        for changes, digest in (([], "d" * 64), ({"goal": {}}, "d" * 63), ({"goal": {}}, "--digest"), ({}, None)):
            with self.subTest(changes=changes, digest=digest), self.assertRaises(watches.WatchError):
                self.watches.set_goal("work/circuits", changes, digest)

    def test_a_command_that_cannot_be_started_says_how_to_name_it(self):
        broken = watches.Watches(str(self.served), command=str(self.served / "no-such-qbuddy"))
        said = broken.ensure("work/circuits/bell.py", False, True)
        self.assertEqual(said["state"], "ended")
        self.assertIn("QBUDDY_COMMAND", broken.get("work/circuits").why)

    def test_qbuddy_is_the_one_named_then_the_one_that_came_with_the_package_then_the_paths(self):
        unnamed = watches.Watches(str(self.served))
        inside = ["/venv/bin/python", "-I", "-c", "start", "/inside/host"]
        with unittest.mock.patch.dict(os.environ, {"QBUDDY_COMMAND": "/named/qbuddy"}):
            self.assertEqual(watches.Watches(str(self.served), command="/chosen/qbuddy").command(), ["/chosen/qbuddy"])
            self.assertEqual(unnamed.command(), ["/named/qbuddy"])
        environment = {k: v for k, v in os.environ.items() if k != "QBUDDY_COMMAND"}
        with unittest.mock.patch.dict(os.environ, environment, clear=True):
            with unittest.mock.patch.object(watches.launcher, "command", return_value=inside):
                self.assertEqual(unnamed.command(), inside)
            with unittest.mock.patch.object(watches.launcher, "command", return_value=None), \
                    unittest.mock.patch.object(watches.shutil, "which", return_value="/usr/bin/qbuddy"):
                self.assertEqual(unnamed.command(), ["/usr/bin/qbuddy"])

    def test_from_a_checkout_the_qbuddy_that_came_with_it_is_the_checkouts_own(self):
        command = watches.launcher.command()
        self.assertEqual(command[:2], [sys.executable, "-I"])
        self.assertEqual(command[-1], str(HERE.parents[1] / "host"))
        said = subprocess.run([*command, "image", "name"], capture_output=True, text=True, timeout=60)
        self.assertEqual(said.returncode, 0, said.stderr)
        self.assertTrue(said.stdout.strip().startswith("localhost/qbuddy-sandbox:"))

    def test_a_page_that_comes_late_reads_what_is_kept_and_learns_where_it_starts(self):
        self.watches.ensure("work/circuits/bell.py", False, True)
        watch = self.watches.get("work/circuits")
        self.events("work/circuits", until=lambda s: s["next"] >= 2)
        for n in range(watches.MOST_EVENTS + 5):
            watch._keep({"event": "reading", "n": n})
        said = watch.since(0)
        self.assertEqual(said["first"], said["from"])
        self.assertEqual(len(said["events"]), watches.MOST_EVENTS)
        self.assertEqual(said["events"][-1]["n"], watches.MOST_EVENTS + 4)


if __name__ == "__main__":
    unittest.main()
