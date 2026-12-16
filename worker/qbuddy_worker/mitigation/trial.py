"""A program run as IBM would run it, on a simulator with the device's reported noise, and read by the client's own
post-processing (decision 0024, 4).

The program is the exact one the client made: its samplexes are sampled as
IBM's local runner samples them (`broadcast_sample`), each randomisation's
circuit is simulated, shots are drawn, and the bits are given, with the
program's own passthrough data, to qiskit-ibm-runtime's decoders. So what
TREX, ZNE or twirling make of them is the client's own arithmetic, not
QBuddy's.

The simulation: the circuit is scheduled as late as possible with the
device's durations, and split into the groups of qubits two-qubit gates join.
Each group that holds a measured qubit is simulated exactly, as a density
matrix, with each gate's reported error (relaxation for its length, and
depolarisation for the rest), relaxation in each wait, and each measurement's
reported error flipping its bit; all of a group's randomisations go to the
simulator in one call. A qubit that no two-qubit gate joins is simulated alone,
in numpy, the same way. So the noise is the device's reported noise, without
crosstalk, leakage or coherent errors: what twirling and decoupling remove is
not in it, and their effect is not measured here (IBM's skill says as much of
its own Clifford stand-in).
"""

import math

import numpy

MOST_QUBITS = 10          # a group of qubits joined by two-qubit gates, simulated exactly: 16 MiB at 10
MOST_EXPERIMENTS = 4096   # randomisations and parameter sets of one program, in all
SEED = 20261215


class NotTried(Exception):
    """A program the trial does not run: why."""


def _groups(circuit):
    """The qubits of the circuit, in groups joined by two-qubit gates (union-find over its instructions)."""
    parent = list(range(circuit.num_qubits))

    def find(q):
        while parent[q] != q:
            parent[q] = parent[parent[q]]
            q = parent[q]
        return q

    for item in circuit.data:
        if item.operation.name == "barrier" or len(item.qubits) < 2:
            continue
        qubits = [circuit.find_bit(q).index for q in item.qubits]
        for other in qubits[1:]:
            parent[find(other)] = find(qubits[0])
    groups = {}
    for q in range(circuit.num_qubits):
        groups.setdefault(find(q), []).append(q)
    return list(groups.values())


def _measures(circuit):
    """(qubit, clbit) for each measurement, refusing a qubit acted on after it is measured or one measured twice."""
    done, pairs = set(), []
    for item in circuit.data:
        name = item.operation.name
        if name == "barrier":
            continue
        qubits = [circuit.find_bit(q).index for q in item.qubits]
        if getattr(item.operation, "blocks", None):
            raise NotTried("it has control flow")
        if any(q in done for q in qubits) and name != "delay":
            raise NotTried("it acts on a qubit after measuring it")
        if name == "measure":
            pairs.append((qubits[0], circuit.find_bit(item.clbits[0]).index))
            done.add(qubits[0])
        elif name == "reset":
            raise NotTried("it resets a qubit")
        elif item.clbits:
            raise NotTried(f"its {name} writes a classical bit")
    return pairs


def _readout(target, qubit):
    figures = target["measure"].get((qubit,)) if "measure" in target.operation_names else None
    return (figures.error or 0.0) if figures is not None else 0.0


