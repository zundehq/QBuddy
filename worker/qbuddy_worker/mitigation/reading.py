"""What the choice of a mitigation depends on, read from a program and the PUBs it was made from (decision 0024, 1).

For each PUB, the developer's own circuit as compiled for the device, with its
first parameter set:

- **the problem:** the primitive; an estimator's observables (how many terms,
  their Pauli weight, the qubits they act on against the qubits used, and the
  groups measured together); the parameter sets; and whether an optimiser's
  loop called the primitive;
- **the circuit:** qubits used, gates, two-qubit gates and their depth against
  the most on any one qubit, unique entangling layers, gates outside the
  Clifford group, fractional gates, control flow, measurements before the end,
  stretches, `store`; and its idle windows, scheduled as late as possible with
  the device's durations, against its qubits' T2;
- **the noise it meets,** by the digital error model of the outcomes analyser:
  each gate and wait in the light cone of what is read fails with the chance of
  a Pauli error that gives its reported error. For a sampler, the chance the
  whole circuit runs without one. For an estimator, how much of each
  observable term's ideal value survives: its gates' chances, times (1 − 2e)
  for the reported measurement error e of each qubit it reads. From these, the
  most the noise can move each value the PUB returns, Σ |c| (1 − s) over its
  terms of coefficient c and survival s: before mitigation, and with the
  readout's part taken away, as TREX takes it. A bound, reached when each
  term's ideal value is ±1; QBuddy's, not IBM's. And PEC's γ², roughly
  exp(4 Σ e) over the two-qubit gates in that light cone: QBuddy's estimate.

And for the program: what mitigation the developer's options already ask for,
as the client recorded them in it.

A reading that cannot be made is None, and said so: it is never guessed.
"""

import math

CLIFFORD = frozenset({"id", "x", "y", "z", "h", "s", "sdg", "sx", "sxdg", "cx", "cz", "cy", "ecr", "swap", "iswap",
                      "dcx"})
ROTATIONS = frozenset({"rz", "rx", "ry", "p", "u1", "rzz", "rxx", "ryy", "rzx"})
TWIRLABLE = frozenset({"cx", "cz", "ecr"})            # "standard Clifford two-qubit gates (CNOT, ECR, CZ)"
FOLDABLE = frozenset({"cz", "ecr", "cx", "cy", "swap"})  # "Clifford gates that folding amplifies"
FRACTIONAL = frozenset({"rx", "rzz"})
NOT_GATES = frozenset({"barrier", "measure", "delay", "reset", "store"})
FITS = 4  # an idle window fits a decoupling sequence when it is this many times as long as the qubit's x
# Distinct observable supports whose light cones are followed; past this, no bound is given, and the reading says so.
# About 15 ms each on a 156-qubit circuit of two layers (15 December 2026): 512 is under 8 s.
MOST_SUPPORTS = 512


def _angles_clifford(operation):
    for value in operation.params:
        try:
            angle = float(value)
        except (TypeError, ValueError):
            return False
        turns = angle / (math.pi / 2)
        if abs(turns - round(turns)) > 1e-9:
            return False
    return True


def is_clifford(operation):
    name = operation.name
    if name in CLIFFORD:
        return True
    if name in ROTATIONS:
        return _angles_clifford(operation)
    return False


def _layers(circuit):
    from qiskit.converters import circuit_to_dag

    layers = set()
    for layer in circuit_to_dag(circuit).layers():
        pairs = frozenset(tuple(sorted(circuit.find_bit(q).index for q in node.qargs))
                          for node in layer["graph"].op_nodes()
                          if node.op.num_qubits == 2 and node.op.name not in NOT_GATES)
        if pairs:
            layers.add(pairs)
    return len(layers)


def _pauli(error, qubits):
    dimension = 2 ** qubits
    return min(1.0, max(0.0, error * (dimension + 1) / dimension))


def _gate_error(target, name, qubits):
    if target is None or name not in target.operation_names:
        return None
    figures = target[name].get(tuple(qubits))
    return None if figures is None or figures.error is None else figures.error


