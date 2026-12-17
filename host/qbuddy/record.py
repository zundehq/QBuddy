"""QBuddy's record, and its program store: what QBuddy saw and said, kept on the host, outside every sandbox.

The program store keeps each program's bytes, as the builder wrote them,
under their digest, which is taken here on the host and not believed from
the sandbox. The record is one SQLite file:

| Table | One row for each |
|---|---|
| builds | run of the program builder: the entry, the code version it ran on, how it ended |
| programs | program, by digest: its identity, format, device, figures and calibration set |
| built_programs | program a build wrote down, and where in the code |
| readings | analyser's reading of a program, by identity and the analyser's version |
| findings | thing an analyser said about a program, with whether it matters |
| cards | card asked for, and what became of it |
| card_attempts | attempt of zunde's gateway to write a card, by its reference |
| proposals | edit a card proposes: the file, its digest before and after, the program the edit makes, the evidence, and the developer's answer |
| edit_attempts | attempt of zunde's gateway to write an edit into the project, by its reference |
| jobs | hardware job offered to the developer: the exact program, device, calibration set, QBuddy's estimate and the ceiling; the developer's answer; and what became of it |
| predictions | outcomes prediction of a program under the figures IBM reported for its device, by identity, the figures' digest and the analyser's version |

The edits store keeps each edited file's bytes under their digest: what is
written into the project on the developer's yes.

What the sandbox says (readings, findings, identities) is kept as it said
it: it is the sandbox's word. What is taken on the host is the digest of a
program's bytes, and when each thing happened.
"""

import hashlib
import json
import os
import functools
import sqlite3
import threading
import time

from . import state

SCHEMA = """
CREATE TABLE IF NOT EXISTS builds (
    id INTEGER PRIMARY KEY, at REAL NOT NULL, project TEXT NOT NULL, entry TEXT NOT NULL,
    code_version TEXT NOT NULL, how TEXT NOT NULL, took_ms REAL, said TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS programs (
    digest TEXT PRIMARY KEY, identity TEXT, format TEXT NOT NULL, client TEXT, device TEXT, figures TEXT,
    calibration_set TEXT, bytes INTEGER NOT NULL, first_seen REAL NOT NULL);
CREATE TABLE IF NOT EXISTS built_programs (
    build INTEGER NOT NULL REFERENCES builds(id), digest TEXT NOT NULL REFERENCES programs(digest),
    place TEXT, PRIMARY KEY (build, digest));
CREATE TABLE IF NOT EXISTS readings (
    identity TEXT NOT NULL, analyser TEXT NOT NULL, version INTEGER NOT NULL, at REAL NOT NULL,
    took_ms REAL, said TEXT NOT NULL, PRIMARY KEY (identity, analyser, version));
CREATE TABLE IF NOT EXISTS findings (
    id TEXT PRIMARY KEY, identity TEXT NOT NULL, analyser TEXT NOT NULL, version INTEGER NOT NULL,
    kind TEXT NOT NULL, item INTEGER, matters INTEGER NOT NULL, said TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS cards (
    id TEXT PRIMARY KEY, finding TEXT NOT NULL REFERENCES findings(id), digest TEXT NOT NULL,
    identity TEXT NOT NULL, project TEXT NOT NULL, asked_at REAL NOT NULL, standing TEXT NOT NULL,
    session TEXT, written_at REAL, card TEXT, attempt TEXT, why TEXT);
CREATE TABLE IF NOT EXISTS card_attempts (
    attempt TEXT PRIMARY KEY, card TEXT, outcome TEXT NOT NULL, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS proposals (
    card TEXT PRIMARY KEY REFERENCES cards(id), project TEXT NOT NULL, entry TEXT NOT NULL, file TEXT NOT NULL,
    before TEXT NOT NULL, after TEXT NOT NULL, diff TEXT NOT NULL, standing TEXT NOT NULL, at REAL NOT NULL,
    program TEXT, identity TEXT, evidence TEXT, why TEXT, answered_at REAL, applied_at REAL, landed TEXT);
CREATE TABLE IF NOT EXISTS edit_attempts (
    attempt TEXT PRIMARY KEY, card TEXT, outcome TEXT NOT NULL, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS jobs (
    job TEXT PRIMARY KEY, project TEXT NOT NULL, entry TEXT, program TEXT NOT NULL, identity TEXT,
    device TEXT NOT NULL, calibration_set TEXT NOT NULL, estimate_s REAL, estimate TEXT, ceiling_s INTEGER NOT NULL,
    standing TEXT NOT NULL, offered_at REAL NOT NULL, answered_at REAL, session TEXT, ibm_job TEXT, status TEXT,
    usage_s REAL, result TEXT, why TEXT, updated_at REAL);
CREATE TABLE IF NOT EXISTS predictions (
    identity TEXT NOT NULL, figures TEXT NOT NULL, version INTEGER NOT NULL, at REAL NOT NULL, said TEXT NOT NULL,
    PRIMARY KEY (identity, figures, version));
"""
# Columns added to a record made before them: (table, column, type).
ADDED = (("cards", "cost_usd", "REAL"),       # what the card's session cost: the harness's count, or else list price
         ("cards", "cost_from", "TEXT"),      # "harness", "list_price", "price_set" (the developer's, for a provider through the bridge) or "reserve"
         ("cards", "tokens_in", "INTEGER"),   # zunde's gateway's count of the session's tokens
         ("cards", "tokens_out", "INTEGER"),
         ("cards", "dismissed_at", "REAL"),   # when the developer dismissed the card
         ("jobs", "predicted", "TEXT"),       # the outcomes analyser's reading, and when it was filed
         ("jobs", "measured", "TEXT"),        # what the job's results measured, read in the sandbox
         ("jobs", "compared", "TEXT"),        # each item predicted beside measured (accuracy.py)
         ("jobs", "measured_at", "REAL"),
         ("jobs", "predicted_sent", "TEXT"),  # the prediction under the figures IBM reported when the job was sent
         ("jobs", "compared_sent", "TEXT"),   # each item that predicted beside measured
         ("proposals", "undone_at", "REAL"),  # when QBuddy put the file back as it was, at the developer's asking
         ("edit_attempts", "undo", "INTEGER"),  # 1 for an attempt to put the file back as it was
         ("programs", "pubs", "TEXT"))        # the digest of the PUBs the program was made from (decision 0024)


