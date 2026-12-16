"""Where a path the host names leads, under the project's folder."""

import os


def where(root, path):
    """The file's place under ROOT, or None if the path would lead out of it."""
    if not isinstance(path, str) or not path or path.startswith("/") or "\\" in path or "\0" in path:
        return None
    parts = path.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return None
    full = os.path.join(root, *parts)
    real = os.path.realpath(full)
    if not real.startswith(os.path.realpath(root) + os.sep):
        return None
    return full
