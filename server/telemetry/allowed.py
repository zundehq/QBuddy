"""Writes the telemetry server's copy of the allow-list, in worker.js, from host/qbuddy/telemetry.py.

    python3 -I server/telemetry/allowed.py

Run it after a change to what telemetry keeps; tests/host/test_telemetry.py checks that the two are the same.
"""

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "host"))

from qbuddy import telemetry  # noqa: E402

BLOCK = re.compile(r"(// ALLOWED begins[^\n]*\n)const ALLOWED = .*?;\n(// ALLOWED ends\.)", re.S)


def written(text):
    """worker.js's text, with ALLOWED as telemetry.allowed() says."""
    block = "const ALLOWED = " + json.dumps(telemetry.allowed(), indent=2) + ";\n"
    found = BLOCK.search(text)
    if found is None:
        raise SystemExit("worker.js has no ALLOWED block")
    return text[:found.start()] + found.group(1) + block + found.group(2) + text[found.end():]


def in_worker(text):
    """The ALLOWED that worker.js holds."""
    found = re.search(r"const ALLOWED = (.*?);\n// ALLOWED ends\.", text, re.S)
    return json.loads(found.group(1)) if found else None


if __name__ == "__main__":
    worker = HERE / "worker.js"
    worker.write_text(written(worker.read_text()))
    print(f"wrote ALLOWED in {worker}")
