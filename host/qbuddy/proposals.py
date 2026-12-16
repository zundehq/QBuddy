"""The host's side of checking a proposal: a card's edit, built in the sandbox and compared with the program the code makes now.

When a card is written with an edit (a file, the text to replace and the
text to put there), the edit is made here, on the host, on the file as it is
now; its bytes are kept under their digest. The builder that checks
proposals (builder.py --slow, a process of its own in QBuddy's sandbox) is
then asked, in order:

1. to hold the program the card is about, sent from the program store;
2. to build the card's entry in a copy of the project with the edited file,
   which must have the digest the edit was made on;
3. to compare the two programs with the slow analysers.

The evidence is the analysers' own words and numbers; the model's text on
the card is kept beside it, and never stands in for it. A proposal whose
edit cannot be made, whose build does not make a program, or which changes
what the program measures, is not proposed, and says why. One proposal is
checked at a time.
"""

import base64
import collections
import hashlib
import queue
import time

from . import edits
from . import record as recording
from .programs import BuilderEnded


class Proposals:
    def __init__(self, root, checker, record, emit, sent, goal):
        self.root = root
        self.checker = checker  # the builder that checks proposals
        self.record = record
        self.emit = emit
        self.sent = sent        # () -> {path: digest} of every file in the sandbox
        self.goal = goal        # () -> the goal, or None
        self.ready = None
        self.waiting = collections.deque()
        self.busy = None        # (card, step)
        self.state = {}         # card -> what its check has found so far

    # -------------------------------------------------------------- asking

    def check(self, card):
        """A card was written: if it carries an edit, its check is queued."""
        kept = self.record.card(card)
        fields = (kept or {}).get("card") or {}
        if not fields.get("file"):
            self.emit({"event": "proposal", "card": card, "standing": "no_edit"})
            return
        why = None
        program = self.record.program(kept["digest"])
        built = self.record.built_by(kept["digest"])
        path = fields["file"][2:] if fields["file"].startswith("./") else fields["file"]
        data = before = after = None
        if program is None or built is None:
            why = "the program the card is about is not in the record"
        elif not path.endswith((".py", ".ipynb")):
            why = f"{path} is not a Python file or a notebook"
        elif path not in self.sent():
            why = f"{path} is not one of the project's files in the sandbox"
        else:
            try:
                data, before, _ = edits.read_from(self.root, path)
                edited = edits.apply(path, data, fields.get("old", ""), fields.get("new", ""))
                after = self.record.keep_edit(edited)
                self.record.keep_edit(data)   # the file as it was, to be written back if the edit is undone
            except edits.EditError as error:
                why = str(error)
        if why is not None:
            self.emit({"event": "proposal", "card": card, "standing": "not_proposed", "file": path, "why": why})
            return
        entry, place = built
        self.record.propose(card, self.root, entry, path, before, after, edits.diff(path, data, edited))
        self.state[card] = {"entry": entry, "place": place, "before_program": kept["digest"],
                            "device": program.get("device"), "edited": edited, "file": path, "before": before,
                            "after": after, "evidence": [], "findings": [], "began": time.monotonic()}
        self.emit({"event": "proposal", "card": card, "standing": "checking", "file": path, "before": before,
                   "after": after})
        self.waiting.extend([(card, "hold"), (card, "build"), (card, "compare")])
        self._next()

    def _next(self):
        if self.busy is not None or self.ready is None or not self.waiting:
            return
        card, step = self.waiting.popleft()
        found = self.state.get(card)
        if found is None:
            return self._next()
        goal = self.goal()
        if step == "hold":
            digest = found["before_program"]
            given = self.record.pubs_bytes((self.record.program(digest) or {}).get("pubs"))
            self.checker.ask({"op": "hold", "id": card, "sha256": digest,
                              "data": base64.b64encode(self.record.program_bytes(digest)).decode("ascii")}
                             | ({"pubs": base64.b64encode(given).decode("ascii"),
                                 "pubs_sha256": hashlib.sha256(given).hexdigest()} if given else {}))
        elif step == "build":
            self.checker.ask({"op": "build", "id": card, "entry": found["entry"],
                              "device": goal.device if goal else found["device"],
                              "time_limit": goal.time_limit_seconds if goal else 30,
                              "edit": {"path": found["file"], "sha256": found["before"],
                                       "data": base64.b64encode(found["edited"]).decode("ascii")}})
        else:
            self.checker.ask({"op": "compare", "id": card, "before": found["before_program"],
                              "after": found["after_program"], "device_before": found["device"],
                              "device_after": found.get("after_device"),
                              "goal_device": goal.device if goal else None,
                              "goal": {key: value for key, value in goal.as_dict().items()
                                       if key not in ("run", "time_limit_seconds")} if goal else None})
        self.busy = (card, step)

    def poll(self):
        while True:
            try:
                said = self.checker.answers.get_nowait()
            except queue.Empty:
                break
            if said is None:
                raise BuilderEnded("the builder that checks proposals ended")
            self.handle(said)
            self._next()
        self._next()

    # ------------------------------------------------------------- answers

    def handle(self, said):
        kind = said.get("kind")
        if kind == "ready":
            self.ready = said
            self.emit({"event": "checker", **{k: v for k, v in said.items() if k != "kind"}})
            return
        card = said.get("id")
        found = self.state.get(card)
        if kind in ("held", "built", "compared", "refused"):
            self.busy = None
        if found is None:
            return
        if kind == "refused":
            self._end(card, "not_proposed", f"the checker refused: {said.get('why')}")
        elif kind == "built":
            self._built(card, found, said)
        elif kind == "pair":
            found["identity"] = said.get("identity_after")
        elif kind == "comparison":
            found["evidence"].append({"analyser": said["analyser"], "version": said["version"],
                                      "took_ms": said.get("took_ms"), "failed": said.get("failed"),
                                      **said.get("evidence", {})})
            found["findings"] += said.get("findings", [])
            found.setdefault("readings", {})[said["analyser"]] = said.get("reading")
        elif kind == "compared":
            if said.get("failed"):
                self._end(card, "not_proposed", said["failed"])
            elif found["findings"]:
                self._end(card, "not_proposed", " ".join(f["says"] for f in found["findings"]))
            else:
                self._end(card, "proposed", None)

    def _built(self, card, found, said):
        programs = said.get("programs", [])
        if said.get("how") not in ("held", "ended") or not programs:
            why = said.get("why") or said.get("error") or "it made no program"
            return self._end(card, "not_proposed", f"the code with the edit did not build ({said.get('how')}): {why}")
        chosen = next((p for p in programs if p.get("where") == found["place"]), programs[0])
        data = base64.b64decode(chosen.pop("data"))
        for other in programs:
            other.pop("data", None)
        try:
            digest = self.record.keep_program(data, chosen["sha256"])
        except recording.RecordError as error:
            return self._end(card, "not_proposed", str(error))
        build = self.record.add_build(self.root, found["entry"], f"proposal {card}", said.get("how"),
                                      said.get("took_ms"), {k: v for k, v in said.items() if k != "kind"})
        chosen["bytes"] = len(data)
        self.record.add_program(build, digest, chosen, chosen.get("where"))
        found["after_program"] = digest
        found["after_device"] = chosen.get("device")
        found["build_ms"] = said.get("took_ms")

    def _end(self, card, standing, why):
        found = self.state.pop(card)
        self.waiting = collections.deque(item for item in self.waiting if item[0] != card)
        if found.get("identity"):
            self.record.set_identity(found["after_program"], found["identity"])
        changed = self.record.proposal_checked(card, standing, found.get("after_program"), found.get("identity"),
                                               found["evidence"], why)
        kept = self.record.proposal(card)
        self.emit({"event": "proposal", "card": card, "standing": kept["standing"] if kept else standing,
                   "file": found["file"], "diff": kept["diff"] if kept else None, "program": found.get("after_program"),
                   "identity": found.get("identity"), "evidence": found["evidence"], "why": why if changed else
                   (kept or {}).get("why"), "build_ms": found.get("build_ms"),
                   "took_ms": round((time.monotonic() - found["began"]) * 1000, 1)})

    # ------------------------------------------------------------- landing

    def program_built(self, meta, identity):
        """A program of the developer's own code was read: if an applied edit made it, say whether it is the one proposed."""
        files = meta.get("files") or {}
        for card in self.record.proposals(self.root, "applied"):
            proposal = self.record.proposal(card)
            if proposal["landed"] is not None or proposal["entry"] != meta.get("entry"):
                continue
            if files.get(proposal["file"]) != proposal["after"]:
                continue  # built from code that does not hold the edit yet
            said = {"digest": meta.get("digest"), "identity": identity,
                    "as_proposed": identity == proposal["identity"]}
            self.record.landed(card, said)
            self.emit({"event": "landed", "card": card, **said})
