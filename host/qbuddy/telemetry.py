"""Anonymous telemetry, to make QBuddy better: counts, timings, versions and kinds, and nothing else.

What it never holds: code, a file's or a folder's name, a card's text, a finding's words, the goal, a device's or an
account's name, an IBM job's id, a key, or anything the developer typed. Each event is made from an allow-list:
a field not named in SCHEMA is left out, and so is a value not of its field's kind. Strings are only QBuddy's own
words for things (`written`, `idle_without_decoupling`), never free text. Times are to the day.

It is off:
- when the developer says so: `qbuddy telemetry off`, which also deletes what was kept and the installation's id;
- when DO_NOT_TRACK is set to anything but 0 or nothing (https://consoledonottrack.com);
- when QBUDDY_TELEMETRY is off, as an editor sets it when its own telemetry, or QBuddy's setting in it, is off.

Events are kept in a spool in QBuddy's state, to be read with `qbuddy telemetry show`: exactly what will be sent.
About once an hour, a watch sends them to QBuddy's telemetry server, a Cloudflare Worker (server/telemetry) that checks
each against the same allow-list, ALLOWED, and refuses anything else; what it took is deleted here (decision 0020).
The owner deployed it on 14 December 2026, at ADDRESS. QBUDDY_TELEMETRY_ADDRESS names another server, to try one, or
`none`, to send nowhere: QBuddy's own tests set it, so that their events never reach QBuddy's server. It is on by
default, as the owner decided on 14 December 2026, and says so once, with how to turn it off, the first time it makes
an installation's id.
"""

import datetime
import fcntl
import json
import os
import platform
import re
import secrets
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import __version__
from . import state

ADDRESS = "https://qbuddy-telemetry.vault-collector.workers.dev/v1/events"   # QBuddy's telemetry server (server/telemetry)
ADDRESS_VARIABLE = "QBUDDY_TELEMETRY_ADDRESS"   # another server to send to, to try one; or none, as the tests set it
NOWHERE = ("none", "off")                       # what QBUDDY_TELEMETRY_ADDRESS is set to, to send nowhere
SCHEMA_VERSION = 1
SETTINGS = "telemetry.json"
SPOOL = "telemetry.jsonl"
SENDING = "telemetry.sending.jsonl"  # what is being sent, or what a send could not finish: sent first next time
SENT = "telemetry.sent.json"         # when it was last sent, and how many events have been, here
LOCK = "telemetry.lock"              # held to add to the spool, and to take it for sending
SEND_LOCK = "telemetry.send.lock"    # held while sending: one qbuddy sends at a time
MOST_SPOOL_BYTES = 1_000_000
SEND_FIRST_S = 60                    # a watch's first send, after it starts, if none was tried in the last hour
SEND_EVERY_S = 3600                  # at most once an hour, by any qbuddy on the machine
SEND_WAIT_S = 20
MOST_EVENTS_PER_UPLOAD = 1000        # as the server takes them
MOST_UPLOAD_BYTES = 256_000
USER_AGENT = "qbuddy-telemetry/1"
REFUSED = (400, 413, 422)            # the server will never take these events: they are deleted, not sent again
NOTICE = ("qbuddy: anonymous telemetry is on: counts, timings, versions and kinds, kept on this machine and not sent "
          "anywhere yet (qbuddy telemetry show); never code, names, card text, IBM ids or keys. To turn it off: "
          "qbuddy telemetry off\n")
NOTICE_SENT = ("qbuddy: anonymous telemetry is on: counts, timings, versions and kinds, sent about once an hour to "
               "QBuddy's telemetry server (qbuddy telemetry show prints what is waiting to be sent; TELEMETRY.md says "
               "what each event holds); never code, names, card text, IBM ids or keys. To turn it off: "
               "qbuddy telemetry off\n")

WORD = re.compile(r"^[a-z][a-z0-9_]{0,39}$")         # QBuddy's own words: standings, kinds, analysers
IBM_STATUS = re.compile(r"^[A-Z][A-Z_]{0,19}$")      # IBM's job statuses: COMPLETED, CANCELLED
VERSION = re.compile(r"^[0-9]{1,4}(\.[0-9]{1,4}){1,3}([.+-]?[a-z0-9]{1,12}){0,3}$")   # 0.1.0.dev0, 3.14
DAY = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
INSTALL = re.compile(r"^[0-9a-f]{32}$")
RUN = re.compile(r"^[0-9a-f]{16}$")
EDITORS = ("vscode", "jupyterlab", "terminal")
METHODS = ("exact", "digital")
TYPES = ("up to 2 qubits", "3 to 10 qubits", "11 to 20 qubits")


