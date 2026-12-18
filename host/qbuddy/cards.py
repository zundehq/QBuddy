"""Cards: one zunde session for each, which writes the card through zunde's gateway with the tool `write_card`.

When a finding matters, QBuddy asks for a card. The card's session is sealed
by zunde's session runner from zunde's Claude session image, runs zunde's
Claude adapter on one task, and has one tool: `write_card`, declared by a
zunde contract (zunde/write_card.json) whose outside system is the card
service here, on 127.0.0.1. The gateway checks the call against the
contract and the policy below, records it, and sends it to the card service,
which writes the card into QBuddy's record once.

The task holds the developer's goal, the finding, the analysers' other
readings of the same program, and the lines of code around where the program
was made, with values that look like secrets withheld. **That text goes to
the model's provider.** Nothing else of the project does.

A card may carry an edit: a file, the text to replace and the text to put
there. QBuddy checks it (proposals.py), and the developer says yes or no.
On a yes, the edit is written into the project through zunde's gateway: a
second session, with no model, whose command makes one call of the tool
`apply_edit` (zunde/apply_edit.json); the policy says that call needs the
operator's approval, and QBuddy, acting on the developer's yes, approves it
at the operator door only if its arguments are exactly the card's
(operator.py). The edit service here writes the file only if it still has
the digest it had when the card was written.
"""

import datetime
import hashlib
import hmac
import http.server
import io
import json
import os
import queue
import re
import secrets
import threading
import time
import tokenize
import urllib.parse

from . import REPOSITORY, accuracy, bridge, edits, operator, project, state, zunde
from .record import RecordError

# What one card's session may do, at most. One place for these numbers.
POLICY_NAME = "card"
TOOL_CALLS_IN_ALL = 4
MODEL_CALLS = 6
MOST_TOKENS_A_REPLY = 4000
TOKENS_OUT_IN_ALL = 16000
MOST_TOKENS_IN_A_CALL = 200000
TOKENS_IN_IN_ALL = 600000
MAX_TURNS = 4
MAX_BUDGET_USD = "1.00"
SESSION_SECONDS = 300
# The developer's daily limit on what cards cost, kept in SETTINGS in QBuddy's state. A card is asked for only
# while the day's cards, with RESERVE_USD for each card still being written, cost less than the limit; its
# harness may spend at most what is left. The day begins at local midnight.
SETTINGS = "cards.json"
RESERVE_USD = 0.10
LEAST_BUDGET_USD = 0.01
# The model providers QBuddy knows by their address. Another is named by its address: zunde's model door sends a
# card's model calls to whichever provider the model provider file names, if it speaks Anthropic's Messages API.
PROVIDER_NAMES = {"api.anthropic.com": "Anthropic"}
# Who writes the cards, as the developer chose with `qbuddy model`, kept in MODEL_SETTINGS (decision 0023):
# Anthropic's API, reached by zunde's door itself; or, through QBuddy's model bridge, OpenAI's, or a server that
# speaks OpenAI's Chat Completions API, such as one serving an open-weights model.
MODEL_SETTINGS = "model.json"
PROVIDERS = ("anthropic", "openai", "compatible")
OPENAI_URL = "https://api.openai.com/v1"
# The name of each provider's key in zunde's vault: a key is sent to its own provider alone.
CREDENTIALS = {"anthropic": "model_key", "openai": "openai_key", "compatible": "compatible_key"}
# Who is paid for cards written by a model served on this machine.
ON_THIS_MACHINE = "no one: the model runs on this machine"
# How every one of Anthropic's API keys begins. A key is checked against it before it is sent anywhere, so that one
# provider's key is never sent to another to be asked about.
ANTHROPIC_KEY = "sk-ant-"
# List prices, US dollars a million tokens in and out, for a card whose harness gave no cost.
LIST_PRICES = {"claude-opus-5-5": (4.0, 20.0)}
# What QBuddy suggests for OpenAI when the developer names no model: the one that wrote QBuddy's first card through
# the bridge (15 December 2026), at the prices noted for it then, US dollars a million tokens in and out. A provider's
# prices change, and QBuddy does not read them: `qbuddy model` shows these, to be checked against OpenAI's own page,
# and --price sets others. They are what each card is said to have cost, and what the daily limit counts.
OPENAI_SUGGESTED = ("gpt-6.2-sol", (2.0, 10.0))
# What one edit's session may do: one call of apply_edit, made again while it
# waits for the approval, and nothing else.
EDIT_POLICY_NAME = "edit"
EDIT_CALLS_IN_ALL = 8
EDIT_SESSION_SECONDS = 240  # longer than the gateway waits for an outside system, with hardware on (jobs.py)
# Lines of code around where a program was made, each way.
LINES_AROUND = 20
DEFAULT_MODEL = "claude-opus-5-5"

CONTRACT = REPOSITORY / "zunde" / "write_card.json"
EDIT_CONTRACT = REPOSITORY / "zunde" / "apply_edit.json"
MODEL_PROVIDER = REPOSITORY / "zunde" / "model-provider.json"
INSTRUCTIONS = REPOSITORY / "companion" / "instructions.md"
FIELDS = ("short", "saw", "change", "effect", "evidence", "cost", "risk")
EDIT_FIELDS = ("file", "old", "new")
ATTEMPT = re.compile(r"^[0-9a-f]{64}-[0-9]{1,9}$")


def policy(model):
    return json.dumps({"policy_version": 1, "policies": policies(model)}, indent=2)


def policies(model):
    return {POLICY_NAME: {
        "calls_in_all": TOOL_CALLS_IN_ALL,
        "model": {"models": [model], "calls": MODEL_CALLS, "most_tokens_a_reply": MOST_TOKENS_A_REPLY,
                  "tokens_out_in_all": TOKENS_OUT_IN_ALL, "most_tokens_in_a_call": MOST_TOKENS_IN_A_CALL,
                  "tokens_in_in_all": TOKENS_IN_IN_ALL},
        "tools": {"write_card": {"rule": "allowed", "session_caps": {"calls": 1},
                                 "after_untrusted_content": "deny"}}},
        EDIT_POLICY_NAME: {
            "calls_in_all": EDIT_CALLS_IN_ALL,
            "tools": {"apply_edit": {"rule": "needs_approval", "session_caps": {"calls": 1}}}}}


