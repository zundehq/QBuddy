"""The watch's events: one JSON object a line, in one versioned schema, filed along the concept's spine.

The concept's spine is developer › project › experiment › code version ›
program digest › proposal › job › result. Every line the watch prints has:

- `v`: the schema's version, VERSION;
- `event`: its kind, one of KINDS;
- `project`: the project's folder, absolute;
- `experiment`: the digest of the project's `qbuddy.toml` as the watch last
  read it, or null: one goal is one experiment;
- `code_version`: the digest of every file of the project sent into the
  sandbox, by path (programs.code_version). An event about a build names the
  code it built; any other, the code as it stood.

An event about something further down the spine names it:

- `program`: a program's digest. A `program`, `reading` or `analysed` event
  names it as `digest` too, as it did before the schema;
- `card`: a card, whose edit is the concept's proposal;
- `job`: a job;
- `result`: the digest of a job's results, as the adapter keeps them.

The developer is the account the watch runs as, and is not written: the
events stay on the developer's machine. A field added to an event keeps the
version; a field taken away or given another meaning makes a new one.
docs/events.md says what each kind is.
"""

VERSION = 1

# Each kind of event, and what it says.
KINDS = {
    "sandbox": "the project's sandbox is made, from which image, with what CPU and memory",
    "ready": "the worker in the sandbox has started",
    "watching": "the project's files are in the sandbox, and the watch looks for changes",
    "withheld": "a file not sent into the sandbox, and why",
    "reading": "a file the worker read (`path`), or a program an analyser read (`digest`, `analyser`)",
    "gone": "a file gone from the project, removed from the sandbox",
    "goal": "the project's qbuddy.toml as read, or its problems",
    "builder": "the program builder has started, with its analysers",
    "build": "an entry the goal names was run once, and the programs it made",
    "program": "a program read back from its bytes: its identity, kind and items",
    "analysed": "every fast analyser has read a program",
    "refused": "a request the builder or the host refused, and why",
    "unexpected": "an answer the host did not expect, as it came",
    "cards": "cards are on, with their daily limit and who is paid for them; or off (`asking` false), cards written before still answered; with `off`, why they could not be asked for, the programs read all the same",
    "card": "a card: asked for, written, failed, dismissed or void",
    "card_limit": "a card not asked for: the day's limit is reached",
    "checker": "the builder that checks proposals has started, with its slow analysers",
    "proposal": "a card's edit: checked in the sandbox, proposed, answered, written, undone or refused",
    "landed": "what a written edit's next build made",
    "hardware": "hardware is on: the adapter and the gateway, the instance and the 28 days; or, with `off`, why it could not come on, the programs read all the same",
    "devices": ("the devices the IBM instance offers, as a session through zunde listed them: each one's qubits, "
                "whether it is online and the jobs waiting at it, and `least_busy`, the online one with the fewest; "
                "listed when hardware comes on, and again on `devices`, said `again` if listed in the last 30 s"),
    "ranking": ("the online devices ranked for the goal's programs, on `rank`: `asked`, with the devices and those wh"
                "ose figures of now are fetched; `ranked`, with each device's mean over the programs of the logarithm"
                " of the chance a program runs with no error at all, each program compiled the same way for each devi"
                "ce under the figures IBM reports for it now, `best`, those `close` to it, and each program's figures"
                " on each device and as its code compiles it; or `failed`, and why"),
    "figures": "the figures IBM reports for a device, now or as they were when a job was sent, as a session through zunde fetched them",
    "predicted": "a program predicted under figures IBM reported: the goal's, or a job's under the figures of when it was sent",
    "job": "a job: offered (naming the figures its prediction was made under), answered, submitted, settled, looked up, measured beside its prediction, or predicted again under the figures of when it was sent",
    "answer": "the developer's yes, no, dismiss or undo, and whether it was taken",
    "command": ("a line the developer typed that is not an answer: run, look, settle, devices or rank; a run asked for while its "
                "offer waits for the figures IBM reports now, or for the program's prediction under them, is held, "
                "and offered as soon as it can be"),
    "failed": "the watch could not go on, and why",
    "stopping": "the watch was asked to stop, and waits for a session under way in zunde's sandbox to end, so that "
                "what it spends is counted whole: what it waits for, and for at most how long; Ctrl-C again stops it "
                "at once",
    "stopped": "the watch stopped, and whether its sandbox was taken down",
}

SPINE = ("project", "experiment", "code_version", "program", "card", "job", "result")
NAMED_AS_DIGEST = ("program", "reading", "analysed", "predicted")


def stamp(event, spine):
    """EVENT as the watch prints it: the schema's version first, and the spine as it stands where the event has none."""
    stamped = {"v": VERSION, **event}
    for key in ("project", "experiment", "code_version"):
        if stamped.get(key) is None:
            stamped[key] = spine.get(key)
    if stamped.get("event") in NAMED_AS_DIGEST and "program" not in stamped and isinstance(stamped.get("digest"), str):
        stamped["program"] = stamped["digest"]
    return stamped


def problems(event):
    """What in EVENT, a line the watch printed, does not follow the schema: [] when it does."""
    found = []
    if event.get("v") != VERSION:
        found.append(f"v is {event.get('v')!r}, not {VERSION}")
    if event.get("event") not in KINDS:
        found.append(f"the kind {event.get('event')!r} is not one of the schema's")
    if not isinstance(event.get("project"), str):
        found.append("no project")
    for key in ("experiment", "code_version", "program", "result"):
        value = event.get(key)
        if value is not None and not (isinstance(value, str) and len(value) == 64):
            found.append(f"{key} is not a SHA-256")
    if event.get("event") in NAMED_AS_DIGEST and isinstance(event.get("digest"), str) \
            and event.get("program") != event["digest"]:
        found.append("program is not the digest")
    return found