def _number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _count(value):
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _ms(value):
    value = _number(value)
    return None if value is None else int(round(value))


def _seconds(value):
    value = _number(value)
    return None if value is None else round(value, 1)


def _usd(value):
    value = _number(value)
    return None if value is None else round(value, 3)


def _flag(value):
    return value if isinstance(value, bool) else None


def _word(value):
    return value if isinstance(value, str) and WORD.match(value) else None


def _status(value):
    return value if isinstance(value, str) and IBM_STATUS.match(value) else None


def _version(value):
    return value if isinstance(value, str) and VERSION.match(value) else None


def _present(value):
    return value is not None


def _one_of(*allowed):
    def kind(value):
        return value if value in allowed else None
    kind.allowed = allowed
    return kind


def _findings(value):
    """A reading's findings, as how many and the kinds of those that matter: never their words or numbers."""
    if not isinstance(value, list):
        return None
    findings = [f for f in value if isinstance(f, dict)]
    return {"found": len(findings), "matter": sum(1 for f in findings if f.get("matters") is True),
            "kinds": sorted({k for k in (_word(f.get("kind")) for f in findings if f.get("matters") is True) if k})}


def _evidence(value):
    """A proposal's evidence, as whether equivalence was proven: never its words."""
    if not isinstance(value, list):
        return None
    same = next((e for e in value if isinstance(e, dict) and e.get("analyser") == "equivalence"), None)
    return None if same is None else {"equivalent": _flag(same.get("equivalent")), "strength": _word(same.get("strength"))}


def _compared(value):
    """Each item predicted beside measured, as its kinds and whether the prediction was right: never the numbers."""
    if not isinstance(value, list):
        return None
    kept = []
    for item in value:
        if not isinstance(item, dict):
            continue
        technique = item.get("technique")
        kept.append({"method": _one_of(*METHODS)(item.get("method")),
                     "type": _one_of(*TYPES)(item.get("type")),
                     "technique": _word(technique.rsplit("/", 1)[-1]) if isinstance(technique, str) else None,
                     "right": _flag(item.get("right"))})
    return kept


# For each of the watch's events that is kept: what it is kept as, and its fields with the kind of each.
SCHEMA = {
    "watching": ("watch_started", {"since_start_ms": _ms, "files": _count}),
    "analysed": ("analysed", {"since_noticed_ms": _ms}),
    "reading": ("reading", {"analyser": _word, "version": _count, "took_ms": _ms, "failed": _present,
                            "cached": _flag, "findings": _findings}),
    "card": ("card", {"standing": _word, "kind": _word, "analyser": _word, "took_s": _seconds, "cost_usd": _usd,
                      "cost_from": _one_of("harness", "list_price", "reserve"), "again": _flag}),
    "card_limit": ("card_limit", {"in_flight": _count}),
    "proposal": ("proposal", {"standing": _word, "evidence": _evidence, "again": _flag}),
    "answer": ("answer", {"answer": _one_of("yes", "no", "dismiss", "undo"), "taken": _flag}),
    "job": ("job", {"standing": _word, "status": _status, "usage_s": _seconds, "usage_final": _flag,
                    "estimate_s": _seconds, "ceiling_s": _seconds, "took_s": _seconds, "settling": _flag,
                    "predicted_filed": _one_of("at_offer", "after_results"), "compared": _compared}),
    "failed": ("watch_failed", {}),
    "stopped": ("watch_stopped", {}),
}
# What each watch keeps first, of itself: QBuddy's and Python's versions, the system, and the editor it was started by.
STARTED = {"qbuddy": _version, "python": _version, "os": _word, "machine": _word, "editor": _one_of(*EDITORS)}
KINDS = {_number: "number", _count: "count", _ms: "ms", _seconds: "seconds", _usd: "usd", _flag: "flag", _word: "word",
         _status: "status", _version: "version", _present: "flag", _findings: "findings", _evidence: "evidence",
         _compared: "compared"}