def _idle(circuit, target):
    """Idle windows between each qubit's first and last instruction, by the device's durations (IBM's method)."""
    import statistics

    from qiskit.transpiler import PassManager
    from qiskit.transpiler.passes import ALAPScheduleAnalysis, PadDelay, RemoveBarriers

    timed = PassManager([RemoveBarriers(), ALAPScheduleAnalysis(target=target), PadDelay(target=target)]).run(circuit)
    used = {timed.find_bit(q).index for item in timed.data if item.operation.name not in ("delay", "barrier")
            for q in item.qubits}
    sequence = {q: [] for q in used}
    for item in timed.data:
        name = item.operation.name
        qubits = [timed.find_bit(q).index for q in item.qubits]
        if name == "delay":
            seconds = item.operation.duration * target.dt
        else:
            figures = target[name].get(tuple(qubits)) if name in target.operation_names else None
            seconds = (figures.duration or 0.0) if figures is not None else 0.0
        for q in qubits:
            if q in sequence:
                sequence[q].append((name, seconds))
    windows, fractions, fit = [], [], 0
    for q, ops in sequence.items():
        while ops and ops[0][0] == "delay":
            ops.pop(0)
        while ops and ops[-1][0] in ("measure", "delay"):
            ops.pop()
        span = sum(s for _, s in ops)
        own = [s for n, s in ops if n == "delay"]
        windows += own
        if span:
            fractions.append(sum(own) / span)
        x = target["x"].get((q,)) if "x" in target.operation_names else None
        if x is not None and x.duration:
            fit += sum(1 for s in own if s >= FITS * x.duration)
    t2 = [target.qubit_properties[q].t2 for q in used
          if target.qubit_properties and target.qubit_properties[q] is not None and target.qubit_properties[q].t2]
    median_t2 = statistics.median(t2) if t2 else None
    longest = max(windows, default=0.0)
    return {"length_ns": round(float(timed.estimate_duration(target, unit="s")) * 1e9, 1),
            "windows": len(windows), "fit_decoupling": fit,
            "longest_ns": round(longest * 1e9, 1),
            "idle_fraction_median": round(statistics.median(fractions), 4) if fractions else 0.0,
            "median_t2_us": None if median_t2 is None else round(median_t2 * 1e6, 2),
            "longest_against_t2": None if not median_t2 else round(longest / median_t2, 6)}, timed


def wait_fidelity(properties, seconds):
    """The chance that a qubit's wait of SECONDS causes no error, by the digital model: the process fidelity of
    thermal relaxation with no excited population, (1 + e^(−t/T1) + 2 e^(−t/T2)) / 4, T2 at most 2 T1. It equals the
    outcomes analyser's, which builds Aer's channel to get it (a test holds the two together), at a thousandth of the
    time. None when T1 or T2 is not reported."""
    if properties is None or not properties.t1 or not properties.t2:
        return None
    if not seconds:
        return 1.0
    t2 = min(properties.t2, 2 * properties.t1)
    return (1 + math.exp(-seconds / properties.t1) + 2 * math.exp(-seconds / t2)) / 4


class Timed:
    """A scheduled circuit, with each instruction's qubits, and the digital model's chance that it causes no error
    (None when the device reports no figure), computed once for all the light cones followed in it."""

    def __init__(self, timed, target):
        self.circuit = timed
        self.target = target
        self.qubits, self.fidelity, self.two = [], [], []
        properties = target.qubit_properties
        for item in timed.data:
            name = item.operation.name
            physical = [timed.find_bit(q).index for q in item.qubits]
            self.qubits.append(physical)
            fidelity, two = 1.0, 0.0
            if name in ("measure", "barrier", "reset", "store"):
                pass
            elif name == "delay":
                fidelity = wait_fidelity(properties[physical[0]] if properties else None,
                                         item.operation.duration * target.dt)
            else:
                error = _gate_error(target, name, physical)
                fidelity = None if error is None else 1.0 - _pauli(error, len(physical))
                if error is not None and len(physical) == 2:
                    two = _pauli(error, 2)
            self.fidelity.append(fidelity)
            self.two.append(two)

    def cone(self, qubits):
        """The indices of the instructions whose qubits can reach QUBITS by the end."""
        inside, kept = set(qubits), []
        for index in range(len(self.qubits) - 1, -1, -1):
            touched = self.qubits[index]
            if self.circuit.data[index].operation.name == "barrier":
                continue
            if inside.intersection(touched):
                inside.update(touched)
                kept.append(index)
        return kept


