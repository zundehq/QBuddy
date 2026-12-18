"""A stand-in for zunde as it comes inside QBuddy's packages (`bin/qbuddy zunde dist` makes the real one): the same
files by name, small, with a manifest that names each by its SHA-256, the commit QBuddy is pinned to and the session
image's name for them. Its two programs are scripts that say which they are. For both packers' tests, beside the first of them, and the host's."""

import hashlib
import json
import os
import platform
import sys
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPOSITORY / "host"))

from qbuddy import zunde  # noqa: E402

FILES = {
    "bin/gateway": "#!/bin/sh\necho \"a stand-in for zunde's gateway\"\n",
    "bin/session-runner": "#!/bin/sh\necho \"a stand-in for zunde's session runner\"\n",
    "LICENSE": "zunde's licence, in a stand-in\n",
    "sandbox/image/Dockerfile": "FROM scratch\n",
    "adapters/claude/.containerignore": "node_modules/\ndist/\n",
    "adapters/claude/package.json": "{}\n",
    "adapters/claude/package-lock.json": "{}\n",
    "adapters/claude/tsconfig.json": "{}\n",
    "adapters/claude/src/main.ts": "export {};\n",
    "adapters/claude/test/main.test.ts": "export {};\n",
}


def make(folder, needs_glibc="2.17", machine=None, commit=None):
    """Makes the stand-in in FOLDER, and returns its manifest."""
    folder = Path(folder)
    for name, text in FILES.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        os.chmod(path, 0o755 if name.startswith("bin/") else 0o644)
    manifest = {"zunde": commit or zunde.PINNED, "machine": machine or platform.machine(), "made_with": "a test",
                "needs_glibc": needs_glibc, "session_image": zunde.session_image_name(str(folder)),
                "files": {name: hashlib.sha256((folder / name).read_bytes()).hexdigest() for name in sorted(FILES)}}
    (folder / zunde.MANIFEST).write_text(json.dumps(manifest, indent=1, sort_keys=True) + "\n")
    return manifest