# What a proposal's standing may be, and what it may become:
#   checking -> proposed | not_proposed | void
#   proposed -> applying (the developer's yes) | declined (no) | void
#   applying -> applied | refused | proposed (the session ended without writing)
STANDINGS = ("checking", "proposed", "not_proposed", "applying", "applied", "undoing", "undone", "refused", "declined",
             "void")

# What a job's standing may be, and what it may become:
#   offered -> submitting (the developer's yes) | declined (no) | void
#   submitting -> submitted | not_submitted | offered (the session ended with
#       nothing settled: a yes asks again, and zunde's ledger makes the call
#       the same operation as before)
#   submitted -> completed | failed | cancelled (as IBM says)
JOB_STANDINGS = ("offered", "submitting", "declined", "void", "submitted", "not_submitted", "completed", "failed",
                 "cancelled")
JOB_COLUMNS = ("job", "project", "entry", "program", "identity", "device", "calibration_set", "estimate_s", "estimate",
               "ceiling_s", "standing", "offered_at", "answered_at", "session", "ibm_job", "status", "usage_s",
               "result", "why", "updated_at", "predicted", "measured", "compared", "measured_at", "predicted_sent",
               "compared_sent")


class RecordError(Exception):
    pass


def _one_at_a_time(method):
    """The record is used from the watch's loop and from the card service's thread, one use at a time."""
    @functools.wraps(method)
    def held(self, *args, **kwargs):
        with self.lock:
            return method(self, *args, **kwargs)
    return held


def finding_id(identity, analyser, version, kind, item):
    return hashlib.sha256(json.dumps([identity, analyser, version, kind, item]).encode()).hexdigest()[:20]


