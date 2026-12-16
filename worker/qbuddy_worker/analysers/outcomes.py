"""Outcomes: what each item of a sampler program should measure, ideally and under the device's reported noise, said before it runs.

This is QBuddy's prediction. It is kept under the program's identity when
the program is read, and a job's offer files it, before anything is sent;
the job's measured outcomes are put beside it when its results come back
(decision 0017). For each item, with its first parameter set:

- **ideal:** the outcome probabilities of its classical bits, computed
  exactly, by state vector, from |0…0⟩, for an item using up to 20 qubits
  (slow/simulate.py);
- **exact:** up to 10 qubits, the outcome probabilities computed exactly
  under the noise the device reports, by density matrix, as the noise
  analyser computes them: gate, relaxation and measurement errors, no
  crosstalk and no slow noise (simulate.py);
- **digital:** up to 20 qubits, the digital error model: the item runs
  with no error at all with the product, over its operations, of 1 − e,
  and otherwise its outcomes are spread evenly over every outcome of the
  bits it measures. For a gate on n qubits, e is the chance of a Pauli
  error that gives the gate's reported average error r: e = r(d + 1)/d,
  d = 2^n; for a wait, the same for relaxation over its length, by the
  qubit's T1 and T2; for a measurement, its reported error. Google
  predicted its 53-qubit circuits' fidelity by this product (Arute et al.,
  Nature 574, 505, 2019). Every error is taken to spoil the outcome, which
  is near the truth for a circuit that undoes itself, and too pessimistic
  for one whose outcomes some errors leave alone.

Each is compared with the ideal by the Hellinger fidelity: 1 is the ideal.
The prediction is the exact one where it was computed, and the digital one
otherwise; both are kept. It is **estimated**, from the figures of the fake
device that qiskit-ibm-runtime ships, which is not the device today; or,
when the host asks with `predict`, from the figures IBM reports for the
device (decision 0018). The reading's `figures` says which.
"""

NAME = "outcomes"
VERSION = 2
TIME_LIMIT = 30

import math  # noqa: E402

from . import compiled_for, flattened, two_qubit_gates  # noqa: E402

TOP = 4  # outcomes said for each distribution, the likeliest first
NEGLIGIBLE = 1e-12  # an ideal probability below this is a state vector's rounding, not an outcome


def bitstring(outcome, clbits):
    """An outcome over all classical bits as Qiskit writes it: bit 0 rightmost."""
    return format(outcome, f"0{clbits}b") if clbits else ""


def top(distribution, clbits, most=TOP):
    ordered = sorted(distribution.items(), key=lambda pair: (-pair[1], pair[0]))[:most]
    return {bitstring(outcome, clbits): round(p, 6) for outcome, p in ordered}


def _pauli(error, qubits):
    """The chance of a Pauli error whose channel, on that many qubits, has this average error."""
    dimension = 2 ** qubits
    return min(1.0, max(0.0, error * (dimension + 1) / dimension))


def _wait_fidelity(properties, seconds):
    from qiskit.quantum_info import average_gate_fidelity

    from ..slow.simulate import _relaxation

    relax = _relaxation(properties, seconds)
    if relax is None:
        return None
    return 1.0 - _pauli(1.0 - average_gate_fidelity(relax), 1)


def error_free(piece, target):
    """The digital error model's chance that the cut, scheduled circuit runs without error; and how many operations had no reported figure."""
    from ..slow.simulate import _seconds

    properties = [target.qubit_properties[q] if target.qubit_properties else None for q in piece.physical]
    product, unknown = 1.0, 0
    for item in piece.circuit.data:
        operation = item.operation
        local = [piece.circuit.find_bit(q).index for q in item.qubits]
        if operation.name == "delay":
            length = operation.duration
            seconds = length * target.dt if operation.unit == "dt" else _seconds(length, operation.unit)
            fidelity = _wait_fidelity(properties[local[0]], seconds) if seconds else 1.0
        else:
            figures = target[operation.name].get(tuple(piece.physical[q] for q in local)) \
                if operation.name in target.operation_names else None
            error = None if figures is None else figures.error
            fidelity = None if error is None else 1.0 - _pauli(error, len(local))
        if fidelity is None:
            unknown += 1
            continue
        product *= fidelity
    for qubit, _ in piece.measured:
        figures = target["measure"].get((piece.physical[qubit],)) if "measure" in target.operation_names else None
        if figures is None or figures.error is None:
            unknown += 1
            continue
        product *= max(0.0, 1.0 - figures.error)
    return product, unknown