def _group_probabilities(timed, group, measured, target, binds):
    """For each set of values in BINDS, the probabilities of the group's measured qubits, little-endian in the order
    of MEASURED, under the device's noise."""
    from qiskit import QuantumCircuit
    from qiskit_aer import AerSimulator
    from qiskit_aer.noise import NoiseModel

    from ..slow.simulate import _gate_error, _relaxation, _seconds

    index = {q: n for n, q in enumerate(group)}
    properties = [target.qubit_properties[q] if target.qubit_properties else None for q in group]
    run = QuantumCircuit(len(group))
    names = set()
    for item in timed.data:
        qubits = [timed.find_bit(q).index for q in item.qubits]
        name = item.operation.name
        if name in ("barrier", "measure") or not all(q in index for q in qubits):
            continue
        local = [index[q] for q in qubits]
        if name == "delay":
            length = item.operation.duration
            seconds = length * target.dt if item.operation.unit == "dt" else _seconds(length, item.operation.unit)
            relax = _relaxation(properties[local[0]], seconds)
            if relax is not None:
                run.append(relax.to_instruction(), local)
            continue
        names.add(name)
        run.append(item.operation, local)
    model = NoiseModel(basis_gates=sorted(names))
    for name in sorted(names):
        if name not in target.operation_names:
            raise NotTried(f"the device has no {name}")
        for qargs, figures in target[name].items():
            if qargs is None or figures is None or not all(q in index for q in qargs):
                continue
            error = _gate_error(figures.error, figures.duration, [properties[index[q]] for q in qargs])
            if error is not None:
                model.add_quantum_error(error, name, [index[q] for q in qargs])
    run.save_probabilities([index[q] for q in measured])
    parameters = list(run.parameters)
    simulator = AerSimulator(method="density_matrix", noise_model=model)
    if parameters:
        columns = {p: [float(row[p.name]) for row in binds] for p in parameters}
        result = simulator.run(run, parameter_binds=[columns]).result()
        found = [numpy.asarray(result.data(i)["probabilities"], dtype=float) for i in range(len(binds))]
    else:
        probabilities = numpy.asarray(simulator.run(run).result().data(0)["probabilities"], dtype=float)
        found = [probabilities] * len(binds)
    flips = [_readout(target, q) for q in measured]
    shape = [2] * len(measured)
    out = []
    for probabilities in found:
        for position, flip in enumerate(flips):
            if not flip:
                continue
            grid = numpy.moveaxis(probabilities.reshape(shape), len(measured) - 1 - position, 0)
            grid = numpy.stack([(1 - flip) * grid[0] + flip * grid[1], flip * grid[0] + (1 - flip) * grid[1]])
            probabilities = numpy.moveaxis(grid, 0, len(measured) - 1 - position).reshape(-1)
        out.append(numpy.clip(probabilities, 0.0, None) / max(probabilities.sum(), 1e-300))
    return out


def _alone(timed, qubit, target, binds):
    """For each set of values, the chance a lone qubit reads 1: its 2×2 density matrix carried through its gates, each
    followed by depolarisation for its reported error, relaxation in its waits, and its measurement's error."""
    from qiskit.quantum_info import Operator

    from ..slow.simulate import _seconds

    count = len(binds)
    rho = numpy.zeros((count, 2, 2), dtype=complex)
    rho[:, 0, 0] = 1.0
    properties = target.qubit_properties[qubit] if target.qubit_properties else None
    for item in timed.data:
        if not item.qubits or timed.find_bit(item.qubits[0]).index != qubit:
            continue
        name = item.operation.name
        if name in ("barrier", "measure"):
            continue
        if name == "delay":
            length = item.operation.duration
            seconds = length * target.dt if item.operation.unit == "dt" else _seconds(length, item.operation.unit)
            if properties is not None and properties.t1 and properties.t2 and seconds:
                damp = 1 - math.exp(-seconds / properties.t1)
                dephase = math.exp(-seconds / min(properties.t2, 2 * properties.t1))
                excited = rho[:, 1, 1].copy()
                rho[:, 0, 0] += damp * excited
                rho[:, 1, 1] -= damp * excited
                rho[:, 0, 1] *= dephase
                rho[:, 1, 0] *= dephase
            continue
        operation = item.operation
        if name == "rz":
            angle = operation.params[0]
            angles = numpy.array([float(_value(angle, row)) for row in binds])
            unitaries = numpy.zeros((count, 2, 2), dtype=complex)
            unitaries[:, 0, 0] = numpy.exp(-0.5j * angles)
            unitaries[:, 1, 1] = numpy.exp(0.5j * angles)
        elif operation.is_parameterized():
            unitaries = numpy.stack([Operator(type(operation)(*[_value(value, row) for value in operation.params]))
                                     .data for row in binds])
        else:
            unitaries = numpy.broadcast_to(Operator(operation).data, (count, 2, 2))
        rho = unitaries @ rho @ numpy.conj(numpy.transpose(unitaries, (0, 2, 1)))
        figures = target[name].get((qubit,)) if name in target.operation_names else None
        error = (figures.error or 0.0) if figures is not None else 0.0
        if error:
            shrink = min(1.0, 2 * error)  # the depolarising parameter of a one-qubit channel of average error e
            rho = (1 - shrink) * rho + shrink * numpy.eye(2) / 2
    one = numpy.clip(rho[:, 1, 1].real, 0.0, 1.0)
    flip = _readout(target, qubit)
    return one * (1 - flip) + (1 - one) * flip


