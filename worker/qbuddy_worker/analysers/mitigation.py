"""Mitigation: IBM's decision table for error mitigation, run on the program's problem and circuit (decision 0024).

The program's PUBs, as the developer gave them to the client-side Estimator or
Sampler, are read (mitigation/reading.py); the programs the same client would
make with other options are made and priced (mitigation/candidates.py); and
IBM's table is run on the readings (mitigation/table.py), against the goal's
accuracy and budget. What it leads to is the reading: the techniques kept and
avoided, each with IBM's words and the numbers that decided it, the stack, its
QPU time, and the calibration IBM recommends for it.

A finding matters, by this module's rules, when:

- a technique the program turns on is one IBM's table avoids for it;
- the table asks for a setting the program does not have (twirling's strategy
  on many sequential layers; its group with fractional rzz gates);
- the goal gives an accuracy, and the noise can move a value by more than it
  with what the program does, or the precision asked is coarser than it;
- the program pays for ZNE or PEC while TREX alone keeps every value within
  the goal's accuracy;
- the program, or the stack the table leads to, costs more QPU time than the
  goal's budget;
- the program was made in an optimiser's loop and pays for ZNE or PEC on each
  evaluation (QBuddy's rule: each evaluation pays the overhead);
- the stack needs PEA or PEC and the program does not use the calibration IBM
  strongly recommends for learning noise.

The goal is part of what it reads: the host keeps its reading with the goal it
was made under, and reads the program again when the goal changes.
"""

NAME = "mitigation"
VERSION = 1
TIME_LIMIT = 30
READS_GOAL = True

TITLES = {"no-mitigation": "no mitigation", "dynamical-decoupling": "dynamical decoupling",
          "pauli-twirling": "Pauli twirling", "trex": "TREX", "m3": "M3", "zne-gate-folding": "ZNE by gate folding",
          "zne-pea": "ZNE with PEA", "pec": "PEC", "pec-slc": "PEC with SLC", "obp": "OBP", "pna": "PNA",
          "postselection-non-markovian": "post-selection on bit-flip checks", "sqd": "SQD"}
COSTLY = ("zne-gate-folding", "zne-pea", "pec")


def _title(name):
    return TITLES.get(name, name)


def _candidate(stack, primitive):
    """The priced candidate whose QPU time is this stack's: decoupling and twirling add none the cost formula sees."""
    if primitive == "sampler":
        return "none"
    if "pec" in stack:
        return "pec"
    if "zne-pea" in stack:
        return "pea"
    if "zne-gate-folding" in stack:
        return "zne"
    if "trex" in stack:
        return "trex"
    return "own"


def _quote(condition):
    numbers = f" ({condition['numbers']})" if condition.get("numbers") else ""
    return f"“{condition['says']}”{numbers}"


def _compact_reading(readings):
    keep = ("primitive", "parameter_sets", "circuit", "observables", "idle", "noise", "precision", "shots", "peak")
    return {"family": readings.get("family"), "optimiser": readings.get("optimiser"),
            "does": readings["does"]["techniques"], "pubs": [{k: p.get(k) for k in keep} for p in readings["pubs"]]}


def _compact_judged(entry):
    said = {"id": entry["id"], "status": entry.get("status")}
    if entry.get("needs"):
        said["needs"] = entry["needs"]
    if entry.get("status") == "for another primitive":
        return said
    if entry.get("avoided_because"):
        said["avoided_because"] = [{"says": c["says"], "numbers": c["numbers"]} for c in entry["avoided_because"]]
    if "uses" in entry:
        said["uses"] = [{"says": c["says"], "numbers": c["numbers"]} for c in entry["uses"]]
        said["undecided"] = entry["undecided"]
    return said