class Record:
    def __init__(self, folder=None):
        self.folder = folder or state.folder()
        self.programs = state.private_folder(os.path.join(self.folder, "programs"))
        self.edits = state.private_folder(os.path.join(self.folder, "edits"))
        self.given = state.private_folder(os.path.join(self.folder, "pubs"))
        path = os.path.join(self.folder, "record.sqlite")
        try:
            os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        except FileExistsError:
            pass   # made already, perhaps a moment ago by another qbuddy
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        try:
            self.db.execute("PRAGMA journal_mode=WAL")
            # Made and brought up to date in one transaction: a watch and a qbuddy command started with it on a new
            # state (an editor runs both) would otherwise both find a column missing, and the second to add it fail.
            self.db.executescript("BEGIN IMMEDIATE;\n" + SCHEMA)
            for table, column, kind in ADDED:
                if column not in {row[1] for row in self.db.execute(f"PRAGMA table_info({table})")}:
                    self.db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
            self.db.execute("COMMIT")
        except BaseException:
            if self.db.in_transaction:
                self.db.execute("ROLLBACK")
            self.db.close()
            raise

    @_one_at_a_time
    def close(self):
        self.db.close()

    # ------------------------------------------------------------ programs

    def keep_program(self, data, claimed):
        """Keeps a program's bytes under the digest taken here. Refuses bytes whose digest is not the one claimed."""
        digest = hashlib.sha256(data).hexdigest()
        if digest != claimed:
            raise RecordError(f"the builder named the program {claimed}, and its bytes are {digest}")
        path = state.stored(self.programs, digest)
        if not os.path.exists(path):
            state.write_private(path, data)
        return digest

    def program_bytes(self, digest):
        with open(state.stored(self.programs, digest), "rb") as file:
            data = file.read()
        if hashlib.sha256(data).hexdigest() != digest:
            raise RecordError(f"the program store's copy of {digest} is not those bytes")
        return data

    def keep_pubs(self, data, claimed):
        """Keeps the PUBs a program was made from (the worker's pubs.py), under their digest. Refuses others."""
        digest = hashlib.sha256(data).hexdigest()
        if digest != claimed:
            raise RecordError(f"the builder named the PUBs {claimed}, and their bytes are {digest}")
        path = state.stored(self.given, digest)
        if not os.path.exists(path):
            state.write_private(path, data)
        return digest

    def pubs_of(self, program):
        """The digest of the PUBs the program of digest PROGRAM was made from, if they are kept; else None."""
        row = self.db.execute("SELECT pubs FROM programs WHERE digest = ?", (program,)).fetchone()
        return row[0] if row else None

    def pubs_bytes(self, digest):
        """The PUBs kept under DIGEST, or None if none are."""
        try:
            with open(state.stored(self.given, digest), "rb") as file:
                data = file.read()
        except FileNotFoundError:
            return None
        if hashlib.sha256(data).hexdigest() != digest:
            raise RecordError(f"the store's copy of the PUBs {digest} is not those bytes")
        return data

    def keep_edit(self, data):
        """Keeps an edited file's bytes under their digest."""
        digest = hashlib.sha256(data).hexdigest()
        path = state.stored(self.edits, digest)
        if not os.path.exists(path):
            state.write_private(path, data)
        return digest

    def edit_bytes(self, digest):
        with open(state.stored(self.edits, digest), "rb") as file:
            data = file.read()
        if hashlib.sha256(data).hexdigest() != digest:
            raise RecordError(f"the edits store's copy of {digest} is not those bytes")
        return data

    @_one_at_a_time
    def add_build(self, project, entry, code_version, how, took_ms, said):
        cursor = self.db.execute(
            "INSERT INTO builds (at, project, entry, code_version, how, took_ms, said) VALUES (?,?,?,?,?,?,?)",
            (time.time(), project, entry, code_version, how, took_ms, json.dumps(said)))
        return cursor.lastrowid

    @_one_at_a_time
    def add_program(self, build, digest, program, place):
        self.db.execute(
            "INSERT OR IGNORE INTO programs (digest, format, client, device, figures, calibration_set, bytes,"
            " first_seen, pubs) VALUES (?,?,?,?,?,?,?,?,?)",
            (digest, program["format"], program.get("client"), program.get("device"), program.get("figures"),
             program.get("calibration_set"), program["bytes"], time.time(), program.get("pubs_kept")))
        if program.get("pubs_kept"):
            self.db.execute("UPDATE programs SET pubs = ? WHERE digest = ? AND pubs IS NULL",
                            (program["pubs_kept"], digest))
        self.db.execute("INSERT OR IGNORE INTO built_programs (build, digest, place) VALUES (?,?,?)",
                        (build, digest, place))

    @_one_at_a_time
    def built_by(self, digest):
        """(entry, place in the code) of the newest build that made a program, or None."""
        row = self.db.execute("SELECT builds.entry, built_programs.place FROM built_programs JOIN builds ON"
                              " builds.id = built_programs.build WHERE built_programs.digest = ?"
                              " ORDER BY builds.id DESC LIMIT 1", (digest,)).fetchone()
        return None if row is None else (row[0], row[1])

    @_one_at_a_time
    def set_identity(self, digest, identity):
        self.db.execute("UPDATE programs SET identity = ? WHERE digest = ?", (identity, digest))

    @_one_at_a_time
    def program(self, digest):
        row = self.db.execute("SELECT digest, identity, format, client, device, figures, calibration_set, bytes,"
                              " pubs FROM programs WHERE digest = ?", (digest,)).fetchone()
        if row is None:
            return None
        return dict(zip(("digest", "identity", "format", "client", "device", "figures", "calibration_set",
                         "bytes", "pubs"), row))

    # ------------------------------------------------------------ readings

    @_one_at_a_time
    def add_reading(self, identity, analyser, version, took_ms, said):
        """Keeps one reading and its findings; returns the findings, each with its id."""
        self.db.execute("INSERT OR REPLACE INTO readings (identity, analyser, version, at, took_ms, said)"
                        " VALUES (?,?,?,?,?,?)", (identity, analyser, version, time.time(), took_ms, json.dumps(said)))
        kept = []
        for finding in said.get("findings", []):
            named = finding_id(identity, analyser, version, finding.get("kind"), finding.get("item"))
            finding = dict(finding, id=named)
            self.db.execute("INSERT OR REPLACE INTO findings (id, identity, analyser, version, kind, item, matters,"
                            " said) VALUES (?,?,?,?,?,?,?,?)",
                            (named, identity, analyser, version, finding.get("kind"), finding.get("item"),
                             1 if finding.get("matters") else 0, json.dumps(finding)))
            kept.append(finding)
        return kept

    @_one_at_a_time
    def readings(self, identity, versions):
        """The readings kept for an identity, one for each analyser at the version given, or None if one is missing."""
        found = []
        for analyser, version in versions.items():
            row = self.db.execute("SELECT took_ms, said FROM readings WHERE identity = ? AND analyser = ? AND"
                                  " version = ?", (identity, analyser, version)).fetchone()
            if row is None:
                return None
            said = json.loads(row[1])
            said["findings"] = [dict(f, id=finding_id(identity, analyser, version, f.get("kind"), f.get("item")))
                                for f in said.get("findings", [])]
            found.append({"analyser": analyser, "version": version, "took_ms": row[0], **said})
        return found

    @_one_at_a_time
    def known_identities(self, versions, goal_readers=(), goal_key=None, most=200):
        """The newest identities that have a reading from every analyser at the version given; and, from each analyser
        that reads the goal (GOAL_READERS), one made under the goal of GOAL_KEY."""
        if not versions:
            return []
        clauses = " OR ".join("(analyser = ? AND version = ?)" for _ in versions)
        values = [part for pair in versions.items() for part in pair]
        rows = self.db.execute(f"SELECT identity FROM readings WHERE {clauses} GROUP BY identity"
                               f" HAVING COUNT(*) = ? ORDER BY MAX(at) DESC LIMIT ?",
                               values + [len(versions), most]).fetchall()
        known = [row[0] for row in rows]
        for analyser in goal_readers:
            if analyser not in versions:
                continue
            kept = []
            for identity in known:
                row = self.db.execute("SELECT said FROM readings WHERE identity = ? AND analyser = ? AND version = ?",
                                      (identity, analyser, versions[analyser])).fetchone()
                reading = (json.loads(row[0]).get("reading") or {}) if row else {}
                if reading.get("goal_key") == goal_key:
                    kept.append(identity)
            known = kept
        return known

    @_one_at_a_time
    def finding(self, named):
        row = self.db.execute("SELECT said, identity, analyser, version FROM findings WHERE id = ?",
                              (named,)).fetchone()
        if row is None:
            return None
        return dict(json.loads(row[0]), identity=row[1], analyser=row[2], version=row[3])

    # ------------------------------------------------------------ cards

    @_one_at_a_time
    def card_for(self, finding, project):
        """The latest card about FINDING asked in PROJECT, or None. A finding is about a program, and two projects
        can make the same one; but a card quotes its own project's code and edits its own project's file, so a
        project is never shown another's card."""
        row = self.db.execute("SELECT id, standing FROM cards WHERE finding = ? AND project = ?"
                              " ORDER BY asked_at DESC LIMIT 1", (finding, project)).fetchone()
        return None if row is None else {"id": row[0], "standing": row[1]}

    @_one_at_a_time
    def ask_card(self, card, finding, digest, identity, project):
        self.db.execute("INSERT INTO cards (id, finding, digest, identity, project, asked_at, standing)"
                        " VALUES (?,?,?,?,?,?, 'asked')", (card, finding, digest, identity, project, time.time()))

    @_one_at_a_time
    def card(self, card):
        row = self.db.execute("SELECT id, finding, digest, identity, project, asked_at, standing, session,"
                              " written_at, card, attempt, why, cost_usd, cost_from, tokens_in, tokens_out,"
                              " dismissed_at FROM cards WHERE id = ?", (card,)).fetchone()
        if row is None:
            return None
        named = dict(zip(("id", "finding", "digest", "identity", "project", "asked_at", "standing", "session",
                          "written_at", "card", "attempt", "why", "cost_usd", "cost_from", "tokens_in", "tokens_out",
                          "dismissed_at"), row))
        named["card"] = None if named["card"] is None else json.loads(named["card"])
        return named

    @_one_at_a_time
    def cards(self, project=None):
        """Each card, with its proposal if it has one."""
        rows = self.db.execute("SELECT id FROM cards" + (" WHERE project = ?" if project else "")
                               + " ORDER BY asked_at", (project,) if project else ()).fetchall()
        return [dict(self.card(row[0]), proposal=self.proposal(row[0])) for row in rows]

    @_one_at_a_time
    def card_spent(self, card, cost_usd, cost_from, tokens_in, tokens_out):
        self.db.execute("UPDATE cards SET cost_usd = ?, cost_from = ?, tokens_in = ?, tokens_out = ? WHERE id = ?",
                        (cost_usd, cost_from, tokens_in, tokens_out, card))

    @_one_at_a_time
    def spent_since(self, at):
        """What the cards asked for since AT cost, in US dollars, by what each card's record holds."""
        row = self.db.execute("SELECT COALESCE(SUM(cost_usd), 0) FROM cards WHERE asked_at >= ?", (at,)).fetchone()
        return float(row[0])

    @_one_at_a_time
    def dismiss_card(self, card):
        """The developer dismissed a card. Returns whether it was there to dismiss."""
        changed = self.db.execute("UPDATE cards SET dismissed_at = ? WHERE id = ? AND dismissed_at IS NULL",
                                  (time.time(), card)).rowcount
        return changed == 1

    @_one_at_a_time
    def card_session(self, card, session):
        self.db.execute("UPDATE cards SET session = ? WHERE id = ?", (session, card))

    @_one_at_a_time
    def card_ended(self, card, standing, why):
        """A card's session ended. A card already written keeps its standing."""
        self.db.execute("UPDATE cards SET standing = ?, why = ? WHERE id = ? AND standing = 'asked'",
                        (standing, why, card))

    @_one_at_a_time
    def void_cards(self, project, current):
        """Cards of the project, asked or written, about a program no longer current: void, with any proposal not yet answered.

        A card whose edit is being written or was written is not void: the code
        moved on because of it. Returns the names of the cards made void.
        """
        rows = self.db.execute(
            "SELECT cards.id, cards.identity FROM cards LEFT JOIN proposals ON proposals.card = cards.id"
            " WHERE cards.project = ? AND cards.standing IN ('asked', 'written')"
            " AND (proposals.standing IS NULL OR proposals.standing NOT IN ('applying', 'applied', 'undoing'))",
            (project,)).fetchall()
        voided = [card for card, identity in rows if identity not in current]
        for card in voided:
            self.db.execute("UPDATE cards SET standing = 'void', why = 'the code moved on' WHERE id = ?", (card,))
            self.db.execute("UPDATE proposals SET standing = 'void', why = 'the code moved on' WHERE card = ?"
                            " AND standing IN ('checking', 'proposed', 'not_proposed')", (card,))
        return voided

    @_one_at_a_time
    def write_card(self, attempt, card, written):
        """Writes a card for an attempt, once. Returns 'written', 'done before' or 'refused' with why."""
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            row = self.db.execute("SELECT outcome FROM card_attempts WHERE attempt = ?", (attempt,)).fetchone()
            if row is not None:
                return ("done before", None) if row[0] == "written" else ("refused", "the attempt was called off")
            standing = self.db.execute("SELECT standing FROM cards WHERE id = ?", (card,)).fetchone()
            if standing is None:
                return "refused", "no card of that name was asked for"
            if standing[0] != "asked":
                return "refused", f"the card is {standing[0]}"
            self.db.execute("INSERT INTO card_attempts (attempt, card, outcome, at) VALUES (?,?, 'written', ?)",
                            (attempt, card, time.time()))
            self.db.execute("UPDATE cards SET standing = 'written', written_at = ?, card = ?, attempt = ?"
                            " WHERE id = ?", (time.time(), json.dumps(written), attempt, card))
            return "written", None

    @_one_at_a_time
    def attempt(self, attempt):
        """What became of an attempt. One that is not known is called off here, so that it never happens later."""
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            row = self.db.execute("SELECT outcome FROM card_attempts WHERE attempt = ?", (attempt,)).fetchone()
            if row is None:
                self.db.execute("INSERT INTO card_attempts (attempt, card, outcome, at) VALUES (?, NULL,"
                                " 'did_not_happen', ?)", (attempt, time.time()))
                return "did_not_happen"
            return "happened" if row[0] == "written" else "did_not_happen"

    # ------------------------------------------------------------ proposals

    @_one_at_a_time
    def propose(self, card, project, entry, file, before, after, diff):
        self.db.execute("INSERT INTO proposals (card, project, entry, file, before, after, diff, standing, at)"
                        " VALUES (?,?,?,?,?,?,?, 'checking', ?)",
                        (card, project, entry, file, before, after, diff, time.time()))

    @_one_at_a_time
    def proposal(self, card):
        row = self.db.execute("SELECT card, project, entry, file, before, after, diff, standing, at, program, identity,"
                              " evidence, why, answered_at, applied_at, landed FROM proposals WHERE card = ?",
                              (card,)).fetchone()
        if row is None:
            return None
        named = dict(zip(("card", "project", "entry", "file", "before", "after", "diff", "standing", "at", "program",
                          "identity", "evidence", "why", "answered_at", "applied_at", "landed"), row))
        named["evidence"] = None if named["evidence"] is None else json.loads(named["evidence"])
        named["landed"] = None if named["landed"] is None else json.loads(named["landed"])
        return named

    @_one_at_a_time
    def proposal_checked(self, card, standing, program=None, identity=None, evidence=None, why=None):
        """The check of a proposal is done: proposed, or not, with why. Only a proposal still being checked changes."""
        cursor = self.db.execute(
            "UPDATE proposals SET standing = ?, program = ?, identity = ?, evidence = ?, why = ?"
            " WHERE card = ? AND standing = 'checking'",
            (standing, program, identity, None if evidence is None else json.dumps(evidence), why, card))
        return cursor.rowcount == 1

    @_one_at_a_time
    def answer(self, card, yes):
        """The developer's answer to a proposal, or to one whose edit was undone. Returns (True, None), or (False,
        why) if it cannot be answered now."""
        row = self.db.execute("SELECT standing FROM proposals WHERE card = ?", (card,)).fetchone()
        if row is None:
            return False, "no proposal of that name"
        if row[0] not in ("proposed", "undone"):
            return False, f"the proposal is {row[0]}"
        self.db.execute("UPDATE proposals SET standing = ?, answered_at = ? WHERE card = ?",
                        ("applying" if yes else "declined", time.time(), card))
        return True, None

    @_one_at_a_time
    def refuse_proposal(self, card, why):
        """A yes to a proposal whose file has changed since: nothing is written, and it is said why."""
        self.db.execute("UPDATE proposals SET standing = 'refused', why = ?, answered_at = ? WHERE card = ?"
                        " AND standing IN ('proposed', 'undone')", (why, time.time(), card))

    @_one_at_a_time
    def made_again(self, card, standing, before, after, diff):
        """The proposal's edit, made again on its file as it is now, which holds the same code as when it was checked:
        a notebook saved since with new outputs. Its digests and diff become the new ones. Only a proposal that still
        stands as STANDING changes; returns whether it did."""
        cursor = self.db.execute("UPDATE proposals SET before = ?, after = ?, diff = ? WHERE card = ? AND standing = ?",
                                 (before, after, diff, card, standing))
        return cursor.rowcount == 1

    @_one_at_a_time
    def undo(self, card):
        """The developer asks for an edit QBuddy wrote to be undone. Returns (True, None), or (False, why)."""
        row = self.db.execute("SELECT standing FROM proposals WHERE card = ?", (card,)).fetchone()
        if row is None:
            return False, "no proposal of that name"
        if row[0] != "applied":
            return False, f"the proposal is {row[0]}, not an edit QBuddy wrote"
        self.db.execute("UPDATE proposals SET standing = 'undoing', why = NULL WHERE card = ?", (card,))
        return True, None

    @_one_at_a_time
    def refuse_undo(self, card, why):
        """An undo that cannot be done: the edit stays, and it is said why."""
        self.db.execute("UPDATE proposals SET why = ? WHERE card = ? AND standing = 'applied'", (why, card))

    @_one_at_a_time
    def edit_session_ended(self, card, why):
        """The session that was to write the edit, or undo it, ended. If nothing was written, the proposal stands as it
        stood: proposed, or applied."""
        self.db.execute("UPDATE proposals SET standing = 'proposed', why = ? WHERE card = ? AND standing = 'applying'",
                        (why, card))
        self.db.execute("UPDATE proposals SET standing = 'applied', why = ? WHERE card = ? AND standing = 'undoing'",
                        (why, card))
        return self.proposal(card)

    @_one_at_a_time
    def landed(self, card, said):
        self.db.execute("UPDATE proposals SET landed = ? WHERE card = ?", (json.dumps(said), card))

    @_one_at_a_time
    def proposals(self, project, standing):
        rows = self.db.execute("SELECT card FROM proposals WHERE project = ? AND standing = ?",
                               (project, standing)).fetchall()
        return [row[0] for row in rows]

    @_one_at_a_time
    def start_edit_attempt(self, attempt, card, before, after):
        """Before an edit is written, or undone: 'go', or what the attempt came to before, or ('refused', why).

        An edit said yes to goes from the proposal's digest before to its
        digest after; one asked to be undone, from after to before. The
        attempt is recorded as being sent, in one transaction with the
        checks, so that a later question about it can be answered.
        """
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            row = self.db.execute("SELECT outcome FROM edit_attempts WHERE attempt = ?", (attempt,)).fetchone()
            if row is not None:
                return row[0], None
            found = self.db.execute("SELECT standing, before, after FROM proposals WHERE card = ?",
                                    (card,)).fetchone()
            why = None
            undo = found is not None and found[0] == "undoing"
            if found is None:
                why = "no proposal of that name"
            elif found[0] not in ("applying", "undoing"):
                why = f"the proposal is {found[0]}, not said yes to, nor asked to be undone"
            elif (before, after) != ((found[2], found[1]) if undo else (found[1], found[2])):
                why = "the digests are not the proposal's"
            if why is not None:
                self.db.execute("INSERT INTO edit_attempts (attempt, card, outcome, at) VALUES (?,?, 'did_not_happen', ?)",
                                (attempt, card, time.time()))
                return "refused", why
            self.db.execute("INSERT INTO edit_attempts (attempt, card, outcome, at, undo) VALUES (?,?, 'sending', ?, ?)",
                            (attempt, card, time.time(), 1 if undo else 0))
            return "go", None

    @_one_at_a_time
    def end_edit_attempt(self, attempt, card, happened, why=None):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self.db.execute("UPDATE edit_attempts SET outcome = ?, at = ? WHERE attempt = ?",
                            ("happened" if happened else "did_not_happen", time.time(), attempt))
            if happened:
                self.db.execute("UPDATE proposals SET standing = 'applied', applied_at = ?, why = NULL"
                                " WHERE card = ? AND standing = 'applying'", (time.time(), card))
                self.db.execute("UPDATE proposals SET standing = 'undone', undone_at = ?, why = NULL"
                                " WHERE card = ? AND standing = 'undoing'", (time.time(), card))
            else:
                self.db.execute("UPDATE proposals SET standing = 'refused', why = ? WHERE card = ?"
                                " AND standing = 'applying'", (why, card))
                self.db.execute("UPDATE proposals SET standing = 'applied', why = ? WHERE card = ?"
                                " AND standing = 'undoing'", (why, card))

    @_one_at_a_time
    def edit_attempt(self, attempt, written):
        """What became of an attempt to write an edit, or undo one. WRITTEN(card, undo) says whether the file now
        holds what the attempt was to write: the edit, or the file as it was before it.

        An attempt not known is called off here, so that it never happens
        later. One recorded as being sent, by a process that then stopped,
        is settled by the file: it has the edit's bytes, or it does not, and
        then never will by that attempt.
        """
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            row = self.db.execute("SELECT outcome, card, undo FROM edit_attempts WHERE attempt = ?",
                                  (attempt,)).fetchone()
            if row is None:
                self.db.execute("INSERT INTO edit_attempts (attempt, card, outcome, at) VALUES (?, NULL,"
                                " 'did_not_happen', ?)", (attempt, time.time()))
                return "did_not_happen"
            outcome, card, undo = row
            if outcome == "sending":
                outcome = "happened" if written(card, bool(undo)) else "did_not_happen"
                self.db.execute("UPDATE edit_attempts SET outcome = ? WHERE attempt = ?", (outcome, attempt))
            return outcome

    # ----------------------------------------------------------------- jobs

    @_one_at_a_time
    def offer_job(self, job, project, entry, program, identity, device, calibration_set, estimate_s, estimate,
                  ceiling_s, predicted=None):
        self.db.execute("INSERT INTO jobs (job, project, entry, program, identity, device, calibration_set, estimate_s,"
                        " estimate, ceiling_s, standing, offered_at, updated_at, predicted) VALUES"
                        " (?,?,?,?,?,?,?,?,?,?, 'offered', ?, ?, ?)",
                        (job, project, entry, program, identity, device, calibration_set, estimate_s,
                         json.dumps(estimate), ceiling_s, time.time(), time.time(),
                         None if predicted is None else json.dumps(predicted)))

    @_one_at_a_time
    def job(self, job):
        row = self.db.execute(f"SELECT {', '.join(JOB_COLUMNS)} FROM jobs WHERE job = ?", (job,)).fetchone()
        if row is None:
            return None
        named = dict(zip(JOB_COLUMNS, row))
        for column in ("estimate", "predicted", "measured", "compared", "predicted_sent", "compared_sent"):
            named[column] = None if named[column] is None else json.loads(named[column])
        return named

    @_one_at_a_time
    def jobs(self, project=None, standings=None):
        sql = "SELECT job FROM jobs WHERE 1 = 1"
        given = []
        if project is not None:
            sql += " AND project = ?"
            given.append(project)
        if standings:
            sql += f" AND standing IN ({', '.join('?' for _ in standings)})"
            given += list(standings)
        return [self.job(row[0]) for row in self.db.execute(sql + " ORDER BY offered_at", given).fetchall()]

    @_one_at_a_time
    def answer_job(self, job, yes):
        """The developer's answer to a job offered. Returns (True, None), or (False, why).

        A job unsettled (sent, and not known to have reached IBM) takes a yes again: zunde then asks what became of
        it, and sends it only if it never reached IBM. A no does not settle it."""
        row = self.db.execute("SELECT standing FROM jobs WHERE job = ?", (job,)).fetchone()
        if row is None:
            return False, "no job of that name"
        if row[0] == "unsettled" and not yes:
            return False, ("the job was sent and may have reached IBM, so a no cannot call it off; "
                           f"`settle {job}` asks what became of it")
        if row[0] not in ("offered", "unsettled"):
            return False, f"the job is {row[0]}"
        self.db.execute("UPDATE jobs SET standing = ?, answered_at = ?, why = NULL, updated_at = ? WHERE job = ?",
                        ("submitting" if yes else "declined", time.time(), time.time(), job))
        return True, None

    @_one_at_a_time
    def job_session_ended(self, job, outcome, session, why, ibm_job=None):
        """The session that was to submit the job ended: submitted, not_submitted, unsettled (it was sent, and what
        became of it is not known), or offered again with why (nothing was sent)."""
        standing = {"done": "submitted", "failed": "not_submitted", "denied": "not_submitted",
                    "unresolved": "unsettled"}.get(outcome, "offered")
        self.db.execute("UPDATE jobs SET standing = ?, session = ?, ibm_job = COALESCE(?, ibm_job), why = ?,"
                        " updated_at = ? WHERE job = ? AND standing = 'submitting'",
                        (standing, session, ibm_job, why, time.time(), job))
        return self.job(job)

    @_one_at_a_time
    def job_settled(self, job, standing, session, why, ibm_job=None):
        """What asking about a job sent and not known to have reached IBM found: submitted, not_submitted, or still
        unsettled. A job being submitted again on a second yes is left to that."""
        self.db.execute("UPDATE jobs SET standing = ?, session = COALESCE(?, session), ibm_job = COALESCE(?, ibm_job),"
                        " why = ?, updated_at = ? WHERE job = ? AND standing IN ('unsettled', 'offered')",
                        (standing, session, ibm_job, why, time.time(), job))
        return self.job(job)

    @_one_at_a_time
    def job_seen(self, job, status, usage_s=None, result=None, why=None):
        """What IBM says of a submitted job, as the adapter's ledger keeps it."""
        final = {"COMPLETED": "completed", "FAILED": "failed", "CANCELLED": "cancelled"}.get(status)
        self.db.execute("UPDATE jobs SET status = ?, usage_s = COALESCE(?, usage_s), result = COALESCE(?, result),"
                        " why = COALESCE(?, why), standing = COALESCE(?, standing), updated_at = ? WHERE job = ? AND"
                        " standing IN ('submitted', 'completed', 'failed', 'cancelled')",
                        (status, usage_s, result, why, final, time.time(), job))
        return self.job(job)

    @_one_at_a_time
    def job_measured(self, job, measured, compared, predicted=None):
        """What a completed job's results measured, read in the sandbox, and each item beside its prediction. A job
        offered with no prediction gets PREDICTED, if one is given, filed now."""
        self.db.execute("UPDATE jobs SET measured = ?, compared = ?, measured_at = COALESCE(measured_at, ?),"
                        " predicted = COALESCE(predicted, ?),"
                        " updated_at = ? WHERE job = ? AND standing = 'completed'",
                        (json.dumps(measured), json.dumps(compared), time.time(),
                         None if predicted is None else json.dumps(predicted), time.time(), job))
        return self.job(job)

    @_one_at_a_time
    def unpredicted_sent_jobs(self):
        """Completed jobs, of any project, whose results were read and which have no prediction under the figures IBM
        reported when they were sent."""
        rows = self.db.execute("SELECT job FROM jobs WHERE standing = 'completed' AND measured IS NOT NULL AND"
                               " predicted_sent IS NULL ORDER BY offered_at").fetchall()
        return [row[0] for row in rows]

    @_one_at_a_time
    def job_predicted_sent(self, job, predicted, compared):
        """A job's prediction under the figures IBM reported when it was sent, and each item of it beside measured."""
        self.db.execute("UPDATE jobs SET predicted_sent = ?, compared_sent = ?, updated_at = ? WHERE job = ?",
                        (json.dumps(predicted), json.dumps(compared), time.time(), job))
        return self.job(job)

    @_one_at_a_time
    def keep_prediction(self, identity, figures, version, reading):
        """The outcomes analyser's prediction for the program of IDENTITY under FIGURES, the digest of what IBM
        reported for its device."""
        self.db.execute("INSERT OR REPLACE INTO predictions (identity, figures, version, at, said) VALUES (?, ?, ?, ?, ?)",
                        (identity, figures, version, time.time(), json.dumps(reading)))

    @_one_at_a_time
    def prediction(self, identity, figures, version):
        """The prediction kept for the program of IDENTITY under FIGURES, or None."""
        row = self.db.execute("SELECT said FROM predictions WHERE identity = ? AND figures = ? AND version = ?",
                              (identity, figures, version)).fetchone()
        return None if row is None else json.loads(row[0])

    @_one_at_a_time
    def unmeasured_jobs(self):
        """Completed jobs, of any project, whose results are kept and not yet read."""
        rows = self.db.execute("SELECT job FROM jobs WHERE standing = 'completed' AND result IS NOT NULL AND"
                               " measured IS NULL ORDER BY offered_at").fetchall()
        return [row[0] for row in rows]

    @_one_at_a_time
    def uncompared_jobs(self, identity):
        """Completed jobs of the program of IDENTITY whose results were read before any prediction of it was kept."""
        rows = self.db.execute("SELECT job FROM jobs WHERE identity = ? AND standing = 'completed' AND measured IS NOT"
                               " NULL AND predicted IS NULL ORDER BY offered_at", (identity,)).fetchall()
        return [row[0] for row in rows]

    @_one_at_a_time
    def measured_of(self, identity):
        """The completed jobs of the program of IDENTITY whose results were read, oldest first."""
        rows = self.db.execute("SELECT job FROM jobs WHERE identity = ? AND standing = 'completed' AND measured IS NOT"
                               " NULL ORDER BY measured_at", (identity,)).fetchall()
        return [self.job(row[0]) for row in rows]

    @_one_at_a_time
    def parent_of(self, identity):
        """The program an applied card's edit changed into the program of IDENTITY: (card, its identity), or None."""
        row = self.db.execute("SELECT p.card, c.identity FROM proposals p JOIN cards c ON c.id = p.card WHERE"
                              " p.identity = ? AND p.standing = 'applied' AND c.identity != ? ORDER BY p.applied_at"
                              " DESC LIMIT 1", (identity, identity)).fetchone()
        return None if row is None else (row[0], row[1])

    @_one_at_a_time
    def technique_of(self, identity):
        """The analyser and finding behind the applied card whose edit made the program of IDENTITY, or None."""
        row = self.db.execute("SELECT f.analyser, f.kind FROM proposals p JOIN cards c ON c.id = p.card"
                              " JOIN findings f ON f.id = c.finding WHERE p.identity = ? AND p.standing = 'applied'"
                              " ORDER BY p.applied_at DESC LIMIT 1", (identity,)).fetchone()
        return None if row is None else f"{row[0]}/{row[1]}"

    @_one_at_a_time
    def void_jobs(self, project, current):
        """Jobs offered and not yet answered, about a program no longer current: void. Returns their names."""
        rows = self.db.execute("SELECT job, identity FROM jobs WHERE project = ? AND standing = 'offered'",
                               (project,)).fetchall()
        voided = [job for job, identity in rows if identity not in current]
        for job in voided:
            self.db.execute("UPDATE jobs SET standing = 'void', why = 'the code moved on', updated_at = ? WHERE job = ?",
                            (time.time(), job))
        return voided