def model_provider_text():
    """The model provider's file, in zunde's format. QBUDDY_MODEL_PROVIDER may name another: one that stands in for the real one."""
    chosen = os.environ.get("QBUDDY_MODEL_PROVIDER")
    return open(chosen).read() if chosen else MODEL_PROVIDER.read_text()


def model_choice(folder=None):
    """Who writes the cards: {"provider", "model"}, and through the bridge "url" (for "compatible"), "price" (US
    dollars a million tokens in and out, or None) and "roots". Anthropic's DEFAULT_MODEL unless the developer chose."""
    try:
        with open(os.path.join(folder or state.folder(), MODEL_SETTINGS)) as file:
            said = json.load(file)
    except (OSError, ValueError):
        said = None
    if not isinstance(said, dict) or said.get("provider") not in PROVIDERS or choice_problem(said):
        return {"provider": "anthropic", "model": DEFAULT_MODEL}
    return said


def chose(folder=None):
    """Whether the developer ever chose who writes the cards: until then QBuddy may ask."""
    try:
        with open(os.path.join(folder or state.folder(), MODEL_SETTINGS)) as file:
            said = json.load(file)
    except (OSError, ValueError):
        return False
    return isinstance(said, dict) and said.get("provider") in PROVIDERS and not choice_problem(said)


def door_name(model):
    """The name zunde's model door knows MODEL by. zunde's policy takes a model's name of 1 to 100 letters, digits,
    `-`, `.` and `_` alone (its core's is_a_models_name, at f8225ea); a provider's may have more, as Ollama's
    `qwen3:4b-instruct` and vLLM's `org/model` do. Any other character stands as `-`, and the bridge sends the
    provider's own name on."""
    return re.sub(r"[^A-Za-z0-9._-]", "-", model)[:100]


def choice_problem(choice):
    """Why CHOICE cannot be who writes the cards; None if it can."""
    if choice.get("provider") not in PROVIDERS:
        return f"the provider is one of {', '.join(PROVIDERS)}"
    if not re.match(r"^[A-Za-z0-9._:/-]{1,100}$", str(choice.get("model") or "")):
        return "the model is named by its provider's name for it, such as gpt-5.2 or llama3.3:70b"
    if choice["provider"] == "compatible":
        problem = bridge.upstream_problem(str(choice.get("url") or ""))
        if problem:
            return problem
    price = choice.get("price")
    if price is not None and not (isinstance(price, list) and len(price) == 2 and
                                  all(isinstance(p, (int, float)) and not isinstance(p, bool) and 0 <= p <= 1000
                                      for p in price)):
        return "the price is two numbers, US dollars a million tokens in and out, each from 0 to 1000"
    if choice["provider"] != "anthropic" and price is None and payee(choice) != ON_THIS_MACHINE:
        return ("QBuddy does not know this provider's prices: give them with --price IN OUT, in US dollars a "
                "million tokens, from the provider's own page, so that each card can say what it cost")
    roots = choice.get("roots")
    if roots is not None and not (isinstance(roots, str) and os.path.isabs(roots) and os.path.isfile(roots)):
        return "--roots is the whole path of a file of trusted roots, in PEM"
    return None


def set_model_choice(folder, choice):
    state.write_private(os.path.join(folder, MODEL_SETTINGS), json.dumps(choice).encode())


def upstream(choice):
    """Where the bridge sends the calls of CHOICE. QBUDDY_OPENAI_URL may name another place for OpenAI's: one that
    stands in for it, in tests, as QBUDDY_MODEL_PROVIDER does for Anthropic's."""
    if choice["provider"] == "openai":
        return os.environ.get("QBUDDY_OPENAI_URL") or OPENAI_URL
    return choice["url"]


def payee(choice):
    """Who is paid for cards written as CHOICE says."""
    if choice["provider"] == "anthropic":
        return provider_name()
    if choice["provider"] == "openai":
        return "OpenAI"
    url = str(choice.get("url") or "")
    return ON_THIS_MACHINE if bridge.on_this_machine(url) else urllib.parse.urlsplit(url).hostname


def prices_of(choice):
    """(in, out) in US dollars a million tokens, or None if not known."""
    if choice["provider"] == "anthropic":
        return LIST_PRICES.get(choice.get("model"))
    if choice.get("price") is not None:
        return tuple(choice["price"])
    return (0.0, 0.0) if payee(choice) == ON_THIS_MACHINE else None


def provider_name(text=None):
    """Who bills the developer's model key for cards: the provider the model provider file names, by name if QBuddy
    knows it, or by its address. One on this machine stands in for a provider, in tests."""
    try:
        at = json.loads(model_provider_text() if text is None else text).get("at")
    except (OSError, ValueError, AttributeError):
        return "your model provider"
    host = at.get("host") if isinstance(at, dict) else None
    if isinstance(host, str) and re.fullmatch(r"[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?", host):
        return PROVIDER_NAMES.get(host, host)
    return "the model provider on this machine" if isinstance(at, dict) and "loopback_port" in at else \
        "your model provider"


def who_is_paid(provider):
    """Said wherever what cards cost is: who is paid for them, and that QBuddy is not."""
    if provider == ON_THIS_MACHINE:
        return "Cards are written by a model served on this machine: no one is paid for them, and QBuddy itself " \
            "charges nothing"
    return f"Cards are billed by {provider} to your own model key, for the model that writes them; QBuddy itself " \
        "charges nothing"


def daily_limit(folder):
    """The developer's daily limit on cards, in US dollars; None if there is none."""
    try:
        with open(os.path.join(folder, SETTINGS)) as file:
            said = json.load(file)
    except (OSError, ValueError):
        return None
    value = said.get("daily_usd") if isinstance(said, dict) else None
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0 else None


def set_daily_limit(folder, usd):
    """Sets the daily limit; 0 turns cards asked for by themselves off."""
    state.write_private(os.path.join(folder, SETTINGS), json.dumps({"daily_usd": usd}).encode())