def findings_for(readings, priced, table_said, calibration_id=None):
    """The findings, by the rules in this module's docstring."""
    from ..mitigation.table import SETTINGS

    findings = []
    does = readings["does"]["techniques"]
    judged = {j["id"]: j for j in table_said["judged"]}
    goal = readings.get("goal") or {}
    accuracy = goal.get("accuracy")
    units = goal.get("budget_resource_units")
    budget_s = None if units is None else 60.0 * float(units)
    own_s = (priced.get("own") or {}).get("qpu_s")

    for name in does:
        entry = judged.get(name) or {}
        if entry.get("avoided_because"):
            quotes = "; ".join(_quote(c) for c in entry["avoided_because"])
            findings.append({"kind": "avoided_" + name.replace("-", "_"), "item": None, "matters": True,
                             "technique": name, "title": _title(name),
                             "says": f"The program turns on {_title(name)}, which IBM's table avoids here: {quotes}."})
        for condition in entry.get("configure", []):
            wanted = SETTINGS.get(condition["test"], {})
            setting = next(iter(wanted.items()), None)
            findings.append({"kind": "configure_" + (setting[0].replace(".", "_") if setting else "setting"),
                             "item": None, "matters": True, "technique": name, "title": _title(name),
                             "set": wanted,
                             "says": f"IBM's table warns, for {_title(name)}: {_quote(condition)}."
                                     + (f" Set {setting[0]} = {setting[1]!r}." if setting else "")})

    noise = table_said["gate_noise"]
    if readings["primitive"] == "estimator" and accuracy is not None:
        if not any(name in does for name in COSTLY):
            bound = noise["after_readout"] if "trex" in does else noise["unmitigated"]
            what = "with TREX" if "trex" in does else "with no mitigation"
            if bound is not None and bound > accuracy:
                stack = table_said["stack"]
                chosen = _candidate(stack, "estimator")
                cost = (priced.get(chosen) or {}).get("qpu_s")
                advice = (f" IBM's table leads to {', '.join(_title(s) for s in stack) or 'no mitigation'}"
                          + (f", about {cost:.1f} s of QPU time" if cost is not None else "")
                          + (f" against the program's {own_s:.1f} s" if own_s is not None else "") + ".")
                if "trex" not in does and noise["after_readout"] is not None and noise["after_readout"] <= accuracy:
                    advice = (f" With the readout's errors taken away, as TREX takes them, it is at most "
                              f"{noise['after_readout']:.3g}: TREX (resilience_level = 1) would do"
                              + (f", about {(priced.get('trex') or {}).get('qpu_s', 0):.1f} s of QPU time."
                                 if (priced.get("trex") or {}).get("qpu_s") is not None else "."))
                findings.append({"kind": "accuracy", "item": None, "matters": True, "bound": bound,
                                 "accuracy": accuracy,
                                 "says": f"By the device's reported errors, the noise can move a value by up to "
                                         f"{bound:.3g} {what} (QBuddy's bound, reached when each term's ideal "
                                         f"value is ±1); the goal accepts {accuracy:g}." + advice})
        elif noise["after_readout"] is not None and noise["after_readout"] <= accuracy:
            costly = next(name for name in COSTLY if name in does)
            cheap = (priced.get("trex") or {}).get("qpu_s")
            findings.append({"kind": "more_than_needed", "item": None, "matters": True, "technique": costly,
                             "title": _title(costly), "bound": noise["after_readout"], "accuracy": accuracy,
                             "says": f"The program pays for {_title(costly)}, but with TREX alone the noise can "
                                     f"move a value by at most {noise['after_readout']:.3g}, within the goal's "
                                     f"{accuracy:g}"
                                     + (f": TREX alone is about {cheap:.1f} s of QPU time" if cheap is not None
                                        else "")
                                     + (f", against the program's {own_s:.1f} s." if own_s is not None else ".")})
        precisions = [p["precision"] for p in readings["pubs"] if p.get("precision") is not None]
        if precisions and max(precisions) > accuracy:
            findings.append({"kind": "precision", "item": None, "matters": True, "precision": max(precisions),
                             "accuracy": accuracy,
                             "says": f"The precision asked, {max(precisions):g}, is the standard error the shots "
                                     f"are chosen for: coarser than the {accuracy:g} the goal accepts, however the "
                                     f"noise is mitigated."})

    if budget_s is not None:
        if own_s is not None and own_s > budget_s:
            findings.append({"kind": "budget", "item": None, "matters": True, "qpu_s": own_s, "budget_s": budget_s,
                             "says": f"The program would use about {own_s:.1f} s of QPU time, more than the goal's "
                                     f"budget of {budget_s:.0f} s."})
        chosen = _candidate(table_said["stack"], readings["primitive"])
        cost = (priced.get(chosen) or {}).get("qpu_s")
        if cost is not None and cost > budget_s and set(table_said["stack"]) != set(does):
            findings.append({"kind": "budget_of_the_stack", "item": None, "matters": True, "qpu_s": cost,
                             "budget_s": budget_s,
                             "says": f"What IBM's table leads to, {', '.join(_title(s) for s in table_said['stack'])}"
                                     f", would use about {cost:.1f} s of QPU time, more than the goal's budget of "
                                     f"{budget_s:.0f} s."})

    if readings.get("optimiser") and any(name in does for name in COSTLY):
        costly = next(name for name in COSTLY if name in does)
        findings.append({"kind": "optimiser", "item": None, "matters": True, "technique": costly,
                         "title": _title(costly), "optimiser": readings["optimiser"],
                         "says": f"The program was made in {readings['optimiser']}'s loop, and pays for "
                                 f"{_title(costly)} on each evaluation"
                                 + (f" (about {own_s:.1f} s of QPU time each)" if own_s is not None else "")
                                 + ". QBuddy's rule: optimise with TREX alone, and keep the costlier technique for "
                                   "the final evaluation."})

    calibration = table_said.get("calibration")
    if calibration is not None and calibration["id"] != calibration_id:
        # Never a reason for a card by itself: QBuddy is built for the Open Plan, whose accounts cannot choose a
        # calibration set (decision 0003, checked on 14 December 2026).
        strongly = any(name in table_said["stack"] for name in ("zne-pea", "pec"))
        findings.append({"kind": "calibration", "item": None, "matters": False, "calibration": calibration["id"],
                         "says": f"For {', '.join(_title(s) for s in table_said['stack'] if s in COSTLY)} on a "
                                 f"{readings.get('family')} device, IBM's page on specially calibrated instructions "
                                 f"recommends the calibration {calibration['id']!r} ({calibration['name']}: "
                                 f"{calibration['changes']}), chosen with "
                                 f"service.backend(name, calibration_id={calibration['id']!r})."
                                 + (" IBM strongly recommends it for learning noise." if strongly else "")
                                 + " An Open Plan account cannot choose a calibration set (QBuddy's check of 14 "
                                   "December 2026); this is for a plan that can. What its slower gates cost this "
                                   "program is not known: QBuddy does not yet fetch that calibration's own figures."})
    return findings


