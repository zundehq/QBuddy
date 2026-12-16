"""An edit a card proposes: text that occurs once in one of the project's code files, and the text to put in its place.

In a Python file, `old` must occur exactly once in the file, read as UTF-8,
and it is replaced. In a notebook, `old` must occur exactly once in all the
code cells' sources together; it is replaced in its cell, and the notebook is
written again as it was written before. A notebook that cannot be written
again to the very same bytes, unedited, is refused: written our way, an
edit to one cell would change the whole file.

The same function makes the bytes QBuddy checks in the sandbox and the bytes
written into the project on the developer's yes. Both are named by their
digest, and the file must still have the digest it had when the card was
written.
"""

import difflib
import hashlib
import json
import os
import secrets
import stat

MOST_TEXT = 20000  # characters of `old` and of `new`, as the contract allows


class EditError(Exception):
    pass


def digest(data):
    return hashlib.sha256(data).hexdigest()


def apply(path, data, old, new):
    """The file's bytes with the edit made. Raises EditError, saying why, if it cannot be made exactly."""
    if not old:
        raise EditError("the edit names no text to replace")
    if old == new:
        raise EditError("the edit replaces the text with itself")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise EditError(f"{path} is not UTF-8 text") from None
    if path.endswith(".py"):
        found = text.count(old)
        if found != 1:
            raise EditError(_count_said(path, found))
        return text.replace(old, new, 1).encode("utf-8")
    if path.endswith(".ipynb"):
        return _apply_to_notebook(path, text, old, new)
    raise EditError(f"{path} is not a Python file or a notebook")


def _count_said(path, found):
    if found == 0:
        return f"the text to replace is not in {path}"
    return f"the text to replace is in {path} {found} times, not once"


def _apply_to_notebook(path, text, old, new):
    try:
        notebook = json.loads(text)
        cells = notebook["cells"]
    except (ValueError, KeyError, TypeError):
        raise EditError(f"{path} is not a notebook") from None
    write = _writer(path, text, notebook)
    places = []
    for index, cell in enumerate(cells):
        if not isinstance(cell, dict) or cell.get("cell_type") != "code":
            continue
        source = cell.get("source", "")
        joined = "".join(source) if isinstance(source, list) else source
        places += [index] * joined.count(old)
    if len(places) != 1:
        raise EditError(_count_said(path, len(places)))
    cell = cells[places[0]]
    source = cell.get("source", "")
    joined = ("".join(source) if isinstance(source, list) else source).replace(old, new, 1)
    cell["source"] = joined.splitlines(keepends=True) if isinstance(source, list) else joined
    return write(notebook).encode("utf-8")


def _writer(path, text, notebook):
    """How the notebook was written, found by writing it again until the bytes are the same."""
    for indent in (1, 2, 4, None):
        for sort_keys in (True, False):
            for ensure_ascii in (False, True):
                for end in ("\n", ""):
                    options = {"indent": indent, "sort_keys": sort_keys, "ensure_ascii": ensure_ascii}
                    if json.dumps(notebook, **options) + end == text:
                        return lambda edited, options=options, end=end: json.dumps(edited, **options) + end
    raise EditError(f"{path} is not written as Jupyter writes a notebook, so an edit to one cell would change "
                    "the whole file; make this change by hand")


def diff(path, before, after, context=3):
    """A unified diff of the edit, for the developer to read."""
    if path.endswith(".ipynb"):
        before, after = _cells_text(before), _cells_text(after)
    else:
        before, after = before.decode("utf-8"), after.decode("utf-8")
    return "".join(difflib.unified_diff(before.splitlines(keepends=True), after.splitlines(keepends=True),
                                        fromfile=f"a/{path}", tofile=f"b/{path}", n=context))


def same_code(path, one, other):
    """Whether two versions of a file hold the same code. For a notebook: the same cells, of the same kinds, with the
    same text, in the same order; its outputs, execution counts and metadata may differ, as they do each time JupyterLab
    saves it after a run. For any other file: the same bytes."""
    if one == other:
        return True
    if not path.endswith(".ipynb"):
        return False
    try:
        return _cells(one) == _cells(other)
    except (ValueError, KeyError, AttributeError, TypeError):
        return False


def _cells(data):
    cells = []
    for cell in json.loads(data.decode("utf-8"))["cells"]:
        source = cell.get("source", "")
        cells.append((cell.get("cell_type"), "".join(source) if isinstance(source, list) else source))
    return cells


def _cells_text(data):
    notebook = json.loads(data.decode("utf-8"))
    parts = []
    for index, cell in enumerate(notebook.get("cells", [])):
        source = cell.get("source", "")
        joined = "".join(source) if isinstance(source, list) else source
        parts.append(f"# --- cell {index} ({cell.get('cell_type')}) ---\n{joined}\n")
    return "".join(parts)


# ------------------------------------------------- the project's files


def _place(root, relative):
    """The full path of RELATIVE under ROOT, through folders only, never a link. Raises EditError."""
    parts = relative.split("/") if isinstance(relative, str) else []
    if not parts or relative.startswith("/") or any(part in ("", ".", "..") for part in parts):
        raise EditError(f"{relative!r} is not a path in the project")
    folder = os.path.realpath(root)
    for part in parts[:-1]:
        folder = os.path.join(folder, part)
        if not stat.S_ISDIR(os.lstat(folder).st_mode):
            raise EditError(f"{relative}: {part} is not a folder")
    return folder, os.path.join(folder, parts[-1])


def read_from(root, relative):
    """(bytes, digest, mode) of a plain file in the project, read without following a link."""
    _, full = _place(root, relative)
    try:
        descriptor = os.open(full, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError as error:
        raise EditError(f"{relative} cannot be read: {error.strerror}") from None
    try:
        details = os.fstat(descriptor)
        if not stat.S_ISREG(details.st_mode):
            raise EditError(f"{relative} is not a plain file")
        chunks = []
        while True:
            chunk = os.read(descriptor, 1 << 20)
            if not chunk:
                break
            chunks.append(chunk)
    finally:
        os.close(descriptor)
    data = b"".join(chunks)
    return data, digest(data), stat.S_IMODE(details.st_mode)


def write_into(root, relative, before, data):
    """Writes DATA in place of the project's file, only if the file's digest is BEFORE. Raises EditError if not.

    The new bytes are written beside the file, with its mode, and put in its
    place in one step, so the file is whole whatever happens. Its digest is
    taken again just before.
    """
    folder, full = _place(root, relative)
    _, found, mode = read_from(root, relative)
    if found != before:
        raise EditError("the file has changed since the card was written")
    temporary = os.path.join(folder, f".{os.path.basename(full)}.qbuddy-{secrets.token_hex(6)}")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        view = memoryview(data)
        while view:
            view = view[os.write(descriptor, view):]
        os.fchmod(descriptor, mode)
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    try:
        if read_from(root, relative)[1] != before:
            raise EditError("the file changed while the edit was being written")
        os.replace(temporary, full)
    except BaseException:
        try:
            os.remove(temporary)
        except OSError:
            pass
        raise
    try:
        handle = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(handle)
        finally:
            os.close(handle)
    except OSError:
        pass
