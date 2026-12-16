"""The host's side of the program builder: what to build and when, what to analyse, and what is kept and said.

After each change to the project's code or goal, every entry the goal names
is built again, in order. Each program a build writes down is kept in the
program store under the digest taken here, and analysed, unless a program
with the same identity was read before by every analyser at its present
version, in which case those readings are said again. One request is with
the builder at a time; a change while a build runs drops the builds still
waiting, and builds again.

A completed job's results are read by the builder too, when it has nothing
else to do: the host holds the job's program in it, and sends the results'
bytes, which only the sandbox decodes (jobs.py).

The figures IBM reports for a device are held in the builder too, when the
execution adapter has fetched them (jobs.py), and each program of that
device is predicted under them, besides under the fake device's figures:
the figures of now, for every program the goal makes; or the figures of
when a job was sent, for that job's program.

**What is large goes in as a file.** OpenShell streams at most 4 MiB into
the builder's standard input over its whole life, and the figures of one
device are about 1 MiB as base64. A held program's bytes, a job's results
and a device's figures are uploaded into the sandbox's inbox as a file
named by its SHA-256, and the request names the file.
"""

import base64
import collections
import hashlib
import json
import queue
import time

from . import cards as carding
from . import openshell, project
from . import ranking as rankings
from . import record as recording


