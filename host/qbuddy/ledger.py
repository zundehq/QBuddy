"""The execution adapter's ledger, and the developer's settings for hardware.

**The ledger** is one SQLite file, `ledger.sqlite` in QBuddy's state folder.
The execution adapter alone writes it; the host service reads it.

| Table | One row for each |
|---|---|
| attempts | attempt of zunde's gateway to submit a job, by its reference: what it named, and what became of it |
| jobs | job IBM took: its id there, what it ran, its ceiling, its status, the QPU time it used and its results |
| usage | time IBM was asked how much of the plan's allowance is used |

An attempt is `sending` from just before the job is sent to IBM until IBM's
answer; then `submitted`, or `did_not_happen` when IBM refused or nothing
was sent. With no answer from IBM, and no job found by its tag, it is
`cannot_tell`: it may still land. Each job's results are kept in the
results store, under their digest.

**The developer's settings** are `hardware.json` in the same folder: the IBM
instance (its CRN), and the ceiling of QPU time for any 28 days, in seconds.
With no ceiling, hardware is off (decision 0003).

**The 28 days.** What a job counts for in the window is the QPU time it
used, once IBM says the figure is final; until then its whole ceiling. An
attempt that may still land counts its whole ceiling too.
"""

import functools
import hashlib
import json
import os
import re
import sqlite3
import threading
import time

from . import state

WINDOW_SECONDS = 28 * 86400
# The longest a job may run on IBM's side: three hours (IBM's guide to maximum execution time).
MOST_CEILING = 3 * 3600
CRN = re.compile(r"^crn:v1:[a-z0-9-]+:[a-z]+:quantum-computing:[a-z0-9-]+:a/[0-9A-Za-z]+:[0-9A-Za-z-]+::$")
FINAL = ("COMPLETED", "FAILED", "CANCELLED")

SCHEMA = """
CREATE TABLE IF NOT EXISTS attempts (
    attempt TEXT PRIMARY KEY, job TEXT NOT NULL, program TEXT, device TEXT, calibration_set TEXT,
    ceiling_s INTEGER, standing TEXT NOT NULL, ibm_job TEXT, at REAL NOT NULL, settled_at REAL, why TEXT);
CREATE TABLE IF NOT EXISTS jobs (
    job TEXT PRIMARY KEY, ibm_job TEXT NOT NULL UNIQUE, attempt TEXT NOT NULL, program TEXT NOT NULL,
    device TEXT NOT NULL, calibration_set TEXT, ceiling_s INTEGER NOT NULL, submitted_at REAL NOT NULL,
    status TEXT NOT NULL, status_at REAL NOT NULL, reason TEXT, usage_s REAL, usage_final INTEGER NOT NULL DEFAULT 0,
    result TEXT, result_bytes INTEGER, fetched_at REAL, looks INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS usage (
    at REAL NOT NULL, used_s REAL, allowed_s REAL, said TEXT NOT NULL);
"""
# Columns added to a ledger made before them: (table, column, type).
ADDED = (("jobs", "calibration_ran", "TEXT"),    # the calibration IBM says the job ran on
         ("jobs", "found_by_tag", "INTEGER"))    # 1 if IBM's list of jobs by the attempt's tag held it, 0 if not

# ------------------------------------------------------------- the settings


def settings_path(folder=None):
    return os.path.join(folder or state.folder(), "hardware.json")


def settings(folder=None):
    try:
        with open(settings_path(folder)) as file:
            said = json.load(file)
        return said if isinstance(said, dict) else {}
    except (OSError, ValueError):
        return {}


def set_settings(folder=None, **changes):
    now = settings(folder)
    now.update({k: v for k, v in changes.items() if v is not None})
    state.write_private(settings_path(folder), json.dumps(now, indent=1, sort_keys=True).encode())
    return now


# ---------------------------------------------------------------- the ledger


def _one_at_a_time(method):
    """One connection, used from more than one thread: one use, and one transaction, at a time."""
    @functools.wraps(method)
    def held(self, *args, **kwargs):
        with self.lock:
            return method(self, *args, **kwargs)
    return held


