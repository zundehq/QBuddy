"""A fake IBM Quantum, on 127.0.0.1: IBM Cloud's IAM and the parts of IBM's REST service that QBuddy's execution adapter uses.

It answers the requests ibm.py makes, in the shapes qiskit-ibm-runtime
0.52.1's client reads. **It was written from that client's code, not from
IBM's service,** so it agrees with QBuddy's reading of IBM and cannot show
that reading wrong: what only the real service can show is shown by a run
on the Open Plan.

- `POST /identity/token`: the API key it was started with gives a token.
- `POST /api/v1/jobs`: keeps the job, with the exact bytes of its `params`,
  and answers its id. A job is Queued, then Running, then Completed, each
  for as long as it is told; it uses `usage_s` seconds of QPU time, or is
  Cancelled at its `cost` if that is less, as IBM does at a job's maximum
  execution time. The fake charges no more than the `cost`; IBM, on 14
  December 2026, charged a Bell pair of about 2 s, cancelled at a `cost` of
  1 s, 2.0 s, what it used. QBuddy no longer offers a ceiling below its
  estimate, so it does not ask for that case.
- `GET /api/v1/jobs?tags=…`, `/jobs/ID`, `/jobs/ID/results`,
  `/jobs/ID/metrics`, `/instances/usage`, `/backends`: as IBM's, from what
  it keeps. `/backends/NAME/properties`: the bytes it was given for the
  device, whatever time or calibration is asked, which it notes.
  Its results are a stand-in that says nothing ran, or, once told what
  each register measured, those outcomes in the Executor's result format
  (version 2.0, as qiskit-ibm-runtime 0.52.1 decodes it), for each item.
- **As IBM's API did on 13 December 2026,** it refuses a request in
  Python's own urllib's name with a 403, Cloudflare's error 1010: the one
  thing here learnt from IBM's service rather than its client.
- `POST /fake/control` changes how it behaves, for tests; `GET /fake/jobs`
  says what it was sent. Neither is IBM's.

    python3 -m qbuddy.fake_ibm [--port N] [--key KEY]   prints its addresses, its key and its instance, then serves
"""

import base64
import datetime
import hashlib
import http.server
import json
import secrets
import sys
import threading
import time
import urllib.parse
import zlib

INSTANCE = "crn:v1:bluemix:public:quantum-computing:us-east:a/0000fake0000:00000000-fake-0000-0000-000000000000::"


def _now_iso(at):
    return datetime.datetime.fromtimestamp(at, datetime.timezone.utc).isoformat().replace("+00:00", "Z")