def _value(expression, row):
    """A gate's angle, a number or an expression of parameters, for one set of values."""
    try:
        return float(expression)
    except TypeError:
        return float(expression.bind({p: float(row[p.name]) for p in expression.parameters}))


def _flat(item):
    from ..analysers import flattened

    return flattened(item.circuit)


def _values(item, rng):
    """The item's parameter values for each of its entries, shape (*shape, parameters); and the samplex's other
    outputs, which go to the results beside the bits."""
    shape = tuple(int(n) for n in item.shape)
    if hasattr(item, "samplex"):
        from qiskit_ibm_runtime.fake_provider.executor.broadcast_sample import broadcast_sample

        item.samplex.finalize()
        data = broadcast_sample(item.samplex, item.samplex_arguments, shape, rng)
        return data.pop("parameter_values"), data
    arguments = getattr(item, "circuit_arguments", None)
    if arguments is None:
        return numpy.zeros(shape + (0,)), {}
    return numpy.asarray(arguments), {}


class Simulated:
    """A program's outcome distributions under the device's noise, for each entry of each item: drawn from as often
    as wanted, at the cost of drawing only."""

    def __init__(self, quantum_program, items):
        self.quantum_program = quantum_program
        self.items = items  # (shape, the samplex's other outputs, clbits, cregs, [(clbits, distributions)])


def simulate(quantum_program, target, rng):
    """The program's distributions, simulated (the slow part). Raises NotTried."""
    from ..slow import simulate as simulation

    experiments = sum(math.prod(int(n) for n in item.shape) for item in quantum_program.items)
    if experiments > MOST_EXPERIMENTS:
        raise NotTried(f"it has {experiments} randomisations and parameter sets, more than {MOST_EXPERIMENTS}")
    items = []
    for item in quantum_program.items:
        circuit = _flat(item)
        values, extra = _values(item, rng)
        shape = tuple(int(n) for n in item.shape)
        names = [p.name for p in circuit.parameters]
        rows = values.reshape(-1, values.shape[-1]) if values.size else numpy.zeros((math.prod(shape), 0))
        binds = [dict(zip(names, row)) for row in rows]
        timed, _ = simulation.scheduled(circuit, target)
        pairs = _measures(timed)
        parts = []
        for group in _groups(timed):
            here = [(q, c) for q, c in pairs if q in group]
            if not here:
                continue
            if len(group) == 1:
                parts.append(("one", [c for _, c in here], _alone(timed, group[0], target, binds)))
                continue
            if len(group) > MOST_QUBITS:
                raise NotTried(f"{len(group)} of its qubits are joined by two-qubit gates, more than {MOST_QUBITS}")
            measured = [q for q, _ in here]
            parts.append(("group", [c for _, c in here],
                          numpy.stack(_group_probabilities(timed, group, measured, target, binds))))
        cregs = [(register.name, [circuit.find_bit(clbit).index for clbit in register]) for register in circuit.cregs]
        items.append((shape, extra, circuit.num_clbits, cregs, parts, len(binds)))
    return Simulated(quantum_program, items)


def sample(simulated, shots, rng):
    """Shots drawn from the simulated distributions, as qiskit-ibm-runtime's QuantumProgramResult."""
    from qiskit_ibm_runtime.results import QuantumProgramItemResult, QuantumProgramResult

    results = []
    for shape, extra, clbits, cregs, parts, count in simulated.items:
        bits = numpy.zeros((count, shots, clbits), dtype=bool)
        for kind, columns, chances in parts:
            if kind == "one":
                bits[:, :, columns[0]] = rng.random((count, shots)) < chances[:, None]
                continue
            cumulative = numpy.cumsum(chances, axis=1)
            cumulative[:, -1] = 1.0
            draws = rng.random((count, shots))
            outcomes = numpy.stack([numpy.searchsorted(cumulative[b], draws[b], side="right") for b in range(count)])
            for position, column in enumerate(columns):
                bits[:, :, column] = (outcomes >> position) & 1
        data = dict(extra)
        for name, columns in cregs:
            data[name] = bits[:, :, columns].reshape(shape + (shots, len(columns)))
        results.append(QuantumProgramItemResult(result=data, metadata=None))
    program = simulated.quantum_program
    said = QuantumProgramResult(data=results, metadata=None, passthrough_data=program.passthrough_data)
    said._semantic_role = program._semantic_role  # as IBM's local runner sets it, for the role's decoder
    return said