class Programs:
    def __init__(self, root, builder, record, emit, on_finding=None, on_program=None, on_current=None,
                 on_results=None, on_analysed=None, on_predicted=None, upload=None):
        self.root = root
        self.builder = builder
        self.record = record
        self.emit = emit
        self.on_finding = on_finding or (lambda finding, program, others: None)
        self.on_program = on_program or (lambda meta, identity: None)
        self.on_current = on_current or (lambda identities: None)  # the identities every entry's newest build made
        self.on_results = on_results or (lambda job, said: None)   # what the builder read in a job's results
        self.on_analysed = on_analysed or (lambda identity: None)   # every fast analyser has read the program
        self.on_predicted = on_predicted or (lambda job, said: None)  # a prediction under figures IBM reported
        self.files = {}           # path -> digest of each file the next build runs on
        self.ready = None
        self.versions = {}        # analyser -> version, as the builder says
        self.goal_readers = ()    # the analysers that read the goal, as the builder says
        self.goal = None
        self.waiting = collections.deque()
        self.busy = None          # the request with the builder, and when it was asked
        self.code_version = None
        self.noticed = None       # when the change now being built was noticed
        self.meta = {}            # digest -> what the build said of the program
        self.identity = {}        # digest -> identity
        self.current = {}         # entry -> identities of its newest build
        self.unread = {}          # entry -> programs of its newest build not yet read back
        self.newest = {}          # entry -> digests of the programs its newest build made
        self.found = {}           # digest -> the findings of its analysis so far
        self.figures_now = {}     # device -> the digest of the figures IBM reported for it last, held by the builder
        self.ranked = {}          # (digest, device or "as_built", figures) -> the builder's figure for the program
        self.ranked_about = {}    # digest -> what the builder said of the program as it ranked it
        self.ranking = None       # the ranking under way: {made, figures, dates, failed, listed, pending, said, began}
        self.upload = upload      # (digest, bytes) -> None: puts bytes in the sandbox's inbox; None sends them inline

    # -------------------------------------------------------------- asking

    def changed(self, goal, code_version, noticed, files=None):
        """The code or the goal changed: everything is built again. FILES: {path: digest} of what it is built on."""
        self.goal = goal
        self.code_version = code_version
        self.files = dict(files or {})
        self.noticed = noticed
        self.waiting = collections.deque(item for item in self.waiting if item[0] != "build")
        if goal is not None:
            for entry in goal.run:
                self.waiting.append(("build", entry))
        self._next()

    def _next(self):
        if self.busy is not None or self.ready is None or not self.waiting:
            return
        item = self.waiting.popleft()
        if item[0] == "build":
            entry = item[1]
            self.builder.ask({"op": "build", "id": entry, "entry": entry, "device": self.goal.device,
                              "time_limit": self.goal.time_limit_seconds})
        elif item[0] == "hold":
            digest, data = item[1], item[2]
            request = {"op": "hold", "id": digest, "sha256": digest}
            pubs = item[3] if len(item) > 3 else None
            if pubs is not None:
                # The PUBs the program was made from, which an estimator is ranked by (decision 0026).
                request |= {"pubs": base64.b64encode(pubs).decode(), "pubs_sha256": hashlib.sha256(pubs).hexdigest()}
            self._ask_carrying(request, data, item)
            return
        elif item[0] == "results":
            _, job, digest, result, data = item
            self._ask_carrying({"op": "results", "id": job, "sha256": digest, "result": result}, data, item)
            return
        elif item[0] == "figures":
            _, device, figures, data, _ = item
            self._ask_carrying({"op": "figures", "id": figures, "sha256": figures, "device": device}, data, item)
            return
        elif item[0] == "rank":
            _, digest, devices = item
            self.builder.ask({"op": "rank", "id": digest, "sha256": digest, "devices": devices,
                              "device": self.meta.get(digest, {}).get("device")})
        elif item[0] == "predict":
            _, digest, figures, device, job = item
            self.builder.ask({"op": "predict", "id": job or digest, "sha256": digest, "figures": figures,
                              "device": device, "goal_device": self.goal.device if self.goal else None})
        else:
            digest = item[1]
            goal, goal_key = self._goal_read()
            self.builder.ask({"op": "analyse", "id": digest, "sha256": digest,
                              "device": self.meta[digest].get("device"),
                              "goal_device": self.goal.device if self.goal else None,
                              "goal": goal, "goal_key": goal_key,
                              "calibration_id": self.meta[digest].get("calibration_set"),
                              "known": self.record.known_identities(self.versions, self.goal_readers, goal_key)})
        self.busy = (item, self.code_version, self.files)

    def _goal_read(self):
        """The goal's fields an analyser may read, and the key a reading made under them keeps (decision 0024)."""
        if self.goal is None:
            return None, None
        goal = {key: value for key, value in self.goal.as_dict().items() if key not in ("run", "time_limit_seconds")}
        return goal, hashlib.sha256(json.dumps(goal, sort_keys=True).encode()).hexdigest()[:16]

    def _ask_carrying(self, request, data, item):
        """Asks the builder with DATA: as a file in its inbox when there is an uploader, else inline. An upload that
        fails is the builder's refusal, said, and what waits on it is not asked."""
        self.busy = (item, self.code_version, self.files)
        if self.upload is None:
            self.builder.ask(request | {"data": base64.b64encode(data).decode()})
            return
        named = hashlib.sha256(data).hexdigest()
        try:
            self.upload(named, data)
        except (openshell.SandboxError, OSError) as error:
            why = str(error) if isinstance(error, openshell.SandboxError) else f"the upload failed: {error}"
            self.handle({"kind": "refused", "id": request.get("id"), "why": why[:300]})
            self._next()
            return
        self.builder.ask(request | {"file": named})

    def read_results(self, job, digest, program, result, data):
        """Has the builder read a job's results: the job's program held first, then its results' bytes."""
        self.waiting.append(("hold", digest, program))
        self.waiting.append(("results", job, digest, result, data))
        self._next()

    def hold_figures(self, device, figures, data, jobs=None):
        """Has the builder hold the figures IBM reported for DEVICE, of digest FIGURES, then predict under them: with
        JOBS None, they are the figures of now, for every program of the device the goal makes; else JOBS is [(job,
        program digest)], and they are the figures of when those jobs were sent."""
        self.waiting.append(("figures", device, figures, data, jobs))
        self._next()

    def rank(self, devices, failed, listed):
        """Has the builder rank every program the goal's files make now on DEVICES, {name: {figures, data,
        last_update_date}}: their figures held first, then each program. FAILED: {name: why} of the devices whose
        figures could not be had; LISTED: the devices as listed. A program figured before under the same figures is
        not figured again. The `ranking` event is said once every program has been."""
        made = [(entry, digest) for entry in (self.goal.run if self.goal else []) for digest in self.newest.get(entry, [])]
        if not made or not devices:
            why = ("the goal's files have made no program yet" if not made else "no device's figures could be had: " +
                   "; ".join(f"{name}, {reason}" for name, reason in failed.items()))
            self.emit({"event": "ranking", "state": "failed", "why": why})
            return
        figures = {name: about["figures"] for name, about in devices.items()}
        self.ranking = {"made": made, "figures": figures, "failed": dict(failed), "listed": listed,
                        "dates": {name: about.get("last_update_date") for name, about in devices.items()},
                        "pending": set(), "said": {}, "began": time.monotonic()}
        asked = list(self.waiting) + ([self.busy[0]] if self.busy is not None else [])
        queued = {(item[1], name, digest) for item in asked if item[0] == "rank" for name, digest in item[2].items()}
        held = False
        for _, digest in dict.fromkeys(made):
            missing = {name: f for name, f in figures.items()
                       if (digest, name, f) not in self.ranked and (digest, name, f) not in queued}
            if any((digest, name, f) in queued for name, f in figures.items()):
                self.ranking["pending"].add(digest)
            if not missing:
                continue
            try:
                data = self.record.program_bytes(digest)
            except (OSError, recording.RecordError) as error:
                self.ranking["said"][digest] = {"failed": f"the program's bytes are not kept: {error}"}
                continue
            if not held:
                # The figures again, each time: the builder keeps the last 16 it was sent, and these may be older.
                for name, about in devices.items():
                    self.waiting.append(("figures", name, about["figures"], about["data"], []))
                held = True
            try:
                pubs = self.record.pubs_bytes(self.record.pubs_of(digest))
            except (OSError, recording.RecordError):
                pubs = None
            self.ranking["pending"].add(digest)
            self.waiting.append(("hold", digest, data, pubs))
            self.waiting.append(("rank", digest, missing))
        self._rank_done()
        self._next()

    def _ranked(self, said):
        _, digest, devices = self.busy[0]
        if "failed" in said:
            self._rank_failed(digest, said["failed"])
            return
        self.ranked_about[digest] = {key: said.get(key) for key in ("identity", "role", "device", "items",
                                                                     "ranked_items", "version")}
        for name, figures in devices.items():
            self.ranked[(digest, name, figures)] = said.get("devices", {}).get(name) or {"why": "not figured"}
        built = said.get("as_built")
        if built and built.get("device") in devices:
            self.ranked[(digest, "as_built", devices[built["device"]])] = built
        if self.ranking is not None:
            self.ranking["pending"].discard(digest)
            self._rank_done()

    def _rank_failed(self, digest, why):
        if self.ranking is not None and digest in self.ranking["pending"]:
            self.ranking["said"][digest] = {"failed": why}
            self.ranking["pending"].discard(digest)
            self._rank_done()

    def _rank_done(self):
        """Says the ranking under way, once every program of it is figured or could not be."""
        ranking = self.ranking
        if ranking is None or ranking["pending"]:
            return
        self.ranking = None
        figures = ranking["figures"]
        programs = []
        for entry, digest in ranking["made"]:
            about = {"entry": entry, "digest": digest, "where": self.meta.get(digest, {}).get("where")}
            said = ranking["said"].get(digest)
            if said is None and digest not in self.ranked_about:
                said = {"failed": "not figured"}
            if said is None:
                own = self.ranked_about[digest].get("device")
                said = {**self.ranked_about[digest],
                        "devices": {name: self.ranked.get((digest, name, f), {"why": "not figured"})
                                    for name, f in figures.items()},
                        "as_built": self.ranked.get((digest, "as_built", figures[own])) if own in figures else None}
            programs.append(about | {"said": said})
        summary = rankings.summary(programs, ranking["listed"],
                                   {name: {"figures": f, "last_update_date": ranking["dates"].get(name)}
                                    for name, f in figures.items()},
                                   ranking["failed"], self.goal.device if self.goal else None)
        self.emit({"event": "ranking", "state": "ranked", **summary, "level": "Qiskit's preset, level 2",
                   "took_s": round(time.monotonic() - ranking["began"], 1)})

    def _predict(self, digest, figures, device, job=None):
        """Puts the program of DIGEST to be predicted under FIGURES: held in the builder first, from the store."""
        try:
            data = self.record.program_bytes(digest)
        except (OSError, recording.RecordError) as error:
            self.emit({"event": "predicted", "digest": digest, "figures": figures, "device": device, "job": job,
                       "failed": f"the program's bytes are not kept: {error}"})
            self.on_predicted(job, {"failed": "the program's bytes are not kept"})
            return
        self.waiting.append(("hold", digest, data))
        self.waiting.append(("predict", digest, figures, device, job))

    def preparing(self, device, digest):
        """What an offer of the program of DIGEST on DEVICE waits for: "figures" while the builder has DEVICE's
        figures of now still to take in, "prediction" while the program is still to be predicted under them; else
        None."""
        asked = list(self.waiting) + ([self.busy[0]] if self.busy is not None else [])
        if any(item[0] == "figures" and item[1] == device and item[4] is None for item in asked):
            return "figures"
        figures = self.figures_now.get(device)
        if figures and any(item[0] == "predict" and item[1] == digest and item[2] == figures and item[4] is None
                           for item in asked):
            return "prediction"
        return None

    def _predict_now(self, digest):
        """Puts a program the goal makes to be predicted under its device's figures of now, if they are held and it
        has no prediction under them yet."""
        device = self.meta.get(digest, {}).get("device")
        figures = self.figures_now.get(device)
        identity = self.identity.get(digest)
        version = self.versions.get("outcomes")
        if figures is None or identity is None or version is None:
            return
        if self.record.prediction(identity, figures, version) is not None:
            return
        asked = list(self.waiting) + ([self.busy[0]] if self.busy is not None else [])
        if any(item[0] == "predict" and item[1] == digest and item[2] == figures for item in asked):
            return
        self._predict(digest, figures, device)

    def idle(self):
        return self.ready is not None and self.busy is None and not self.waiting

    def poll(self, wait=0.0):
        """Takes every answer the builder has given, waiting up to WAIT seconds for the first, and asks the next thing."""
        while True:
            try:
                said = self.builder.answers.get(timeout=wait) if wait > 0 else self.builder.answers.get_nowait()
            except queue.Empty:
                break
            wait = 0.0
            if said is None:
                raise BuilderEnded("the program builder ended")
            self.handle(said)
            self._next()
        self._next()

    # ------------------------------------------------------------- answers

    def _since(self):
        return None if self.noticed is None else round((time.monotonic() - self.noticed) * 1000, 1)

    def handle(self, said):
        kind = said.get("kind")
        if kind == "ready":
            self.ready = said
            self.versions = {a["name"]: a["version"] for a in said["analysers"]}
            self.goal_readers = tuple(a["name"] for a in said["analysers"] if a.get("reads_goal"))
            self.emit({"event": "builder", **{k: v for k, v in said.items() if k != "kind"}})
        elif kind == "built":
            self._built(said)
            self.busy = None
        elif kind == "program":
            self._program(said)
        elif kind == "reading":
            self._reading(said)
        elif kind == "analysed":
            self._analysed(said)
            self.busy = None
        elif kind == "held":
            self.busy = None
        elif kind == "results":
            self.on_results(said.get("id"), said)
            self.busy = None
        elif kind == "figures":
            self._figures(said)
            self.busy = None
        elif kind == "predicted":
            self._predicted(said)
            self.busy = None
        elif kind == "ranked":
            self._ranked(said)
            self.busy = None
        elif kind == "refused":
            self.emit({"event": "refused", "by": "builder", **{k: v for k, v in said.items()
                                                               if k not in ("kind", "data")}})
            failed = {"failed": f"the builder refused: {said.get('why')}"}
            if self.busy is not None and self.busy[0][0] == "results":
                self.on_results(self.busy[0][1], failed)
            elif self.busy is not None and self.busy[0][0] == "predict":
                self.on_predicted(self.busy[0][4], failed)
            elif self.busy is not None and self.busy[0][0] == "rank":
                self._rank_failed(self.busy[0][1], failed["failed"])
            elif self.busy is not None and self.busy[0][0] in ("hold", "figures"):
                # The program, or the figures, were not held: what waits on them is not asked for.
                held = self.busy[0][0]
                name = self.busy[0][1] if held == "hold" else self.busy[0][2]
                dropped = [item for item in self.waiting if (item[0] == "results" and item[2] == name) or
                           (item[0] == "predict" and item[1 if held == "hold" else 2] == name) or
                           (item[0] == "rank" and (item[1] == name if held == "hold" else name in item[2].values()))]
                self.waiting = collections.deque(item for item in self.waiting if item not in dropped)
                for item in dropped:
                    if item[0] == "results":
                        self.on_results(item[1], failed)
                    elif item[0] == "rank":
                        self._rank_failed(item[1], failed["failed"])
                    else:
                        self.on_predicted(item[4], failed)
            self.busy = None
        else:
            self.emit({"event": "unexpected", "from": "builder", "said": said})

    def _built(self, said):
        entry = said.get("entry")
        stale = self.busy is not None and self.busy[1] != self.code_version
        programs = said.pop("programs", [])
        kept = []
        build = self.record.add_build(self.root, entry, self.busy[1] if self.busy else "", said.get("how"),
                                      said.get("took_ms"), said)
        for program in programs:
            data = base64.b64decode(program.pop("data"))
            given = program.pop("pubs", None)
            try:
                digest = self.record.keep_program(data, program["sha256"])
                if given:
                    program["pubs_kept"] = self.record.keep_pubs(base64.b64decode(given), program.get("pubs_sha256"))
            except recording.RecordError as error:
                self.emit({"event": "refused", "by": "host", "entry": entry, "why": str(error)})
                continue
            program["bytes"] = len(data)
            named = program.get("where")
            program["where"] = project.place_in(named, self.busy[2] if self.busy else {})
            if named is not None and program["where"] is None:
                self.emit({"event": "refused", "by": "host", "entry": entry,
                           "why": "the builder named a place that is not one of the project's files: it is not kept"})
            self.record.add_program(build, digest, program, program["where"])
            self.meta[digest] = dict(program, entry=entry, digest=digest, files=self.busy[2] if self.busy else {})
            kept.append(digest)
        if not stale:
            self.current[entry] = None if kept else set()
            self.unread[entry] = set(kept)
            self.newest[entry] = list(kept)
            if not kept:
                self._void()
        self.emit({"event": "build", **{k: v for k, v in said.items() if k != "kind"}, "programs": kept,
                   "code_version": self.busy[1] if self.busy else None, "stale": stale,
                   "since_noticed_ms": self._since()})
        if not stale:
            for digest in reversed(kept):
                self.waiting.appendleft(("analyse", digest))

    def _program(self, said):
        digest = said["sha256"]
        self.identity[digest] = said["identity"]
        self.record.set_identity(digest, said["identity"])
        meta = self.meta.get(digest, {})
        entry = meta.get("entry")
        self.found[digest] = []
        if entry is not None:
            self.unread.get(entry, set()).discard(digest)
            if self.current.get(entry) is None:
                self.current[entry] = set()
            self.current[entry].add(said["identity"])
        self.emit({"event": "program", "digest": digest, "identity": said["identity"], "entry": entry,
                   "where": meta.get("where"), "format": meta.get("format"), "client": meta.get("client"),
                   "device": meta.get("device"), "figures": meta.get("figures"),
                   "calibration_set": meta.get("calibration_set"), "bytes": meta.get("bytes"),
                   "role": said.get("role"), "items": said.get("items"), "decoded_ms": said.get("decoded_ms")})
        if entry is not None:
            self.on_program(meta, said["identity"])

    def _reading(self, said, cached=False):
        digest = said["sha256"]
        identity = said.get("identity") or self.identity.get(digest)
        findings = said.get("findings", [])
        if "failed" not in said and identity:
            findings = self.record.add_reading(identity, said["analyser"], said["version"], said.get("took_ms"),
                                               {"reading": said.get("reading"), "findings": findings})
        self._say_reading(digest, identity, said, findings, cached)

    def _say_reading(self, digest, identity, said, findings, cached):
        # Each finding goes out with QBuddy's own headline: the line an editor shows for it before any card.
        findings = [dict(f, headline=carding.headline(f)) if isinstance(f, dict) and f.get("matters") else f
                    for f in findings]
        self.emit({"event": "reading", "digest": digest, "identity": identity, "analyser": said["analyser"],
                   "version": said["version"], "took_ms": said.get("took_ms"), "reading": said.get("reading"),
                   "failed": said.get("failed"), "findings": findings, "cached": cached})
        self.found.setdefault(digest, []).extend(
            dict(finding, identity=identity, analyser=said["analyser"], version=said["version"])
            for finding in findings)

    def _analysed(self, said):
        digest = said["sha256"]
        identity = said.get("identity") or self.identity.get(digest)
        if said.get("cached") and identity:
            for kept in self.record.readings(identity, self.versions) or []:
                self._say_reading(digest, identity, kept, kept.get("findings", []), True)
        self.emit({"event": "analysed", "digest": digest, "identity": identity, "cached": bool(said.get("cached")),
                   "failed": said.get("failed"), "since_noticed_ms": self._since()})
        if identity and not said.get("failed"):
            self.on_analysed(identity)
            if self.meta.get(digest, {}).get("entry") is not None:
                self._predict_now(digest)
        self._void()
        found = self.found.pop(digest, [])
        if identity in self.current_identities():
            for finding in found:
                if finding.get("matters"):
                    self.on_finding(finding, self.meta.get(digest, {"digest": digest}),
                                    [other for other in found if other is not finding])

    def _void(self):
        """A card is about one exact program: once no entry's newest build made it, the card is void. Not before
        every entry the goal names has been built in this watch and each of its programs read back: until then, what
        an entry makes is not known, and a card about it is not void."""
        if any(identities is None for identities in self.current.values()):
            return  # a build whose programs are not all read yet
        if self.goal is None or any(self.current.get(entry) is None or self.unread.get(entry)
                                    for entry in self.goal.run):
            return  # an entry not yet built in this watch, or a program of its build not yet read
        for card in self.record.void_cards(self.root, self.current_identities()):
            self.emit({"event": "card", "card": card, "standing": "void",
                       "why": "the code moved on: no entry's newest build makes this program"})
        self.on_current(self.current_identities())

    def _figures(self, said):
        """The builder holds figures IBM reported: what waits on them is put to be predicted."""
        _, device, figures, _, jobs = self.busy[0]
        if jobs is None:
            self.figures_now[device] = figures
            for made in self.newest.values():
                for digest in made:
                    self._predict_now(digest)
        else:
            for job, digest in jobs:
                self._predict(digest, figures, device, job)

    def _predicted(self, said):
        _, digest, figures, device, job = self.busy[0]
        identity = said.get("identity") or self.identity.get(digest)
        if "failed" not in said and identity and said.get("reading"):
            self.record.keep_prediction(identity, figures, said["version"], said["reading"])
        self.emit({"event": "predicted", "digest": digest, "identity": identity, "device": device, "figures": figures,
                   "job": job, "version": said.get("version"), "took_ms": said.get("took_ms"),
                   "reading": said.get("reading"), "failed": said.get("failed")})
        self.on_predicted(job, said)

    def current_identities(self):
        found = set()
        for identities in self.current.values():
            found |= identities or set()
        return found


class BuilderEnded(Exception):
    pass


def code_version(digests):
    """The digest of every file sent, by path: what a build ran on."""
    joined = "".join(f"{path}\0{digest}\n" for path, digest in sorted(digests.items()))
    return hashlib.sha256(joined.encode()).hexdigest()