def day_began(now=None):
    """Local midnight, as a time in seconds, of the day NOW is in."""
    moment = datetime.datetime.fromtimestamp(time.time() if now is None else now)
    return moment.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


def headline(finding):
    """QBuddy's own line for a finding, with the analyser's numbers: never the model's words."""
    f, kind = finding or {}, (finding or {}).get("kind")
    try:
        if kind == "shorter":
            return f"Level 3 compiles this to {f['two_qubit_gates_shorter']} two-qubit gates, not {f['two_qubit_gates']}"
        if kind == "idle_without_decoupling":
            qubits = len(f["qubits"]) if isinstance(f["qubits"], list) else f["qubits"]
            return f"{f['gaps']} idle gaps on {qubits} qubits, {f['idle_ns']:g} ns in all, not decoupled"
        if kind == "outside_light_cone":
            return f"{f['gates_outside']} of {f['gates']} gates cannot change what is measured"
        if kind == "not_compiled_for_device":
            return f"Not compiled for the device: {f['instructions']} instructions it does not run"
        if kind == "another_device":
            return f"Compiled for {f['device']}; the goal names {f['goal_device']}"
        if kind == "wider_than_device":
            return f"{f['qubits']} qubits; the device has {f['device_qubits']}"
        if kind == "nothing_measured":
            return "A Sampler that measures nothing"
        # The mitigation analyser's (decision 0024)
        if kind == "accuracy":
            return f"The noise can move a value by up to {f['bound']:.3g}; the goal accepts {f['accuracy']:g}"
        if kind == "more_than_needed":
            return f"{f['title']} paid for where TREX alone keeps within {f['accuracy']:g}"
        if kind == "precision":
            return f"Precision {f['precision']:g} asked; the goal accepts an error of {f['accuracy']:g}"
        if kind in ("budget", "budget_of_the_stack"):
            what = "This program" if kind == "budget" else "IBM's choice of mitigation"
            return f"{what}: about {f['qpu_s']:.1f} s of QPU time, past the goal's {f['budget_s']:.0f} s"
        if kind == "optimiser":
            return f"{f['title']} on every evaluation of {f['optimiser']}'s loop"
        if kind == "calibration":
            return f"IBM recommends the calibration {f['calibration']} for this mitigation"
        # The checks analyser's (decision 0024, section 5)
        if kind == "error_checks":
            checks = f"{f['checks']} error check{'s keep' if f['checks'] != 1 else ' keeps'} {f['keep']:.0%} of shots"
            if f.get("primitive") == "estimator":
                return (f"{checks}; the noise moves the value by {f['shift']:.3g}, not "
                        f"{f['shift_without']:.3g}")
            return f"{checks}, with {f['error']:.1%} error among them, not {f['error_without']:.1%}"
        if str(kind).startswith("avoided_"):
            return f"{f['title']} is on where IBM's table avoids it"
        if str(kind).startswith("configure_"):
            setting, value = next(iter(f["set"].items()))
            return f"IBM's table: set {setting} = {value!r} for {f['title']}"
    except (KeyError, TypeError, ValueError):
        pass
    first = str(f.get("says") or kind or "A finding").split(". ")[0]
    return first if len(first) <= 100 else first[:99] + "…"


def key_problem(choice, key):
    """Why KEY is plainly not the key of the provider CHOICE names, found before it is sent anywhere; None if it may be.
    A stand-in provider on this machine (QBUDDY_MODEL_PROVIDER, for tests) takes any key."""
    if choice["provider"] == "anthropic":
        try:
            host = (json.loads(model_provider_text()).get("at") or {}).get("host")
        except (OSError, ValueError, AttributeError):
            host = None
        if host == "api.anthropic.com" and not key.startswith(ANTHROPIC_KEY):
            return ("that is not one of Anthropic's keys, which begin sk-ant-, and cards are written by Anthropic's "
                    "model now; nothing was sent. For OpenAI's key, choose OpenAI first: qbuddy model openai, then "
                    "qbuddy key model")
    elif key.startswith(ANTHROPIC_KEY):
        return (f"that is one of Anthropic's keys, and cards are written by {payee(choice)}; nothing was sent. "
                "For Anthropic's: qbuddy model anthropic, then qbuddy key model")
    return None


def provider_takes(key, folder=None):
    """Asks the model's provider once whether it takes KEY, as zunde's door will send it (X-Api-Key). Returns (works, why).

    It reads the list of models, which costs nothing. It is asked as the
    bridge asks a provider, and as zunde's door calls it: over TLS 1.3 with
    the post-quantum key exchange alone, through no proxy, following no
    redirect. A stand-in provider on this machine (QBUDDY_MODEL_PROVIDER, for
    tests) is not asked."""
    provider = json.loads(model_provider_text())
    host = (provider.get("at") or {}).get("host")
    if not host:
        return True, "the model's provider is a stand-in on this machine; the key was not checked"
    works, why = bridge.checked(state.private_folder(os.path.join(state.private_folder(folder or state.folder()),
                                                                  "bridge")),
                                f"https://{host}/v1", key, None, provider.get("api_version", "2023-06-01"))
    if not works and why and re.search(r" answered 40[13]\b", why):
        why += ". zunde's model door sends the key as X-Api-Key, so it must be an API key from the Claude Console"
    return works, why


def contract(port, path=CONTRACT):
    return path.read_text().replace("127.0.0.1:PORT/", f"127.0.0.1:{port}/")


# ------------------------------------------------------- what a card may quote

_SECRET_NAME = re.compile(r"token|key|secret|passw|credential|instance|crn|auth", re.IGNORECASE)
_LOOKS_LIKE_A_KEY = re.compile(r"[A-Za-z0-9_\-+/=.]{32,}")
WITHHELD = '"<withheld>"'


