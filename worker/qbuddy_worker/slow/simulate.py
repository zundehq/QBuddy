"""What the slow analysers share: an item's circuit cut down to the qubits it uses, and its outcome probabilities, ideal and under the device's reported noise.

**The circuit cut down.** A program compiled for a device of 156 qubits uses
a few of them. Its circuit is cut to the qubits that something other than a
delay or a barrier acts on, in their order on the device; delays on the
others are dropped. A circuit with control flow, a reset, or an instruction
after a qubit is measured is not cut: what it measures is not one
distribution of its classical bits.

**Ideal probabilities** of the classical bits' outcomes are computed exactly,
by state vector, from |0…0⟩, with every final measurement read as the
classical bit it writes. A classical bit nothing writes is 0.

**Under the device's reported noise**, the circuit is first scheduled as late
as possible with the device's durations, and every wait is written as a
delay. Then, on each qubit used:

- each gate has the error the device reports for it, on those qubits: thermal
  relaxation for the gate's length, by the qubits' T1 and T2, and
  depolarisation for the rest of the reported error, as Qiskit Aer's own
  device model does;
- each delay is thermal relaxation for its length;
- each measurement flips its bit with the probability of the device's
  reported measurement error, either way.

It has no crosstalk, no leakage and no noise slower than one shot, which is
the noise a decoupling sequence counters. The probabilities are computed
exactly, by density matrix, with no shots.
"""

import numpy

MOST_QUBITS_EXACT = 20      # the state vector of 20 qubits: 16 MiB
MOST_QUBITS_NOISY = 10      # the density matrix of 10 qubits: 16 MiB
MOST_PARAMETER_SETS = 16    # of an item's parameter values, at most this many are computed
SKIPPED = frozenset({"delay", "barrier"})


class NotShown(Exception):
    """Why a computation was not made: it is said as the reason, not as a fault."""


# ------------------------------------------------------------ parameters


def parameter_sets(item):
    """The item's parameter values, one dict for each set, at most MOST_PARAMETER_SETS of them, and how many there are."""
    circuit = item.circuit
    names = list(circuit.parameters)
    if not names:
        return [{}], 1
    values = getattr(item, "circuit_arguments", None)
    if values is None:
        raise NotShown("its parameters are drawn when it runs")
    values = numpy.asarray(values, dtype=float)
    if values.size == 0 or values.shape[-1] != len(names):
        raise NotShown("its parameter values do not match its parameters")
    rows = values.reshape(-1, len(names))
    total = len(rows)
    if total > MOST_PARAMETER_SETS:
        picked = numpy.linspace(0, total - 1, MOST_PARAMETER_SETS).round().astype(int)
        rows = rows[picked]
    return [dict(zip((p.name for p in names), row)) for row in rows], total


def bound(circuit, values):
    if not values:
        return circuit
    by_name = {p.name: p for p in circuit.parameters}
    if set(by_name) != set(values):
        raise NotShown("the two items take different parameters")
    return circuit.assign_parameters({by_name[name]: value for name, value in values.items()})


# ------------------------------------------------------------ cutting down


class Cut:
    """An item's circuit on the qubits it uses: `circuit` without measurements, `physical` its qubits on the device, `measured` (qubit here, clbit) pairs."""

    def __init__(self, circuit, physical, measured, clbits):
        self.circuit = circuit
        self.physical = physical
        self.measured = measured
        self.clbits = clbits

    @property
    def qubits(self):
        return len(self.physical)