def digital_fidelity(ideal, chance, measured_bits):
    """The Hellinger fidelity to the ideal of the digital model's outcomes: the ideal's with CHANCE, else even."""
    even = 1.0 / 2 ** measured_bits
    return sum(math.sqrt(p * (chance * p + (1 - chance) * even)) for p in ideal.values()) ** 2


def _predict(item, target):
    from ..slow import simulate

    circuit = flattened(item.circuit)
    if not compiled_for(circuit, target):
        raise simulate.NotShown("it is not compiled for the device")
    sets, total = simulate.parameter_sets(item)
    circuit = simulate.bound(circuit, sets[0])
    whole = simulate.cut(circuit)
    if not whole.measured:
        raise simulate.NotShown("it measures nothing")
    ideal = {outcome: p for outcome, p in simulate.ideal(whole).items() if p > NEGLIGIBLE}
    timed, seconds = simulate.scheduled(circuit, target)
    piece = simulate.cut(timed)
    clbits = circuit.num_clbits
    chance, unknown = error_free(piece, target)
    measured_bits = len({clbit for _, clbit in piece.measured})
    said = {"predicted": True, "qubits": piece.qubits, "clbits": clbits, "parameter_sets": total,
            "two_qubit_gates": two_qubit_gates(circuit), "length_ns": round(seconds * 1e9, 1),
            "ideal": {"outcomes": len(ideal), "top": top(ideal, clbits)},
            "digital": {"fidelity": round(digital_fidelity(ideal, chance, measured_bits), 6),
                        "error_free": round(chance, 6), "unknown": unknown}}
    try:
        noisy = simulate.noisy(piece, target)
        said["exact"] = {"fidelity": round(simulate.hellinger_fidelity(noisy, ideal), 6), "top": top(noisy, clbits)}
    except simulate.NotShown as reason:
        said["exact"] = {"why": str(reason)}
    method = "exact" if "fidelity" in said["exact"] else "digital"
    said["method"] = method
    said["fidelity"] = said[method]["fidelity"]
    return said


def analyse(program, target=None, figures=None):
    """The prediction, under the fake device's figures, or under TARGET, made from the FIGURES IBM reports
    ({"sha256", "last_update_date"})."""
    from ..slow.simulate import NotShown

    device = program.device
    if target is None:
        target = program.target
        figures = None if target is None else {"source": "snapshot", "name": type(program.backend).__name__,
                                                "last_update_date": _snapshot_date(program.backend)}
    else:
        figures = {"source": "reported", **(figures or {})}
    if target is None:
        return {"reading": {"strength": "not shown", "items": [],
                            "says": "Not predicted: the device's figures are not known."}, "findings": []}
    if program.role != "sampler_v2":
        return {"reading": {"strength": "not shown", "items": [],
                            "says": "Not predicted: only a sampler program's outcomes are predicted."},
                "findings": []}
    items, parts = [], []
    for index, item in enumerate(program.items):
        try:
            said = {"item": index} | _predict(item, target)
        except NotShown as reason:
            said = {"item": index, "predicted": False, "why": str(reason)}
            parts.append(f"item {index} is not predicted: {reason}")
        else:
            which = ("computed exactly; the digital error model gives "
                     f"{said['digital']['fidelity']:.3f}") if said["method"] == "exact" else \
                f"by the digital error model; not computed exactly: {said['exact']['why']}"
            first = "" if said["parameter_sets"] == 1 else f", for the first of {said['parameter_sets']} parameter sets"
            parts.append(f"item {index}: Hellinger fidelity to the ideal outcomes {said['fidelity']:.3f} "
                         f"({which}){first}")
        items.append(said)
    predicted = any(item["predicted"] for item in items)
    if figures["source"] == "reported":
        under = f"{device}'s noise as IBM reported it, last updated {figures.get('last_update_date')}"
    else:
        under = f"{device}'s reported noise, as the fake device in qiskit-ibm-runtime gives it"
    says = (f"Predicted under {under}: " if predicted else "Not predicted: ") + "; ".join(parts) + "."
    return {"reading": {"strength": "estimated" if predicted else "not shown", "items": items, "says": says,
                        "figures": figures}, "findings": []}


def _snapshot_date(backend):
    """When the fake device's figures were last updated at IBM, as its snapshot says."""
    try:
        if backend._props_dict is None:
            backend._set_props_dict_from_json()
        when = backend._props_dict.get("last_update_date")
        return when if isinstance(when, str) else when.isoformat()
    except Exception:  # a snapshot that does not say is said as not known
        return None
