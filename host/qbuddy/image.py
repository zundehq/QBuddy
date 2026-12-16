"""QBuddy's sandbox image: its name, and how it is built.

The name is a digest of everything the image is built from: the recipe, the
pinned requirements and the worker's code and data. So a checkout names
exactly one image, and the host service refuses to run with any other. The
worker's documents are not in the image, and a change to one changes no name.
"""

import hashlib
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import REPOSITORY

RECIPE = REPOSITORY / "sandbox" / "Containerfile"
REQUIREMENTS = REPOSITORY / "sandbox" / "requirements.txt"
WORKER = REPOSITORY / "worker" / "qbuddy_worker"
REPOSITORY_NAME = "localhost/qbuddy-sandbox"


def _worker_files():
    return sorted(path for path in WORKER.rglob("*")
                  if path.is_file() and "__pycache__" not in path.parts and path.suffix not in (".pyc", ".md"))


def inputs():
    """Each input as (its path in the build context, its file)."""
    yield "Containerfile", RECIPE
    yield "requirements.txt", REQUIREMENTS
    for path in _worker_files():
        yield str(Path("worker") / path.relative_to(WORKER.parent)), path


def name():
    digest = hashlib.sha256()
    for place, path in inputs():
        digest.update(place.encode() + b"\0" + hashlib.sha256(path.read_bytes()).hexdigest().encode() + b"\n")
    return f"{REPOSITORY_NAME}:{digest.hexdigest()[:12]}"


def exists(image):
    return subprocess.run(["podman", "image", "exists", image]).returncode == 0


def build():
    """Builds the image from a copy of exactly its inputs, and returns its name."""
    image = name()
    with tempfile.TemporaryDirectory(prefix="qbuddy-image-") as context:
        for place, path in inputs():
            target = Path(context) / place
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
        done = subprocess.run(["podman", "build", "--pull=missing", "-t", image, "-f",
                               str(Path(context) / "Containerfile"), context])
    if done.returncode != 0:
        raise SystemExit(f"the image {image} could not be built")
    return image
