"""QBuddy's host service: what runs on the developer's machine, outside every sandbox.

It uses Python's standard library and nothing else, so that it needs nothing
installed beyond Python 3.11 or later (decision 0007).
"""

from pathlib import Path

__version__ = "0.1.0.dev0"

# The repository this service was started from: its sandbox policy, its
# image recipe and its worker are read from here.
REPOSITORY = Path(__file__).resolve().parents[2]