def _survival(timed, qubits, read):
    """The digital model's chance that the gates and waits in the light cone of QUBITS, of the Timed circuit, cause
    no error; times (1 − e) for each qubit READ ("chance") or (1 − 2e) ("signal"). And how many had no figure, Σ e over
    its two-qubit gates, and the gates' part alone."""
    product, unknown, two = 1.0, 0, 0.0
    for index in timed.cone(qubits):
        fidelity = timed.fidelity[index]
        two += timed.two[index]
        if fidelity is None:
            unknown += 1
            continue
        product *= fidelity
    gates = product
    for qubit, how in read:
        error = _gate_error(timed.target, "measure", [qubit])
        if error is None:
            unknown += 1
            continue
        product *= max(0.0, 1.0 - error) if how == "chance" else max(0.0, 1.0 - 2 * error)
    return product, unknown, two, gates


def _support(label):
    return tuple(sorted(i for i, p in enumerate(reversed(label)) if p != "I"))


def _terms(observables):
    """Each Pauli term of an ObservablesArray, as its support, over every element."""
    return [_support(label) for element in observables.ravel().tolist() for label in element]


def _bounds(observables, survival):
    """The most the noise can move each value: Σ |c| (1 − s) over each element's terms, before mitigation and with
    the readout's part taken away; and Σ |c| over its terms that are not the identity. The largest over elements."""
    worst = {"unmitigated": 0.0, "after_readout": 0.0, "scale": 0.0}
    for element in observables.ravel().tolist():
        said = {"unmitigated": 0.0, "after_readout": 0.0, "scale": 0.0}
        for label, coefficient in element.items():
            support = _support(label)
            if not support:
                continue
            size = abs(complex(coefficient))
            full, gates = survival[support]
            said["unmitigated"] += size * (1 - full)
            said["after_readout"] += size * (1 - gates)
            said["scale"] += size
        for key in worst:
            worst[key] = max(worst[key], said[key])
    return {key: round(value, 6) for key, value in worst.items()}


def _groups(observables):
    from qiskit.quantum_info import SparsePauliOp

    labels = sorted({label for element in observables.ravel().tolist() for label in element})
    if not labels:
        return 0
    return len(SparsePauliOp(labels).group_commuting(qubit_wise=True))


def measured_qubits(circuit):
    return sorted({circuit.find_bit(item.qubits[0]).index for item in circuit.data if item.operation.name == "measure"})


