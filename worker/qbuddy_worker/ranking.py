"""Ranking: how a program would do on each device the instance offers, compiled the same way for each (decision 0026).

What is figured is each item of a sampler program, as the Executor would run it; and each PUB of an estimator's,
measured on the qubits its observables act on, since the Estimator twirls and measures every qubit of the device. Each
circuit is cut to the qubits it uses: those a gate acts on, and those it measures. The cut circuit is compiled for each
device's target, made from the figures
IBM reports for it now, by Qiskit's preset pass manager at its default level, 2, with a fixed seed, so that its layout
and routing are chosen by those figures. Compiled, it is scheduled as late as possible, and the digital error model of
the outcomes analyser gives the chance that it runs with no error at all: the product, over its gates, waits and
measurements, of 1 - e. For one program, the devices fall in the same order by this chance as by that model's
predicted fidelity; and the chance is defined for an estimator's circuits, and for circuits too large to simulate.

What is kept is the chance's natural logarithm, which does not round to 0 for a large circuit: minus it is about the
number of errors a run makes. A program's figure on a device is the mean of its items' (the geometric mean of their
chances), over its first MOST_ITEMS items or PUBs. The program as the developer's code compiled it is figured the same way on
its own device, with its own qubits: `as_built`.

This is a prediction from reported figures, not a measurement; and the circuit is compiled again from the program, in
which the code's own routing is already written, not from the code.
"""

import math

VERSION = 1
LEVEL = 2          # Qiskit's preset pass manager's default level
SEED = 11
MOST_ITEMS = 8     # the items of a program ranked
BROKEN = 0.8       # an operation whose reported error is at least this makes no run error-free: said, not ranked


class NotRanked(Exception):
    """Why a program, or an item of it, is not ranked on a device: said as the reason, not as a fault."""


def circuits(program):
    """The circuits figured: a sampler's items; an estimator's PUBs, each measured on the qubits its observables act
    on. Each a circuit, or why it is not figured (NotRanked)."""
    if program.role == "sampler_v2":
        return [item.circuit for item in program.items]
    if program.role != "estimator_v2":
        raise NotRanked(f"a program of the kind {program.role} is not ranked")
    if program.given is None:
        raise NotRanked("the PUBs it was made from are not held")
    from . import pubs

    said = []
    for pub in pubs.read(program.given).pubs:
        try:
            said.append(observed(pub))
        except NotRanked as reason:
            said.append(reason)
    return said


def observed(pub):
    """An estimator PUB's circuit, measured on the qubits its observables act on."""
    from qiskit import ClassicalRegister

    from .analysers import flattened

    circuit = flattened(pub.circuit).remove_final_measurements(inplace=False)
    support = sorted({q for element in pub.observables.ravel().tolist() for label in element
                      for q, p in enumerate(reversed(label)) if p != "I"})
    if not support:
        raise NotRanked("its observables are the identity alone")
    register = ClassicalRegister(len(support), "qbuddy_observed")
    circuit.add_register(register)
    circuit.measure(support, register)
    return circuit


def cut(circuit):
    """The circuit on the qubits it uses, those a gate acts on and those it measures, as a circuit of its own; and the
    qubits it used on its device."""
    from qiskit import QuantumCircuit

    from .analysers import flattened, has_control_flow, is_gate

    circuit = flattened(circuit)
    if has_control_flow(circuit):
        raise NotRanked("it has control flow")
    at = {bit: n for n, bit in enumerate(circuit.qubits)}
    keep = sorted({at[q] for item in circuit.data if is_gate(item.operation) or item.operation.name == "measure"
                   for q in item.qubits})
    if not keep:
        raise NotRanked("it acts on no qubit")
    index = {q: n for n, q in enumerate(keep)}
    small = QuantumCircuit(len(keep), circuit.num_clbits)
    for item in circuit.data:
        name = item.operation.name
        if name in ("barrier", "delay"):
            continue
        qubits = [index[at[q]] for q in item.qubits]
        if name == "measure":
            small.measure(qubits[0], circuit.find_bit(item.clbits[0]).index)
            continue
        if item.clbits:
            raise NotRanked(f"its {name} writes a classical bit")
        small.append(item.operation, qubits)
    return small, keep