def run(quantum_program, target, shots=None, seed=SEED):
    """The program's results as qiskit-ibm-runtime's QuantumProgramResult, simulated. Raises NotTried."""
    rng = numpy.random.default_rng(seed)
    return sample(simulate(quantum_program, target, rng), int(shots or quantum_program.shots), rng)


def decoded(result):
    """The results, read by the client's own post-processing, as a job's `.result()` gives them."""
    from functools import reduce

    from qiskit_ibm_runtime.decoders.defaults import DEFAULT_DECODERS

    return reduce(lambda said, decoder: decoder.decode(said) if decoder.is_applicable(said) else said,
                  DEFAULT_DECODERS["executor"], result)


# ------------------------------------------------------------ the ideal, from the developer's own PUBs


def ideal_values(pub):
    """An estimator PUB's exact expectation values, shape of its broadcast, from its circuit cut to the qubits its
    observables act on. Raises NotTried."""
    from qiskit.quantum_info import SparsePauliOp, Statevector

    from ..analysers import flattened
    from ..slow.simulate import MOST_QUBITS_EXACT

    circuit = flattened(pub.circuit).remove_final_measurements(inplace=False)
    used = sorted({circuit.find_bit(q).index for item in circuit.data if item.operation.name not in ("barrier", "delay")
                   for q in item.qubits})
    observables = pub.observables
    support = sorted({i for element in observables.ravel().tolist() for label in element
                      for i, p in enumerate(reversed(label)) if p != "I"})
    keep = sorted(set(used) | set(support))
    if len(keep) > MOST_QUBITS_EXACT:
        raise NotTried(f"its ideal values need {len(keep)} qubits, more than {MOST_QUBITS_EXACT}")
    index = {q: n for n, q in enumerate(keep)}
    from qiskit import QuantumCircuit

    small = QuantumCircuit(len(keep))
    for item in circuit.data:
        if item.operation.name in ("barrier", "delay"):
            continue
        small.append(item.operation, [index[circuit.find_bit(q).index] for q in item.qubits])
    shape = pub.shape
    values = pub.parameter_values
    rows = values.as_array(small.parameters).reshape(-1, small.num_parameters) if small.num_parameters else None
    obs = observables.broadcast_to(shape) if shape else observables
    out = numpy.zeros(shape if shape else ())
    for position in numpy.ndindex(shape if shape else ()):
        flat_index = numpy.ravel_multi_index(position, shape) if shape and rows is not None and len(rows) > 1 else 0
        bound = small.assign_parameters(rows[flat_index % len(rows)]) if rows is not None else small
        state = Statevector(bound)
        element = obs[position] if shape else obs.ravel()[0]
        labels = []
        for label, coefficient in element.items():
            local = ["I"] * len(keep)
            for i, p in enumerate(reversed(label)):
                if p != "I":
                    local[index[i]] = p
            labels.append(("".join(reversed(local)), coefficient))
        out[position] = state.expectation_value(SparsePauliOp.from_list(labels)).real if labels else 0.0
    return out


# ------------------------------------------------------------ a program judged against the ideal

REPETITIONS = 16  # draws of the program's shots, from one simulation


def _sampler_ideal(pub, most_sets=16):
    """A sampler PUB's exact outcome distributions, one for each of its first parameter sets, as {int: p}."""
    from ..slow import simulate

    circuit = _flat(pub)
    shape = pub.shape
    count = int(math.prod(shape)) if shape else 1
    rows = (pub.parameter_values.as_array(circuit.parameters).reshape(-1, circuit.num_parameters)
            if circuit.num_parameters else None)
    out = []
    for position in range(min(count, most_sets)):
        bound = circuit.assign_parameters(rows[position % len(rows)]) if rows is not None else circuit
        try:
            out.append(simulate.ideal(simulate.cut(bound)))
        except simulate.NotShown as why:
            raise NotTried(str(why))
    return out