def allowed():
    """The allow-list, as data: each event kept, its fields, and the kind of each, with the words' shapes. The
    telemetry server checks each event it is sent against it (server/telemetry/worker.js holds a copy, checked)."""
    def kind(check):
        return {"one_of": list(check.allowed)} if hasattr(check, "allowed") else KINDS[check]
    events = {name: {field: kind(check) for field, check in fields.items()} for name, fields in SCHEMA.values()}
    events["started"] = {field: kind(check) for field, check in STARTED.items()}
    return {"v": SCHEMA_VERSION,
            "envelope": {"v": "schema_version", "install": "install", "run": "run", "day": "day"},
            "events": events,
            "patterns": {"word": WORD.pattern, "status": IBM_STATUS.pattern, "version": VERSION.pattern,
                         "day": DAY.pattern, "install": INSTALL.pattern, "run": RUN.pattern},
            "lists": {"methods": list(METHODS), "types": list(TYPES)}}


def kept(event):
    """What would be kept of one of the watch's events: its allowed fields, of their kinds; None if it is not kept."""
    if not isinstance(event, dict) or event.get("event") not in SCHEMA:
        return None
    name, fields = SCHEMA[event["event"]]
    out = {"event": name}
    for field, kind in fields.items():
        if field in event:
            value = kind(event[field])
            if value is not None:
                out[field] = value
    return out


def why_off(settings=None):
    """Why telemetry is off, in a few words; None if it is on."""
    dnt = os.environ.get("DO_NOT_TRACK", "").strip()
    if dnt not in ("", "0"):
        return "DO_NOT_TRACK is set"
    if os.environ.get("QBUDDY_TELEMETRY", "").strip().lower() in ("off", "0", "false", "no"):
        return "QBUDDY_TELEMETRY is off, as an editor sets it when its own telemetry is off"
    if settings is None:
        settings = read_settings()
    if settings.get("on") is False:
        return "the developer turned it off (qbuddy telemetry off)"
    return None


def address():
    """Where telemetry is sent: QBUDDY_TELEMETRY_ADDRESS, if set, or ADDRESS; None if nowhere, as when
    QBUDDY_TELEMETRY_ADDRESS is none. Only https, or http to this machine, as a stand-in for the server in tests."""
    said = os.environ.get(ADDRESS_VARIABLE, "").strip() or ADDRESS
    if not said or said.lower() in NOWHERE:
        return None
    parsed = urllib.parse.urlparse(said)
    if parsed.scheme == "https" and parsed.hostname:
        return said
    if parsed.scheme == "http" and parsed.hostname in ("127.0.0.1", "localhost", "::1"):
        return said
    return None


def _paths(folder=None):
    folder = folder or state.folder()
    return os.path.join(folder, SETTINGS), os.path.join(folder, SPOOL)


