"""Which device is best for the goal's programs: the builder's figures for each, put in order (decision 0026).

The builder compiles each program the goal's files make for each device online, under the figures IBM reports for
it now, and gives the natural logarithm of the chance that it runs with no error at all (worker/ranking.py). A
device's figure is the mean of the programs': minus it is about the errors a run makes, on average over them. The
devices that run every program come first, the fewest errors first; then those that do not, by how many they run. A
device whose errors are within CLOSE of the best's, or within CLOSE_ABSOLUTE, is said to be about the same: the jobs
waiting at each may then be what decides.
"""

import math

CLOSE = 0.05           # errors within 5% of the best's
CLOSE_ABSOLUTE = 0.02  # or within 0.02 errors a run: about 2% in the chance of none


def share(log_chance, programs=1):
    """A device's figure said for a person: the share of runs with no error, or, below 1%, the errors a run makes;
    for several programs, on average over them (the geometric mean of their chances)."""
    if log_chance is None:
        return None
    chance, mean = math.exp(log_chance), ", on average" if programs > 1 else ""
    if chance >= 0.995:
        return f"{chance * 100:.1f}% of runs with no error{mean}"
    if chance >= 0.01:
        return f"{chance * 100:.0f}% of runs with no error{mean}"
    return f"about {-log_chance:.1f} errors a run{mean}"


def fewer(log_chance, than):
    """How many fewer errors a run LOG_CHANCE makes than THAN, as a share of THAN's: 0.08 for 8% fewer."""
    return None if not than else round(1 - log_chance / than, 4)


def summary(programs, listed, figures, failed, goal_device=None):
    """The `ranking` event's fields. PROGRAMS: [{entry, digest, said}], SAID the builder's `ranked` answer, or
    {"failed": why}. LISTED: the devices as listed, [{name, qubits, online, queue_length}]. FIGURES: {device:
    {figures, last_update_date}} of the devices ranked. FAILED: {device: why} of those whose figures were not had."""
    by_name = {d.get("name"): d for d in listed or []}
    names = list(figures) + [d for d in failed if d not in figures]
    ranked = [p for p in programs if "failed" not in p["said"]
              and any("log_chance" in p["said"]["devices"].get(d, {}) for d in figures)]
    devices = []
    for name in names:
        about = by_name.get(name, {})
        device = {"device": name, "qubits": about.get("qubits"), "queue_length": about.get("queue_length")}
        if name in failed:
            devices.append(device | {"why": failed[name]})
            continue
        logs, not_for = [], []
        for program in ranked:
            got = program["said"]["devices"].get(name, {})
            if "log_chance" in got:
                logs.append(got["log_chance"])
            else:
                not_for.append({"entry": program["entry"], "why": got.get("why") or "not ranked"})
        log = round(sum(logs) / len(logs), 6) if logs else None
        devices.append(device | {"log_chance": log, "chance": None if log is None else round(math.exp(log), 6),
                                 "errors": None if log is None else round(-log, 4),
                                 "share": share(log, len(logs)), "programs": len(logs), "not_for": not_for})

    def order(device):
        if "why" in device or device["log_chance"] is None:
            return (2, 0, 0, device["device"])
        return (0 if not device["not_for"] else 1, -device["programs"], -device["log_chance"], device["device"])

    devices.sort(key=order)
    first = devices[0] if devices else None
    best = first["device"] if first and "why" not in first and first.get("log_chance") is not None \
        and not first["not_for"] else None
    close = [] if best is None else [d["device"] for d in devices[1:] if "why" not in d and not d["not_for"]
                                     and d["log_chance"] is not None
                                     and first["log_chance"] - d["log_chance"]
                                     <= max(CLOSE_ABSOLUTE, CLOSE * -first["log_chance"])]
    said_programs = []
    for program in programs:
        said = program["said"]
        if "failed" in said:
            said_programs.append({"entry": program["entry"], "digest": program["digest"],
                                  "where": program.get("where"), "why": said["failed"]})
            continue
        said_programs.append({"entry": program["entry"], "digest": program["digest"], "where": program.get("where"),
                              "role": said.get("role"),
                              "device": said.get("device"), "items": said.get("items"),
                              "ranked_items": said.get("ranked_items"), "as_built": said.get("as_built"),
                              "devices": said.get("devices", {})})
    return {"best": best, "close": close, "goal_device": goal_device, "devices": devices,
            "programs": said_programs, "figures": figures, "says": _says(best, close, devices, ranked, goal_device)}


def _says(best, close, devices, ranked, goal_device):
    if not ranked:
        return "Not ranked: no program of the goal's could be compiled for any device."
    if best is None:
        return "No device runs every program of the goal's: " + "; ".join(
            f"{d['device']} does not run {', '.join(n['entry'] for n in d['not_for'])}"
            for d in devices if d.get("not_for"))
    by = {d["device"]: d for d in devices}
    said = f"Best for your programs: {best}, {by[best]['share']}"
    goal = by.get(goal_device)
    if goal_device == best:
        said += ", the goal's device"
    elif goal and goal.get("log_chance") is not None and not goal["not_for"]:
        cut = fewer(by[best]["log_chance"], goal["log_chance"])
        said += f": {round(cut * 100)}% fewer errors than on {goal_device}, the goal's device" if cut else ""
    if close:
        said += "; about the same: " + ", ".join(close)
    return (said + ". Each program compiled the same way for each device, under the figures IBM reports now: "
            "a prediction by the digital error model, not a measurement.")
