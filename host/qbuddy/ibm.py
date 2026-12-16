"""IBM Quantum's REST service, as the execution adapter speaks to it: Python's standard library, and no Qiskit.

What is asked, and how, is read from qiskit-ibm-runtime 0.52.1's own client
(its `api/rest/runtime.py`, `api/rest/program_job.py` and `api/auth.py`), on
13 December 2026:

- **A token.** The IBM Cloud API key is exchanged at IBM Cloud's IAM for a
  bearer token, which lasts about an hour. Every request carries it, with the
  instance's CRN as `Service-CRN` and `IBM-API-Version: 2026-04-15`.
- **A job.** `POST /jobs` with `program_id` "executor", the device as
  `backend`, the program as `params`, its tags, its most QPU time as `cost`,
  and its calibration set as `calibration_id` when it has one. The answer
  names the job's `id`.
- **Jobs by tag:** `GET /jobs?tags=…`; a job is listed only if it has every
  tag asked for. **A job:** `GET /jobs/ID`, whose `state.status` is Queued,
  Running, Completed, Failed or Cancelled. **Its results:** `GET
  /jobs/ID/results`. **Its usage:** `GET /jobs/ID/metrics`.
- **The instance's usage:** `GET /instances/usage`: what was used, and the
  limit, over the plan's period.
- **A device's figures:** `GET /backends/NAME/properties`: each qubit's T1,
  T2 and readout error, each gate's error and length, as last calibrated;
  as they were before a time with `updated_before`, or of one calibration
  with `calibration_id` (its `api/rest/cloud_backend.py`).

The program's bytes are put into the request as they are: the body of a job
is written around them, never by reading them and writing them again.

A failure is a `Refused` when IBM answered with a refusal (a 4xx status), and
an `Unknown` when nothing definite came back: no connection, a timeout, a
5xx, a redirect, an answer that cannot be read. After an `Unknown` to a job's
submission, the job may or may not exist.

**IBM is reached as the model bridge reaches a provider:** over TLS 1.3, with
the post-quantum key exchange `X25519MLKEM768` alone (the adapter's process
runs with OpenSSL settings that offer nothing else, jobs.start_adapter),
through no proxy, following no redirect, so that the key and the token go to
IBM's own addresses alone and never over a classical exchange. Both of IBM's
addresses agreed on it, offered alone, on 15 December 2026, and IBM's API
description lists no redirect for the requests above.
"""

import json
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

API_VERSION = "2026-04-15"
GROUP = "X25519MLKEM768"  # the one key exchange the adapter's process offers (jobs.start_adapter)
IAM = "https://iam.cloud.ibm.com"
SUBMIT_WAIT = 60  # seconds; zunde's gateway is started to wait longer than this for the adapter
WAIT = 30


class IBMError(Exception):
    def __init__(self, why, status=None, code=None):
        super().__init__(why)
        self.status = status
        self.code = code


class Refused(IBMError):
    """IBM answered, and refused."""


class Unknown(IBMError):
    """Nothing definite came back."""


def api_for(crn):
    """The API's address for an instance, by the region in its CRN, as qiskit-ibm-runtime works it out."""
    parts = crn.split(":")
    region = parts[5] if len(parts) > 5 else ""
    prefix = "" if region in ("", "us-east") else f"{region}."
    return f"https://{prefix}quantum.cloud.ibm.com/api/v1"


def _checked(url):
    """An address may be https, or http to this machine's loopback alone: the fake IBM."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme == "https" and parsed.hostname:
        return url.rstrip("/")
    if parsed.scheme == "http" and parsed.hostname == "127.0.0.1":
        return url.rstrip("/")
    raise ValueError(f"{url} is neither https nor http to 127.0.0.1")


# Every request names its client. IBM's API, behind Cloudflare, refuses the signature of Python's own
# urllib with a 403, Cloudflare's error 1010; IBM's IAM does not (seen 13 December 2026).
USER_AGENT = "qbuddy-execution-adapter/0.1"


def _reason(data):
    """IBM's words for a refusal: {"errors":[{"code","message"}]}; Cloudflare's {"title","detail","error_code"}; or whatever came."""
    text = data[:300].decode("utf-8", "replace") if isinstance(data, bytes) else str(data)[:300]
    try:
        said = json.loads(data)
        if said.get("errors"):
            first = said["errors"][0]
            return str(first.get("message") or text), first.get("code")
        if said.get("title"):
            return ": ".join(str(said[k]) for k in ("title", "detail") if said.get(k)), said.get("error_code")
        return str(said.get("message") or text), None
    except (ValueError, AttributeError, TypeError, IndexError, KeyError):
        return text, None


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    """A redirect would send the token on to wherever it points: it is not followed, and is said as IBM's answer."""

    def redirect_request(self, *args, **kwargs):
        return None