class _Held:
    """An exclusive lock on a file in QBuddy's state, across processes; with wait=False, None if another holds it."""

    def __init__(self, folder, name, wait=True):
        self.descriptor = os.open(os.path.join(folder, name), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(self.descriptor, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except OSError:
            os.close(self.descriptor)
            raise

    def __enter__(self):
        return self

    def __exit__(self, *exception):
        os.close(self.descriptor)   # which lets the lock go


def _hold(folder, name, wait=True):
    try:
        return _Held(folder, name, wait)
    except BlockingIOError:
        return None


def read_settings(folder=None):
    try:
        with open(_paths(folder)[0]) as file:
            said = json.load(file)
    except (OSError, ValueError):
        return {}
    return said if isinstance(said, dict) else {}


def turn(on, folder=None):
    """Turns telemetry on or off. Off deletes what is kept, what was being sent and the installation's id; on makes a
    new id."""
    folder = folder or state.folder()
    settings_path, spool_path = _paths(folder)
    if on:
        # `told`: which notice the developer has had, or is about to: that it is sent, or only kept, with no server.
        told = "sent" if address() else "kept"
        state.write_private(settings_path, json.dumps({"on": True, "install": secrets.token_hex(16),
                                                       "told": told}).encode())
    else:
        state.write_private(settings_path, json.dumps({"on": False}).encode())
        for path in (spool_path, os.path.join(folder, SENDING), os.path.join(folder, SENT)):
            try:
                os.unlink(path)
            except FileNotFoundError:
                pass


def _count_lines(path):
    try:
        with open(path) as file:
            return sum(1 for _ in file)
    except OSError:
        return 0


def _sent(folder):
    try:
        with open(os.path.join(folder, SENT)) as file:
            said = json.load(file)
    except (OSError, ValueError):
        return {}
    return said if isinstance(said, dict) else {}


def status(folder=None):
    folder = folder or state.folder()
    settings = read_settings(folder)
    spool_path = _paths(folder)[1]
    sent = _sent(folder)
    return {"on": why_off(settings) is None, "why_off": why_off(settings), "install": settings.get("install"),
            "kept": _count_lines(spool_path) + _count_lines(os.path.join(folder, SENDING)), "spool": spool_path,
            "sent": sent.get("sent", 0), "refused": sent.get("refused", 0), "last_sent": sent.get("last_sent"),
            "last_said": sent.get("last_said"), "address": address()}


def show(folder=None):
    """What is waiting to be sent, one JSON line each: what a send left first, then the spool."""
    folder = folder or state.folder()
    said = []
    for path in (os.path.join(folder, SENDING), _paths(folder)[1]):
        try:
            with open(path) as file:
                said.append(file.read())
        except OSError:
            pass
    return "".join(said)


def _now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def due_in(folder=None, now=None):
    """Seconds until a send is due: an hour after the last one tried here, by any qbuddy; 0 if it is due."""
    folder = folder or state.folder()
    last = _sent(folder).get("last_try")
    if not last:
        return 0
    try:
        tried = datetime.datetime.strptime(last, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
    except ValueError:
        return 0
    now = now or datetime.datetime.now(datetime.timezone.utc)
    return max(0.0, SEND_EVERY_S - (now - tried).total_seconds())


def _post(to, events):
    """Sends one upload. 'taken', 'refused' (it never will be), or why it could not be sent now, in a few words."""
    body = json.dumps({"v": SCHEMA_VERSION, "events": events}, separators=(",", ":")).encode()
    request = urllib.request.Request(to, data=body, method="POST",
                                     headers={"Content-Type": "application/json", "User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=SEND_WAIT_S) as reply:
            return "taken" if 200 <= reply.status < 300 else f"the server answered {reply.status}"
    except urllib.error.HTTPError as error:
        error.close()
        return "refused" if error.code in REFUSED else f"the server answered {error.code}"
    except (urllib.error.URLError, OSError, ValueError):
        return "the server could not be reached"


def _uploads(events):
    """The events in uploads the server takes: at most so many, and so many bytes, each of one installation."""
    upload, size = [], 0
    for event, length in events:
        if upload and (len(upload) >= MOST_EVENTS_PER_UPLOAD or size + length > MOST_UPLOAD_BYTES
                       or event.get("install") != upload[0].get("install")):
            yield upload
            upload, size = [], 0
        upload.append(event)
        size += length
    if upload:
        yield upload


def _send_file(folder, to, path, said):
    """Sends a file of events, upload by upload, keeping in it what is not yet taken. True if it is all gone."""
    try:
        with open(path) as file:
            lines = file.readlines()
    except FileNotFoundError:
        return True
    events = []
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict):
            events.append((event, len(line)))
    left = len(events)
    for upload in _uploads(events):
        outcome = _post(to, upload)
        if outcome not in ("taken", "refused"):
            said["why"] = outcome
            return False
        said["sent" if outcome == "taken" else "refused"] += len(upload)
        left -= len(upload)
        rest = "".join(json.dumps(event, separators=(",", ":")) + "\n" for event, _ in events[len(events) - left:])
        if rest:
            state.write_private(path, rest.encode())
        else:
            os.unlink(path)
    if left == 0 and os.path.exists(path):
        os.unlink(path)
    return True


def send(folder=None):
    """Sends what is kept to the telemetry server, and deletes what it took, or refused. What a send could not finish
    stays, and goes first next time. Returns {"sent", "refused", "why"}: how many events, and why not, if not."""
    folder = folder or state.folder()
    said = {"sent": 0, "refused": 0, "why": None}
    off = why_off(read_settings(folder))
    if off is not None:
        said["why"] = f"telemetry is off: {off}"
        return said
    to = address()
    if to is None:
        said["why"] = "there is no telemetry server to send to"
        return said
    held = _hold(folder, SEND_LOCK, wait=False)
    if held is None:
        said["why"] = "another qbuddy is sending"
        return said
    with held:
        note = _sent(folder)
        note["last_try"] = _now()
        state.write_private(os.path.join(folder, SENT), json.dumps(note).encode())
        sending = os.path.join(folder, SENDING)
        if _send_file(folder, to, sending, said):
            # The spool is taken whole for sending, under the lock a watch holds to add to it: an event added from
            # here on goes to a new spool, and none is lost.
            with _hold(folder, LOCK):
                spool = _paths(folder)[1]
                if os.path.exists(spool):
                    os.replace(spool, sending)
            _send_file(folder, to, sending, said)
        note = _sent(folder)
        note["sent"] = note.get("sent", 0) + said["sent"]
        note["refused"] = note.get("refused", 0) + said["refused"]
        if said["sent"]:
            note["last_sent"] = _now()
        note["last_said"] = said["why"] or "sent"
        state.write_private(os.path.join(folder, SENT), json.dumps(note).encode())
    return said


class Telemetry:
    """Keeps the watch's events, as SCHEMA allows, in the spool. It never raises: telemetry must not stop a watch."""

    def __init__(self, folder=None, editor=None):
        self.lock = threading.Lock()
        self.on = False
        try:
            self.folder = folder or state.folder()
            settings = read_settings(self.folder)
            if why_off(settings) is not None:
                return
            if not settings.get("install"):
                turn(True, self.folder)
                settings = read_settings(self.folder)
                # On by default: said once, when the installation's id is made.
                sys.stderr.write(NOTICE_SENT if address() else NOTICE)
                sys.stderr.flush()
            elif address() and settings.get("told") != "sent":
                # Told, when there was no server, that nothing was sent: told once more, before anything is.
                settings["told"] = "sent"
                state.write_private(_paths(self.folder)[0], json.dumps(settings).encode())
                sys.stderr.write(NOTICE_SENT)
                sys.stderr.flush()
            self.install = settings["install"]
            self.run = secrets.token_hex(8)
            self.on = True
        except Exception:  # telemetry is never why a watch fails
            self.on = False
            return
        editor = editor if editor in EDITORS else "terminal"
        started = {"qbuddy": __version__, "python": "%d.%d" % sys.version_info[:2], "os": platform.system().lower(),
                   "machine": platform.machine().lower(), "editor": editor}
        try:
            self._keep({"event": "started"} | {field: STARTED[field](value) for field, value in started.items()
                                               if STARTED[field](value) is not None})
        except Exception:  # as above
            pass
        self.stopping = threading.Event()
        if address() is not None:
            threading.Thread(target=self._send_now_and_then, name="telemetry", daemon=True).start()

    def _send_now_and_then(self):
        """Sends what is kept a minute after the watch starts, if no qbuddy here has tried in the last hour, and then
        once an hour. Never raises, and never holds the watch up: it is a thread of its own."""
        wait = SEND_FIRST_S
        while not self.stopping.wait(wait):
            try:
                wait = due_in(self.folder)
                if wait <= 0:
                    send(self.folder)
                    wait = SEND_EVERY_S
            except Exception:  # as above
                wait = SEND_EVERY_S

    def close(self):
        if self.on:
            self.stopping.set()

    def observe(self, event):
        if not self.on:
            return
        try:
            out = kept(event)
            if out is not None:
                self._keep(out)
        except Exception:  # as above
            pass

    def _keep(self, out):
        record = {"v": SCHEMA_VERSION, "install": self.install, "run": self.run,
                  "day": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")} | out
        line = json.dumps(record, separators=(",", ":")) + "\n"
        spool_path = _paths(self.folder)[1]
        with self.lock, _hold(self.folder, LOCK):
            try:
                if os.path.getsize(spool_path) > MOST_SPOOL_BYTES:
                    with open(spool_path) as file:
                        lines = file.readlines()
                    state.write_private(spool_path, "".join(lines[len(lines) // 2:]).encode())
            except OSError:
                pass
            descriptor = os.open(spool_path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            with os.fdopen(descriptor, "a") as file:
                file.write(line)
