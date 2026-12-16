"""qbuddy.toml as QBuddy's goal form reads and writes it: what it says, as written, with each problem where it is;
the program files in the project; and the developer's changes, written so that only the lines that change do.

The form is the developer's own hand on their own file, as their editor is: it is written here, on the developer's
machine, not through zunde, which carries what a model proposes. What is to be written is first read back: it must
say exactly what was asked and nothing else differently, and be a goal QBuddy takes; else nothing is written.
"""

import datetime
import difflib
import hashlib
import json
import os
import re
import tempfile
import tomllib

from . import goal as goals

TABLES = ("goal", "build")
ORDER = {"goal": list(goals._GOAL), "build": list(goals._BUILD)}
HEADER = re.compile(r"^\s*\[\s*([A-Za-z0-9_-]+)\s*\]\s*(?:#.*)?$")
KEY = re.compile(r"^(\s*)([A-Za-z0-9_-]+)\s*=")
MOST_SPAN = 2000                 # the lines one value may take
MOST_BYTES = 256 * 1024          # the largest qbuddy.toml the form edits
MOST_WIDE = 100                  # a list wider than this is written one item a line
NEW = ("# What QBuddy reads this folder's programs for. Change it here, or from QBuddy's goal form: your comments "
       "stay.\n[goal]\n\n[build]\n")
UNREADABLE = "change it in the file"

# The program files the form offers: .py and .ipynb files under the project, not in a hidden folder, a virtual
# environment or a cache, at most MOST_FILES of them and MOST_DEPTH folders down. Each is looked at, not run: for
# whether it uses Qiskit, the device it names, and the primitive it makes.
SKIPPED = {"__pycache__", "node_modules", "site-packages"}
MOST_FILES = 200
MOST_DEPTH = 4
MOST_LOOKED_AT = 1024 * 1024
NAMED_DEVICE = re.compile(r"""\.backend\(\s*(?:name\s*=\s*)?["'](ibm_[a-z0-9_]{1,60})["']""")
PRIMITIVE = re.compile(r"\b(Sampler|Estimator)(?:V2)?\s*\(")
QISKIT = re.compile(r"\bqiskit")


class Refused(Exception):
    """Changes QBuddy did not write: the words say why, and PROBLEMS are the goal's, if those were why."""

    def __init__(self, why, problems=()):
        super().__init__(why)
        self.problems = list(problems)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def _jsonable(value):
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_jsonable(v) for v in value]
    if isinstance(value, (datetime.date, datetime.time)):
        return value.isoformat()
    return value


def _end(lines, start):
    """The line after the value that begins on line START: the fewest lines from START that read as TOML."""
    for end in range(start + 1, min(len(lines), start + MOST_SPAN) + 1):
        try:
            tomllib.loads("\n".join(lines[start:end]))
            return end
        except tomllib.TOMLDecodeError:
            continue
    return start + 1


def _layout(lines):
    """Where each plain table is, and each `key = value` in it: {table: {header, keys: {key: (start, end)}, last,
    indent}}. A value is skipped whole, so that a line inside a string is not taken for a table."""
    tables, current, at = {}, None, 0
    while at < len(lines):
        line = lines[at]
        header = HEADER.match(line)
        if header:
            current = header.group(1) if header.group(1) not in tables else None
            if current is not None:
                tables[current] = {"header": at, "keys": {}, "last": at, "indent": None}
            at += 1
            continue
        if line.lstrip().startswith("["):
            current = None       # [[an array of tables]], or [a.dotted] one: not one the form edits
            at += 1
            continue
        key = KEY.match(line)
        if key:
            end = _end(lines, at)
            if current is not None:
                place = tables[current]
                place["keys"].setdefault(key.group(2), (at, end))
                place["last"] = end - 1
                if place["indent"] is None:
                    place["indent"] = key.group(1)
            at = end
            continue
        at += 1
    return tables


def _comment(line):
    """The comment after a one-line value, with the space before it: ('  ', '# why'), or None."""
    key = KEY.match(line)
    rest = line[key.end():]
    for at, letter in enumerate(rest):
        if letter != "#":
            continue
        try:
            tomllib.loads("x =" + rest[:at])
        except tomllib.TOMLDecodeError:
            continue
        before = rest[:at]
        return before[len(before.rstrip()):] or " ", rest[at:]
    return None


def _toml(value):
    if isinstance(value, bool):
        raise Refused("a setting of the goal is never true or false")
    if isinstance(value, str):
        return json.dumps(value)          # a TOML basic string: the same escapes
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        said = repr(value)
        return said if any(letter in said for letter in ".en") else said + ".0"
    if isinstance(value, datetime.date):
        return value.isoformat()
    if isinstance(value, list):
        return "[" + ", ".join(_toml(item) for item in value) + "]"
    raise Refused(f"{value!r} is not a value the goal takes")