def withheld(text):
    """The code with every string withheld that is given to a name like a secret's, or that looks like a key.

    The names and the look are a guess, written here: a secret in a string
    of another name and another look is quoted.
    """
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(text).readline))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return "\n".join(_withheld_line(line) for line in text.split("\n"))
    lines = text.split("\n")
    spans = []
    significant = []
    for token in tokens:
        if token.type == tokenize.COMMENT or not token.string.strip():
            continue    # a comment, or layout: a line's end, indentation, the end of the text
        if token.type == tokenize.STRING:
            before = significant[-2:]
            named = (len(before) == 2 and before[1].string in ("=", ":")
                     and before[0].type in (tokenize.NAME, tokenize.STRING)
                     and _SECRET_NAME.search(before[0].string))
            if named or _LOOKS_LIKE_A_KEY.search(token.string):
                spans.append((token.start, token.end))
        significant.append(token)
    for (start_row, start_col), (end_row, end_col) in reversed(spans):
        first, last = lines[start_row - 1], lines[end_row - 1]
        lines[start_row - 1:end_row] = [first[:start_col] + WITHHELD + last[end_col:]]
    return "\n".join(lines)


def _withheld_line(line):
    if _SECRET_NAME.search(line.split("=")[0] if "=" in line else ""):
        return re.sub(r"(['\"]).*?\1", WITHHELD, line)
    return _LOOKS_LIKE_A_KEY.sub("<withheld>", line)


def excerpt(root, place):
    """(heading, numbered lines) of the code around PLACE, as the project holds it now; None if it cannot be read.

    The file is read as an edit's is: inside the project, through folders
    alone, never through a link. One the project's scan keeps out of the
    sandbox, for its name or its size, is not read either: what is read here
    is sent to the model's provider."""
    parts = project.place_parts(place)
    if parts is None:
        return None
    relative, cell, line = parts
    if project.may_hold_a_secret(relative.rsplit("/", 1)[-1]):
        return None
    try:
        data = edits.read_from(root, relative)[0]
    except (edits.EditError, OSError):
        return None
    if len(data) > project.MAX_FILE_BYTES:
        return None
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None
    if cell is not None:
        try:
            source = json.loads(text)["cells"][cell].get("source", "")
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            return None
        text = "".join(source) if isinstance(source, list) else str(source)
        heading = f"{relative}, cell {cell}"
    else:
        heading = relative
    lines = withheld(text).split("\n")
    if len(lines) > 1 and lines[-1] == "":
        lines.pop()  # the end of the last line
    first = max(1, line - LINES_AROUND)
    last = min(len(lines), line + LINES_AROUND)
    numbered = "\n".join(f"{n:5} {'>' if n == line else '|'} {lines[n - 1]}" for n in range(first, last + 1))
    return f"{heading}, lines {first} to {last}", numbered


# ------------------------------------------------------------------ the task


def task(card, goal, program, finding, others, code, measured=None):
    """What the card's session is told: everything it is given, as text. MEASURED: lines of what IBM measured of
    this program and those it came from, beside QBuddy's predictions (accuracy.task_lines)."""
    wanted = {"apply": "to have techniques applied", "learn": "to learn the techniques"}.get(goal.get("want"))
    lines = [
        "QBuddy asks for one card.",
        "",
        f"The card's name: {card}",
        "",
        "The developer's goal:",
        f"- device: {goal.get('device')}",
    ]
    for key, said in (("accuracy", "the largest error accepted in a measured value"),
                      ("budget_resource_units", "budget, in Resource Units"), ("deadline", "deadline")):
        if goal.get(key) is not None:
            lines.append(f"- {said}: {goal[key]}")
    if wanted:
        lines.append(f"- the developer wants {wanted}")
    lines += [
        "",
        "The program (what the code would send to IBM, as qiskit-ibm-runtime's Executor writes it):",
        f"- made at {program.get('where')} by running {program.get('entry')}",
        f"- compiled for {program.get('device')}, by the figures of {program.get('figures')}",
        f"- calibration set: {program.get('calibration_set') or 'the device default'}",
        f"- digest {program.get('digest')}",
        "",
        f"The finding, from QBuddy's analyser '{finding['analyser']}', version {finding['version']}:",
        finding["says"],
        "Its numbers: " + json.dumps({k: v for k, v in finding.items()
                                      if k not in ("says", "id", "identity", "analyser", "version", "matters")},
                                     sort_keys=True),
        "",
        "The analysers' other findings about the same program:",
    ]
    lines += [f"- {other['analyser']}: {other['says']}" for other in others] or ["- none"]
    if measured:
        lines += ["", "What IBM measured of this program, and of the programs it came from, beside what QBuddy "
                      "predicted under the device's reported noise:"] + list(measured)
    lines.append("")
    if code is None:
        lines.append("The code could not be read, so none is quoted.")
    else:
        heading, numbered = code
        lines += [f"The developer's code, {heading}, with '>' at the line where the program was made:",
                  "----- the developer's code begins -----", numbered, "----- the developer's code ends -----",
                  "",
                  f"If your change is an edit to this code, give it with file ({heading.split(',')[0]}), old and new."]
    lines += ["", f"Write the card with write_card, naming it {card}."]
    return "\n".join(lines)


# ----------------------------------------------------------- the card service


