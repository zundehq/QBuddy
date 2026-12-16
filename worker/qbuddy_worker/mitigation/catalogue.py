"""QBuddy's catalogue: IBM's decision table and IBM's calibration sets, read from the image, each with an expiry.

An entry past its expiry is not used: the table is then not run, and what it
would have said is said as not known, with the date it expired. Today's date
is the sandbox's clock, or the one a test gives.
"""

import datetime
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))


class Expired(Exception):
    """A catalogue past its expiry: its date, and its source."""


def _load(name):
    with open(os.path.join(HERE, name), encoding="utf-8") as file:
        return json.load(file)


def _fresh(catalogue, name, today):
    expires = datetime.date.fromisoformat(catalogue["expires"])
    today = today or datetime.date.today()
    if today > expires:
        source = catalogue.get("source", {})
        raise Expired(f"QBuddy's {name} expired on {expires.isoformat()}: it is read from "
                      f"{source.get('name', 'its source')}, read on {source.get('read', '?')}, and must be read "
                      f"again before it is used")
    return catalogue


def techniques(today=None, catalogue=None):
    """IBM's table: the catalogue of techniques, if it has not expired. Raises Expired."""
    return _fresh(catalogue or _load("techniques.json"), "table of mitigation techniques", today)


def calibrations(today=None, catalogue=None):
    """IBM's calibration sets, if their entry has not expired. Raises Expired."""
    return _fresh(catalogue or _load("calibrations.json"), "list of calibration sets", today)