def read_pub(pub, primitive, target):
    """The readings of one PUB: its circuit bound to its first parameter set, on the device's TARGET (or None)."""
    from ..analysers import compiled_for, flattened, has_control_flow

    circuit = flattened(pub.circuit)
    values = pub.parameter_values
    if circuit.num_parameters:
        first = values.as_array(circuit.parameters).reshape(-1, circuit.num_parameters)[0]
        circuit = circuit.assign_parameters(first)
    parameter_sets = int(math.prod(values.shape)) if values.shape else 1
    reading = {"primitive": primitive, "parameter_sets": parameter_sets}

    # The circuit's structure.
    ops = circuit.count_ops()
    gates = [item for item in circuit.data if item.operation.name not in NOT_GATES
             and not getattr(item.operation, "blocks", None)]
    two = [item for item in gates if item.operation.num_qubits == 2]
    per_qubit = {}
    for item in two:
        for q in item.qubits:
            index = circuit.find_bit(q).index
            per_qubit[index] = per_qubit.get(index, 0) + 1
    non_clifford = [item for item in gates if not is_clifford(item.operation)]
    rotations = [item for item in non_clifford if item.operation.name in ROTATIONS]
    used = sorted({circuit.find_bit(q).index for item in circuit.data
                   if item.operation.name not in ("barrier", "delay") for q in item.qubits})
    measured = measured_qubits(circuit)
    done, mid, after = set(), False, False
    for item in circuit.data:
        qubits = {circuit.find_bit(q).index for q in item.qubits}
        if item.operation.name == "barrier":
            continue
        if qubits & done:
            mid = True
        if item.operation.name == "measure":
            done |= qubits
    dynamic = has_control_flow(circuit)
    reading["circuit"] = {
        "qubits_used": len(used), "gates": len(gates), "two_qubit_gates": len(two),
        "two_qubit_depth": circuit.depth(lambda i: i.operation.num_qubits == 2 and i.operation.name not in NOT_GATES),
        "most_on_one_qubit": max(per_qubit.values(), default=0),
        "unique_layers": _layers(circuit) if not dynamic else None,
        "two_qubit_names": sorted({item.operation.name for item in two}),
        "non_clifford": len(non_clifford), "non_clifford_rotations": len(rotations),
        "non_clifford_share": round(len(non_clifford) / len(gates), 4) if gates else 0.0,
        "rzz_share": round(sum(1 for i in two if i.operation.name == "rzz") / len(two), 4) if two else 0.0,
        "fractional": sorted(FRACTIONAL & set(ops)),
        "dynamic": dynamic, "mid_circuit_measurement": mid or dynamic,
        "terminal_measurements": bool(measured) and not mid if primitive == "sampler" else True,
        "measured_qubits": len(measured) if primitive == "sampler" else None,
        "stretches": bool(getattr(circuit, "num_stretches", 0)), "store": "store" in ops,
    }

    # The problem: an estimator's observables.
    support_all = set(measured)
    if primitive == "estimator":
        terms = _terms(pub.observables)
        weights = [len(t) for t in terms]
        support_all = set().union(*terms) if terms else set()
        reading["observables"] = {
            "terms": len(terms), "distinct": len(set(terms)),
            "most_weight": max(weights, default=0),
            "median_weight": sorted(weights)[len(weights) // 2] if weights else 0,
            "support": len(support_all), "groups": _groups(pub.observables)}
    else:
        reading["observables"] = None

    # The device's figures: idle time, and the noise in the light cone of what is read.
    reading["idle"] = None
    reading["noise"] = None
    reading["precision"] = getattr(pub, "precision", None)
    reading["shots"] = getattr(pub, "shots", None)
    if target is not None and not dynamic and compiled_for(circuit, target):
        idle, scheduled = _idle(circuit, target)
        reading["idle"] = idle
        timed = Timed(scheduled, target)
        if primitive == "sampler":
            chance, unknown, two_sum, _ = _survival(timed, measured, [(q, "chance") for q in measured])
            reading["noise"] = {"error_free": round(chance, 6), "unknown": unknown}
        else:
            supports = sorted({s for s in _terms(pub.observables) if s}, key=len, reverse=True)
            survival, unknown = {}, 0
            for support in supports[:MOST_SUPPORTS]:
                signal, missed, _, gates = _survival(timed, support, [(q, "signal") for q in support])
                survival[support] = (signal, gates)
                unknown = max(unknown, missed)
            _, _, two_sum, _ = _survival(timed, sorted(support_all), [])
            signals = sorted(signal for signal, _ in survival.values())
            reading["noise"] = {"signal_median": round(signals[len(signals) // 2], 6) if signals else None,
                                "signal_least": round(signals[0], 6) if signals else None,
                                "supports": len(supports), "unknown": unknown,
                                "bound": _bounds(pub.observables, survival) if len(supports) <= MOST_SUPPORTS
                                else None}
            if len(supports) > MOST_SUPPORTS:
                reading["noise"]["bound_not_known"] = (f"its observables act on {len(supports)} different sets of "
                                                       f"qubits; QBuddy follows at most {MOST_SUPPORTS}")
        reading["noise"]["gamma_squared"] = round(math.exp(4 * two_sum), 3) if two_sum < 50 else float("inf")
        reading["noise"]["two_qubit_error_sum"] = round(two_sum, 6)
        readout = [_gate_error(target, "measure", [q]) for q in sorted(support_all)]
        readout = [e for e in readout if e is not None]
        reading["noise"]["readout_error_median"] = round(sorted(readout)[len(readout) // 2], 6) if readout else None
    return reading


def _peaked(pub):
    """The largest ideal probability of a sampler PUB's outcomes, with its first parameter set; None if not computed."""
    from ..analysers import flattened
    from ..slow import simulate

    circuit = flattened(pub.circuit)
    if circuit.num_parameters:
        first = pub.parameter_values.as_array(circuit.parameters).reshape(-1, circuit.num_parameters)[0]
        circuit = circuit.assign_parameters(first)
    try:
        piece = simulate.cut(circuit)
        if not piece.measured or piece.qubits > simulate.MOST_QUBITS_EXACT:
            return None
        return max(simulate.ideal(piece).values())
    except simulate.NotShown:
        return None


def what_it_does(program):
    """The mitigation the developer's options ask for, as the client recorded them in the program."""
    passthrough = getattr(program.quantum_program, "passthrough_data", None) or {}
    options = ((passthrough.get("post_processor") or {}).get("options")) or {}
    twirling = options.get("twirling") or {}
    decoupling = options.get("dynamical_decoupling") or {}
    resilience = options.get("resilience") or {}
    zne = resilience.get("zne") or {}
    said = {"recorded": bool(options),
            "resilience_level": options.get("resilience_level"),
            "trex": bool(resilience.get("measure_mitigation")),
            "zne": (zne.get("amplifier") or "gate_folding") if resilience.get("zne_mitigation") else None,
            "pec": bool(resilience.get("pec_mitigation")),
            "twirl_gates": bool(twirling.get("enable_gates")),
            "twirl_measure": bool(twirling.get("enable_measure")),
            "twirl_strategy": twirling.get("strategy"),
            "twirl_group": twirling.get("group"),
            "decoupling": bool(decoupling.get("enable")),
            "decoupling_sequence": decoupling.get("sequence_type") if decoupling.get("enable") else None}
    techniques = []
    if said["pec"]:
        techniques.append("pec")
    if said["zne"] == "pea":
        techniques.append("zne-pea")
    elif said["zne"]:
        techniques.append("zne-gate-folding")
    if said["trex"]:
        techniques.append("trex")
    if said["twirl_gates"]:
        techniques.append("pauli-twirling")
    if said["decoupling"]:
        techniques.append("dynamical-decoupling")
    said["techniques"] = techniques
    return said


def device_family(backend):
    configuration = getattr(backend, "configuration", None)
    kind = getattr(configuration(), "processor_type", None) if callable(configuration) else None
    return (kind or {}).get("family") if isinstance(kind, dict) else None


def read(program, given, goal=None):
    """Everything the table is run on: the program's readings, each PUB's, and the goal's."""
    target = program.target
    primitive = given.primitive if given is not None else (
        "estimator" if program.role == "estimator_v2" else "sampler" if program.role == "sampler_v2" else None)
    said = {"primitive": primitive, "device": program.device, "family": device_family(program.backend),
            "instructions": None if target is None else sorted(target.operation_names),
            "does": what_it_does(program), "goal": dict(goal or {}),
            "optimiser": getattr(given, "optimiser", None) if given is not None else None,
            "pubs": [], "from_pubs": given is not None}
    if given is None:
        return said
    for pub in given.pubs:
        reading = read_pub(pub, given.primitive, target)
        if given.primitive == "sampler":
            peak = _peaked(pub)
            reading["peak"] = None if peak is None else round(peak, 6)
        said["pubs"].append(reading)
    return said