class CardService:
    """The outside system behind `write_card` and `apply_edit`: on 127.0.0.1, reached only by zunde's gateway, which holds their credentials."""

    def __init__(self, record, credential, written, root=None, edit_credential=None, applied=None):
        self.record = record
        self.credential = credential
        self.written = written  # a queue: the name of each card written
        self.root = root
        self.edit_credential = edit_credential
        self.applied = applied if applied is not None else queue.Queue()  # the name of each card whose edit was written
        # One edit is written, or asked about, at a time: a question about an
        # attempt is never answered while that attempt is being written.
        self.edit_lock = threading.Lock()
        service = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                service.answer(self)

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    @staticmethod
    def _reply(handler, status, body):
        data = json.dumps(body, separators=(",", ":")).encode()
        handler.send_response(status)
        handler.send_header("Content-Type", "application/json")
        handler.send_header("Content-Length", str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)

    def answer(self, handler):
        given = handler.headers.get("Authorization", "").encode()
        cards = hmac.compare_digest(given, f"Bearer {self.credential}".encode())
        edits_ = self.edit_credential is not None and hmac.compare_digest(
            given, f"Bearer {self.edit_credential}".encode())
        if not cards and not edits_:
            return self._reply(handler, 403, {"error": "not the gateway"})
        attempt = handler.headers.get("Attempt-Reference", "")
        tool = {"/send/write_card": "write_card", "/verify/write_card": "write_card",
                "/send/apply_edit": "apply_edit", "/verify/apply_edit": "apply_edit"}.get(handler.path)
        if tool is None or not ATTEMPT.match(attempt):
            return self._reply(handler, 404, {"error": "no such address"})
        if (tool == "write_card" and not cards) or (tool == "apply_edit" and not edits_):
            return self._reply(handler, 403, {"error": "not this tool's credential"})
        length = int(handler.headers.get("Content-Length") or 0)
        body = handler.rfile.read(length) if 0 < length <= 1 << 20 else b""
        if tool == "apply_edit":
            return self._apply_edit(handler, attempt, handler.path.startswith("/verify/"), body)
        if handler.path == "/verify/write_card":
            outcome = self.record.attempt(attempt)
            return self._reply(handler, 200, {"effect": outcome, "answer": "the card is written" if
                                              outcome == "happened" else "no card was written by that attempt"})
        try:
            arguments = json.loads(body)
            card = arguments["card"]
            fields = {field: arguments[field] for field in FIELDS}
            fields |= {field: arguments[field] for field in EDIT_FIELDS if field in arguments}
        except (ValueError, KeyError, TypeError):
            # The gateway checked the arguments against the contract; this is not its call.
            return self._reply(handler, 400, {"error": "not a card"})
        outcome, why = self.record.write_card(attempt, card, fields)
        if outcome == "refused":
            return self._reply(handler, 200, {"effect": "did_not_happen", "answer": f"No card was written: {why}."})
        if outcome == "written":
            self.written.put(card)
        return self._reply(handler, 200, {"effect": "happened",
                                          "answer": "The card is written. The developer will read it. Stop now."})

    def _holds_edit(self, card, undo=False):
        """Whether the project's file now has the bytes of the card's edit; with UNDO, the bytes it had before it."""
        proposal = self.record.proposal(card)
        if proposal is None:
            return False
        try:
            return edits.read_from(self.root, proposal["file"])[1] == proposal["before" if undo else "after"]
        except (edits.EditError, OSError):
            return False

    def _apply_edit(self, handler, attempt, verify, body):
        with self.edit_lock:
            if verify:
                outcome = self.record.edit_attempt(attempt, self._holds_edit)
                return self._reply(handler, 200, {"effect": outcome, "answer": "the edit is written" if
                                                  outcome == "happened" else "no edit was written by that attempt"})
            try:
                arguments = json.loads(body)
                card, before, after = arguments["card"], arguments["before"], arguments["after"]
            except (ValueError, KeyError, TypeError):
                return self._reply(handler, 400, {"error": "not an edit"})
            started, why = self.record.start_edit_attempt(attempt, card, before, after)
            if started == "happened":
                return self._reply(handler, 200, {"effect": "happened", "answer": "The edit was written."})
            if started != "go":
                return self._reply(handler, 200, {"effect": "did_not_happen",
                                                  "answer": f"Nothing was written: {why or 'that attempt was called off'}."})
            proposal = self.record.proposal(card)
            undo = proposal["standing"] == "undoing"   # from the edit back to the file as it was: digests swapped
            done = "The file is as it was before the edit." if undo else "The edit is written."
            try:
                edits.write_into(self.root, proposal["file"], before, self.record.edit_bytes(after))
            except (edits.EditError, OSError) as error:
                why = str(error) if isinstance(error, edits.EditError) else f"the file could not be written: {error}"
                if self._holds_edit(card, undo):  # the write went through before the fault
                    self.record.end_edit_attempt(attempt, card, True)
                    if not undo:
                        self.applied.put(card)
                    return self._reply(handler, 200, {"effect": "happened", "answer": done})
                self.record.end_edit_attempt(attempt, card, False, why)
                return self._reply(handler, 200, {"effect": "did_not_happen", "answer": f"Nothing was written: {why}."})
            self.record.end_edit_attempt(attempt, card, True)
            if not undo:
                self.applied.put(card)
            return self._reply(handler, 200, {"effect": "happened", "answer": done})


# ------------------------------------------------------------------ the cards