class IBM:
    def __init__(self, key, instance, api=None, iam=None):
        self.key = key
        self.instance = instance
        self.api = _checked(api or api_for(instance))
        self.iam = _checked(iam or IAM)
        self.context = ssl.create_default_context()
        self.context.minimum_version = ssl.TLSVersion.TLSv1_3
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirects(),
                                                  urllib.request.HTTPSHandler(context=self.context))
        self._token = None
        self._expires = 0.0
        self._lock = threading.Lock()

    # ------------------------------------------------------------ the token

    def token(self):
        with self._lock:
            if self._token and time.monotonic() < self._expires:
                return self._token
            body = urllib.parse.urlencode({"grant_type": "urn:ibm:params:oauth:grant-type:apikey",
                                           "apikey": self.key}).encode()
            status, data = self._send("POST", self.iam + "/identity/token", body, {
                "Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"}, WAIT)
            try:
                said = json.loads(data)
                token, lasts = said["access_token"], int(said.get("expires_in", 3600))
            except (ValueError, KeyError, TypeError):
                raise Unknown("IBM Cloud's IAM gave no token that could be read") from None
            self._token = token
            self._expires = time.monotonic() + max(60, lasts - 300)
            return token

    # ------------------------------------------------------------- requests

    def _send(self, method, url, body, headers, wait):
        request = urllib.request.Request(url, data=body, method=method, headers={"User-Agent": USER_AGENT, **headers})
        try:
            with self.opener.open(request, timeout=wait) as reply:
                return reply.status, reply.read()
        except urllib.error.HTTPError as error:
            try:
                data = error.read()
                place = error.headers.get("Location") if error.headers else None
            finally:
                error.close()
            if 300 <= error.code < 400:
                where = urllib.parse.urlsplit(place).hostname if place else None
                raise Unknown(f"IBM answered {error.code}, a redirect{f' to {where}' if where else ''}; QBuddy follows "
                              f"none, so that the token goes to IBM's own address alone", error.code) from None
            why, code = _reason(data)
            if 400 <= error.code < 500:
                raise Refused(f"IBM refused ({error.code}): {why}", error.code, code) from None
            raise Unknown(f"IBM answered {error.code}: {why}", error.code, code) from None
        except (urllib.error.URLError, OSError, ValueError) as error:
            reason = getattr(error, "reason", error)
            if isinstance(reason, ssl.SSLError):
                raise Unknown(f"IBM could not be reached over TLS 1.3 with the post-quantum key exchange "
                              f"{GROUP} alone and a certificate this machine trusts, so nothing was sent: {reason}"
                              ) from None
            raise Unknown(f"IBM could not be reached: {error}") from None

    def _ask(self, method, path, body=None, wait=WAIT, kind="application/json"):
        headers = {"Authorization": f"Bearer {self.token()}", "Service-CRN": self.instance,
                   "IBM-API-Version": API_VERSION, "Accept": "application/json"}
        if body is not None:
            headers["Content-Type"] = kind
        return self._send(method, self.api + path, body, headers, wait)[1]

    def _json(self, method, path, body=None, wait=WAIT):
        data = self._ask(method, path, body, wait)
        try:
            return json.loads(data)
        except ValueError:
            raise Unknown(f"IBM's answer to {path} could not be read") from None

    # -------------------------------------------------------- what is asked

    @staticmethod
    def job_body(program, device, tags, cost, calibration_set=None):
        """The body of a job, written around the program's own bytes. Members in byte order, as canonical JSON."""
        def j(value):
            return json.dumps(value, separators=(",", ":"), ensure_ascii=True).encode()

        parts = [b'"backend":' + j(device)]
        if calibration_set:
            parts.append(b'"calibration_id":' + j(calibration_set))
        parts += [b'"cost":' + j(int(cost)), b'"params":' + program, b'"program_id":"executor"',
                  b'"tags":' + j(list(tags))]
        return b"{" + b",".join(parts) + b"}"

    def submit(self, body):
        """Submits a job's body. Returns IBM's id for it."""
        said = self._json("POST", "/jobs", body, SUBMIT_WAIT)
        job = said.get("id") if isinstance(said, dict) else None
        if not isinstance(job, str) or not job:
            raise Unknown("IBM's answer to a submission named no job")
        return job

    def jobs_tagged(self, tags):
        query = urllib.parse.urlencode([("tags", tag) for tag in tags] + [("exclude_params", "true")])
        said = self._json("GET", f"/jobs?{query}")
        jobs = said.get("jobs") if isinstance(said, dict) else None
        if not isinstance(jobs, list):
            raise Unknown("IBM's list of jobs could not be read")
        return jobs

    def job(self, job):
        return self._json("GET", f"/jobs/{urllib.parse.quote(job, safe='')}?exclude_params=true")

    def results(self, job):
        return self._ask("GET", f"/jobs/{urllib.parse.quote(job, safe='')}/results", wait=120)

    def metrics(self, job):
        return self._json("GET", f"/jobs/{urllib.parse.quote(job, safe='')}/metrics")

    def usage(self):
        return self._json("GET", "/instances/usage")

    def devices(self):
        """The devices the instance offers, as IBM lists them: `GET /backends` answers `{"devices": [...]}`."""
        said = self._json("GET", "/backends")
        devices = said.get("devices") if isinstance(said, dict) else None
        if not isinstance(devices, list):
            raise Unknown("IBM's list of devices could not be read")
        return devices


    def properties(self, device, before=None, calibration=None):
        """The figures IBM reports for DEVICE, as the bytes it answered: as last calibrated, as they were BEFORE a
        time (ISO 8601), or of one CALIBRATION."""
        query = [(name, value) for name, value in (("updated_before", before), ("calibration_id", calibration))
                 if value]
        path = f"/backends/{urllib.parse.quote(device, safe='')}/properties"
        return self._ask("GET", path + (f"?{urllib.parse.urlencode(query)}" if query else ""), wait=120)


