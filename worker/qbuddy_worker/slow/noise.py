"""Noise: what an edit is estimated to do to the program's results, under the device's reported noise.

For each item of a sampler program, with its first parameter set, both
programs are scheduled with the device's durations, cut to the qubits they
use, and their outcome probabilities computed exactly under the noise the
device reports (simulate.py says which noise, and which it leaves out). Each
is compared with its own ideal outcome probabilities by the Hellinger
fidelity: 1 is the ideal; lower is worse.

The evidence is **estimated**, from the device's reported figures in the
fake device that qiskit-ibm-runtime ships, which is not the device today.
Each item also gives its two-qubit gates and its length on the device,
before and after.
"""

NAME = "noise"
VERSION = 2
TIME_LIMIT = 60

from ..analysers import compiled_for, flattened, two_qubit_gates  # noqa: E402
from .simulate import NotShown, bound, cut, hellinger_fidelity, ideal, noisy, parameter_sets, scheduled  # noqa: E402


def _estimate(item, target):
    circuit = flattened(item.circuit)
    if not compiled_for(circuit, target):
        raise NotShown("it is not compiled for the device")
    sets, _ = parameter_sets(item)
    circuit = bound(circuit, sets[0])
    timed, seconds = scheduled(circuit, target)
    piece = cut(timed)
    fidelity = hellinger_fidelity(noisy(piece, target), ideal(cut(circuit)))
    return {"fidelity": fidelity, "two_qubit_gates": two_qubit_gates(circuit), "length_ns": round(seconds * 1e9, 1),
            "qubits": piece.qubits}


def compare(before, after):
    items = []
    why_not = None
    if before.target is None or after.target is None:
        why_not = "the device's figures are not known"
    elif before.role != "sampler_v2" or after.role != "sampler_v2":
        why_not = "only sampler programs are estimated"
    elif len(before.items) != len(after.items):
        why_not = f"the programs have {len(before.items)} and {len(after.items)} items"
    else:
        for index, (first, second) in enumerate(zip(before.items, after.items)):
            try:
                items.append({"item": index, "estimated": True, "before": _estimate(first, before.target),
                              "after": _estimate(second, after.target)})
            except NotShown as reason:
                items.append({"item": index, "estimated": False, "why": str(reason)})
                why_not = why_not or f"item {index}: {reason}"
    estimated = [item for item in items if item["estimated"]]
    device = after.device or before.device
    if not estimated:
        evidence = {"strength": "not shown",
                    "says": f"The effect under {device}'s reported noise was not estimated: {why_not}."}
    else:
        parts = []
        for item in estimated:
            b, a = item["before"], item["after"]
            parts.append(f"item {item['item']}: Hellinger fidelity to the ideal outcomes {b['fidelity']:.3f} before, "
                         f"{a['fidelity']:.3f} after; two-qubit gates {b['two_qubit_gates']} and "
                         f"{a['two_qubit_gates']}; length {b['length_ns']:.0f} ns and {a['length_ns']:.0f} ns")
        evidence = {"strength": "estimated",
                    "says": f"Under {device}'s reported noise, as the fake device in qiskit-ibm-runtime gives it "
                            f"(gate, relaxation and measurement errors; no crosstalk or slow noise): "
                            + "; ".join(parts) + "."
                            + (f" Not estimated: {why_not}." if why_not else "")}
    return {"reading": {"items": items}, "evidence": evidence, "findings": []}
