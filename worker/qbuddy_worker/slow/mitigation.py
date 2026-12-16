"""Mitigation: what an edit does to the program's error and QPU time, by running both programs as IBM would run them,
on a simulator with the device's reported noise (decision 0024, 4).

Each program is the exact one the client made: run by mitigation/trial.py,
drawn 16 times at its own shots from one simulation, and read by
qiskit-ibm-runtime's own post-processing, so TREX, ZNE and PEC's arithmetic is
the client's. Each is compared with the exact answer of the PUBs it was made
from: an estimator's values by their bias (the mean's distance from the exact
value) and spread (over the draws, at the program's shots); a sampler's
distributions by their Hellinger fidelity. And each program's QPU time, by the
cost analyser.

The evidence is **simulated**, under the fake device's reported figures,
without crosstalk, leakage or coherent noise: what twirling and dynamical
decoupling remove is not in it, so an edit that only adds them is not judged.

A finding, which keeps the edit from being proposed, is made only when the
edit makes the error clearly worse (by more than the draws' noise, and no
longer within the goal's accuracy), or takes the program past the goal's
budget.
"""

NAME = "mitigation"
VERSION = 1
TIME_LIMIT = 120

import math  # noqa: E402

NOT_MEASURED = {"pauli-twirling", "dynamical-decoupling"}  # their noise is not in the simulation


def _evaluate(program):
    from .. import pubs as pubs_module
    from ..analysers import cost
    from ..mitigation import reading, trial

    given = pubs_module.read(program.given)
    said = trial.evaluate(program.quantum_program, program.target, given)
    said["qpu_s"] = cost.analyse(program)["reading"]["estimate_s"]
    said["does"] = reading.what_it_does(program)["techniques"]
    said["primitive"] = given.primitive
    return said


def _words(said):
    if said["primitive"] == "estimator":
        return (f"bias {said['bias']:.3g}, spread {said['spread']:.3g} at its {said['shots']} shots (the client "
                f"reports a standard error of {said['pubs'][0]['reported_std']:.3g}), about {said['qpu_s']:.1f} s "
                f"of QPU time")
    return f"fidelity {said['fidelity']:.3f} ± {said['spread']:.3f}, about {said['qpu_s']:.1f} s of QPU time"


def compare(before, after):
    from ..mitigation.trial import NotTried

    device = after.device or before.device
    why_not = None
    if before.target is None or after.target is None:
        why_not = "the device's figures are not known"
    elif getattr(before, "given", None) is None or getattr(after, "given", None) is None:
        why_not = "the PUBs a program was made from were not seen"
    if why_not is None:
        try:
            first, second = _evaluate(before), _evaluate(after)
        except NotTried as reason:
            why_not = str(reason)
    if why_not is not None:
        return {"reading": {"tried": False, "why": why_not}, "findings": [],
                "evidence": {"strength": "not shown",
                             "says": f"Not tried on a simulator with {device}'s noise: {why_not}."}}
    if first["primitive"] != second["primitive"]:
        return {"reading": {"tried": False, "why": "the edit changes the primitive"}, "findings": [],
                "evidence": {"strength": "not shown", "says": "Not compared: the edit changes the primitive."}}
    goal = getattr(after, "goal", None) or {}
    accuracy = goal.get("accuracy")
    units = goal.get("budget_resource_units")
    budget_s = None if units is None else 60.0 * float(units)
    added = set(second["does"]) - set(first["does"])
    removed = set(first["does"]) - set(second["does"])
    only_unmeasured = bool(added | removed) and (added | removed) <= NOT_MEASURED

    says = (f"Run as IBM would run them, on a simulator with {device}'s reported noise (the fake device's figures; "
            f"no crosstalk, leakage or coherent noise), drawn {first['repetitions']} times at each program's own shots, "
            f"and read by qiskit-ibm-runtime's own post-processing. Before: {_words(first)}. After: {_words(second)}.")
    findings = []
    if second["primitive"] == "estimator":
        noise = 2 * max(first["spread"], second["spread"]) / math.sqrt(first["repetitions"])
        worse = second["error"] > first["error"] + noise and second["error"] > 1.25 * first["error"]
        within = accuracy is not None and second["error"] <= accuracy
        if accuracy is not None:
            says += (f" The goal accepts {accuracy:g}: the error at the program's shots, √(bias² + spread²), is "
                     f"{first['error']:.3g} before and {second['error']:.3g} after.")
        if worse and not within and not only_unmeasured:
            findings.append({"kind": "worse", "item": None, "matters": True,
                             "says": f"On a simulator with {device}'s noise, the edit makes the error worse: "
                                     f"{first['error']:.3g} before, {second['error']:.3g} after."})
    else:
        noise = 2 * max(first["spread"], second["spread"]) / math.sqrt(first["repetitions"])
        if second["fidelity"] < first["fidelity"] - noise and not only_unmeasured:
            findings.append({"kind": "worse", "item": None, "matters": True,
                             "says": f"On a simulator with {device}'s noise, the edit lowers the fidelity to the "
                                     f"ideal outcomes: {first['fidelity']:.3f} before, {second['fidelity']:.3f} "
                                     f"after."})
    if only_unmeasured:
        says += (f" The edit changes only {', '.join(sorted(added | removed))}, whose effect is on noise this "
                 f"simulation does not have: not judged here.")
    if budget_s is not None and second["qpu_s"] > budget_s >= first["qpu_s"]:
        findings.append({"kind": "budget", "item": None, "matters": True,
                         "says": f"The edit takes the program to about {second['qpu_s']:.1f} s of QPU time, past "
                                 f"the goal's budget of {budget_s:.0f} s."})
    return {"reading": {"tried": True, "before": first, "after": second, "only_unmeasured": only_unmeasured},
            "evidence": {"strength": "simulated", "says": says}, "findings": findings}