def cut(circuit):
    from qiskit import QuantumCircuit

    from ..analysers import flattened, has_control_flow

    circuit = flattened(circuit)
    if has_control_flow(circuit):
        raise NotShown("it has control flow")
    cone, inside = _cone(circuit)
    used = sorted({circuit.find_bit(q).index for item in circuit.data if item.operation.name not in SKIPPED
                   for q in item.qubits} & cone)
    index = {qubit: n for n, qubit in enumerate(used)}
    small = QuantumCircuit(len(used), global_phase=circuit.global_phase)
    measured = []
    done = set()
    for position, item in enumerate(circuit.data):
        name = item.operation.name
        qubits = [circuit.find_bit(q).index for q in item.qubits]
        if name == "barrier":
            continue
        if any(q in done for q in qubits):
            raise NotShown("it acts on a qubit after measuring it")
        if item.clbits and name != "measure":
            raise NotShown(f"its {name} writes a classical bit")
        if position not in inside and name != "delay":
            # Outside what any measurement depends on, where it is: a qubit in the light cone may be used again
            # after its last link to a measured one, with a qubit that is not (15 December 2026).
            continue
        if name == "reset":
            raise NotShown("it resets a qubit")
        if name == "delay":
            if qubits[0] in index:
                small.append(item.operation, [index[qubits[0]]])
            continue
        if name == "measure":
            measured.append((index[qubits[0]], circuit.find_bit(item.clbits[0]).index))
            done.add(qubits[0])
            continue
        small.append(item.operation, [index[q] for q in qubits])
    return Cut(small, used, measured, circuit.num_clbits)


def light_cone(circuit):
    """The qubits the measurements depend on: each measured qubit, and every qubit an earlier operation joins to one.
    An operation on other qubits cannot change what is measured, with no crosstalk in the model: dynamical
    decoupling on qubits the program does not use, as the Sampler's option puts on every idle qubit of the device, is
    left out."""
    return _cone(circuit)[0]


def _cone(circuit):
    """The light cone's qubits, and its operations by their positions: each measurement, and each operation on a
    qubit in the cone at that point, walking back from the end. An operation on a qubit after its last link to a
    measured one is not in it, though the qubit is."""
    cone, inside = set(), set()
    data = circuit.data
    for position in range(len(data) - 1, -1, -1):
        item = data[position]
        name = item.operation.name
        qubits = [circuit.find_bit(q).index for q in item.qubits]
        if name == "measure":
            cone.update(qubits)
            inside.add(position)
        elif name not in SKIPPED and any(q in cone for q in qubits):
            cone.update(qubits)
            inside.add(position)
    return cone, inside


# ------------------------------------------------------------ probabilities


def _outcomes(probabilities, measured, clbits):
    """Probabilities over the measured qubits, little-endian in clbit order, as {outcome of all clbits: probability}."""
    order = sorted(measured, key=lambda pair: pair[1])
    found = {}
    for index, p in enumerate(probabilities):
        if p <= 0:
            continue
        outcome = 0
        for position, (_, clbit) in enumerate(order):
            if index >> position & 1:
                outcome |= 1 << clbit
        found[outcome] = found.get(outcome, 0.0) + float(p)
    return found


def _measured_qubits(piece):
    return [qubit for qubit, _ in sorted(piece.measured, key=lambda pair: pair[1])]


def ideal(piece):
    """The exact outcome probabilities of the classical bits, from |0…0⟩."""
    from qiskit_aer import AerSimulator

    if piece.qubits > MOST_QUBITS_EXACT:
        raise NotShown(f"it uses {piece.qubits} qubits, more than {MOST_QUBITS_EXACT}")
    if not piece.measured:
        return {0: 1.0}
    circuit = piece.circuit.copy()
    circuit.save_probabilities(_measured_qubits(piece))
    result = AerSimulator(method="statevector").run(circuit).result()
    return _outcomes(result.data(0)["probabilities"], piece.measured, piece.clbits)


def distance(first, second):
    """Total variation distance between two distributions."""
    return 0.5 * sum(abs(first.get(k, 0.0) - second.get(k, 0.0)) for k in set(first) | set(second))


def hellinger_fidelity(first, second):
    return float(sum(numpy.sqrt(first.get(k, 0.0) * second.get(k, 0.0)) for k in set(first) | set(second)) ** 2)


# ------------------------------------------------------------ the device's noise


def scheduled(circuit, target):
    """The circuit scheduled as late as possible, every wait written as a delay; and its length in seconds."""
    from qiskit.transpiler import PassManager
    from qiskit.transpiler.passes import ALAPScheduleAnalysis, PadDelay

    from ..analysers import flattened

    manager = PassManager([ALAPScheduleAnalysis(target=target), PadDelay(target=target)])
    done = manager.run(flattened(circuit))
    return done, float(done.estimate_duration(target, unit="s"))