class FakeIBM:
    def __init__(self, key=None, port=0, instance=INSTANCE):
        self.key = key or ("fake" + secrets.token_hex(20))
        self.instance = instance
        self.tokens = set()
        self.jobs = {}       # id -> job
        self.order = []
        self.requests = []   # (method, path) of every request, in order
        self.lock = threading.Lock()
        # How it behaves; changed with set() or POST /fake/control.
        self.queued_s = 0.2
        self.running_s = 0.2
        self.usage_s = 3.0
        self.limit_s = 600.0
        self.consumed_s = 0.0
        self.refuse_next = None        # {"status", "code", "message"}: the next submission is refused so
        self.drop_next = None          # "before" or "after": the next submission's connection is closed with no answer, before or after the job is kept
        self.unknown_backends = set()
        self.default_calibration = None  # the calibration a job runs on when none is named
        self.jobs_tagged_finds_nothing = False  # a list of jobs by tag that holds none, as if IBM stopped finding them
        self.measures = None  # {register: {bitstring: shots}}: what each item of a job measured, in the Executor's format
        self.properties = {}  # device -> the bytes GET /backends/NAME/properties answers; a device not here is IBM's 404
        self.properties_asked = []  # (device, {query}) of each GET /backends/NAME/properties, in order
        self.devices = [  # as GET /backends lists them
            {"name": "ibm_fez", "qubits": 156, "status": {"name": "online", "reason": ""}, "queue_length": 3},
            {"name": "ibm_marrakesh", "qubits": 156, "status": {"name": "online", "reason": ""}, "queue_length": 11},
            {"name": "ibm_torino", "qubits": 133, "status": {"name": "paused", "reason": "maintenance"},
             "queue_length": 0},
            {"name": "test_eagle", "qubits": 127, "class": "mock", "status": {"name": "online"}, "queue_length": 0}]
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def do_GET(self):
                fake.answer(self, "GET")

            def do_POST(self):
                fake.answer(self, "POST")

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.port = self.server.server_address[1]
        self.api = f"http://127.0.0.1:{self.port}/api/v1"
        self.iam = f"http://127.0.0.1:{self.port}"
        threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def set(self, **changes):
        with self.lock:
            for name, value in changes.items():
                if name not in ("queued_s", "running_s", "usage_s", "limit_s", "consumed_s", "refuse_next",
                                "drop_next", "devices", "jobs_tagged_finds_nothing", "measures", "properties"):
                    raise KeyError(name)
                setattr(self, name, value)

    # ---------------------------------------------------------- answering

    @staticmethod
    def _reply(handler, status, body, kind="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body, separators=(",", ":")).encode()
        handler.send_response(status)
        handler.send_header("Content-Type", kind)
        handler.send_header("Content-Length", str(len(data)))
        handler.send_header("Connection", "close")
        handler.end_headers()
        handler.wfile.write(data)
        handler.close_connection = True

    def _error(self, handler, status, message, code=None):
        return self._reply(handler, status, {"errors": [{"message": message, "code": code}], "status_code": status})

    def answer(self, handler, method):
        body = handler.rfile.read(int(handler.headers.get("Content-Length") or 0))
        url = urllib.parse.urlparse(handler.path)
        path = url.path
        with self.lock:
            self.requests.append((method, path))
        if path == "/identity/token" and method == "POST":
            form = urllib.parse.parse_qs(body.decode())
            if form.get("grant_type") != ["urn:ibm:params:oauth:grant-type:apikey"] or form.get("apikey") != [self.key]:
                return self._error(handler, 400, "Provided API key could not be found.", "BXNIM0415E")
            token = secrets.token_hex(24)
            with self.lock:
                self.tokens.add(token)
            return self._reply(handler, 200, {"access_token": token, "token_type": "Bearer", "expires_in": 3600})
        if path == "/fake/control" and method == "POST":
            try:
                self.set(**json.loads(body))
            except (ValueError, KeyError, TypeError) as error:
                return self._error(handler, 400, f"not a change the fake knows: {error}")
            return self._reply(handler, 200, {"ok": True})
        if path == "/fake/jobs" and method == "GET":
            with self.lock:
                return self._reply(handler, 200, [self._public(self.jobs[j], with_params=True) for j in self.order])
        if not path.startswith("/api/v1/"):
            return self._error(handler, 404, "no such address")
        if handler.headers.get("User-Agent", "").startswith("Python-urllib"):
            return self._reply(handler, 403, {
                "type": "https://developers.cloudflare.com/support/troubleshooting/http-status-codes/cloudflare-1xxx-errors/error-1010/",
                "title": "Error 1010: Access denied", "status": 403,
                "detail": "The site owner has blocked access based on your browser's signature.", "error_code": 1010})
        token = handler.headers.get("Authorization", "")
        if not token.startswith("Bearer ") or token[7:] not in self.tokens:
            return self._error(handler, 401, "Unauthorized", 1001)
        if handler.headers.get("Service-CRN") != self.instance:
            return self._error(handler, 403, "The instance is not one this key can use", 1002)
        if not handler.headers.get("IBM-API-Version"):
            return self._error(handler, 400, "IBM-API-Version is needed")
        rest = path[len("/api/v1"):]
        if rest == "/jobs" and method == "POST":
            return self._submit(handler, body)
        if rest == "/jobs" and method == "GET":
            query = urllib.parse.parse_qs(url.query)
            wanted = set(query.get("tags", []))
            with self.lock:
                found = [self._public(self._advance(self.jobs[j])) for j in reversed(self.order)
                         if wanted <= set(self.jobs[j]["tags"]) and not self.jobs_tagged_finds_nothing]
            return self._reply(handler, 200, {"jobs": found, "count": len(found), "limit": 200, "offset": 0})
        if rest == "/backends" and method == "GET":
            with self.lock:
                return self._reply(handler, 200, {"devices": self.devices})
        if rest == "/instances/usage" and method == "GET":
            with self.lock:
                for job in self.jobs.values():
                    self._advance(job)
                used = self.consumed_s + sum(job["charged_s"] for job in self.jobs.values())
                # The members of IBM's own answer, 14 December 2026; Resource Units are minutes.
                return self._reply(handler, 200, {
                    "instance_id": self.instance, "plan_id": "open", "usage_consumed_seconds": used,
                    "usage_consumed_ru": used / 60, "usage_limit_seconds": self.limit_s,
                    "usage_limit_ru": self.limit_s / 60, "usage_allocation_seconds": self.limit_s,
                    "usage_allocation_ru": self.limit_s / 60, "usage_limit_reached": used >= self.limit_s,
                    "usage_period": {"start_time": _now_iso(time.time() - 14 * 86400),
                                     "end_time": _now_iso(time.time() + 14 * 86400)}})
        parts = rest.split("/")
        if len(parts) == 4 and parts[1] == "backends" and parts[3] == "properties" and method == "GET":
            device = urllib.parse.unquote(parts[2])
            with self.lock:
                self.properties_asked.append((device, {k: v[-1] for k, v in urllib.parse.parse_qs(url.query).items()}))
                data = self.properties.get(device)
            if data is None:
                return self._error(handler, 404, "Backend not found", 1216)
            return self._reply(handler, 200, data)
        if len(parts) >= 3 and parts[1] == "jobs" and method == "GET":
            with self.lock:
                job = self.jobs.get(parts[2])
                if job is None:
                    return self._error(handler, 404, "Job not found", 1291)
                self._advance(job)
                if len(parts) == 3:
                    return self._reply(handler, 200, self._public(job))
                if parts[3] == "results":
                    if job["status"] != "Completed":
                        return self._error(handler, 404, "Job results not found", 1294)
                    return self._reply(handler, 200, job["results"])
                if parts[3] == "metrics":
                    final = job["status"] in ("Completed", "Failed", "Cancelled")
                    return self._reply(handler, 200, {
                        "usage": {"quantum_seconds": job["charged_s"], "seconds": job["charged_s"],
                                  "status": "final" if final else "pending"},
                        "timestamps": {"created": _now_iso(job["created"]), "finished": _now_iso(job["ends"])
                                       if final else None}})
        return self._error(handler, 404, "no such address")

    def _submit(self, handler, body):
        try:
            said = json.loads(body)
            program_id, backend, cost, tags = said["program_id"], said["backend"], said.get("cost"), said.get("tags", [])
            params_bytes = _member_bytes(body, "params")
        except (ValueError, KeyError, TypeError):
            return self._error(handler, 400, "Invalid request body")
        if program_id != "executor" or not isinstance(said.get("params"), dict):
            return self._error(handler, 400, "Invalid program or params")
        with self.lock:
            refuse, self.refuse_next = self.refuse_next, None
            drop, self.drop_next = self.drop_next, None
        if refuse:
            return self._error(handler, refuse.get("status", 403), refuse.get("message", "refused"), refuse.get("code"))
        if drop == "before":
            handler.close_connection = True
            handler.connection.close()
            return None
        if backend in self.unknown_backends or not str(backend).startswith("ibm_"):
            return self._error(handler, 404, f"Backend {backend} not found", 1216)
        job_id = "fake" + secrets.token_hex(8)
        now = time.time()
        with self.lock:
            used = self.consumed_s + sum(job["charged_s"] for job in self.jobs.values())
            if used >= self.limit_s:
                return self._error(handler, 403, "Open Plan Usage Limit Exceeded", 4317)
            runs = self.usage_s if cost is None else min(self.usage_s, float(cost))
            self.jobs[job_id] = {
                "id": job_id, "backend": backend, "tags": list(tags), "cost": cost, "program_id": program_id,
                "calibration_id": said.get("calibration_id") or self.default_calibration, "created": now, "status": "Queued",
                "starts": now + self.queued_s, "ends": now + self.queued_s + self.running_s,
                "cut_at_cost": cost is not None and self.usage_s > float(cost), "will_use_s": runs, "charged_s": 0.0,
                "params_sha256": hashlib.sha256(params_bytes).hexdigest(), "params_bytes": len(params_bytes),
                "results": json.dumps({"qbuddy_fake_ibm": True, "job": job_id,
                                       "says": "QBuddy's fake IBM ran nothing; these are not results"}).encode()
                if self.measures is None else executor_results(said["params"], self.measures, now)}
            self.order.append(job_id)
        if drop == "after":
            handler.close_connection = True
            handler.connection.close()
            return None
        return self._reply(handler, 200, {"id": job_id, "backend": backend})

    def _advance(self, job):
        now = time.time()
        if job["status"] in ("Completed", "Failed", "Cancelled"):
            return job
        if now >= job["ends"]:
            job["charged_s"] = job["will_use_s"]
            if job["cut_at_cost"]:
                job["status"] = "Cancelled"
                job["reason"] = ("Job " + job["id"] + " exceeded the max_execution_time of "
                                 + str(job["cost"]) + " seconds.", 1305)
            else:
                job["status"] = "Completed"
        elif now >= job["starts"]:
            job["status"] = "Running"
        return job

    def _public(self, job, with_params=False):
        state = {"status": job["status"]}
        if job.get("reason"):
            state["reason"], state["reasonCode"] = job["reason"]
        public = {"id": job["id"], "backend": job["backend"], "status": job["status"], "state": state,
                  "tags": job["tags"], "cost": job["cost"], "program": {"id": job["program_id"]},
                  "created": _now_iso(job["created"]), "calibration_id": job["calibration_id"]}
        if with_params:
            public |= {"params_sha256": job["params_sha256"], "params_bytes": job["params_bytes"]}
        return public


def executor_results(params, measures, at):
    """Results in the Executor's format, version 2.0: each item of the program measured MEASURES, {register: {bitstring: shots}}, for each of its parameter sets.

    Each register's shots are a table of booleans, the item's shape first, then a row for each shot and a column
    for each bit, bit 0 first; packed eight to a byte, bit 0 of a byte first, compressed with zlib, in base64."""
    program = params.get("quantum_program") or {}
    data = []
    for item in program.get("items") or []:
        # A circuit item's parameter sets are its arguments' shape but the last axis, as qiskit-ibm-runtime reads it;
        # a samplex item's are its own shape.
        arguments = item.get("circuit_arguments")
        shape = [int(n) for n in ((arguments.get("shape") or [0])[:-1] if isinstance(arguments, dict)
                                  else item.get("shape") or [])]
        sets = 1
        for n in shape:
            sets *= n
        registers = {}
        for name, outcomes in measures.items():
            width = len(next(iter(outcomes)))
            shots = sum(outcomes.values())
            packed = bytearray((sets * shots * width + 7) // 8)
            position = 0
            for _ in range(sets):
                for outcome, many in sorted(outcomes.items()):
                    for _ in range(many):
                        for bit in range(width):
                            if outcome[-1 - bit] == "1":
                                packed[position >> 3] |= 1 << (position & 7)
                            position += 1
            registers[name] = {"data": base64.b64encode(zlib.compress(bytes(packed))).decode(),
                               "shape": shape + [shots, width], "dtype": "bool"}
        data.append({"results": registers, "metadata": {"scheduler_timing": None, "stretch_values": None}})
    when = datetime.datetime.fromtimestamp(at, datetime.timezone.utc).replace(tzinfo=None).isoformat()
    return json.dumps({
        "schema_version": "v2.0", "data": data,
        "metadata": {"chunk_timing": [{"start": when, "stop": when, "parts": [
            {"idx_item": index, "size": 1, "permutation": [], "element_range": [0, 1, 1]}
            for index in range(len(data))]}]},
        "passthrough_data": program.get("passthrough_data") or {},
        "semantic_role": program.get("semantic_role")}).encode()


def _member_bytes(body, name):
    """The exact bytes of one top-level member's value in a JSON object, as they were sent."""
    decoder = json.JSONDecoder()
    text = body.decode("utf-8")
    index = 1
    while True:
        while text[index] in " \t\r\n,":
            index += 1
        key, index = decoder.raw_decode(text, index)
        while text[index] in " \t\r\n:":
            index += 1
        _, end = decoder.raw_decode(text, index)
        if key == name:
            return text[index:end].encode("utf-8")
        index = end


def main(argv):
    port, key = 0, None
    for i, arg in enumerate(argv):
        if arg == "--port":
            port = int(argv[i + 1])
        if arg == "--key":
            key = argv[i + 1]
    fake = FakeIBM(key=key, port=port)
    print(json.dumps({"api": fake.api, "iam": fake.iam, "key": fake.key, "instance": fake.instance}), flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    fake.close()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