def evaluate(quantum_program, target, given, repetitions=REPETITIONS, seed=SEED):
    """The program's results against the ideal of the PUBs it was made from, drawn REPETITIONS times from one
    simulation. For an estimator: each value's bias (the mean's distance from the ideal), its spread at the
    program's own shots (the standard deviation over the draws), and the client's own standard error. For a
    sampler: the fidelity of each distribution to the ideal. Raises NotTried.

    The spread is measured, not taken from the client's standard error: on the 4-qubit Ising energy of
    experiments/2026-12-14, the values spread 1.3–1.5 times the client's reported standard error over 64 and 200
    draws (15 December 2026), likely because terms measured together are correlated and the reported error treats
    them as independent. Both are said."""
    rng = numpy.random.default_rng(seed)
    began = __import__("time").monotonic()
    simulated = simulate(quantum_program, target, rng)
    shots = int(quantum_program.shots)
    simulated_s = __import__("time").monotonic() - began
    draws = [decoded(sample(simulated, shots, rng)) for _ in range(repetitions)]
    said = {"shots": shots, "repetitions": repetitions, "simulated_s": round(simulated_s, 2),
            "experiments": sum(item[5] for item in simulated.items), "pubs": []}
    if given.primitive == "estimator":
        for index, pub in enumerate(given.pubs):
            ideal = numpy.asarray(ideal_values(pub), dtype=float)
            values = numpy.stack([numpy.asarray(draw[index].data.evs, dtype=float) for draw in draws])
            stds = numpy.stack([numpy.asarray(draw[index].data.stds, dtype=float) for draw in draws])
            finite = numpy.isfinite(values).all(axis=tuple(range(1, values.ndim)))
            if finite.sum() < 2:
                raise NotTried(f"{repetitions - int(finite.sum())} of its {repetitions} draws gave no finite value")
            values, stds = values[finite], stds[finite]
            bias = numpy.abs(values.mean(axis=0) - ideal)
            spread = values.std(axis=0, ddof=1)
            reported = numpy.where(numpy.isfinite(stds), stds, numpy.nan)
            said["pubs"].append({"values": int(ideal.size),
                                 "ideal": float(ideal.ravel()[0]), "mean": float(values.mean(axis=0).ravel()[0]),
                                 "bias": float(bias.max()), "spread": float(spread.max()),
                                 "reported_std": float(numpy.nanmax(numpy.nanmedian(reported, axis=0))),
                                 "error": float(numpy.sqrt(bias ** 2 + spread ** 2).max()),
                                 "not_finite": repetitions - int(finite.sum())})
        worst = max(said["pubs"], key=lambda p: p["error"])
        said.update(bias=worst["bias"], spread=worst["spread"], error=worst["error"])
    else:
        from ..slow import simulate as simulation

        for index, pub in enumerate(given.pubs):
            ideals = _sampler_ideal(pub)
            fidelities = []
            for draw in draws:
                joined = draw[index].join_data()
                flat = joined.reshape(-1) if joined.shape else joined
                for position, ideal in enumerate(ideals):
                    counts = (flat[position] if joined.shape else flat).get_int_counts()
                    total = sum(counts.values())
                    fidelities.append(simulation.hellinger_fidelity({k: v / total for k, v in counts.items()},
                                                                    ideal))
            said["pubs"].append({"fidelity": float(numpy.mean(fidelities)),
                                 "spread": float(numpy.std(fidelities, ddof=1)) if len(fidelities) > 1 else 0.0})
        worst = min(said["pubs"], key=lambda p: p["fidelity"])
        said.update(fidelity=worst["fidelity"], spread=worst["spread"])
    return said


def shots_for(accuracy, bias, spread):
    """How many times the program's shots would bring its error, √(bias² + spread²), to ACCURACY, the spread falling
    as 1/√shots; None if the bias alone is ACCURACY or more."""
    if bias >= accuracy:
        return None
    room = accuracy ** 2 - bias ** 2
    return max(1.0, spread ** 2 / room)
