"""The execution adapter: a process of its own beside zunde's gateway, on 127.0.0.1, which submits a program's exact bytes to IBM once.

It is the outside system behind QBuddy's zunde contracts for IBM:

- **`submit_job`** (zunde/submit_job.json), a tool with an effect. Its call
  names a job the developer said yes to, the program's digest, the device,
  the calibration set and the ceiling of QPU time. The adapter submits the
  bytes kept under that digest, as they are, with zunde's attempt reference
  as one of the job's tags and the ceiling as its maximum execution time.
- **`look_up_job`** (zunde/look_up_job.json), a tool that only reads. It
  asks IBM what became of a job, and keeps its status, the QPU time it used
  and its results in the ledger; the results never pass the gateway.
- **`list_devices`** (zunde/list_devices.json), a tool that only reads: the
  devices the instance offers.
- **`device_figures`** (zunde/device_figures.json), a tool that only reads.
  It asks IBM for the figures it reports for one device (`GET
  /backends/NAME/properties`), as last calibrated or as they were before a
  time, and keeps them under their digest beside the results; the answer names the digest, and the figures never pass the
  gateway.

**The IBM key reaches it with each call,** as the bearer token the gateway
sends from its vault. It is kept in memory, and nowhere else. A call whose
bearer is not the key whose digest the host service gave the adapter when it
started is refused: only the gateway, which holds the key, gets an answer.

**Before a job is sent,** the adapter checks, and sends nothing if any check
fails:
- the developer said yes to exactly this job, program, device, calibration
  set and ceiling (QBuddy's record);
- the program's bytes are kept, have the digest named, and are in the one
  format it submits;
- the job fits the developer's ceiling for any 28 days (decision 0003), with
  every ceiling not yet settled counted in full;
- and it fits what IBM says is left of the plan's allowance.

**It submits once.** Each attempt is written in the ledger as `sending`
before anything is sent. If IBM's answer is lost, the job is looked for by
its tag at once. Not found, the attempt is `cannot_tell`: the gateway is
given no answer, so the operation stays unresolved and is never sent again
by itself. Asked about an attempt it has no record of, the adapter promises
that it did not happen, and keeps that promise: the attempt is written as
`did_not_happen` and never sent.

**An attempt it cannot tell is settled when the gateway asks about it
again** (`verify`), which it does when the same call is made again: the
watch makes it to settle the job, and a second yes makes it too. The job is
looked for by the attempt's tag. Found, it happened. Not listed at IBM
SETTLE_AFTER_S or more after it was sent, the adapter promises that it did
not happen, and keeps that promise as above; its ceiling is then no longer
held. Before that, or if IBM cannot be asked, there is still no answer. The
promise rests on a judgment: IBM's list by tag found both jobs it was asked
about on 14 December 2026, but how soon a new job is listed was not
measured, and ten minutes is taken as long enough.

    python3 -I -m qbuddy.adapter   reads its settings as one JSON line on standard input, prints
                                   "listening on 127.0.0.1:PORT", and serves until its standard input ends
"""

import hashlib
import hmac
import http.server
import json
import os
import re
import sqlite3
import sys
import threading
import time

from . import ibm as ibming
from . import ledger as ledgers
from . import state

ATTEMPT = re.compile(r"^[0-9a-f]{64}-[0-9]{1,9}$")
WHEN = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,9})?(Z|[+-][0-9]{2}:[0-9]{2})$")
MOST_FIGURES = 8 << 20
FORMAT = "qiskit-ibm-runtime/executor-inputs/v2.0"
MOST_ANSWER = 16000
# How long after an attempt was sent a job that IBM does not list by the attempt's tag is taken never to have been made.
SETTLE_AFTER_S = 600


