"""Hardware jobs: offered at the developer's word, submitted through zunde's gateway on a yes, and looked up until IBM is done with them.

The developer types into the watch, one a line:

    run ENTRY [SECONDS]   offers a job: the one program ENTRY's newest build made
                          (or name the program by the first 12 or more digits of its
                          digest), on the device and calibration set it was compiled
                          for, up to SECONDS of QPU time
    yes JOB, no JOB       answers the offer
    look JOB              asks IBM about the job now
    settle JOB            asks now what became of a job sent whose answer was lost

**At the start,** a session with no model calls `list_devices`, and the
watch says which devices the instance offers. A job is offered only for one
of them.

**An offer is for one exact program,** named by its digest, with QBuddy's
estimate of the QPU time it would use (the `cost` analyser: there is no dry
run on the Open Plan) and a ceiling. With no ceiling given, the ceiling is
twice the estimate, and at least 10 s. An offer is refused if the ceiling
is below the estimate, rounded up to a whole second: IBM takes such a job,
cancels it at the ceiling, and still charges what it used (on 14 December
2026, 2.0 s on a ceiling of 1 s, with no results). It is refused too if the
ceiling does not fit what is left of the developer's ceiling for 28 days. Like a
card, an offer not yet answered is void once the code moves on.

**On a yes,** one session with no model calls `submit_job`, which needs the
operator's approval; QBuddy approves it only with exactly the offer's
arguments (operator.py). The execution adapter, behind the gateway, checks
the yes, the program, the 28 days and IBM's allowance, and submits the
program's bytes once (adapter.py).

**A job sent whose answer was lost is unsettled:** it may or may not have
reached IBM, so zunde keeps its operation unresolved and the adapter holds
its whole ceiling. The watch settles it by itself. It makes the same call
again, with every request for approval denied so that nothing new can be
sent, and zunde then asks the adapter what became of the attempt
(adapter.py). It asks 30 s after the job became unsettled, then 60, 120 and
300 s after each ask and every 10 minutes after that, as soon as ten
minutes have passed since the job was sent, and when the watch starts.
Found at IBM by the attempt's tag, the job is submitted and looked up as any
other. Not listed ten minutes after it was sent, it never reached IBM: it is
not_submitted, and its ceiling is no longer held. `settle JOB` asks at once.
A second yes asks the same, and sends the job if it never reached IBM.

**Results are collected by looking:** a session with no model calls
`look_up_job`, 10, 20, 40, 80, 160 and 300 s after the submission and then
every 10 minutes, until IBM says the job is completed, failed or cancelled.
The adapter keeps what IBM says, and the results, in its ledger.

**Predicted beside measured** (decision 0017). An offer files the outcomes
analyser's prediction for the program, before anything is sent. Once a job
is completed, the builder in QBuddy's sandbox reads its results, and what
each item measured is filed beside what was predicted for it (accuracy.py).
When the watch starts, it reads every completed job not yet read, of any
project, as the builder is free.

**The devices ranked for the goal's programs** (decision 0026). On `rank`,
the devices are listed again if their listing is DEVICES_AGAIN_S old, and
the figures of now of each online one, at most MOST_RANKED, are fetched if
this watch has none of the last FIGURES_EVERY_S, each in a session of its
own with one free call; then the builder ranks the programs on them.

**Predicted from the figures IBM reports** (decision 0018). Once the goal
is read, whenever its device changes, and every hour after (five minutes
after a failure), a session with no model calls `device_figures` for the
goal's device: the figures IBM reports for it now, which the adapter
keeps. The builder predicts every program the goal makes under them, and an
offer files that prediction, not the one under the fake device's figures,
once there is one. Each job whose results were read is predicted again
under the figures IBM reported when it was sent (`updated_before` that
time), and filed beside what it measured as `compared_sent`: how right the
prediction would have been, from the figures of its day.
"""

import datetime
import hashlib
import json
import math
import os
import queue
import re
import secrets
import subprocess
import sys
import threading
import time

from . import REPOSITORY, accuracy, adapter, bridge, ibm, operator, state, zunde
from . import ledger as ledgers
from .record import RecordError

JOB_POLICY_NAME = "job"
LOOK_POLICY_NAME = "look"
JOB_CALLS_IN_ALL = 8
LOOK_CALLS_IN_ALL = 4
FIGURES_EVERY_S = 3600
FIGURES_AGAIN_S = 300    # after the figures of now could not be fetched
FIGURES_AWAITED_S = 120  # how long an offer waits for a watch's first figures of a device, at most
HELD_MOST_S = FIGURES_AWAITED_S + 60  # how long a job asked for is held while its offer waits, at most
MOST_RANKED = 6         # the online devices ranked for the goal's programs, at most (the builder's own limit)
RANK_HELD_S = 600        # a ranking not ready in this long is given up when another is asked for
MOST_SENT_AT_START = 24  # jobs predicted again under the figures of when they were sent, when a watch starts
# How long zunde's gateway is started to wait for the adapter: longer than the adapter waits for IBM.
OUTSIDE_WAIT_MS = (ibm.SUBMIT_WAIT + 30) * 1000
# zunde begins a call only if its session has as much time left as the gateway waits for an outside system
# (zunde's decision 0028): a session of one call lives longer than that wait.
JOB_SESSION_SECONDS = 240
LOOK_SESSION_SECONDS = 240
LOOKS = (10, 20, 40, 80, 160, 300, 600)
# When an unsettled job is asked about again: seconds after it became unsettled, then after each ask.
SETTLES = (30, 60, 120, 300, 600)
FORMAT = "qiskit-ibm-runtime/executor-inputs/v2.0"
SUBMIT_CONTRACT = REPOSITORY / "zunde" / "submit_job.json"
LOOK_CONTRACT = REPOSITORY / "zunde" / "look_up_job.json"
DEVICES_CONTRACT = REPOSITORY / "zunde" / "list_devices.json"
FIGURES_CONTRACT = REPOSITORY / "zunde" / "device_figures.json"
LEAST_CEILING = 10
DEVICES_AGAIN_S = 30            # the goal form's devices are listed again at most this often
JOB = re.compile(r"^[0-9a-f]{20}$")


