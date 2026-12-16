"""python -I -m qbuddy_worker ROOT

Reads requests on standard input and answers on standard output, one JSON
object per line, as protocol.md says. ROOT is the folder the project was
sent to. Ends when standard input ends.
"""

import hashlib
import json
import os
import signal
import sys
import time

from . import PROTOCOL
from .paths import where
from .readings import reading_for

# A file is read for at most this long; past it, the reading says so.
TIME_LIMIT_SECONDS = 10


class TooLong(Exception):
    pass


def _too_long(signum, frame):
    raise TooLong()


def say(message):
    sys.stdout.write(json.dumps(message, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def seen(root, request):
    path = request.get("path")
    full = where(root, path)
    if full is None:
        return {"kind": "refused", "path": path, "why": "the path is not one under the project"}
    began = time.monotonic()
    try:
        with open(full, "rb") as file:
            data = file.read()
    except OSError as error:
        return {"kind": "reading", "path": path, "sha256_host": request.get("sha256"), "here": False,
                "why": error.strerror}
    digest = hashlib.sha256(data).hexdigest()
    answer = {"kind": "reading", "path": path, "sha256_host": request.get("sha256"), "here": True,
              "sha256": digest, "same": digest == request.get("sha256"), "bytes": len(data)}
    signal.alarm(TIME_LIMIT_SECONDS)
    try:
        answer["reading"] = reading_for(path, data)
    except TooLong:
        answer["reading"] = {"type": "unread", "why": f"not read within {TIME_LIMIT_SECONDS} s"}
    except Exception as error:  # a reader's fault is a reading, not the worker's end
        answer["reading"] = {"type": "unread", "why": f"{type(error).__name__}: {str(error)[:200]}"}
    finally:
        signal.alarm(0)
    answer["took_ms"] = round((time.monotonic() - began) * 1000, 1)
    return answer


def gone(root, request):
    path = request.get("path")
    full = where(root, path)
    if full is None:
        return {"kind": "refused", "path": path, "why": "the path is not one under the project"}
    try:
        os.remove(full)
        removed = True
    except FileNotFoundError:
        removed = False
    except OSError as error:
        return {"kind": "gone", "path": path, "removed": False, "why": error.strerror}
    return {"kind": "gone", "path": path, "removed": removed}


def main():
    if len(sys.argv) != 2:
        sys.stderr.write("usage: python -I -m qbuddy_worker ROOT\n")
        return 2
    root = sys.argv[1]
    signal.signal(signal.SIGALRM, _too_long)
    began = time.monotonic()
    import qiskit  # once, here, so that no reading waits for it

    say({"kind": "ready", "protocol": PROTOCOL, "python": sys.version.split()[0], "qiskit": qiskit.__version__,
         "import_ms": round((time.monotonic() - began) * 1000), "root": root})
    for line in sys.stdin:
        if not line.strip():
            continue
        try:
            request = json.loads(line)
            if not isinstance(request, dict):
                raise ValueError("not an object")
        except ValueError:
            say({"kind": "refused", "why": "the request is not a JSON object"})
            continue
        op = request.get("op")
        if op == "seen":
            say(seen(root, request))
        elif op == "gone":
            say(gone(root, request))
        elif op == "ping":
            say({"kind": "pong", "id": request.get("id")})
        else:
            say({"kind": "refused", "why": f"no such request: {op!r}"[:200]})
    return 0


if __name__ == "__main__":
    sys.exit(main())