def _relaxation(properties, seconds):
    from qiskit_aer.noise import thermal_relaxation_error

    if properties is None or properties.t1 is None or properties.t2 is None or not seconds:
        return None
    return thermal_relaxation_error(properties.t1, min(properties.t2, 2 * properties.t1), seconds)


def _gate_error(error, seconds, properties):
    """Relaxation for the gate's length on each qubit, and depolarisation for the rest of the reported error."""
    from qiskit.quantum_info import average_gate_fidelity
    from qiskit_aer.noise import depolarizing_error

    count = len(properties)
    relax = None
    for one in properties:
        own = _relaxation(one, seconds)
        if own is None:
            relax = None
            break
        relax = own if relax is None else relax.expand(own)
    relax_infidelity = 0.0 if relax is None else 1 - average_gate_fidelity(relax)
    if error is None or error <= relax_infidelity:
        return relax
    dimension = 2 ** count
    if relax is None:
        parameter = dimension * error / (dimension - 1)
    else:
        parameter = dimension * (error - relax_infidelity) / (dimension * (1 - relax_infidelity) - 1)
    parameter = min(parameter, 4 ** count / (4 ** count - 1))
    depolarising = depolarizing_error(parameter, count)
    return depolarising if relax is None else depolarising.compose(relax)


def noisy(piece, target):
    """The outcome probabilities under the device's reported noise, for a circuit already scheduled and cut."""
    from qiskit import QuantumCircuit
    from qiskit_aer import AerSimulator
    from qiskit_aer.noise import NoiseModel

    if piece.qubits > MOST_QUBITS_NOISY:
        raise NotShown(f"it uses {piece.qubits} qubits, more than {MOST_QUBITS_NOISY}")
    if not piece.measured:
        return {0: 1.0}
    properties = [target.qubit_properties[q] if target.qubit_properties else None for q in piece.physical]
    index = {qubit: n for n, qubit in enumerate(piece.physical)}
    names = sorted({item.operation.name for item in piece.circuit.data} - {"delay"})
    model = NoiseModel(basis_gates=names)
    for name in names:
        if name not in target.operation_names:
            raise NotShown(f"the device has no {name}")
        for qargs, figures in target[name].items():
            if qargs is None or figures is None or not all(q in index for q in qargs):
                continue
            error = _gate_error(figures.error, figures.duration, [properties[index[q]] for q in qargs])
            if error is not None:
                model.add_quantum_error(error, name, [index[q] for q in qargs])
    run = QuantumCircuit(piece.qubits, global_phase=piece.circuit.global_phase)
    for item in piece.circuit.data:
        qubits = [piece.circuit.find_bit(q).index for q in item.qubits]
        if item.operation.name == "delay":
            length = item.operation.duration
            seconds = length * target.dt if item.operation.unit == "dt" else _seconds(length, item.operation.unit)
            relax = _relaxation(properties[qubits[0]], seconds)
            if relax is not None:
                run.append(relax.to_instruction(), qubits)
            continue
        run.append(item.operation, qubits)
    measured = _measured_qubits(piece)
    run.save_probabilities(measured)
    result = AerSimulator(method="density_matrix", noise_model=model).run(run).result()
    probabilities = numpy.asarray(result.data(0)["probabilities"], dtype=float)
    # Each measurement's error, as the device reports it, flips its bit either way.
    shape = [2] * len(measured)
    for position, qubit in enumerate(measured):
        figures = target["measure"].get((piece.physical[qubit],)) if "measure" in target.operation_names else None
        flip = (figures.error or 0.0) if figures is not None else 0.0
        if not flip:
            continue
        grid = probabilities.reshape(shape)
        axis = len(measured) - 1 - position
        grid = numpy.moveaxis(grid, axis, 0)
        grid = numpy.stack([(1 - flip) * grid[0] + flip * grid[1], flip * grid[0] + (1 - flip) * grid[1]])
        probabilities = numpy.moveaxis(grid, 0, axis).reshape(-1)
    return _outcomes(probabilities, piece.measured, piece.clbits)


def _seconds(length, unit):
    return length * {"s": 1.0, "ms": 1e-3, "us": 1e-6, "ns": 1e-9, "ps": 1e-12}.get(unit, 0.0)