def _edit(lines, table, key, value):
    """LINES with TABLE.KEY set to VALUE, or taken away with None: the key's own lines alone change."""
    place = _layout(lines).get(table)
    if place is None:
        if value is None:
            return lines
        return lines + ([""] if lines and lines[-1].strip() else []) + [f"[{table}]", f"{key} = {_toml(value)}"]
    span = place["keys"].get(key)
    if value is None:
        return lines if span is None else lines[:span[0]] + lines[span[1]:]
    indent = place["indent"] or ""
    one = f"{key} = {_toml(value)}"
    if span is None:
        at = place["last"] + 1
        return lines[:at] + [indent + one] + lines[at:]
    start, end = span
    indent = KEY.match(lines[start]).group(1)
    if isinstance(value, list) and (end - start > 1 or len(one) > MOST_WIDE):
        written = [f"{indent}{key} = ["] + [f"{indent}    {_toml(item)}," for item in value] + [f"{indent}]"]
    else:
        comment = _comment(lines[start]) if end - start == 1 else None
        written = [indent + one + ("".join(comment) if comment else "")]
    return lines[:start] + written + lines[end:]


def _looks_like(table, key):
    """The setting of TABLE that KEY, a word QBuddy does not know there, looks like, misspelt; or None."""
    close = difflib.get_close_matches(key, ORDER[table], 1, 0.7) if table in ORDER else []
    return close[0] if close else None


def _rename(lines, table, old, new, value):
    """LINES with TABLE.OLD, a misspelt setting, written in its place as NEW = VALUE, with its comment."""
    start, end = _layout(lines)[table]["keys"][old]
    indent = KEY.match(lines[start]).group(1)
    comment = _comment(lines[start]) if end - start == 1 else None
    return lines[:start] + [f"{indent}{new} = {_toml(value)}" + ("".join(comment) if comment else "")] + lines[end:]


def _problems(text, problems):
    """Each problem of the goal, where it is: {says, line, key, looks_like}. LINE counts from 1; LOOKS_LIKE is the
    setting a word not known looks like, misspelt."""
    places = _layout(text.splitlines()) if text is not None else {}
    found = []
    for says in problems:
        said = {"says": says, "line": None, "key": None, "looks_like": None}
        setting = re.match(r"^(goal|build)\.([A-Za-z0-9_-]+)\b", says)
        table = re.match(r"^\[([^\]]+)\] is not a table", says)
        if setting:
            table_name, key = setting.groups()
            said["key"] = f"{table_name}.{key}"
            span = places.get(table_name, {}).get("keys", {}).get(key)
            said["line"] = None if span is None else span[0] + 1
            if "is not a setting QBuddy knows" in says:
                close = _looks_like(table_name, key)
                said["looks_like"] = f"{table_name}.{close}" if close else None
        elif table and table.group(1) in places:
            said["line"] = places[table.group(1)]["header"] + 1
        else:
            line = re.search(r"at line (\d+)", says)
            said["line"] = int(line.group(1)) if line else None
        found.append(said)
    return found


def _comments(text):
    """The comment written after each one-line setting: {"goal.want": "# why"}. A changed setting keeps its comment,
    and the form says so, since the comment may no longer say what the setting does."""
    lines = text.splitlines()
    found = {}
    for table, place in _layout(lines).items():
        for key, (start, end) in place["keys"].items():
            comment = _comment(lines[start]) if table in TABLES and end - start == 1 else None
            if comment:
                found[f"{table}.{key}"] = comment[1]
    return found


def _editable(text, data):
    """None if the form can change the goal and the build as the file writes them, else why not."""
    places = _layout(text.splitlines())
    for table in TABLES:
        written = data.get(table)
        if written is None:
            continue
        if not isinstance(written, dict) or table not in places or set(written) - set(places[table]["keys"]):
            return (f"{goals.FILE} writes [{table}] in a way the form does not change, such as {table}.key = … or "
                    f"{table} = {{…}}: {UNREADABLE}")
    return None


def _read_raw(path):
    with open(path, "rb") as file:
        raw = file.read(MOST_BYTES + 1)
    if len(raw) > MOST_BYTES:
        raise Refused(f"{goals.FILE} is larger than {MOST_BYTES // 1024} KiB: {UNREADABLE}")
    return raw


