"""Cost: QBuddy's own estimate of the QPU time a program would use, by IBM's published formula for workload usage.

The Open Plan offers no dry run (decision 0003), so this estimate is the
cost a job offer shows, and it says it is an estimate. IBM's guide to
workload usage gives about 2 s for a job, plus, for each execution, the
repetition delay and the circuit's length. **An execution** is one shot of
one circuit with one set of values: the program's shots times the number of
entries in the item's shape (its parameter sets, or its randomisations).
**The repetition delay** is the program's own, or else the device's default
by its figures (250 µs for FakeFez). **A circuit's length** is from the
device's figures, scheduled as late as possible.

Not counted: resetting and initialising qubits before each shot, a job split
into more than one sub-job, and anything else the service adds. What IBM
reports after each job is what this estimate is checked against.
"""

NAME = "cost"
VERSION = 1
TIME_LIMIT = 10

import math  # noqa: E402

from . import compiled_for, flattened, has_control_flow  # noqa: E402

OVERHEAD_S = 2.0
REP_DELAY_S = 250e-6  # IBM's default on most devices, used when neither the program nor the figures give one


def _rep_delay(program):
    given = getattr(getattr(program.options, "execution", None), "rep_delay", None)
    if isinstance(given, (int, float)) and given >= 0:
        return float(given), "the program's options"
    configuration = getattr(program.backend, "configuration", None)
    default = getattr(configuration(), "default_rep_delay", None) if callable(configuration) else None
    if isinstance(default, (int, float)) and default >= 0:
        return float(default), f"{program.device}'s figures"
    return REP_DELAY_S, "IBM's usual default"


def analyse(program):
    rep_delay, rep_delay_from = _rep_delay(program)
    shots = int(program.quantum_program.shots)
    items = []
    seconds = OVERHEAD_S
    executions_in_all = 0
    lengths_read = True
    for index, item in enumerate(program.items):
        executions = shots * math.prod(int(n) for n in item.shape)
        circuit = flattened(item.circuit)
        length = None
        if program.target is not None and not has_control_flow(circuit) and compiled_for(circuit, program.target):
            try:
                length = float(circuit.estimate_duration(program.target, unit="s"))
            except Exception:  # a circuit the scheduler cannot time: its length is left out, and said so
                length = None
        lengths_read = lengths_read and length is not None
        item_seconds = executions * (rep_delay + (length or 0.0))
        seconds += item_seconds
        executions_in_all += executions
        items.append({"item": index, "executions": executions, "shape": [int(n) for n in item.shape],
                      "length_ns": None if length is None else round(length * 1e9, 1),
                      "seconds": round(item_seconds, 4)})
    says = (f"About {seconds:.1f} s of QPU time, by IBM's published formula: {OVERHEAD_S:g} s for the job, plus "
            f"{executions_in_all} executions ({shots} shots each) of {rep_delay * 1e6:g} µs repetition delay "
            f"({rep_delay_from}) and the circuit's length")
    says += "." if lengths_read else "; some circuits' lengths could not be read, and are left out."
    return {"reading": {"strength": "estimated", "estimate_s": round(seconds, 3), "overhead_s": OVERHEAD_S,
                        "shots": shots, "executions": executions_in_all, "rep_delay_us": round(rep_delay * 1e6, 3),
                        "rep_delay_from": rep_delay_from, "lengths_read": lengths_read, "items": items,
                        "says": says}, "findings": []}