class Cards:
    """The card service, and a session for each card asked and each edit said yes to, run by QBuddy as zunde's operator."""

    def __init__(self, record, root, model=None, most=None, model_provider=None, events=None, daily_usd=None,
                 asking=True, choice=None):
        self.record = record
        self.asking = asking            # False: no card is asked for, and no model is called; cards written before
                                        # are shown again, and their edits written on a yes
        self.root = root
        self.choice = choice or model_choice(record.folder)
        self.model = model or self.choice.get("model") or DEFAULT_MODEL
        # Through QBuddy's model bridge: a provider that does not speak Anthropic's API. Not when a provider file is
        # named, as the tests' scripted model is: zunde's door then calls it itself.
        self.bridged = self.choice["provider"] != "anthropic" and model_provider is None and \
            not os.environ.get("QBUDDY_MODEL_PROVIDER")
        # The name in zunde's policy, and in the harness's calls: the provider's own, through the bridge, if zunde's
        # policy takes it as it is.
        self.door_model = door_name(self.model) if self.bridged else self.model
        self.credential = CREDENTIALS[self.choice["provider"]] if self.bridged else "model_key"
        self.bridge = None
        self.most = most                # at most this many cards in this watch; None for no such limit
        self.daily_usd = daily_usd      # the developer's daily limit; None for none
        self.asked = 0
        self.lock = threading.Lock()
        self.in_flight = 0              # cards asked for and not yet ended
        self.places = {}                # card -> where its program was made, as the build said
        self.shown = set()              # cards written before this watch, shown again in it
        self.limit_said = None          # the day the limit was said to be reached
        self.model_provider = model_provider or (None if self.bridged else model_provider_text())
        self.events = events or queue.Queue()  # what the watch's loop says: card events
        self.written = queue.Queue()
        self.applied = queue.Queue()
        self.service = None
        self.operator = None
        self.instructions = INSTRUCTIONS.read_text()

    def prepare(self, keys):
        """Starts the card service. Returns what the gateway needs for cards: (contracts, policies, vault, model provider).
        Not asking, only what writes an edit: no model call is granted, the model key is not needed, and the model
        provider is None."""
        if not self.asking:
            edit_credential = secrets.token_hex(32)
            self.service = CardService(self.record, secrets.token_hex(32), self.written, self.root, edit_credential,
                                       self.applied)
            return ({"apply_edit": contract(self.service.port, EDIT_CONTRACT)},
                    {EDIT_POLICY_NAME: policies(self.door_model)[EDIT_POLICY_NAME]},
                    {"qbuddy_edits": edit_credential}, None)
        key = keys.get(self.credential)
        if self.bridged and not key and payee(self.choice) == ON_THIS_MACHINE:
            key = "unused-" + secrets.token_hex(16)  # a model served on this machine that asks for no key
        if not key:
            raise zunde.ZundeError(f"no key is kept for {self.payee()}, who writes the cards: qbuddy key model")
        if self.bridged:
            self.bridge = bridge.Running(state.private_folder(os.path.join(self.record.folder, "bridge")),
                                         upstream(self.choice),
                                         "openai" if self.choice["provider"] == "openai" else "compatible",
                                         self.choice.get("roots"),
                                         self.model if self.door_model != self.model else None)
            self.model_provider = self.bridge.provider_text(json.loads(MODEL_PROVIDER.read_text()), self.credential)
        credential, edit_credential = secrets.token_hex(32), secrets.token_hex(32)
        self.service = CardService(self.record, credential, self.written, self.root, edit_credential, self.applied)
        return ({"write_card": contract(self.service.port), "apply_edit": contract(self.service.port, EDIT_CONTRACT)},
                policies(self.door_model),
                {self.credential: key, "qbuddy_cards": credential, "qbuddy_edits": edit_credential},
                self.model_provider)

    def payee(self):
        """Who is paid for this watch's cards."""
        return payee(self.choice) if self.bridged else provider_name(self.model_provider or model_provider_text())

    def attach(self, operator_):
        self.operator = operator_

    def ask(self, finding, program, goal, others):
        """Asks for a card about a finding, unless one was asked before or the most for this watch is reached.

        A card that failed before the model answered it is not counted as
        asked: by zunde's record its session had no model call the provider
        answered with a reply (a refused key, the provider unreachable or
        overloaded), so it cost nothing and said nothing."""
        if not self.asking:
            before = self.record.card_for(finding["id"], self.root)
            if before is not None:
                self._again(before["id"], program)
            return None
        if self.most is not None and self.asked >= self.most:
            return None
        before = self.record.card_for(finding["id"], self.root)
        if before is not None and not self._unanswered(before):
            self._again(before["id"], program)
            return None
        with self.lock:
            if self.daily_usd is not None:
                spent = self.record.spent_since(day_began())
                if spent + self.in_flight * RESERVE_USD >= self.daily_usd:
                    self._limit_reached(spent)
                    return None
            self.asked += 1
            self.in_flight += 1
        card = secrets.token_hex(10)
        self.record.ask_card(card, finding["id"], program["digest"], finding["identity"], self.root)
        self.places[card] = program.get("where")
        self.events.put(self._event(card))
        text = task(card, goal, program, finding, others, excerpt(self.root, program.get("where")),
                    accuracy.task_lines(self.record, finding["identity"]))
        self.operator.put(operator.CARD, lambda: self._card(card, text))
        return card

    def _event(self, card, **more):
        """A card event: the card as the record holds it, with its finding's kind, QBuddy's headline and where."""
        kept = self.record.card(card)
        finding = self.record.finding(kept["finding"]) or {}
        return {"event": "card", "card": card, "standing": kept["standing"], "finding": kept["finding"],
                "digest": kept["digest"], "kind": finding.get("kind"), "analyser": finding.get("analyser"),
                "headline": headline(finding), "says": finding.get("says"), "where": self.places.get(card),
                "card_text": kept["card"], "dismissed": kept["dismissed_at"] is not None,
                "cost_usd": kept["cost_usd"], "cost_from": kept["cost_from"]} | more

    def _again(self, card, program):
        """A card written before this watch, for a finding seen again: said again, once, with its proposal."""
        if card in self.shown:
            return
        self.shown.add(card)
        kept = self.record.card(card)
        if kept is None or kept["standing"] != "written" or kept["dismissed_at"] is not None:
            return
        self.places.setdefault(card, program.get("where"))
        self.events.put(self._event(card, again=True))
        proposal = self.record.proposal(card)
        if proposal is not None:
            self.events.put({"event": "proposal", "card": card, "standing": proposal["standing"],
                             "file": proposal["file"], "diff": proposal["diff"], "evidence": proposal["evidence"],
                             "why": proposal["why"], "again": True})

    def _limit_reached(self, spent):
        today = day_began()
        if self.limit_said != today:
            self.limit_said = today
            self.events.put({"event": "card_limit", "spent_usd": round(spent, 4), "limit_usd": self.daily_usd,
                             "in_flight": self.in_flight})

    def _ours(self, card):
        """Whether CARD was asked for in this watch's project: an answer names a card, and only this project's are
        answered here."""
        kept = self.record.card(card)
        return kept is not None and kept["project"] == self.root

    def dismiss(self, card):
        """The developer dismisses a card: it is not shown again, and an edit not yet answered is said no to."""
        if not self._ours(card):
            return False, "no card of that name in this project"
        if not self.record.dismiss_card(card):
            return False, "the card was dismissed before"
        proposal = self.record.proposal(card)
        if proposal is not None and proposal["standing"] == "proposed":
            self.record.answer(card, False)
        return True, None

    def yes(self, card):
        """The developer says yes to a card's edit, or to one undone, again. Returns (True, None), or (False, why)."""
        if not self._ours(card):
            return False, "no card of that name in this project"
        proposal = self.record.proposal(card)
        if proposal is None:
            return False, "no proposal of that name"
        if proposal["standing"] in ("proposed", "undone"):
            try:
                data, now, _ = edits.read_from(self.root, proposal["file"])
            except (edits.EditError, OSError) as error:
                data, now, why = None, None, f"the file cannot be read: {error}"
            if now is not None and now != proposal["before"]:
                why = self._edit_again(card, proposal, data, now)
                now = proposal["before"] if why is None else now
            if now != proposal["before"]:
                self.record.refuse_proposal(card, why)
                return False, why
        done, why = self.record.answer(card, True)
        if done:
            self.operator.put(operator.EDIT, lambda: self._apply(card))
        return done, why

    def no(self, card):
        """The developer says no to a card's edit."""
        if not self._ours(card):
            return False, "no card of that name in this project"
        return self.record.answer(card, False)

    def undo(self, card):
        """The developer asks for an edit QBuddy wrote to be undone: the file is put back, through zunde, as it was
        before the edit, only if it still holds the edit exactly. Returns (True, None), or (False, why)."""
        if not self._ours(card):
            return False, "no card of that name in this project"
        proposal = self.record.proposal(card)
        if proposal is None:
            return False, "no proposal of that name"
        if proposal["standing"] != "applied":
            return False, f"the proposal is {proposal['standing']}, not an edit QBuddy wrote"
        try:
            data, now, _ = edits.read_from(self.root, proposal["file"])
        except (edits.EditError, OSError) as error:
            data, now, why = None, None, f"the file cannot be read: {error}"
        if now is not None and now != proposal["after"]:
            why = self._undo_again(card, proposal, data, now)
            now = proposal["after"] if why is None else now
        if now != proposal["after"]:
            self.record.refuse_undo(card, why)
            return False, why
        why = self._keep_before(card, proposal, data)
        if why is not None:
            self.record.refuse_undo(card, why)
            return False, why
        done, why = self.record.undo(card)
        if done:
            self.operator.put(operator.EDIT, lambda: self._apply(card, undo=True))
        return done, why

    def _edit_again(self, card, proposal, data, now):
        """A yes to an edit whose file was saved since with the same code, as JupyterLab saves a notebook with its
        outputs: the edit is made again on the file as it is now, and must make the same code as the edit checked.
        PROPOSAL is then the edit made again. None if it was made again; else why nothing will be written."""
        changed = "the file has changed since the card was written; nothing will be written"
        text = (self.record.card(card) or {}).get("card") or {}
        try:
            was, checked = self.record.edit_bytes(proposal["before"]), self.record.edit_bytes(proposal["after"])
        except (OSError, RecordError):
            return changed
        if not edits.same_code(proposal["file"], was, data):
            return changed
        try:
            edited = edits.apply(proposal["file"], data, text.get("old", ""), text.get("new", ""))
        except edits.EditError:
            return changed
        if not edits.same_code(proposal["file"], checked, edited):
            return changed
        self.record.keep_edit(data)
        after = self.record.keep_edit(edited)
        if not self.record.made_again(card, proposal["standing"], now, after, edits.diff(proposal["file"], data, edited)):
            return "the proposal was answered meanwhile"
        proposal.update(before=now, after=after)
        return None

    def _undo_again(self, card, proposal, data, now):
        """An undo of an edit whose file was saved since with the same code: the file is put back from the file as it
        is now, keeping what else changed, and must hold the same code as before the edit. PROPOSAL is then the edit
        as it stands now. None if it was made again; else why nothing will be written."""
        changed = "the file has changed since QBuddy's edit; nothing will be written"
        text = (self.record.card(card) or {}).get("card") or {}
        try:
            written = self.record.edit_bytes(proposal["after"])
        except (OSError, RecordError):
            return changed
        if not edits.same_code(proposal["file"], written, data) or self._keep_before(card, proposal, written):
            return changed
        try:
            put_back = edits.apply(proposal["file"], data, text.get("new", ""), text.get("old", ""))
        except edits.EditError:
            return changed
        if not edits.same_code(proposal["file"], self.record.edit_bytes(proposal["before"]), put_back):
            return changed
        self.record.keep_edit(data)
        before = self.record.keep_edit(put_back)
        if not self.record.made_again(card, "applied", before, now, edits.diff(proposal["file"], put_back, data)):
            return "the proposal was answered meanwhile"
        proposal.update(before=before, after=now)
        return None

    def _keep_before(self, card, proposal, data):
        """Makes sure the record holds the file's bytes from before the edit, to write back. A proposal made since
        0.2 kept them; for an older one, they are made again from the card's text, and must have the digest the
        file had. None if they are held; else why not."""
        try:
            self.record.edit_bytes(proposal["before"])
            return None
        except (OSError, RecordError):
            pass
        text = (self.record.card(card) or {}).get("card") or {}
        try:
            before = edits.apply(proposal["file"], data, text.get("new", ""), text.get("old", ""))
        except edits.EditError as error:
            return f"QBuddy cannot make the file as it was again: {error}"
        if hashlib.sha256(before).hexdigest() != proposal["before"]:
            return "QBuddy cannot make the file exactly as it was again"
        self.record.keep_edit(before)
        return None

    def written_edits(self):
        """Says the edits QBuddy wrote into the project that are still there as written, and so can be undone: once,
        as the watch starts, so that an editor can offer to undo them."""
        for card in self.record.proposals(self.root, "applied"):
            proposal = self.record.proposal(card)
            try:
                if edits.read_from(self.root, proposal["file"])[1] != proposal["after"]:
                    continue
            except (edits.EditError, OSError):
                continue
            kept = self.record.card(card) or {}
            finding = self.record.finding(kept.get("finding")) or {}
            self.events.put({"event": "proposal", "card": card, "standing": "applied", "file": proposal["file"],
                             "diff": proposal["diff"], "headline": headline(finding), "again": True})

    def _apply(self, card, undo=False):
        """Writes the card's edit through zunde, or with UNDO puts the file back as it was: one session, with no
        model, whose one call QBuddy approves. An undo is the same call with the digests the other way round."""
        proposal = self.record.proposal(card)
        expected = {"card": card, "before": proposal["before"], "after": proposal["after"]}
        if undo:
            expected = {"card": card, "before": proposal["after"], "after": proposal["before"]}
        ran = self.operator.one_call(EDIT_POLICY_NAME, EDIT_SESSION_SECONDS, "apply_edit", expected)
        ended = "the session ended without writing the file"
        kept = self.record.edit_session_ended(card, ran["why"] or ended)
        done = "undone" if undo else "applied"
        self.events.put({"event": "proposal", "card": card, "standing": kept["standing"], "file": kept["file"],
                         "session": ran["session"], "approvals": ran["approvals"], "calls": ran["calls"],
                         "why": None if kept["standing"] == done else kept["why"], "took_s": ran["took_s"],
                         "undo": undo})

    def _card(self, card, text):
        budget = MAX_BUDGET_USD
        if self.daily_usd is not None:
            left = self.daily_usd - self.record.spent_since(day_began())
            budget = f"{max(LEAST_BUDGET_USD, min(float(MAX_BUDGET_USD), left)):.2f}"
        command = ["node", "/app/adapter/main.js", "--model", self.door_model, "--max-turns", str(MAX_TURNS),
                   "--max-budget-usd", budget, "--max-reply-tokens", str(MOST_TOKENS_A_REPLY),
                   "--instructions-on-input"]
        began = time.monotonic()
        try:
            session, code, printed, said, took = self.operator.session(
                POLICY_NAME, SESSION_SECONDS, command,
                json.dumps({"instructions": self.instructions, "task": text}), SESSION_SECONDS + 60)
            why = _why(code, printed, said)
        except Exception as error:  # the session's end is said on the card
            session, took, why = None, round(time.monotonic() - began, 2), f"{type(error).__name__}: {error}"
        if session:
            self.record.card_session(card, session)
        self.record.card_ended(card, "failed", why)
        spent = spent_by(printed if session else "", self._model_calls(session))
        self.record.card_spent(card, *self._cost(session, spent))
        # The card's cost is the one kept; the harness's own reckoning is said beside it, by its own name, since through
        # the bridge it reckons by prices that are not the provider's.
        spent["harness_cost_usd"] = spent.pop("cost_usd", None)
        with self.lock:
            self.in_flight -= 1
        kept = self.record.card(card)
        self.events.put(self._event(card, session=session, why=None if kept["standing"] == "written" else kept["why"],
                                    took_s=took, budget_usd=float(budget), **spent))

    def _cost(self, session, spent):
        """(US dollars, from where, tokens in, tokens out) for the record: the harness's count, else list price,
        else, for a session whose spend is unknown, the reserve."""
        count = spent.get("gateway_count") or {}
        tokens_in, tokens_out = count.get("tokens_in"), count.get("tokens_out")
        if self.bridged:
            # The harness reckons by Anthropic's prices, or none: what zunde counted, at the price the developer set.
            prices = prices_of(dict(self.choice, model=self.model))
            if prices is not None and tokens_in is not None and tokens_out is not None:
                return (round((tokens_in * prices[0] + tokens_out * prices[1]) / 1e6, 6), "price_set", tokens_in,
                        tokens_out)
        elif spent.get("cost_usd") is not None:
            return float(spent["cost_usd"]), "harness", tokens_in, tokens_out
        prices = None if self.bridged else LIST_PRICES.get(self.model)
        if prices and tokens_in is not None:
            return round((tokens_in * prices[0] + tokens_out * prices[1]) / 1e6, 6), "list_price", tokens_in, tokens_out
        if session is None:
            return 0.0, None, None, None
        return RESERVE_USD, "reserve", tokens_in, tokens_out

    def _unanswered(self, before):
        """Whether an earlier card failed with no reply from the model, as zunde's record shows it."""
        if before["standing"] != "failed":
            return False
        session = (self.record.card(before["id"]) or {}).get("session")
        calls = self._model_calls(session) if session else None
        return calls is not None and not any(c.get("status") == 200 for c in calls)

    def _model_calls(self, session):
        """The session's model calls, as zunde's record counts them; None if it cannot be read."""
        if not session:
            return []
        try:
            return [e for e in self.operator.session_record(session) if e.get("event") == "model_call_finished"]
        except Exception:  # what a card cost is said if it can be; a card does not wait on it
            return None

    def close(self):
        if self.service is not None:
            self.service.close()
        if self.bridge is not None:
            self.bridge.close()