def analyse(program, today=None):
    from .. import pubs as pubs_module
    from ..mitigation import candidates, reading, table
    from . import cost

    given_bytes = getattr(program, "given", None)
    if given_bytes is None:
        return {"reading": {"strength": "not shown", "says": "Not read: the PUBs the program was made from were not "
                            "seen (it was not made by the client-side Estimator or Sampler)."}, "findings": []}
    given = pubs_module.read(given_bytes)
    goal = getattr(program, "goal", None) or {}
    readings = reading.read(program, given, goal)
    priced, _ = candidates.priced(given, readings, program.backend, decoupling=False,
                                  only=candidates.NEEDED[given.primitive])
    priced["own"] = {"qpu_s": cost.analyse(program)["reading"]["estimate_s"]}
    said = table.run(readings, priced, today)
    if not said.get("run"):
        return {"reading": {"strength": "not shown", "says": f"IBM's table was not run: {said['why']}.",
                            "goal_key": getattr(program, "goal_key", None)}, "findings": []}
    stack = said["stack"]
    chosen = _candidate(stack, readings["primitive"])
    avoided = [j for j in said["judged"] if j.get("status") == "avoided" and j["id"] != "no-mitigation"]
    options = [j for j in said["judged"] if j.get("status") in ("kept", "needs") and j["id"] not in stack
               and j["id"] != "no-mitigation" and j.get("uses")]
    says = (f"IBM's table, run on this {readings['primitive']}'s problem and circuit, leads to "
            f"{', '.join(_title(s) for s in stack) or 'no mitigation'}"
            + (f" (about {priced[chosen]['qpu_s']:.1f} s of QPU time)" if (priced.get(chosen) or {}).get("qpu_s")
               is not None else "") + ".")
    if (said.get("gate_noise") or {}).get("not_known"):
        says += (" How far the gates' noise can move a value is not known, so no technique for it was chosen: "
                 f"{said['gate_noise']['not_known']}.")
    if avoided:
        says += " Avoided here: " + "; ".join(
            f"{_title(j['id'])} ({j['avoided_because'][0]['numbers'] or 'by its conditions'})" for j in avoided) + "."
    if options:
        says += " Also open, for the developer to weigh: " + "; ".join(
            f"{_title(j['id'])}" + (f", which needs {' and '.join(j['needs'])}" if j.get("needs") else "")
            for j in options) + "."
    findings = findings_for(readings, priced, said, getattr(program, "calibration_id", None))
    return {"reading": {"strength": "table", "says": says, "stack": stack, "steps": said["steps"],
                        "gate_noise": said["gate_noise"], "configure": [
                            {"technique": c["technique"], "says": c["says"], "numbers": c["numbers"], "set": c["set"]}
                            for c in said["configure"]],
                        "calibration": None if said["calibration"] is None else said["calibration"]["id"],
                        "candidates": priced, "techniques": [_compact_judged(j) for j in said["judged"]],
                        "read": _compact_reading(readings), "source": said["source"],
                        "goal_key": getattr(program, "goal_key", None)},
            "findings": findings}
