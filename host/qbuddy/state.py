"""Where QBuddy keeps what lasts on this machine: its record, its program store, and zunde's files as QBuddy runs zunde.

`$QBUDDY_STATE`, or `$XDG_DATA_HOME/qbuddy`, or `~/.local/share/qbuddy`.
Every folder QBuddy makes there can be entered by this account alone, and
every file it writes there can be read by this account alone, whatever the
umask: zunde's gateway refuses files that anyone else could change, and the
program store holds the developer's programs.
"""

import fcntl
import os
import re
import stat

DIGEST = re.compile(r"[0-9a-f]{64}")


class StateError(Exception):
    pass


def folder():
    chosen = os.environ.get("QBUDDY_STATE")
    if not chosen:
        base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
        chosen = os.path.join(base, "qbuddy")
    return private_folder(os.path.realpath(chosen))


def private_folder(path):
    """Makes the folder if it is not there, and sees that this account alone can enter it. A folder above it that is
    not there either is made the same way, this account's alone: os.makedirs would make it as the umask says, open to
    the account's group on many machines, and QBuddy runs no program from under a folder others could change."""
    missing, above = [], os.path.abspath(path)
    while not os.path.lexists(above):
        missing.append(above)
        above = os.path.dirname(above)
    for folder in reversed(missing[1:]):
        try:
            os.mkdir(folder, 0o700)
        except FileExistsError:
            pass   # made meanwhile by another qbuddy
    os.makedirs(path, mode=0o700, exist_ok=True)
    details = os.lstat(path)
    if not stat.S_ISDIR(details.st_mode) or details.st_uid != os.getuid():
        raise StateError(f"{path} is not a folder of this account's")
    if stat.S_IMODE(details.st_mode) != 0o700:
        os.chmod(path, 0o700)
    return path


def stored(store, digest):
    """The path of the file named DIGEST in STORE, a folder of files each named by the SHA-256 of its bytes. A name
    that is not a SHA-256 digest, 64 lowercase hexadecimal digits, is no file of the store's: FileNotFoundError, as for
    one that is not there. So a name that comes from outside, such as a digest in a call through zunde's gateway,
    reaches no file but the store's own, whatever it holds."""
    if not isinstance(digest, str) or not DIGEST.fullmatch(digest):
        raise FileNotFoundError("not a digest: no file of the store's has that name")
    store = os.path.realpath(store)
    path = os.path.realpath(os.path.join(store, digest))
    if not path.startswith(store + os.sep):
        raise FileNotFoundError("not a file of the store's")
    return path


def hold(name):
    """A lock on NAME in QBuddy's state, held until the handle returned is closed or this process ends, however it
    ends; None if another process holds it."""
    held = open(os.path.join(private_folder(os.path.join(folder(), "held")), name + ".lock"), "a")
    try:
        fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        held.close()
        return None
    return held


def write_private(path, data):
    """Writes the file whole, readable by this account alone, in place of any file there."""
    temporary = f"{path}.{os.getpid()}.part"
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    except BaseException:
        try:
            os.remove(temporary)
        except OSError:
            pass
        raise