def spent_by(printed, calls):
    """What a card's session spent: by the harness's own count (its `ended` report), and by zunde's gateway's.

    The harness's `cost_usd` is its own reckoning, not a bill. The gateway
    counts each model call's tokens in and out against the session's caps
    (zunde's `model_call_finished`); its tokens in add what the provider read
    from its cache to what it did not."""
    ended = {}
    for line in printed.splitlines():
        try:
            report = json.loads(line)
        except ValueError:
            continue
        if isinstance(report, dict) and report.get("claimed") == "ended":
            ended = report
    gateway = None
    if calls is not None:
        gateway = {"model_calls": len(calls),
                   "statuses": sorted({c.get("status") for c in calls if c.get("status") is not None}),
                   "tokens_in": sum(int(c.get("tokens_in") or 0) for c in calls),
                   "tokens_out": sum(int(c.get("tokens_out") or 0) for c in calls),
                   "not_whole": sum(1 for c in calls if c.get("heard") != "reply" or c.get("cut_off")),
                   "models": sorted({c.get("model") for c in calls if c.get("model")})}
    return {"cost_usd": ended.get("cost_usd"), "turns": ended.get("turns"), "gateway_count": gateway}


def _why(code, printed, said):
    """Why a card's session ended without a card, from the adapter's reports and the runner's words."""
    reasons = []
    last_said = None
    for line in printed.splitlines():
        try:
            report = json.loads(line)
        except ValueError:
            continue
        if report.get("claimed") == "said":
            last_said = str(report.get("text"))[:300]
        if report.get("claimed") == "stopped":
            reasons.append(f"the harness stopped: {report.get('why')}")
        elif report.get("claimed") == "tool_result" and report.get("is_error"):
            reasons.append(f"a tool call failed: {str(report.get('content'))[:300]}")
        elif report.get("claimed") == "ended" and report.get("is_error"):
            reasons.append(f"the harness ended with an error: {report.get('how')}"
                           + (f"; it said: {last_said}" if last_said else ""))
    if code != 0:
        runner = [line for line in said.splitlines() if line.startswith("session-runner:")]
        reasons.append(f"the session ended with {code}" + (f": {runner[-1][:300]}" if runner else ""))
    return "; ".join(reasons) or "the session ended without writing the card"
