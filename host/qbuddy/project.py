"""Which of the developer's files go into QBuddy's sandbox, and noticing when they change.

A file goes in if it is a plain file under the project, not in a folder that
holds tools or caches, not ignored by git when the project is a git work
tree, not larger than MAX_FILE_BYTES, and not one that may hold a secret.
A link is never followed: a link inside the project can point anywhere on
the machine. What is withheld is said, once, with why.

Nothing here reads the files but `stage`, which copies the ones to send and
takes the digest of the copy, so that the digest is of the bytes sent.
"""

import fnmatch
import hashlib
import os
import re
import shutil
import stat
import subprocess

MAX_FILE_BYTES = 32 * 1024 * 1024
MAX_FILES = 20_000
MAX_TOTAL_BYTES = 1024 * 1024 * 1024

# Folders that hold tools, caches or editors' settings, not the experiment.
SKIPPED_FOLDERS = frozenset({
    ".git", ".hg", ".svn", "__pycache__", ".ipynb_checkpoints", ".venv", "venv", ".tox", ".nox",
    "node_modules", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".idea", ".vscode", ".qiskit",
})

# Names of files that may hold a secret. They stay on the machine, whatever
# git says of them: a sandbox's content can reach a card, and a card's text
# goes to the model's provider.
SECRET_NAMES = (
    ".env", ".env.*", "*.env", ".netrc", ".pypirc", ".npmrc", "*.pem", "*.key", "*.p12", "*.pfx",
    "id_rsa*", "id_dsa*", "id_ecdsa*", "id_ed25519*", "qiskit-ibm.json", "qiskitrc", "credentials*",
    "secrets.*", "*.secret", "*.secrets", "token", "token.txt", "*.token", "*_token", "*-token",
    "*apikey*", "*api_key*", "*api-key*",
)


class ProjectError(Exception):
    pass


# A place in the project, as the builder names one: "path:line", or "path, cell N, line M" in a notebook.
PLACE = (re.compile(r"^(.*), cell (\d+), line (\d+)$"), re.compile(r"^(.*):(\d+)$"))


def place_parts(place):
    """(path, cell or None, line) of PLACE, or None if it is not one."""
    if not isinstance(place, str):
        return None
    for pattern in PLACE:
        found = pattern.match(place)
        if found is not None:
            if pattern.groups == 3:
                return found.group(1), int(found.group(2)), int(found.group(3))
            return found.group(1), None, int(found.group(2))
    return None


def place_in(place, files):
    """PLACE, if it names one of FILES, the project's files a build ran on by their paths; None if not.

    The builder runs the developer's code in the same process, so what it
    says is what that code lets it say: a place naming any other file, such
    as one outside the project, is not taken."""
    parts = place_parts(place)
    return place if parts is not None and parts[0] in files else None


def may_hold_a_secret(name):
    lowered = name.lower()
    return any(fnmatch.fnmatchcase(lowered, pattern) for pattern in SECRET_NAMES)


def _in_a_skipped_folder(relative):
    return any(part in SKIPPED_FOLDERS for part in relative.split("/")[:-1])


def _git_lists(root):
    """The files git does not ignore, relative to root, or None if root is not in a git work tree."""
    try:
        done = subprocess.run(
            # No program the repository's configuration names is run.
            ["git", "-c", "core.fsmonitor=false", "-C", root, "ls-files", "-z", "--cached", "--others",
             "--exclude-standard"],
            capture_output=True, timeout=30, stdin=subprocess.DEVNULL)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    if done.returncode != 0:
        return None
    return [name for name in done.stdout.decode("utf-8", "surrogateescape").split("\0") if name]


def _walk(root):
    for folder, folders, files in os.walk(root, followlinks=False):
        folders[:] = sorted(f for f in folders if f not in SKIPPED_FOLDERS)
        relative_folder = os.path.relpath(folder, root)
        # A link to a folder is not entered; it is named, so that it is said to be withheld.
        linked = [f for f in folders if os.path.islink(os.path.join(folder, f))]
        for name in sorted(files + linked):
            yield name if relative_folder == "." else f"{relative_folder}/{name}".replace(os.sep, "/")


class Scan:
    """One look at the project: the files to send, with what stat says of each, and what is withheld."""

    def __init__(self, files, withheld):
        self.files = files          # relative path -> (size, mtime_ns, inode, ctime_ns)
        self.withheld = withheld    # relative path -> why


def scan(root):
    listed = _git_lists(root)
    candidates = listed if listed is not None else _walk(root)
    files, withheld, total = {}, {}, 0
    for relative in candidates:
        if _in_a_skipped_folder(relative):
            continue
        name = relative.rsplit("/", 1)[-1]
        try:
            # No link is followed, at any depth.
            if any(os.path.islink(os.path.join(root, *relative.split("/")[:depth]))
                   for depth in range(1, relative.count("/") + 1)):
                withheld[relative] = "it is in a folder reached by a link"
                continue
            info = os.lstat(os.path.join(root, *relative.split("/")))
        except (FileNotFoundError, NotADirectoryError):
            continue  # gone since it was listed
        if stat.S_ISLNK(info.st_mode):
            withheld[relative] = "it is a link"
            continue
        if not stat.S_ISREG(info.st_mode):
            continue
        if may_hold_a_secret(name):
            withheld[relative] = "its name says it may hold a secret"
            continue
        if info.st_size > MAX_FILE_BYTES:
            withheld[relative] = f"it is larger than {MAX_FILE_BYTES // (1024 * 1024)} MiB"
            continue
        files[relative] = (info.st_size, info.st_mtime_ns, info.st_ino, info.st_ctime_ns)
        total += info.st_size
        if len(files) > MAX_FILES:
            raise ProjectError(f"the project has more than {MAX_FILES} files to send")
        if total > MAX_TOTAL_BYTES:
            raise ProjectError(f"the project's files come to more than {MAX_TOTAL_BYTES // (1024 ** 3)} GiB")
    return Scan(files, withheld)


def changes(before, after):
    """(changed or new, removed), each sorted, between two scans' files."""
    changed = sorted(path for path, seen in after.items() if before.get(path) != seen)
    removed = sorted(path for path in before if path not in after)
    return changed, removed


def stage(root, paths, folder):
    """Copies the files into folder/project/, as they are under root; returns the digest of each copy.

    A file that is gone by now is left out of the result."""
    digests = {}
    for relative in paths:
        source = os.path.join(root, *relative.split("/"))
        target = os.path.join(folder, "project", *relative.split("/"))
        os.makedirs(os.path.dirname(target), mode=0o700, exist_ok=True)
        digest = hashlib.sha256()
        try:
            # If the file became a link since the scan, it is not read; if it
            # became a pipe, opening it does not wait for a writer.
            descriptor = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError:
            continue
        with os.fdopen(descriptor, "rb") as reading:
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                continue
            with open(target, "wb") as writing:
                while chunk := reading.read(1024 * 1024):
                    digest.update(chunk)
                    writing.write(chunk)
        digests[relative] = digest.hexdigest()
    return digests


def remove_stage(folder):
    shutil.rmtree(folder, ignore_errors=True)
