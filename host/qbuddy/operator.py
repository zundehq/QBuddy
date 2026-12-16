"""QBuddy as zunde's operator: one gateway with every contract and policy QBuddy offers in a run, and one session at a time.

QBuddy runs zunde's gateway as its operator (decision 0006). What a run
offers decides what the gateway is started with: cards and their edits
(cards.py), and hardware jobs (jobs.py). Each part brings its contracts, its
policies and its credentials; the gateway reads them when it starts.

**Sessions run one at a time,** from one queue, in the order of who is
waiting: an edit or a job the developer said yes to, then a look at a job,
then a card.

**A watch that stops lets the session under way end,** for a while: the
queue is held, so nothing more begins, and the session is waited for, so
that zunde hears the end of each model call it makes and counts what it
cost, not the most it could have cost.

**One call, with no model.** An edit, a job and a look are each a session
whose command, zunde/one_call.mjs, makes one tool call at zunde's agent door.
While it runs, QBuddy watches the operator door: it approves a request only
if it is from that session, for that tool, with exactly the arguments the
developer said yes to, and denies every other request from that session.
"""

import itertools
import json
import queue
import sys
import threading
import time
import traceback

from . import REPOSITORY, zunde

EDIT, JOB, LOOK, CARD = 0, 1, 2, 3
WHAT = {EDIT: "an edit", JOB: "a hardware job", LOOK: "a look at IBM", CARD: "a card"}
ONE_CALL = REPOSITORY / "zunde" / "one_call.mjs"


class Operator:
    def __init__(self, folder, contracts, policies, vault, model_provider=None, outside_wait_ms=None):
        self.gateway = zunde.Gateway(folder, contracts,
                                     json.dumps({"policy_version": 1, "policies": policies}, indent=2),
                                     json.dumps(vault), model_provider, outside_wait_ms)
        self.work = queue.PriorityQueue()
        self.order = itertools.count()
        self.stopping = threading.Event()
        self.holding = threading.Event()  # no more work is taken from the queue
        self.lock = threading.Condition()
        self.under_way = None             # the priority of the work under way, or None
        self.thread = None

    def start(self):
        port = self.gateway.start()
        zunde.session_image()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        return port

    def put(self, priority, work):
        """Runs WORK, a callable, in the session thread, after everything waiting before it."""
        self.work.put((priority, next(self.order), work))

    def _run(self):
        while not self.stopping.is_set():
            if self.holding.is_set():
                time.sleep(0.2)
                continue
            try:
                waiting = self.work.get(timeout=0.2)
            except queue.Empty:
                continue
            with self.lock:
                if self.holding.is_set():  # held while it was being taken: it is not begun
                    self.work.put(waiting)
                    continue
                self.under_way = waiting[0]
            try:
                waiting[2]()
            except Exception:  # one piece of work's fault stops neither the thread nor the next piece
                sys.stderr.write("qbuddy: a session's work failed:\n" + traceback.format_exc(limit=5))
                sys.stderr.flush()
            finally:
                with self.lock:
                    self.under_way = None
                    self.lock.notify_all()

    def hold(self):
        """Takes no more work from the queue. Returns the priority of the work under way, or None if there is none."""
        with self.lock:
            self.holding.set()
            return self.under_way

    def settle(self, seconds, cut=None):
        """Waits until the work under way has ended, for at most SECONDS, or until CUT, an Event, is set. Returns
        whether it has ended."""
        deadline = time.monotonic() + seconds
        with self.lock:
            while self.under_way is not None and not (cut is not None and cut.is_set()):
                left = deadline - time.monotonic()
                if left <= 0:
                    break
                self.lock.wait(min(0.2, left))
            return self.under_way is None

    def session(self, *args, **kwargs):
        return self.gateway.session(*args, **kwargs)

    def session_record(self, session):
        return self.gateway.session_record(session)

    def one_call(self, policy, lifetime_seconds, tool, arguments, approving=True):
        """One session that makes one call of TOOL with ARGUMENTS, approved here only if exactly those.

        With APPROVING false, every request for approval is denied: the call can only hear what became of an earlier
        attempt (zunde asks the outside system before it asks the operator), and sends nothing new.
        Returns {session, code, calls, approvals, took_s, outcome, answer, why}.
        """
        sealed, answered, done = {}, [], threading.Event()

        def approve():
            while not done.is_set():
                session = sealed.get("session")
                if session is not None:
                    try:
                        requests = self.gateway.at_the_door({"command": "approvals"}).get("requests", [])
                    except (OSError, zunde.ZundeError):
                        requests = []
                    for request in requests:
                        if request.get("session") != session or request.get("standing") != "waiting":
                            continue
                        try:
                            given = json.loads(request.get("arguments") or "")
                        except ValueError:
                            given = None
                        verdict = "approve" if approving and request.get("tool") == tool and given == arguments \
                            else "deny"
                        try:
                            said = self.gateway.at_the_door({"command": verdict, "approval": request["approval"]})
                        except (OSError, zunde.ZundeError) as error:
                            said = {"ok": False, "error": str(error)}
                        answered.append({"tool": request.get("tool"), "answer": verdict, "ok": said.get("ok")})
                done.wait(0.05)

        approver = threading.Thread(target=approve, daemon=True)
        approver.start()
        began = time.monotonic()
        try:
            session, code, printed, said, took = self.gateway.session(
                policy, lifetime_seconds,
                ["node", "--input-type=module", "-", tool, json.dumps(arguments, separators=(",", ":"))],
                ONE_CALL.read_text(), lifetime_seconds + 60, on_sealed=lambda name: sealed.update(session=name))
            calls = [json.loads(line) for line in printed.splitlines() if line.startswith("{")]
            why = None if code == 0 else _why(code, calls, said)
        except Exception as error:  # the session's end is said by the caller
            session, code, took, calls = None, None, round(time.monotonic() - began, 2), []
            why = f"{type(error).__name__}: {error}"
        finally:
            done.set()
            approver.join(timeout=5)
        last = calls[-1] if calls else {}
        return {"session": session, "code": code, "calls": calls, "approvals": answered, "took_s": took,
                "outcome": last.get("outcome"), "answer": last.get("answer"), "reason": last.get("reason"), "why": why}

    def close(self):
        self.stopping.set()
        self.gateway.stop_session()
        if self.thread is not None:
            self.thread.join(timeout=420)
        self.gateway.stop()


def _why(code, calls, said):
    if calls:
        last = calls[-1]
        return f"the call ended {last.get('outcome')}: {last.get('reason') or last.get('answer')}"
    runner = [line for line in said.splitlines() if line.startswith("session-runner:")]
    return f"the session ended with {code}" + (f": {runner[-1][:300]}" if runner else "")