DEVICE = re.compile(r"^[a-z0-9_]{1,64}$")
MOST_DEVICES = 100


def device_summary(devices):
    """Each device IBM lists, other than its mock ones: its name, qubits, whether it is online, and its queue.

    qiskit-ibm-runtime 0.52.1's `least_busy` reads the same members: `name`,
    `status.name` ("online"), `class` ("mock" for a mock), `qubits` and
    `queue_length`."""
    kept = []
    for device in devices:
        if not isinstance(device, dict) or device.get("class") == "mock":
            continue
        name = device.get("name")
        if not isinstance(name, str) or not DEVICE.match(name):
            continue
        status = device.get("status")
        qubits, queue_length = device.get("qubits"), device.get("queue_length")
        kept.append({"name": name, "qubits": qubits if isinstance(qubits, int) else None,
                     "online": isinstance(status, dict) and status.get("name") == "online",
                     "queue_length": queue_length if isinstance(queue_length, int) else None})
    return sorted(kept, key=lambda d: d["name"])[:MOST_DEVICES]


def least_busy(devices):
    """The name of the online device with the fewest jobs waiting, as qiskit-ibm-runtime's `least_busy` chooses it;
    None if no online device says its queue. A queue is jobs, not time: IBM gives no wait."""
    online = [d for d in devices or () if d.get("online") and isinstance(d.get("queue_length"), int)]
    return min(online, key=lambda d: (d["queue_length"], d["name"]))["name"] if online else None


CALIBRATION = re.compile(r"^[\x21-\x7e]{1,128}$")


def calibration_of(job):
    """The calibration IBM says a job ran on, if it says one that reads as one; else None."""
    said = job.get("calibration_id") if isinstance(job, dict) else None
    return said if isinstance(said, str) and CALIBRATION.match(said) else None


def status_of(job):
    """A job's status, upper case, from IBM's description of it."""
    state = job.get("state") if isinstance(job, dict) else None
    status = (state or {}).get("status") if isinstance(state, dict) else None
    status = status or (job.get("status") if isinstance(job, dict) else None)
    return str(status).upper() if status else "UNKNOWN"


def reason_of(job):
    state = job.get("state") if isinstance(job, dict) else None
    if not isinstance(state, dict):
        return None
    reason = state.get("reason")
    code = state.get("reasonCode") or state.get("reason_code")
    if reason and code:
        return f"error code {code}: {reason}"
    return reason


def usage_seconds(metrics):
    """(seconds of QPU time a job used, whether IBM says the figure is final), from its metrics."""
    usage = metrics.get("usage") if isinstance(metrics, dict) else None
    if not isinstance(usage, dict):
        return None, False
    for name in ("qpu_charge_time_seconds", "quantum_seconds", "seconds"):
        value = usage.get(name)
        if isinstance(value, (int, float)):
            return float(value), usage.get("status", "final") != "pending"
    return None, False


def allowance(usage):
    """(seconds used, seconds allowed) in the plan's period, from the instance's usage. Resource Units are read as minutes."""
    if not isinstance(usage, dict):
        return None, None
    limit = usage.get("usage_limit_seconds", usage.get("usage_allocation_seconds"))
    used = usage.get("usage_consumed_seconds")
    if isinstance(limit, (int, float)) and isinstance(used, (int, float)):
        return float(used), float(limit)
    limit = usage.get("usage_limit_ru", usage.get("usage_allocation_ru"))
    used = usage.get("usage_consumed_ru")
    if isinstance(limit, (int, float)) and isinstance(used, (int, float)):
        return float(used) * 60, float(limit) * 60
    return None, None
