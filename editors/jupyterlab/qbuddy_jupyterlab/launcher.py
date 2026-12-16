"""QBuddy, as it came with this package: where it is, and how it is started.

The wheel carries QBuddy itself in qbuddy_jupyterlab/qbuddy/, as VS Code's extension carries it, marked by a file
named .bundled, and pip installs a `qbuddy` command that runs it. From a checkout of QBuddy's repository (the package
used where it lies, as its tests use it), the QBuddy is the checkout's own.

QBuddy is started as bin/qbuddy starts it: Python run isolated (-I), so that nothing is read from the current folder,
the environment's PYTHON* variables or the user's site packages, with the Python the Jupyter server runs on.
"""

import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
INSIDE = HERE / "qbuddy"
MARK = ".bundled"
START = "import sys; sys.path.insert(0, sys.argv.pop(1)); from qbuddy.cli import main; sys.exit(main(sys.argv[1:]))"


def root():
    """The folder of the QBuddy that came with this package, or None."""
    if (INSIDE / MARK).is_file():
        return INSIDE
    checkout = HERE.parents[2]
    if (checkout / "host" / "qbuddy" / "cli.py").is_file():
        return checkout
    return None


def command():
    """The command that runs that QBuddy, as a list, or None."""
    found = root()
    if found is None:
        return None
    return [sys.executable, "-I", "-c", START, str(found / "host")]


def main():
    """The `qbuddy` command pip installs."""
    found = command()
    if found is None:
        sys.exit("QBuddy did not come with this qbuddy-jupyterlab: install it from PyPI again")
    os.execv(found[0], found + sys.argv[1:])