def described(root):
    """What the form shows: the goal file as written, the goal QBuddy takes from it, its problems, and the program
    files of the project."""
    root = os.path.realpath(root)
    path = os.path.join(root, goals.FILE)
    files, more = program_files(root)
    said = {"project": root, "file": goals.FILE, "exists": False, "digest": None, "written": None, "goal": None,
            "problems": [], "comments": {}, "editable": True, "why_not": None, "files": files, "more_files": more}
    if os.path.islink(path):
        return said | {"exists": True, "editable": False, "why_not": f"{goals.FILE} is a link: {UNREADABLE}"}
    try:
        raw = _read_raw(path)
    except FileNotFoundError:
        return said
    except (OSError, Refused) as error:
        return said | {"exists": True, "editable": False, "why_not": str(error),
                       "problems": _problems(None, [f"{goals.FILE} cannot be read: {error}"])}
    said |= {"exists": True, "digest": digest(raw)}
    try:
        text = raw.decode("utf-8")
        data = tomllib.loads(text)
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        why = f"{goals.FILE} cannot be read: {error}"
        return said | {"editable": False, "why_not": f"{why}; {UNREADABLE}", "problems": _problems(None, [why])}
    goal, problems = goals.check(data)
    why_not = _editable(text, data)
    return said | {"written": {t: _jsonable(data[t]) for t in TABLES if isinstance(data.get(t), dict)},
                   "goal": None if goal is None else goal.as_dict(), "problems": _problems(text, problems),
                   "comments": _comments(text), "editable": why_not is None, "why_not": why_not}


def _wanted(changes):
    """The changes the form sent, checked: [(table, key, value or None)], in the order the goal lists its settings."""
    if not isinstance(changes, dict) or set(changes) - {"goal", "build", "drop"}:
        raise Refused('the changes are {"goal": {…}, "build": {…}, "drop": ["goal.key", …]}')
    wanted = []
    for name in changes.get("drop") or ():
        parts = name.split(".") if isinstance(name, str) else ()
        if len(parts) != 2 or parts[0] not in TABLES or not re.match(r"^[A-Za-z0-9_-]+$", parts[1]):
            raise Refused(f"{name!r} is not a setting to take away, such as goal.acuracy")
        wanted.append((parts[0], parts[1], None))
    for table in TABLES:
        given = changes.get(table) or {}
        if not isinstance(given, dict):
            raise Refused(f"the changes to [{table}] are a JSON object")
        for key in given:
            if key not in ORDER[table]:
                raise Refused(f"{table}.{key} is not a setting QBuddy knows")
        for key in ORDER[table]:
            if key not in given:
                continue
            value = given[key]
            if value is not None and key == "deadline":
                try:
                    value = datetime.date.fromisoformat(value) if isinstance(value, str) else value
                except ValueError:
                    raise Refused("goal.deadline is a date, such as 2027-02-01") from None
            if value is not None and key == "accuracy" and isinstance(value, int) and not isinstance(value, bool):
                value = float(value)
            kind = goals._GOAL.get(key) if table == "goal" else goals._BUILD.get(key)
            if value is not None and (not isinstance(value, kind) or isinstance(value, bool)):
                raise Refused(f"{table}.{key} must be {kind.__name__.replace('str', 'text')}")
            if key == "run" and value is not None and not all(isinstance(item, str) for item in value):
                raise Refused("build.run is a list of file names")
            wanted.append((table, key, value))
    return wanted