class Adapter:
    def __init__(self, folder, key_sha256, instance, api=None, iam=None, settle_after_s=SETTLE_AFTER_S):
        self.folder = folder
        self.settle_after_s = settle_after_s
        self.key_sha256 = key_sha256
        self.instance = instance
        self.api = api
        self.iam = iam
        self.ledger = ledgers.Ledger(folder, writer=True)
        self.clients = {}
        self.submitting = threading.Lock()  # one submission, or question about one, at a time
        self.looking = threading.Lock()
        adapter = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                adapter.answer(self)

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.ledger.close()

    # ----------------------------------------------------------- answering

    @staticmethod
    def _reply(handler, status, body):
        data = json.dumps(body, separators=(",", ":")).encode()
        handler.send_response(status)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)

    def _client(self, key):
        client = self.clients.get(self.key_sha256)
        if client is None:
            client = self.clients[self.key_sha256] = ibming.IBM(key, self.instance, self.api, self.iam)
        return client

    def answer(self, handler):
        given = handler.headers.get("Authorization", "")
        key = given[7:] if given.startswith("Bearer ") else ""
        if not key or not hmac.compare_digest(hashlib.sha256(key.encode()).hexdigest(), self.key_sha256):
            return self._reply(handler, 403, {"error": "not the gateway"})
        length = int(handler.headers.get("Content-Length") or 0)
        body = handler.rfile.read(length) if 0 < length <= 1 << 16 else b""
        try:
            arguments = json.loads(body) if body else {}
        except ValueError:
            return self._reply(handler, 400, {"error": "not JSON"})
        attempt = handler.headers.get("Attempt-Reference", "")
        if handler.path == "/read/list_devices":
            try:
                said = {"devices": ibming.device_summary(self._client(key).devices())}
            except ibming.IBMError as error:
                said = {"devices": None, "why": str(error)}
            return self._reply(handler, 200, {"answer": json.dumps(said, separators=(",", ":"))[:MOST_ANSWER]})
        if handler.path == "/read/device_figures":
            said = self.figures(key, arguments)
            return self._reply(handler, 200, {"answer": json.dumps(said, separators=(",", ":"))[:MOST_ANSWER]})
        if handler.path == "/read/look_up_job":
            if not isinstance(arguments.get("job"), str):
                return self._reply(handler, 400, {"error": "not a job"})
            with self.looking:
                said = self.look_up(self._client(key), arguments["job"])
            return self._reply(handler, 200, {"answer": said[:MOST_ANSWER]})
        if handler.path not in ("/send/submit_job", "/verify/submit_job") or not ATTEMPT.match(attempt):
            return self._reply(handler, 404, {"error": "no such address"})
        with self.submitting:
            if handler.path == "/verify/submit_job":
                effect, said = self.verify(self._client(key), attempt)
            else:
                effect, said = self.submit(self._client(key), attempt, arguments)
        if effect is None:
            # No definite answer: the operation stays unresolved at the gateway, and is not sent again by itself.
            return self._reply(handler, 503, {"error": said})
        return self._reply(handler, 200, {"effect": effect, "answer": said[:MOST_ANSWER]})

    # ------------------------------------------------------------- figures

    def figures(self, key, arguments):
        """Asks IBM for a device's figures and keeps them under their digest. Says the digest, or why there is none."""
        device, before = arguments.get("device"), arguments.get("before")
        if not isinstance(device, str) or not ibming.DEVICE.match(device):
            return {"figures": None, "why": "not a device's name"}
        if before is not None and not (isinstance(before, str) and WHEN.match(before)):
            return {"figures": None, "why": "before is a time in ISO 8601, with its zone"}
        try:
            data = self._client(key).properties(device, before)
        except ibming.IBMError as error:
            return {"figures": None, "device": device, "why": str(error)}
        if len(data) > MOST_FIGURES:
            return {"figures": None, "device": device, "why": f"IBM's figures are larger than {MOST_FIGURES} bytes"}
        try:
            figures = json.loads(data)
        except ValueError:
            figures = None
        if not (isinstance(figures, dict) and isinstance(figures.get("qubits"), list)
                and isinstance(figures.get("gates"), list) and isinstance(figures.get("last_update_date"), str)):
            return {"figures": None, "device": device, "why": "IBM's answer is not a device's figures"}
        digest = hashlib.sha256(data).hexdigest()
        path = state.stored(self.ledger.figures, digest)
        if not os.path.exists(path):
            state.write_private(path, data)
        return {"figures": digest, "device": device, "bytes": len(data),
                "last_update_date": figures["last_update_date"][:40], "qubits": len(figures["qubits"]),
                "before": before}

    # ------------------------------------------------------------ submitting

    def _said_yes(self, job):
        """The developer's yes to the job, as QBuddy's record holds it, or None."""
        path = os.path.join(self.folder, "record.sqlite")
        try:
            db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
            try:
                row = db.execute("SELECT standing, program, device, calibration_set, ceiling_s FROM jobs WHERE job = ?",
                                 (job,)).fetchone()
            finally:
                db.close()
        except sqlite3.Error:
            return None
        if row is None:
            return None
        return {"standing": row[0], "program": row[1], "device": row[2], "calibration_set": row[3] or "",
                "ceiling_seconds": row[4]}

    def _program(self, digest):
        """The program's bytes, by digest, checked again; with its format from QBuddy's record."""
        try:
            with open(state.stored(os.path.join(self.folder, "programs"), digest), "rb") as file:
                data = file.read()
        except OSError:
            return None, "the program is not in QBuddy's program store"
        if hashlib.sha256(data).hexdigest() != digest:
            return None, "the program store's copy is not the program named"
        path = os.path.join(self.folder, "record.sqlite")
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
        try:
            row = db.execute("SELECT format FROM programs WHERE digest = ?", (digest,)).fetchone()
        finally:
            db.close()
        if row is None or row[0] != FORMAT:
            return None, f"the program is not in the one format the adapter submits ({FORMAT})"
        return data, None

    def _check(self, client, arguments):
        """None if the job may be sent; else why not. Sends nothing."""
        job = arguments["job"]
        yes = self._said_yes(job)
        if yes is None:
            return "QBuddy's record has no such job"
        if yes["standing"] != "submitting":
            return f"the developer has not said yes to this job (it is {yes['standing']})"
        named = {name: arguments.get(name) for name in ("program", "device", "calibration_set", "ceiling_seconds")}
        if named != {name: yes[name] for name in named}:
            return "the call does not name what the developer said yes to"
        settings = ledgers.settings(self.folder)
        ceiling = settings.get("window_ceiling_seconds")
        if not isinstance(ceiling, int) or ceiling <= 0:
            return "hardware is off: no ceiling is set for 28 days (bin/qbuddy hardware --ceiling SECONDS)"
        window = self.ledger.window()  # this attempt's ceiling is in it: it is written as sending
        if window["used_s"] + window["reserved_s"] > ceiling:
            return (f"the job does not fit the ceiling of {ceiling} s for 28 days: {window['used_s']:g} s used and "
                    f"{window['reserved_s']:g} s held for jobs not yet settled, this one's {arguments['ceiling_seconds']} s"
                    f" included")
        try:
            said = client.usage()
        except ibming.IBMError as error:
            return f"IBM's usage could not be read, so nothing was sent: {error}"
        used, allowed = ibming.allowance(said)
        self.ledger.note_usage(used, allowed, said)
        if allowed is not None and allowed - used < window["reserved_s"]:
            return (f"the job does not fit what is left of IBM's allowance: {allowed - used:g} s left, and "
                    f"{window['reserved_s']:g} s held for jobs not yet settled, this one's included")
        return None

    def submit(self, client, attempt, arguments):
        try:
            job, program, device = arguments["job"], arguments["program"], arguments["device"]
            calibration_set, ceiling = arguments["calibration_set"], int(arguments["ceiling_seconds"])
        except (KeyError, TypeError, ValueError):
            return "did_not_happen", "Nothing was sent: the call is not a job."
        standing, row = self.ledger.begin_attempt(attempt, job, program, device, calibration_set, ceiling)
        if standing == "submitted":
            return "happened", f"Job {job} was submitted to IBM as {row['ibm_job']}."
        if standing == "did_not_happen":
            return "did_not_happen", f"Nothing was sent: {row['why'] or 'that attempt was called off'}."
        if standing != "go":
            return None, "that attempt may have reached IBM; it is not known whether it did"
        why = self._check(client, arguments)
        data = None
        if why is None:
            data, why = self._program(program)
        if why is not None:
            self.ledger.settle(attempt, "did_not_happen", why=why)
            return "did_not_happen", f"Nothing was sent: {why}."
        tags = ["qbuddy", f"qbuddy-job-{job}", attempt]
        body = ibming.IBM.job_body(data, device, tags, ceiling, calibration_set or None)
        try:
            ibm_job = client.submit(body)
        except ibming.Refused as error:
            self.ledger.settle(attempt, "did_not_happen", why=str(error))
            return "did_not_happen", f"Nothing was run: {error}."
        except ibming.IBMError as error:
            return self._found_or_unsure(client, attempt, job, f"IBM's answer was lost: {error}")
        self.ledger.settle(attempt, "submitted", ibm_job)
        return "happened", f"Job {job} was submitted to IBM as {ibm_job}, on {device}, with at most {ceiling} s of QPU time."

    def _found_or_unsure(self, client, attempt, job, why, sent_at=None):
        """Looks for the attempt's job by its tag. With SENT_AT, when the gateway asks again: a job not listed
        SETTLE_AFTER_S after it was sent did not happen, and that is a promise."""
        listed = True
        try:
            found = client.jobs_tagged([attempt])
        except ibming.IBMError as error:
            found, listed, why = None, False, f"{why}; and IBM's jobs could not be listed: {error}"
        if found:
            ibm_job = found[0].get("id")
            self.ledger.settle(attempt, "submitted", ibm_job)
            return "happened", f"Job {job} was submitted to IBM as {ibm_job} (found by its tag)."
        waited = None if sent_at is None else time.time() - sent_at
        if listed and waited is not None and waited >= self.settle_after_s:
            never = (f"no job with the attempt's tag is listed at IBM {_minutes(waited)} after it was sent, "
                     f"so it never reached IBM; it is not sent again")
            self.ledger.settle(attempt, "did_not_happen", why=never)
            return "did_not_happen", f"Nothing reached IBM: {never}."
        self.ledger.settle(attempt, "cannot_tell", why=why)
        return None, f"{why}; no job with the attempt's tag is listed yet, and one may still appear"

    def verify(self, client, attempt):
        row = self.ledger.attempt(attempt)
        if row is None:
            self.ledger.promise_did_not_happen(attempt)
            return "did_not_happen", "That attempt was never sent, and never will be."
        if row["standing"] == "submitted":
            return "happened", f"Job {row['job']} was submitted to IBM as {row['ibm_job']}."
        if row["standing"] == "did_not_happen":
            return "did_not_happen", f"Nothing was sent: {row['why']}."
        return self._found_or_unsure(client, attempt, row["job"], row["why"] or "the attempt was cut off", row["at"])

    # ------------------------------------------------------------- looking

    def _find_by_tag(self, client, row):
        """Once, when a job is final: does IBM's list of jobs by the attempt's tag hold it?

        It is how an attempt whose answer was lost is found (`_found_or_unsure`).
        Asked of every job, it shows that the way still works."""
        try:
            listed = client.jobs_tagged([row["attempt"]])
        except ibming.IBMError:
            return
        self.ledger.found_by_tag(row["job"], any(found.get("id") == row["ibm_job"] for found in listed))

    def look_up(self, client, job):
        """Asks IBM about a job, keeps what it says, and says it in a line or two."""
        for unsure in self.ledger.unsure(job):
            try:
                found = client.jobs_tagged([unsure["attempt"]])
            except ibming.IBMError:
                found = []
            if found:
                self.ledger.settle(unsure["attempt"], "submitted", found[0].get("id"))
        row = self.ledger.job(job)
        if row is None:
            unsure = self.ledger.unsure(job)
            return (f"Job {job} is not at IBM by QBuddy's ledger" +
                    ("; an attempt to submit it may still appear." if unsure else "."))
        try:
            if row["status"] not in ledgers.FINAL or not row["usage_final"] or (
                    row["status"] == "COMPLETED" and row["result"] is None):
                described = client.job(row["ibm_job"])
                status, reason = ibming.status_of(described), ibming.reason_of(described)
                usage_s, final = None, False
                if status in ledgers.FINAL:
                    usage_s, final = ibming.usage_seconds(client.metrics(row["ibm_job"]))
                self.ledger.looked(job, status, reason, usage_s, final, ibming.calibration_of(described))
                if status in ledgers.FINAL and row["found_by_tag"] is None:
                    self._find_by_tag(client, row)
                if status == "COMPLETED" and row["result"] is None:
                    self.ledger.keep_result(job, client.results(row["ibm_job"]))
        except ibming.IBMError as error:
            return f"Job {job} is {row['ibm_job']} at IBM; IBM could not be asked about it now: {error}"
        row = self.ledger.job(job)
        said = f"Job {job} is {row['ibm_job']} at IBM: {row['status'].lower()}"
        if row["reason"]:
            said += f" ({row['reason']})"
        if row["calibration_ran"]:
            said += f"; on calibration {row['calibration_ran']}"
        if row["found_by_tag"] == 0:
            said += ("; IBM's list of jobs by its tag does not hold it, so a lost answer to a submission"
                     " could not be found again")
        if row["usage_s"] is not None:
            said += f"; it used {row['usage_s']:g} s of QPU time" + ("" if row["usage_final"] else ", so far")
        if row["result"]:
            said += f"; its results are kept: {row['result_bytes']} bytes, digest {row['result']}"
        return said + "."


def _minutes(seconds):
    return f"{seconds / 60:.0f} min" if seconds >= 90 else f"{seconds:.0f} s"


def main(argv):
    settings = json.loads(sys.stdin.readline())
    adapter = Adapter(settings["state"], settings["key_sha256"], settings["instance"], settings.get("api"),
                      settings.get("iam"), settings.get("settle_after_s") or SETTLE_AFTER_S)
    print(f"listening on 127.0.0.1:{adapter.port}", flush=True)
    try:
        sys.stdin.read()  # until the host service ends, or closes it
    except KeyboardInterrupt:
        pass
    adapter.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
