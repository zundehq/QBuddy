"""The developer's goal, as the project's `qbuddy.toml` states it.

    [goal]
    device = "ibm_fez"        # the device the programs are for, as IBM names it
    accuracy = 0.05           # the largest error the developer accepts in a measured value
    budget_resource_units = 0 # what the developer will spend, at most
    deadline = 2027-02-01     # by when
    want = "apply"            # "apply" a technique, or "learn" it

    [build]
    run = ["bell.py", "notebooks/mirror.ipynb"]  # the files the program builder runs
    time_limit_seconds = 30                      # how long one build may run

Only `goal.device` and `build.run` are needed for a build. The rest shapes
the cards: each is given to the companion as the developer wrote it. Nothing
else is accepted, so that a word misspelt is said and not ignored.
"""

import datetime
import os
import tomllib

FILE = "qbuddy.toml"
WANTS = ("apply", "learn")
MOST_TIME_LIMIT = 600

_GOAL = {"device": str, "accuracy": float, "budget_resource_units": int, "deadline": datetime.date, "want": str}
_BUILD = {"run": list, "time_limit_seconds": int}


class Goal:
    def __init__(self, device, run, time_limit_seconds=30, accuracy=None, budget_resource_units=None,
                 deadline=None, want=None):
        self.device = device
        self.run = run
        self.time_limit_seconds = time_limit_seconds
        self.accuracy = accuracy
        self.budget_resource_units = budget_resource_units
        self.deadline = deadline
        self.want = want

    def as_dict(self):
        return {"device": self.device, "run": self.run, "time_limit_seconds": self.time_limit_seconds,
                "accuracy": self.accuracy, "budget_resource_units": self.budget_resource_units,
                "deadline": None if self.deadline is None else self.deadline.isoformat(), "want": self.want}


def _check(table, allowed, where, problems):
    if not isinstance(table, dict):
        problems.append(f"[{where}] is not a table")
        return {}
    kept = {}
    for key, value in table.items():
        kind = allowed.get(key)
        if kind is None:
            problems.append(f"{where}.{key} is not a setting QBuddy knows")
        elif kind is float and isinstance(value, int) and not isinstance(value, bool):
            kept[key] = float(value)
        elif not isinstance(value, kind) or isinstance(value, bool) or (
                kind is datetime.date and isinstance(value, datetime.datetime)):
            problems.append(f"{where}.{key} must be {kind.__name__.replace('str', 'text')}")
        else:
            kept[key] = value
    return kept


def _an_entry(path):
    return (isinstance(path, str) and path.endswith((".py", ".ipynb")) and not path.startswith("/")
            and "\\" not in path and all(part not in ("", ".", "..") for part in path.split("/")))


def read(root):
    """(Goal or None, problems). None with no problem when there is no goal file."""
    path = os.path.join(root, FILE)
    try:
        with open(path, "rb") as file:
            data = tomllib.load(file)
    except FileNotFoundError:
        return None, []
    except (OSError, tomllib.TOMLDecodeError) as error:
        return None, [f"{FILE} cannot be read: {error}"]
    return check(data)


def check(data):
    """(Goal or None, problems), from what a goal file says, as tomllib reads it."""
    problems = []
    for key in data:
        if key not in ("goal", "build"):
            problems.append(f"[{key}] is not a table QBuddy knows")
    goal = _check(data.get("goal", {}), _GOAL, "goal", problems)
    build = _check(data.get("build", {}), _BUILD, "build", problems)
    if "device" not in goal:
        problems.append("goal.device is needed: the device the programs are for, such as \"ibm_fez\"")
    elif not goal["device"].startswith("ibm_"):
        problems.append("goal.device is a device as IBM names it, such as \"ibm_fez\"")
    run = build.get("run", [])
    if not run:
        problems.append("build.run is needed: the files the program builder runs, such as [\"main.py\"]")
    for entry in run:
        if not _an_entry(entry):
            problems.append(f"build.run: {entry!r} is not a .py or .ipynb file under the project")
    limit = build.get("time_limit_seconds", 30)
    if not 1 <= limit <= MOST_TIME_LIMIT:
        problems.append(f"build.time_limit_seconds is from 1 to {MOST_TIME_LIMIT}")
    if "want" in goal and goal["want"] not in WANTS:
        problems.append("goal.want is \"apply\" or \"learn\"")
    if "accuracy" in goal and not 0 < goal["accuracy"] < 1:
        problems.append("goal.accuracy is a number between 0 and 1")
    if goal.get("budget_resource_units", 0) < 0:
        problems.append("goal.budget_resource_units is 0 or more")
    if problems:
        return None, problems
    return Goal(goal["device"], list(dict.fromkeys(run)), limit, goal.get("accuracy"),
                goal.get("budget_resource_units"), goal.get("deadline"), goal.get("want")), []