def figured(small, target, level=LEVEL, layout=None):
    """SMALL compiled for TARGET and figured: its log chance of no error, and what it came to."""
    from qiskit.transpiler import generate_preset_pass_manager

    from .analysers import two_qubit_gates
    from .analysers.outcomes import _pauli, _wait_fidelity
    from .slow import simulate

    if small.num_qubits > target.num_qubits:
        raise NotRanked(f"it uses {small.num_qubits} qubits, more than the device has ({target.num_qubits})")
    manager = generate_preset_pass_manager(optimization_level=level, target=target, seed_transpiler=SEED,
                                           initial_layout=layout)
    compiled = manager.run(small)
    timed, seconds = simulate.scheduled(compiled, target)
    try:
        piece = simulate.cut(timed)
    except simulate.NotShown as reason:
        raise NotRanked(str(reason)) from None
    log, unknown, broken = 0.0, 0, 0
    properties = [target.qubit_properties[q] if target.qubit_properties else None for q in piece.physical]

    def take(fidelity, error=None):
        nonlocal log, unknown, broken
        if fidelity is None:
            unknown += 1
        elif fidelity <= 0 or (error is not None and error >= BROKEN):
            broken += 1
        else:
            log += math.log(fidelity)

    for item in piece.circuit.data:
        operation = item.operation
        local = [piece.circuit.find_bit(q).index for q in item.qubits]
        if operation.name == "delay":
            length = operation.duration
            wait = length * target.dt if operation.unit == "dt" else simulate._seconds(length, operation.unit)
            take(_wait_fidelity(properties[local[0]], wait) if wait else 1.0)
            continue
        figures = target[operation.name].get(tuple(piece.physical[q] for q in local)) \
            if operation.name in target.operation_names else None
        error = None if figures is None else figures.error
        take(None if error is None else 1.0 - _pauli(error, len(local)), error)
    for qubit, _ in piece.measured:
        figures = target["measure"].get((piece.physical[qubit],)) if "measure" in target.operation_names else None
        error = None if figures is None else figures.error
        take(None if error is None else max(0.0, 1.0 - error), error)
    if broken:
        raise NotRanked(f"it would use {broken} operation{'s' if broken > 1 else ''} whose reported error is "
                        f"{round(BROKEN * 100)}% or more")
    return {"log_chance": round(log, 6), "two_qubit_gates": two_qubit_gates(compiled),
            "length_ns": round(seconds * 1e9, 1), "qubits": piece.qubits, "unknown": unknown}


def rank(program, targets):
    """PROGRAM (analysers.Program) figured on each device of TARGETS, {device: target}; and as built, on its own
    device, if that is one of them."""
    said = {"role": program.role, "device": program.device, "items": None, "ranked_items": 0, "as_built": None}
    try:
        made = circuits(program)
    except NotRanked as reason:
        return said | {"devices": {device: {"why": str(reason)} for device in targets}}
    cuts = []
    for circuit in made[:MOST_ITEMS]:
        if isinstance(circuit, NotRanked):
            cuts.append(circuit)
            continue
        try:
            cuts.append(cut(circuit))
        except NotRanked as reason:
            cuts.append(reason)
    said |= {"items": len(made), "ranked_items": len(cuts),
             "devices": {device: _figured_items(cuts, lambda small, keep, target=target: figured(small, target))
                         for device, target in targets.items()}}
    if program.device in targets:
        target = targets[program.device]
        said["as_built"] = {"device": program.device,
                            **_figured_items(cuts, lambda small, keep: figured(small, target, level=0, layout=keep))}
    return said


def _figured_items(cuts, figure):
    """The mean of the items' figures, or why the program is not ranked on the device: the first item's reason."""
    if not cuts:
        return {"why": "it has no items"}
    said = []
    for n, done in enumerate(cuts):
        if isinstance(done, NotRanked):
            return {"why": f"item {n}: {done}"}
        try:
            said.append(figure(*done))
        except NotRanked as reason:
            return {"why": f"item {n}: {reason}"}
        except Exception as error:  # one device's fault is that device's, said; the others are still figured
            return {"why": f"item {n}: it could not be compiled for the device: {type(error).__name__}: "
                           f"{str(error)[:200]}"}
    log = sum(s["log_chance"] for s in said) / len(said)
    return {"log_chance": round(log, 6), "chance": round(math.exp(log), 6),
            "two_qubit_gates": [s["two_qubit_gates"] for s in said], "length_ns": [s["length_ns"] for s in said],
            "qubits": [s["qubits"] for s in said], "unknown": sum(s["unknown"] for s in said)}