class Ledger:
    def __init__(self, folder=None, writer=False):
        self.folder = folder or state.folder()
        self.lock = threading.RLock()
        path = os.path.join(self.folder, "ledger.sqlite")
        self.results = state.private_folder(os.path.join(self.folder, "results"))
        self.figures = state.private_folder(os.path.join(self.folder, "figures"))
        if writer:
            try:
                os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
            except FileExistsError:
                pass   # made already, perhaps a moment ago by another watch's adapter
            self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None, timeout=10)
            try:
                self.db.execute("PRAGMA journal_mode=WAL")
                # Made and brought up to date in one transaction, as the record is: two adapters starting at once
                # would otherwise both find a column missing.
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
        else:
            if not os.path.exists(path):
                self.db = None
                return
            self.db = sqlite3.connect(f"file:{path}?mode=ro", uri=True, check_same_thread=False,
                                      isolation_level=None, timeout=10)
        self.db.row_factory = sqlite3.Row

    @_one_at_a_time
    def close(self):
        if self.db is not None:
            self.db.close()

    # ---------------------------------------------------------- attempts

    @_one_at_a_time
    def begin_attempt(self, attempt, job, program, device, calibration_set, ceiling_s):
        """('go', None) once the attempt is written as sending; else what became of it before: (standing, row)."""
        self.db.execute("BEGIN IMMEDIATE")
        try:
            row = self.db.execute("SELECT * FROM attempts WHERE attempt = ?", (attempt,)).fetchone()
            if row is not None:
                self.db.execute("COMMIT")
                return row["standing"], dict(row)
            self.db.execute("INSERT INTO attempts (attempt, job, program, device, calibration_set, ceiling_s, standing,"
                            " at) VALUES (?, ?, ?, ?, ?, ?, 'sending', ?)",
                            (attempt, job, program, device, calibration_set, ceiling_s, time.time()))
            self.db.execute("COMMIT")
            return "go", None
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    @_one_at_a_time
    def settle(self, attempt, standing, ibm_job=None, why=None):
        """What became of an attempt: submitted (with IBM's job), did_not_happen or cannot_tell."""
        now = time.time()
        self.db.execute("BEGIN IMMEDIATE")
        try:
            row = self.db.execute("SELECT * FROM attempts WHERE attempt = ?", (attempt,)).fetchone()
            self.db.execute("UPDATE attempts SET standing = ?, ibm_job = ?, settled_at = ?, why = ? WHERE attempt = ?",
                            (standing, ibm_job, now, why, attempt))
            if standing == "submitted" and row is not None:
                self.db.execute(
                    "INSERT INTO jobs (job, ibm_job, attempt, program, device, calibration_set, ceiling_s, submitted_at,"
                    " status, status_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'QUEUED', ?) ON CONFLICT(job) DO NOTHING",
                    (row["job"], ibm_job, attempt, row["program"], row["device"], row["calibration_set"],
                     row["ceiling_s"], row["at"], now))
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    @_one_at_a_time
    def promise_did_not_happen(self, attempt):
        """For an attempt the ledger has no record of: written as did_not_happen, so that it is never sent later."""
        self.db.execute("INSERT INTO attempts (attempt, job, standing, at, settled_at, why) VALUES "
                        "(?, '', 'did_not_happen', ?, ?, 'asked about before it was sent') ON CONFLICT(attempt) DO NOTHING",
                        (attempt, time.time(), time.time()))
        return self.attempt(attempt)

    @_one_at_a_time
    def attempt(self, attempt):
        if self.db is None:
            return None
        row = self.db.execute("SELECT * FROM attempts WHERE attempt = ?", (attempt,)).fetchone()
        return None if row is None else dict(row)

    @_one_at_a_time
    def attempts(self, job):
        """Every attempt to submit JOB, the oldest first."""
        if self.db is None:
            return []
        return [dict(row) for row in self.db.execute("SELECT * FROM attempts WHERE job = ? ORDER BY at", (job,))]

    @_one_at_a_time
    def unsure(self, job=None):
        """Attempts that may still land: sending or cannot_tell."""
        if self.db is None:
            return []
        sql = "SELECT * FROM attempts WHERE standing IN ('sending', 'cannot_tell')"
        rows = self.db.execute(sql + (" AND job = ?" if job else ""), (job,) if job else ()).fetchall()
        return [dict(row) for row in rows]

    # -------------------------------------------------------------- jobs

    @_one_at_a_time
    def job(self, job):
        if self.db is None:
            return None
        row = self.db.execute("SELECT * FROM jobs WHERE job = ?", (job,)).fetchone()
        return None if row is None else dict(row)

    @_one_at_a_time
    def jobs(self):
        if self.db is None:
            return []
        return [dict(row) for row in self.db.execute("SELECT * FROM jobs ORDER BY submitted_at")]

    @_one_at_a_time
    def looked(self, job, status, reason=None, usage_s=None, usage_final=False, calibration=None):
        self.db.execute("UPDATE jobs SET status = ?, status_at = ?, reason = COALESCE(?, reason), "
                        "usage_s = COALESCE(?, usage_s), usage_final = ?, calibration_ran = COALESCE(?, calibration_ran),"
                        " looks = looks + 1 WHERE job = ?",
                        (status, time.time(), reason, usage_s, 1 if usage_final else 0, calibration, job))

    @_one_at_a_time
    def found_by_tag(self, job, found):
        self.db.execute("UPDATE jobs SET found_by_tag = ? WHERE job = ?", (1 if found else 0, job))

    @_one_at_a_time
    def keep_result(self, job, data):
        digest = hashlib.sha256(data).hexdigest()
        path = state.stored(self.results, digest)
        if not os.path.exists(path):
            state.write_private(path, data)
        self.db.execute("UPDATE jobs SET result = ?, result_bytes = ?, fetched_at = ? WHERE job = ?",
                        (digest, len(data), time.time(), job))
        return digest

    @_one_at_a_time
    def note_usage(self, used_s, allowed_s, said):
        self.db.execute("INSERT INTO usage (at, used_s, allowed_s, said) VALUES (?, ?, ?, ?)",
                        (time.time(), used_s, allowed_s, json.dumps(said, sort_keys=True)))

    @_one_at_a_time
    def last_usage(self):
        if self.db is None:
            return None
        row = self.db.execute("SELECT * FROM usage ORDER BY at DESC LIMIT 1").fetchone()
        return None if row is None else dict(row)

    # ------------------------------------------------------ the 28 days

    @_one_at_a_time
    def window(self, now=None):
        """{used_s, reserved_s}: final QPU time of jobs submitted in the last 28 days, and the ceilings not yet settled."""
        if self.db is None:
            return {"used_s": 0.0, "reserved_s": 0.0}
        since = (now or time.time()) - WINDOW_SECONDS
        used = reserved = 0.0
        for row in self.db.execute("SELECT * FROM jobs WHERE submitted_at >= ?", (since,)):
            if row["usage_final"] and row["usage_s"] is not None:
                used += row["usage_s"]
            else:
                reserved += row["ceiling_s"]
        for row in self.db.execute("SELECT ceiling_s FROM attempts WHERE standing IN ('sending', 'cannot_tell') "
                                   "AND at >= ? AND ceiling_s IS NOT NULL", (since,)):
            reserved += row["ceiling_s"]
        return {"used_s": round(used, 3), "reserved_s": float(reserved)}