def write(root, changes, expected):
    """Writes the form's CHANGES to the project's goal file, made from NEW if there is none: only if the file is as
    the form read it (EXPECTED, its digest, or 'none' for no file), and only if what is written reads back as exactly
    what was asked, and as a goal QBuddy takes. Returns (what the form shows now, the settings changed); Refused
    says why not, and nothing is written."""
    root = os.path.realpath(root)
    if not os.path.isdir(root):
        raise Refused(f"{root} is not a folder")
    path = os.path.join(root, goals.FILE)
    if os.path.islink(path):
        raise Refused(f"{goals.FILE} is a link: {UNREADABLE}")
    wanted = _wanted(changes)
    try:
        raw = _read_raw(path)
        mode = os.stat(path).st_mode & 0o7777
    except FileNotFoundError:
        raw, mode = None, None
    except OSError as error:
        raise Refused(f"{goals.FILE} cannot be read: {error}") from None
    now = "none" if raw is None else digest(raw)
    if expected != now:
        raise Refused(f"{goals.FILE} has changed since the form read it: open the form again" if raw is not None
                      and expected != "none" else
                      f"{goals.FILE} was made since the form read it: open the form again" if raw is not None else
                      f"{goals.FILE} is gone since the form read it: open the form again")
    try:
        text = NEW if raw is None else raw.decode("utf-8")
        data = tomllib.loads(text)
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as error:
        raise Refused(f"{goals.FILE} cannot be read: {error}; {UNREADABLE}") from None
    why_not = _editable(text, data)
    if why_not:
        raise Refused(why_not)
    ending = "\r\n" if "\r\n" in text else "\n"   # the file's line ending, kept
    lines = text.splitlines()
    intended = {k: (dict(v) if isinstance(v, dict) else v) for k, v in data.items()}
    changed = []
    # A misspelt setting taken away, and the one it looks like set where there is none: the line is mended in its
    # place, with its comment.
    setting = {(table, key): value for table, key, value in wanted if value is not None}
    for table, key, value in list(wanted):
        meant = _looks_like(table, key) if value is None else None
        written = data.get(table, {})
        if (meant is None or key not in written or key in ORDER[table] or meant in written
                or (table, meant) not in setting):
            continue
        wanted = [w for w in wanted if w[:2] not in ((table, key), (table, meant))]
        intended[table].pop(key)
        intended[table][meant] = setting[(table, meant)]
        lines = _rename(lines, table, key, meant, setting[(table, meant)])
        changed += [f"{table}.{key}", f"{table}.{meant}"]
    for table, key, value in wanted:
        before = data.get(table, {}).get(key)
        if value == before and type(value) is type(before):
            continue
        if value is None:
            if table in intended:
                intended[table].pop(key, None)
        else:
            intended.setdefault(table, {})[key] = value
        lines = _edit(lines, table, key, value)
        changed.append(f"{table}.{key}")
    if raw is not None and not changed:
        return described(root), []
    written = ending.join(lines) + ending
    try:
        after = tomllib.loads(written)
    except tomllib.TOMLDecodeError:
        after = None
    if after != intended:
        raise Refused(f"the form could not write that without changing what else {goals.FILE} says: {UNREADABLE}")
    _, problems = goals.check(after)
    if problems:
        raise Refused("the goal would not be one QBuddy takes: " + "; ".join(problems), _problems(written, problems))
    _replace(path, written, mode, now)
    return described(root), changed


def _replace(path, text, mode, expected):
    """Writes TEXT in place of PATH at once, with its mode, or one the umask allows for a new file: a reader sees the
    old file or the new one, never a part."""
    if mode is None:
        mask = os.umask(0)
        os.umask(mask)
        mode = 0o666 & ~mask
    handle, temporary = tempfile.mkstemp(prefix=".qbuddy.toml.", dir=os.path.dirname(path))
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(text.encode("utf-8"))
        os.chmod(temporary, mode)
        try:
            now = digest(_read_raw(path))
        except FileNotFoundError:
            now = "none"
        if now != expected:
            raise Refused(f"{goals.FILE} changed while it was being written: open the form again")
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def _looked_at(path, relative):
    """A program file, looked at and not run: {path, kind, qiskit, device, primitive}."""
    kind = "notebook" if relative.endswith(".ipynb") else "script"
    found = {"path": relative, "kind": kind, "qiskit": False, "device": None, "primitive": None}
    try:
        with open(path, "rb") as file:
            text = file.read(MOST_LOOKED_AT).decode("utf-8", "replace")
    except OSError:
        return found
    if kind == "notebook":
        try:
            cells = json.loads(text).get("cells", [])
            text = "\n".join("".join(c["source"]) if isinstance(c.get("source"), list) else str(c.get("source", ""))
                             for c in cells if isinstance(c, dict) and c.get("cell_type") == "code")
        except (ValueError, AttributeError, TypeError, KeyError):
            pass
    device = NAMED_DEVICE.search(text)
    primitive = PRIMITIVE.search(text)
    return found | {"qiskit": bool(QISKIT.search(text)), "device": device.group(1) if device else None,
                    "primitive": primitive.group(1) if primitive else None}


def program_files(root):
    """([each program file the form offers], whether there were more than MOST_FILES)."""
    found = []
    for folder, folders, names in os.walk(root):
        depth = 0 if folder == root else os.path.relpath(folder, root).count(os.sep) + 1
        folders[:] = sorted(f for f in folders if depth < MOST_DEPTH and not f.startswith(".") and f not in SKIPPED
                            and not os.path.islink(os.path.join(folder, f))
                            and not os.path.exists(os.path.join(folder, f, "pyvenv.cfg")))
        for name in sorted(names):
            path = os.path.join(folder, name)
            relative = os.path.relpath(path, root).replace(os.sep, "/")
            if name.startswith(".") or not goals._an_entry(relative) or os.path.islink(path):
                continue
            if len(found) == MOST_FILES:
                return found, True
            found.append(_looked_at(path, relative))
    return found, False