def policies(window_ceiling):
    return {
        JOB_POLICY_NAME: {"calls_in_all": JOB_CALLS_IN_ALL, "tools": {"submit_job": {
            "rule": "needs_approval",
            "limits": [{"argument": "ceiling_seconds", "forbidden_above": window_ceiling}],
            "session_caps": {"calls": 1, "totals": [{"argument": "ceiling_seconds", "at_most": window_ceiling}]}}}},
        LOOK_POLICY_NAME: {"calls_in_all": LOOK_CALLS_IN_ALL, "tools": {
            "look_up_job": {"rule": "allowed", "session_caps": {"calls": 1}},
            "list_devices": {"rule": "allowed", "session_caps": {"calls": 1}},
            "device_figures": {"rule": "allowed", "session_caps": {"calls": 1}}}}}


def contract(path, port):
    return path.read_text().replace("127.0.0.1:PORT/", f"127.0.0.1:{port}/")


def start_adapter(folder, key, instance, api=None, iam=None, settle_after_s=None):
    """Starts the execution adapter, a process of its own. Returns (process, port). The key itself is not given to it."""
    import hashlib

    log = os.open(os.path.join(folder, "adapter.log"), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    # OpenSSL settings that offer TLS 1.3 with the post-quantum key exchange alone, as the bridge's are: whatever IBM
    # offers, the key and the token never go over a classical exchange (ibm.py).
    settings = bridge.configuration(state.private_folder(os.path.join(folder, "adapter")))
    try:
        process = subprocess.Popen(
            [sys.executable, "-I", "-c", "import sys; sys.path.insert(0, sys.argv.pop(1)); from qbuddy.adapter "
             "import main; sys.exit(main(sys.argv[1:]))", str(REPOSITORY / "host")],
            # In a process group of its own, as zunde's gateway is: Ctrl-C in a terminal signals the watch's group,
            # and the watch lets a job's session end before it stops the adapter. It ends when its input closes.
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log, text=True, process_group=0,
            env=dict(os.environ, OPENSSL_CONF=settings))
    finally:
        os.close(log)
    process.stdin.write(json.dumps({"state": folder, "key_sha256": hashlib.sha256(key.encode()).hexdigest(),
                                    "instance": instance, "api": api, "iam": iam,
                                    "settle_after_s": settle_after_s}) + "\n")
    process.stdin.flush()
    line = process.stdout.readline().strip()
    if not line.startswith("listening on 127.0.0.1:"):
        process.kill()
        raise zunde.ZundeError(f"the execution adapter did not start; see {os.path.join(folder, 'adapter.log')}")
    return process, int(line.rsplit(":", 1)[1])


class Jobs:
    def __init__(self, record, root, programs=None, events=None):
        self.record = record
        self.root = root
        self.programs = programs        # the watch's Programs: what each entry's newest build made
        self.events = events or queue.Queue()
        self.operator = None
        self.adapter = None
        self.port = None
        self.settings = {}
        self.ledger = None
        self.lock = threading.Lock()
        self.due = {}                   # job -> (monotonic time of its next look, looks so far)
        self.devices = None             # what list_devices said, once it has: [{name, qubits, online, queue_length}]
        self.devices_said = None        # the last `devices` event
        self.listing = False            # whether a listing is under way
        self.listed_at = None           # when the last listing was asked for, by time.monotonic()
        self.looking = set()
        self.unsettled = {}             # job -> (monotonic time it is next asked about, asks so far)
        self.settle_after = adapter.SETTLE_AFTER_S
        self.to_read = queue.Queue()    # completed jobs whose results the builder is to read
        self.reading = set()            # jobs put to be read in this watch, read or not
        self.figures_ready = queue.Queue()  # (device, digest, bytes, jobs) of figures fetched, for the builder
        self.figures_due = None         # monotonic time the figures of now are next fetched
        self.figures_for = None         # the device they were last asked for
        self.figures_awaited = {}       # device -> monotonic time until which an offer waits for its first figures
        self.figures_of = {}            # device -> (digest, monotonic time, last_update_date) of its figures of now
        self.ranking = None             # the ranking asked for: {asked_at, devices, fetching, failed}
        self.predicting_sent = set()    # jobs put to be predicted under the figures of when they were sent
        self.held = {}                  # name -> (ceiling, monotonic time it is held until): jobs asked for, waiting

    # ------------------------------------------------------------ starting

    def prepare(self, keys):
        """Starts the execution adapter. Returns what the gateway needs for jobs: (contracts, policies, vault)."""
        folder = self.record.folder
        self.settings = ledgers.settings(folder)
        if not keys.get("ibm_key"):
            raise zunde.ZundeError("no IBM key is kept: bin/qbuddy key ibm")
        if not ledgers.CRN.match(str(self.settings.get("instance", ""))):
            raise zunde.ZundeError("no IBM instance is set: bin/qbuddy hardware --instance CRN")
        ceiling = self.settings.get("window_ceiling_seconds")
        if not isinstance(ceiling, int) or ceiling <= 0:
            raise zunde.ZundeError("hardware is off until a ceiling for 28 days is set: "
                                   "bin/qbuddy hardware --ceiling SECONDS")
        api = os.environ.get("QBUDDY_IBM_API") or self.settings.get("api")
        iam = os.environ.get("QBUDDY_IBM_IAM") or self.settings.get("iam")
        # Tests settle sooner than the adapter's ten minutes.
        self.settle_after = float(os.environ.get("QBUDDY_SETTLE_AFTER_S") or adapter.SETTLE_AFTER_S)
        self.adapter, self.port = start_adapter(folder, keys["ibm_key"], self.settings["instance"], api, iam,
                                                self.settle_after)
        self.ledger = ledgers.Ledger(folder)
        return ({"submit_job": contract(SUBMIT_CONTRACT, self.port), "look_up_job": contract(LOOK_CONTRACT, self.port),
                 "list_devices": contract(DEVICES_CONTRACT, self.port),
                 "device_figures": contract(FIGURES_CONTRACT, self.port)},
                policies(ceiling), {"ibm_key": keys["ibm_key"]})

    def attach(self, operator_):
        self.operator = operator_
        self._ledger()
        for job in self.record.jobs(self.root, ("submitting",)):
            # QBuddy stopped while it was being submitted: the adapter's ledger says whether it was.
            row = self.ledger.job(job["job"]) if self.ledger.db is not None else None
            sent = bool(self.ledger.unsure(job["job"]))
            self.record.job_session_ended(job["job"], "done" if row else ("unresolved" if sent else None),
                                          job["session"], None if row else
                                          "QBuddy stopped while the job was being submitted; " +
                                          ("QBuddy asks zunde what became of it" if sent else
                                           "nothing was sent, and a yes sends it"), row and row["ibm_job"])
        for job in self.record.jobs(self.root, ("offered",)):
            # Made before a job sent and not known to have reached IBM was called unsettled.
            if self.ledger.unsure(job["job"]):
                self.record.job_settled(job["job"], "unsettled", None, "it was sent, and may have reached IBM")
        with self.lock:
            for job in self.record.jobs(self.root, ("submitted",)):
                self.due[job["job"]] = (time.monotonic() + 1, 0)
            for job in self.record.jobs(self.root, ("unsettled",)):
                self.unsettled[job["job"]] = (time.monotonic() + 1, 0)
        for job in self.record.unmeasured_jobs():
            self._to_read(job)
        with self.lock:
            self.listing, self.listed_at = True, time.monotonic()
        self.operator.put(operator.LOOK, self._list_devices)
        self.figures_due = time.monotonic()
        self._want_sent(self.record.unpredicted_sent_jobs()[:MOST_SENT_AT_START])

    def _list_devices(self):
        ran = self.operator.one_call(LOOK_POLICY_NAME, LOOK_SESSION_SECONDS, "list_devices", {})
        try:
            said = json.loads(ran["answer"]) if ran["outcome"] == "done" and ran["answer"] else {}
        except ValueError:
            said = {}
        devices = said.get("devices") if isinstance(said.get("devices"), list) else None
        if devices is not None:
            self.devices = devices
        self.devices_said = {"event": "devices", "devices": devices, "least_busy": ibm.least_busy(devices),
                             "why": None if devices is not None else (said.get("why") or ran["why"] or ran["reason"]),
                             "session": ran["session"], "took_s": ran["took_s"]}
        self.listing = False
        self.events.put(self.devices_said)
        self._rank_fetch()

    def devices_now(self):
        """The devices the instance offers, asked for again, as the goal form opens: listed once more if they were
        listed DEVICES_AGAIN_S ago or longer, each listing a session of its own with one free call; else said again
        as they were listed. Returns (True, None)."""
        now = time.monotonic()
        with self.lock:
            again = not self.listing and (self.listed_at is None or now - self.listed_at >= DEVICES_AGAIN_S)
            if again:
                self.listing, self.listed_at = True, now
        if again:
            self.operator.put(operator.LOOK, self._list_devices)
        elif self.devices_said is not None:
            self.events.put(dict(self.devices_said, again=True))
        return True, None

    # ------------------------------------------------------------- ranking

    def rank_now(self):
        """The online devices ranked for the goal's programs, as the goal form opens or when asked: listed again if
        their listing is DEVICES_AGAIN_S old, then the figures of now of each fetched if this watch has none of the
        last FIGURES_EVERY_S. Returns (True, None), or (False, why) if a ranking is under way."""
        now = time.monotonic()
        with self.lock:
            if self.ranking is not None and now - self.ranking["asked_at"] < RANK_HELD_S:
                return False, "a ranking is under way"
            self.ranking = {"asked_at": now, "devices": None, "fetching": set(), "failed": {}}
            relist = not self.listing and (self.listed_at is None or now - self.listed_at >= DEVICES_AGAIN_S)
            if relist:
                self.listing, self.listed_at = True, now
            listing = self.listing
        if relist:
            self.operator.put(operator.LOOK, self._list_devices)
        elif not listing:
            self._rank_fetch()
        return True, None

    def _rank_fetch(self):
        """The devices listed, for the ranking asked for: the figures of now of each online one fetched, if this
        watch has none of the last FIGURES_EVERY_S."""
        now = time.monotonic()
        failed, stale = None, []
        with self.lock:
            ranking = self.ranking
            if ranking is None or ranking["devices"] is not None:
                return
            online = [d["name"] for d in self.devices or [] if d.get("online") and isinstance(d.get("name"), str)]
            if not online:
                self.ranking = None
                failed = ("no device the instance offers is online" if self.devices is not None else
                          f"the devices could not be listed: {(self.devices_said or {}).get('why')}")
            else:
                ranking["devices"] = online[:MOST_RANKED]
                stale = [d for d in ranking["devices"]
                         if d not in self.figures_of or now - self.figures_of[d][1] >= FIGURES_EVERY_S]
                ranking["fetching"] = set(stale)
        if failed:
            self.events.put({"event": "ranking", "state": "failed", "why": failed})
            return
        self.events.put({"event": "ranking", "state": "asked", "devices": ranking["devices"], "fetching": stale,
                         "left_out": online[MOST_RANKED:]})
        for device in stale:
            self.operator.put(operator.LOOK, lambda device=device: self._figures(device, rank=True))

    def rank_ready(self):
        """The ranking asked for, once each of its devices has its figures of now or could not have them: (devices
        {name: {figures, data, last_update_date}}, failed {name: why}, the devices as listed); else None."""
        with self.lock:
            ranking = self.ranking
            if ranking is None or ranking["devices"] is None or ranking["fetching"]:
                return None
            self.ranking = None
        devices, failed = {}, dict(ranking["failed"])
        for device in ranking["devices"]:
            if device in failed:
                continue
            digest, _, last_update_date = self.figures_of[device]
            try:
                with open(state.stored(self._ledger().figures, digest), "rb") as file:
                    data = file.read()
            except OSError:
                failed[device] = "its figures are not kept"
                continue
            if hashlib.sha256(data).hexdigest() != digest:
                failed[device] = "the figures kept are not of their digest"
                continue
            devices[device] = {"figures": digest, "data": data, "last_update_date": last_update_date}
        return devices, failed, list(self.devices or [])

    # ------------------------------------------------------------- figures

    def _want_sent(self, jobs):
        """Puts each job of JOBS whose results were read to be predicted under the figures IBM reported when it was
        sent, once in this watch."""
        if self.operator is None:
            return
        for job in jobs:
            kept = self.record.job(job)
            row = self._ledger().job(job) if self._ledger().db is not None else None
            if (kept is None or kept["predicted_sent"] is not None or not (kept["measured"] or {}).get("items")
                    or row is None or job in self.predicting_sent):
                continue
            self.predicting_sent.add(job)
            before = _iso(row["submitted_at"])
            self.operator.put(operator.LOOK, lambda job=job, kept=kept, before=before:
                              self._figures(kept["device"], before, [(job, kept["program"])]))

    def _figures(self, device, before=None, jobs=None, rank=False):
        """Asks for the figures IBM reports for DEVICE, now or as they were BEFORE a time, and gives them to the
        builder: for every program of the goal, or for JOBS, [(job, program digest)]. RANK: for the ranking asked for,
        which has the builder hold them itself; the goal's device's are given to the builder all the same."""
        arguments = {"device": device} | ({"before": before} if before else {})
        ran = self.operator.one_call(LOOK_POLICY_NAME, LOOK_SESSION_SECONDS, "device_figures", arguments)
        try:
            said = json.loads(ran["answer"]) if ran["outcome"] == "done" and ran["answer"] else {}
        except ValueError:
            said = {}
        digest, data, why = said.get("figures"), None, said.get("why") or ran["why"] or ran["reason"]
        if isinstance(digest, str) and re.match(r"^[0-9a-f]{64}$", digest):
            try:
                with open(state.stored(self._ledger().figures, digest), "rb") as file:
                    data = file.read()
            except OSError:
                why = "the figures are not kept"
            if data is not None and hashlib.sha256(data).hexdigest() != digest:
                data, why = None, "the figures kept are not of their digest"
        self.events.put({"event": "figures", "device": device, "before": before, "figures": digest if data else None,
                         "last_update_date": said.get("last_update_date"), "bytes": said.get("bytes"),
                         "qubits": said.get("qubits"), "jobs": [job for job, _ in jobs] if jobs else None,
                         "ranking": rank, "why": None if data else why, "session": ran["session"],
                         "took_s": ran["took_s"]})
        if data is not None and before is None:
            self.figures_of[device] = (digest, time.monotonic(), said.get("last_update_date"))
        if rank:
            with self.lock:
                if self.ranking is not None:
                    self.ranking["fetching"].discard(device)
                    if data is None:
                        self.ranking["failed"][device] = f"its figures could not be had: {why}"
            if data is None or device != self.figures_for:
                return
        if data is not None:
            self.figures_ready.put((device, digest, data, jobs))
        elif not jobs:
            self.figures_due = time.monotonic() + FIGURES_AGAIN_S
            self.figures_awaited.pop(device, None)      # offers no longer wait: they are filed as before
        elif ran["outcome"] == "done":
            for job, _ in jobs:
                self.predicted(job, {"failed": f"no figures of when it was sent: {why}"})
        else:
            # The session did not finish: nothing is filed, and a later watch asks again.
            self.predicting_sent.difference_update(job for job, _ in jobs)

    def predicted(self, job, said):
        """A job's program predicted under the figures IBM reported when the job was sent: filed beside what it
        measured. A prediction under the figures of now (JOB None) is kept by the builder's queue, and an offer files it."""
        if job is None:
            return
        kept = self.record.job(job)
        if kept is None:
            return
        if str(said.get("failed", "")).startswith("the builder refused"):
            self.predicting_sent.discard(job)   # not filed: a later watch asks again
            return
        if "failed" in said or not said.get("reading"):
            predicted = {"failed": said.get("failed") or "no prediction", "filed": "sent_figures", "at": time.time()}
            compared = []
        else:
            predicted = {"analyser": "outcomes", "version": said.get("version"), "filed": "sent_figures",
                         "at": time.time(), "reading": said["reading"]}
            compared = accuracy.compare(predicted, kept["measured"], self.record.technique_of(kept["identity"]))
        kept = self.record.job_predicted_sent(job, predicted, compared)
        self.events.put({"event": "job", "job": job, "standing": kept["standing"], "program": kept["program"],
                         "device": kept["device"], "predicted_sent": None if "failed" in predicted else
                         _headline(predicted), "predicted_sent_says": (predicted.get("reading") or {}).get("says"),
                         "compared_sent": compared, "why": predicted.get("failed")})

    def _ledger(self):
        """The ledger, opened for reading once the adapter has made it."""
        if self.ledger is None or self.ledger.db is None:
            self.ledger = ledgers.Ledger(self.record.folder)
        return self.ledger

    def close(self):
        if self.adapter is not None:
            try:
                self.adapter.stdin.close()
                self.adapter.wait(timeout=10)
            except (OSError, subprocess.TimeoutExpired):
                self.adapter.kill()
        if self.ledger is not None:
            self.ledger.close()

    # ------------------------------------------------------------- offering

    def window(self):
        ceiling = ledgers.settings(self.record.folder).get("window_ceiling_seconds") or 0
        now = self._ledger().window()
        last = self._ledger().last_usage()
        return {"ceiling_s": ceiling, "used_s": now["used_s"], "reserved_s": now["reserved_s"],
                "left_s": round(ceiling - now["used_s"] - now["reserved_s"], 3),
                "ibm_left_s": None if not last or last["allowed_s"] is None else
                round(last["allowed_s"] - last["used_s"], 3)}

    def _program(self, named):
        """(digest, meta, entry) of the program NAMED: an entry that made one program, or a digest's beginning."""
        newest = getattr(self.programs, "newest", {})
        if named in newest:
            made = newest[named]
            if len(made) != 1:
                return None, None, (f"{named}'s newest build made {len(made)} programs; name one by its digest"
                                    if made else f"{named}'s newest build made no program")
            digest = made[0]
        elif re.match(r"^[0-9a-f]{12,64}$", named):
            found = [d for made in newest.values() for d in made if d.startswith(named)]
            if len(found) != 1:
                return None, None, "no program of the newest builds has that digest" if not found else \
                    "more than one program begins with that digest"
            digest = found[0]
        else:
            return None, None, f"{named} is neither a file the goal runs nor a program's digest"
        return digest, self.programs.meta.get(digest, {}), None

    def offer(self, named, ceiling=None):
        """Offers a job. Returns (job, None), or (None, why)."""
        job, why, waits = self._offer(named, ceiling)
        return job, (f"{why}; ask again in a few seconds" if waits else why)

    def run(self, named, ceiling=None):
        """A job asked for, by the developer's `run`: offered now, or, while its offer waits for the figures IBM
        reports now or for the program's prediction under them, held, and offered as soon as it can be. Returns
        (job, why, held)."""
        self.held.pop(named, None)
        job, why, waits = self._offer(named, ceiling)
        if waits:
            self.held[named] = (ceiling, time.monotonic() + HELD_MOST_S)
            return None, f"{why}; the job is offered as soon as it has", True
        return job, why, False

    def offer_held(self):
        """Offers each job held, once its offer no longer waits. One that cannot be offered then, or still waits after
        HELD_MOST_S, is said, as a `run` not taken, with why."""
        for named, (ceiling, until) in list(self.held.items()):
            job, why, waits = self._offer(named, ceiling)
            if waits and time.monotonic() < until:
                continue
            del self.held[named]
            if job is None:
                self.events.put({"event": "command", "command": "run", "named": named, "taken": False, "job": None,
                                 "why": f"{why}, after {HELD_MOST_S} s; ask again later" if waits else why})

    def _offer(self, named, ceiling):
        """(job, None, False) if offered; else (None, why, whether it is only waiting for the figures of now or the
        program's prediction under them)."""
        job, why = self._offer_now(named, ceiling)
        return job, (why[1] if isinstance(why, tuple) else why), isinstance(why, tuple)

    def _offer_now(self, named, ceiling):
        digest, meta, why = self._program(named)
        if why:
            return None, why
        identity = self.programs.identity.get(digest)
        if identity is None or identity not in self.programs.current_identities():
            return None, "that program is not read yet, or the code has moved on"
        if meta.get("format") != FORMAT:
            return None, f"a program in {meta.get('format')} is not one the adapter submits"
        if meta.get("dry_run"):
            return None, "the code asked for a dry run; a dry run is not offered as a job"
        device = next((d for d in self.devices or () if d["name"] == meta.get("device")), None)
        if self.devices is not None and device is None:
            offered = ", ".join(d["name"] for d in self.devices) or "none"
            return None, f"{meta.get('device')} is not a device this instance offers; it offers: {offered}"
        waits = self._waits(meta.get("device"), digest)
        if waits:
            return None, ("waits", waits)
        versions = getattr(self.programs, "versions", {})
        kept = self.record.readings(identity, {"cost": versions.get("cost", 1)}) or []
        cost = next((r["reading"] for r in kept if r.get("analyser") == "cost" and r.get("reading")), None)
        if cost is None:
            return None, "QBuddy has no estimate of that program's cost"
        predicted = self._prediction(identity, "at_offer", meta.get("device"))
        estimate = float(cost["estimate_s"])
        if ceiling is None:
            ceiling = max(LEAST_CEILING, math.ceil(2 * estimate))
        if not 1 <= ceiling <= ledgers.MOST_CEILING:
            return None, f"a ceiling is from 1 to {ledgers.MOST_CEILING} s"
        if ceiling < math.ceil(estimate):
            return None, (f"a ceiling of {ceiling} s is below QBuddy's estimate of {estimate:g} s: IBM would cancel the "
                          f"job at the ceiling, with no results, and still charge what it used; the least ceiling for "
                          f"this program is {math.ceil(estimate)} s")
        window = self.window()
        if ceiling > window["left_s"]:
            return None, (f"a ceiling of {ceiling} s does not fit the {window['left_s']:g} s left of the ceiling for 28 "
                          f"days ({window['ceiling_s']} s; {window['used_s']:g} s used, {window['reserved_s']:g} s held)")
        job = secrets.token_hex(10)
        calibration_set = meta.get("calibration_set") or ""
        self.record.offer_job(job, self.root, meta.get("entry"), digest, identity, meta["device"], calibration_set,
                              estimate, cost, ceiling, predicted)
        self.events.put({"event": "job", "job": job, "standing": "offered", "entry": meta.get("entry"),
                         "where": meta.get("where"), "program": digest, "identity": identity,
                         "device": meta["device"], "calibration_set": calibration_set or None,
                         "estimate_s": estimate, "estimate_says": cost.get("says"), "ceiling_s": ceiling,
                         "predicted": predicted and _headline(predicted),
                         "predicted_says": predicted and predicted["reading"].get("says"),
                         "predicted_figures": predicted and (predicted["reading"].get("figures")
                                                             or {"source": "snapshot"}),
                         "resource_units": round(ceiling / 60, 3),
                         "device_online": device and device["online"], "queue_length": device and device["queue_length"],
                         "window": window})
        return job, None

    # ------------------------------------------------------------ answering

    def _waits(self, device, digest):
        """Why an offer of the program of DIGEST on DEVICE waits, or None: so that it is filed under the figures IBM
        reports for the device now, not the fake device's, while this watch is still getting them, at most
        FIGURES_AWAITED_S from asking; or while the program is still being predicted under them."""
        preparing = getattr(self.programs, "preparing", None)
        waits = preparing(device, digest) if preparing else None
        if device not in getattr(self.programs, "figures_now", {}) and (
                waits == "figures" or time.monotonic() < self.figures_awaited.get(device, 0)):
            return f"QBuddy is getting the figures IBM reports for {device} now, to predict the job under them"
        if waits == "prediction":
            return f"QBuddy is predicting this program under the figures IBM reports for {device} now"
        return None

    def yes(self, job):
        found = self.record.job(job)
        if found is None:
            return False, "no job of that name"
        if found["standing"] == "offered" and found["identity"] not in self.programs.current_identities():
            self.record.void_jobs(self.root, self.programs.current_identities())
            return False, "the code has moved on: that program is no longer what the code makes"
        done, why = self.record.answer_job(job, True)
        if done:
            self.operator.put(operator.JOB, lambda: self._submit(job))
        return done, why

    def no(self, job):
        return self.record.answer_job(job, False)

    def settle_now(self, job):
        found = self.record.job(job)
        if found is None:
            return False, "no job of that name"
        if found["standing"] != "unsettled":
            return False, f"the job is {found['standing']}: there is nothing to settle"
        with self.lock:
            self.unsettled[job] = (time.monotonic(), self.unsettled.get(job, (0, 0))[1])
        return True, None

    def look_now(self, job):
        found = self.record.job(job)
        if found is None:
            return False, "no job of that name"
        if found["standing"] not in ("submitted", "completed", "failed", "cancelled"):
            return False, f"the job is {found['standing']}"
        self._look_soon(job, 0)
        return True, None

    def _look_soon(self, job, looks, wait=0):
        with self.lock:
            self.due[job] = (time.monotonic() + wait, looks)

    def _submit(self, job):
        found = self.record.job(job)
        arguments = {"job": job, "program": found["program"], "device": found["device"],
                     "calibration_set": found["calibration_set"], "ceiling_seconds": found["ceiling_s"]}
        ran = self.operator.one_call(JOB_POLICY_NAME, JOB_SESSION_SECONDS, "submit_job", arguments)
        row = self._ledger().job(job) if self._ledger().db is not None else None
        why = None if ran["outcome"] == "done" else (ran["answer"] or ran["reason"] or ran["why"])
        kept = self.record.job_session_ended(job, ran["outcome"], ran["session"], why, row and row["ibm_job"])
        self.events.put({"event": "job", "job": job, "standing": kept["standing"], "ibm_job": kept["ibm_job"],
                         "program": kept["program"], "session": ran["session"], "approvals": ran["approvals"], "calls": ran["calls"],
                         "answer": ran["answer"], "why": kept["why"], "took_s": ran["took_s"]})
        if kept["standing"] == "submitted":
            self._look_soon(job, 0, LOOKS[0])
        elif kept["standing"] == "unsettled":
            with self.lock:
                self.unsettled[job] = (time.monotonic() + SETTLES[0], 0)

    def _settle(self, job):
        """Asks zunde what became of a job sent whose answer was lost, by making its call again with every request
        for approval denied: zunde asks the adapter about the attempt, and nothing new can be sent."""
        found = self.record.job(job)
        with self.lock:
            asks = self.unsettled.pop(job, (0, 0))[1] + 1
            self.looking.discard(("settle", job))
        if found is None or found["standing"] != "unsettled":
            return  # settled meanwhile, or a second yes is submitting it, which asks zunde the same
        arguments = {"job": job, "program": found["program"], "device": found["device"],
                     "calibration_set": found["calibration_set"], "ceiling_seconds": found["ceiling_s"]}
        ran = self.operator.one_call(JOB_POLICY_NAME, JOB_SESSION_SECONDS, "submit_job", arguments, approving=False)
        ledger = self._ledger()
        row = ledger.job(job) if ledger.db is not None else None
        attempts = ledger.attempts(job) if ledger.db is not None else []
        if row is not None:
            standing, why = "submitted", f"found at IBM by its attempt's tag, as {row['ibm_job']}"
        elif not ledger.unsure(job):
            # The adapter writes an attempt before it sends anything to IBM: none that may still land, none landed.
            standing, why = "not_submitted", (attempts[-1]["why"] if attempts else None) or \
                "it never reached IBM: the execution adapter has no attempt that sent it"
        else:
            standing = "unsettled"
            wait = SETTLES[min(asks, len(SETTLES) - 1)]
            if attempts:
                # As soon as the adapter can settle it as never having reached IBM.
                settles_in = self.settle_after - (time.time() - attempts[-1]["at"]) + 2
                if settles_in > 0:
                    wait = min(wait, math.ceil(settles_in))
            why = (f"it was sent, and IBM does not list it yet; QBuddy asks again in {wait} s "
                   f"({ran['reason'] or ran['why'] or ran['outcome']})")
            with self.lock:
                self.unsettled[job] = (time.monotonic() + wait, asks)
        kept = self.record.job_settled(job, standing, ran["session"], why, row and row["ibm_job"])
        self.events.put({"event": "job", "job": job, "standing": kept["standing"], "ibm_job": kept["ibm_job"],
                         "program": kept["program"], "settling": True, "outcome": ran["outcome"], "reason": ran["reason"],
                         "approvals": ran["approvals"], "session": ran["session"], "why": kept["why"],
                         "reserved_s": self.window()["reserved_s"], "took_s": ran["took_s"]})
        if kept["standing"] == "submitted":
            self._look_soon(job, 0)

    # -------------------------------------------------------------- looking

    def poll(self):
        """Puts in a look at every job whose time has come, and a fetch of the figures of now when theirs has; offers
        each job held that no longer waits."""
        self.offer_held()
        now = time.monotonic()
        goal = getattr(self.programs, "goal", None)
        device = goal.device if goal is not None else None
        if device and self.figures_due is not None and (self.figures_due <= now or device != self.figures_for):
            self.figures_due, self.figures_for = now + FIGURES_EVERY_S, device
            self.figures_awaited.setdefault(device, now + FIGURES_AWAITED_S)
            self.operator.put(operator.LOOK, lambda device=device: self._figures(device))
        with self.lock:
            ready = [job for job, (at, _) in self.due.items() if at <= now and job not in self.looking]
            for job in ready:
                self.looking.add(job)
            settling = [job for job, (at, _) in self.unsettled.items()
                        if at <= now and ("settle", job) not in self.looking]
            for job in settling:
                self.looking.add(("settle", job))
        for job in ready:
            self.operator.put(operator.LOOK, lambda job=job: self._look(job))
        for job in settling:
            self.operator.put(operator.JOB, lambda job=job: self._settle(job))

    def _look(self, job):
        ran = self.operator.one_call(LOOK_POLICY_NAME, LOOK_SESSION_SECONDS, "look_up_job", {"job": job})
        row = self._ledger().job(job) if self._ledger().db is not None else None
        kept = self.record.job(job)
        if row is not None:
            kept = self.record.job_seen(job, row["status"], row["usage_s"], row["result"], row["reason"])
            if kept["standing"] == "completed" and kept["result"] and kept["measured"] is None:
                self._to_read(job)
        final = row is not None and row["status"] in ledgers.FINAL and row["usage_final"] and (
            row["status"] != "COMPLETED" or row["result"] is not None)
        with self.lock:
            looks = self.due.get(job, (0, 0))[1] + 1
            self.looking.discard(job)
            if final:
                self.due.pop(job, None)
            else:
                self.due[job] = (time.monotonic() + LOOKS[min(looks, len(LOOKS) - 1)], looks)
        self.events.put({"event": "job", "job": job, "standing": kept["standing"], "ibm_job": kept["ibm_job"],
                         "program": kept["program"], "status": row and row["status"], "usage_s": row and row["usage_s"],
                         "usage_final": bool(row and row["usage_final"]), "ceiling_s": kept["ceiling_s"],
                         "estimate_s": kept["estimate_s"], "result": row and row["result"],
                         "result_bytes": row and row["result_bytes"],
                         "calibration_ran": row and row["calibration_ran"],
                         "found_by_tag": None if row is None or row["found_by_tag"] is None else bool(row["found_by_tag"]),
                         "answer": ran["answer"],
                         "session": ran["session"], "why": None if ran["outcome"] == "done" else ran["why"],
                         "took_s": ran["took_s"]})

    # ------------------------------------------------------------ results

    def _prediction(self, identity, filed, device=None):
        """The outcomes analyser's reading for the program, as it is filed with a job: under the figures IBM reported
        for DEVICE last, if the program has been predicted under them; else under the fake device's. None if neither."""
        version = getattr(self.programs, "versions", {}).get("outcomes", 1)
        figures = getattr(self.programs, "figures_now", {}).get(device) if device else None
        reading = self.record.prediction(identity, figures, version) if figures else None
        if reading is None:
            kept = self.record.readings(identity, {"outcomes": version}) or []
            reading = next((r["reading"] for r in kept if r.get("reading")), None)
        if reading is None:
            return None
        return {"analyser": "outcomes", "version": version, "filed": filed, "at": time.time(), "reading": reading}

    def _to_read(self, job):
        with self.lock:
            if job in self.reading:
                return
            self.reading.add(job)
        self.to_read.put(job)

    def next_to_read(self):
        """(job, program digest, program bytes, result digest, result bytes) for the next job whose results are to
        be read, or None. A job whose bytes are not kept is measured as not read, and the next is taken."""
        while True:
            try:
                job = self.to_read.get_nowait()
            except queue.Empty:
                return None
            kept = self.record.job(job)
            if kept is None or kept["standing"] != "completed" or kept["measured"] is not None or not kept["result"]:
                continue
            try:
                program = self.record.program_bytes(kept["program"])
            except (OSError, RecordError):
                program = None
            path = os.path.join(self._ledger().results, kept["result"])
            try:
                with open(path, "rb") as file:
                    result = file.read()
            except OSError:
                result = None
            if program is None or result is None:
                self.measured(job, {"failed": "the program's bytes are not kept" if program is None
                                    else "the results' bytes are not kept"})
                continue
            return job, kept["program"], program, kept["result"], result

    def measured(self, job, said):
        """What the builder read in a completed job's results: filed beside the prediction, and said."""
        kept = self.record.job(job)
        if kept is None:
            return
        measured = {"version": said.get("version"), "took_ms": said.get("took_ms")}
        measured |= {"failed": said["failed"]} if "failed" in said else {"items": said.get("items", []),
                                                                          "says": said.get("says")}
        self._compare(kept, measured)

    def analysed(self, identity):
        """A program was analysed: its jobs read before any prediction of it was kept are compared now, from what
        was measured, without reading their results again."""
        for job in self.record.uncompared_jobs(identity):
            kept = self.record.job(job)
            if kept and kept["measured"] and "items" in kept["measured"]:
                self._compare(kept, kept["measured"])

    def _compare(self, kept, measured):
        job = kept["job"]
        late = None if kept["predicted"] else self._prediction(kept["identity"], "after_results")
        if not kept["predicted"] and late is None and kept["measured"] is not None:
            return    # compared already, with nothing to compare it to: wait for the program's analysis
        predicted = kept["predicted"] or late
        compared = accuracy.compare(predicted, measured, self.record.technique_of(kept["identity"]))
        kept = self.record.job_measured(job, measured, compared, late)
        if "items" in measured:
            self._want_sent([job])
        self.events.put({"event": "job", "job": job, "standing": kept["standing"], "ibm_job": kept["ibm_job"],
                         "program": kept["program"], "device": kept["device"],
                         "predicted": predicted and _headline(predicted),
                         "predicted_filed": predicted and predicted["filed"],
                         "measured": measured, "compared": compared, "result": kept["result"],
                         "estimate_s": kept["estimate_s"], "usage_s": kept["usage_s"]})

    def void(self, current):
        for job in self.record.void_jobs(self.root, current):
            self.events.put({"event": "job", "job": job, "standing": "void", "program": self.record.job(job)["program"],
                             "why": "the code moved on: no entry's newest build makes this program"})


def _iso(seconds):
    """A time as IBM's `updated_before` takes it: ISO 8601, in UTC, with its zone."""
    return datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc).replace(microsecond=0).isoformat()


def _headline(predicted):
    """Each item's predicted fidelity and how it was computed, from a prediction as it is filed."""
    return [{"item": item["item"], "fidelity": item["fidelity"], "method": item["method"]} if item.get("predicted")
            else {"item": item["item"], "why": item.get("why")} for item in predicted["reading"].get("items", [])]


def kept_keys(folder=None):
    """The keys kept for QBuddy in zunde's vault file: each model provider's, and IBM's."""
    path = os.path.join(folder or state.folder(), "zunde", "vault.json")
    try:
        with open(path) as file:
            vault = json.load(file)
    except (OSError, ValueError):
        return {}
    return {name: vault[name] for name in ("model_key", "openai_key", "compatible_key", "ibm_key")
            if isinstance(vault.get(name), str)}
