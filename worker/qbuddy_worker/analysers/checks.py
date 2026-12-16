"""Checks: where error checks fit in a Clifford circuit, found with Qiskit Paulice (decision 0024, section 5).

A spacetime Pauli check is an ancilla joined to the circuit at a few points,
measured at the end: a shot whose checks do not all read 0 had an error, and
is thrown away. Paulice (`add_pauli_checks`) finds checks for a Clifford
circuit, adding them one target qubit at a time: for a sampler's terminal
measurements, or for stabilisers of the state an estimator prepares.

For each item of a sampler program, or each PUB of an estimator's, with its
first parameter set:

- its circuit is cut to the qubits its measurements, or its observables'
  terms, depend on (slow/simulate.py), without its waits, which Paulice does
  not take;
- if an operation in it is outside the Clifford group, it is not checked, and
  the reading says how many are;
- each check's ancilla is a free neighbour of a qubit it uses: a qubit the
  circuit does not measure, join or depend on, on an edge whose two-qubit gate
  the device reports as working (an error under BROKEN; ibm_fez's figures in
  qiskit-ibm-runtime report seven edges at 1.0); each qubit's best edge
  first, each ancilla once, at most MOST_CHECKS;
- Paulice finds the checks with its own model of the device's figures
  (`NoiseModel.from_backend`) on those qubits and their working edges: each
  edge's reported two-qubit error, and their mean readout error;
- for each number of checks Paulice gives: the qubits, two-qubit gates and
  two-qubit depth it adds; the fraction of shots kept and the error among
  them; and the QPU time it would take to keep as many shots as the program
  asks, by the cost analyser's formula with the checked circuit's length.

**The estimate is QBuddy's own,** sampled as Paulice samples its estimate,
from SHOTS shots of faults. Each fault is carried to the end by carrying each
check and each observable back through the checked circuit (`_faults`), and a
fault flips one when the two anticommute where it happens. The faults are
Paulice's model of the gates' errors, the readout's errors at its rate, and
what Paulice's estimate leaves out: the device's waiting. The checked circuit
is scheduled on the device as late as possible, as QBuddy's simulations are,
and each wait on a qubit after its first gate is relaxation for that long made
a Pauli channel, from the qubit's T1 and T2. Without waiting, QBuddy's
estimate is Paulice's (a test holds it to that). With it, it agrees with Qiskit
Aer running the scheduled circuit with ibm_fez's noise (docs/facts.md). The
waiting is often most of the error, and the checks a circuit takes lengthen
it: on ibm_fez's figures, a 20-qubit cluster state's waiting more than doubles
what the gates' errors move its value by. Crosstalk is left out, and a
program's dynamical decoupling, which takes part of the waiting away, is said
as left out.

**A sampler's** error is the fraction of kept shots with an outcome bit
flipped, by a fault or by the readout. A sampler's check reads the parity of
its ancilla and of some payload outcomes (Paulice's `check_support`).

**An estimator** is read from the PUBs its code gave the client-side
Estimator, at most MOST_OBSERVABLES of each one's observables. A Clifford
circuit prepares a stabiliser state, in which each term's ideal value is +1 or
−1, when the term is a stabiliser of the state, or 0. A Pauli error flips a
stabiliser's value and leaves a 0 at 0, so Paulice is asked for checks for
the stabilisers among the terms (its `stabilizers`), at most MOST_TERMS of
them, the largest first. Paulice's own estimate does not say what a check does
to a value: for stabilisers it counts any error that changes the state. QBuddy
follows each stabiliser term: for each number of checks, the reading says how
far the noise moves each observable's value among the shots kept (2·Σ c·v·f
over its stabiliser terms, with v the ideal value and f the share of kept shots
that flip it), and the largest. The payload's readout errors are left to TREX
when the program uses it, and counted when it does not. The client-side
Estimator in qiskit-ibm-runtime 0.52.1 has no option to throw shots away:
checks mean running the checked circuit as a sampler, each group of terms
measured in its basis beside the checks, and the finding says so. A program
that mitigates the gates' errors already (ZNE, PEA or PEC) is read, and not
judged.

**It matters** when some number of checks brings the error among the shots
kept, or for an estimator the most the noise moves a value, under the goal's
accuracy, from above it, or halves it, while keeping at least a tenth of the
shots; the fewest such checks are said.
"""

NAME = "checks"
VERSION = 2
TIME_LIMIT = 30
READS_GOAL = True

import math  # noqa: E402
import time  # noqa: E402

from . import compiled_for, flattened  # noqa: E402

BROKEN = 0.5        # a two-qubit gate whose reported error is this or more is not used for a check
MOST_CHECKS = 16    # targets offered to Paulice, each with one ancilla
MOST_ITEMS = 8      # items read; the rest are said as not read
SHOTS = 20000       # shots of sampled faults for each estimate, as Paulice's own estimate samples them
SEED = 1            # Paulice's windowed search with its gamma cost is deterministic with a seed
MOST_OBSERVABLES = 8    # of an estimator PUB's observables, at most this many are read
MOST_TERMS = 256        # stabiliser terms given to Paulice and followed, the largest first
KEEP_AT_LEAST = 0.1
SPENT_S = 20.0      # past this, the items left are said as not read, within the time limit
CLIFFORD_NAMES = frozenset({"id", "x", "y", "z", "h", "s", "sdg", "sx", "sxdg", "cx", "cz", "cy", "ecr", "swap",
                            "iswap", "dcx"})
QUARTER_TURNS = frozenset({"rz", "rx", "ry", "p", "u1", "rzz", "rxx", "ryy", "rzx"})


def _clifford(operation, seen):
    """Whether the operation is in the Clifford group: by its name, its angle in quarter turns, or Qiskit's own test."""
    name = operation.name
    if name in CLIFFORD_NAMES:
        return True
    key = (name, tuple(str(p) for p in operation.params))
    if key in seen:
        return seen[key]
    said = False
    if not getattr(operation, "is_parameterized", lambda: False)():
        if name in QUARTER_TURNS and len(operation.params) == 1:
            turns = float(operation.params[0]) / (math.pi / 2)
            said = abs(turns - round(turns)) < 1e-9
        else:
            try:
                from qiskit.quantum_info import Clifford

                Clifford(operation)
                said = True
            except Exception:  # Qiskit refuses it: it is not a Clifford operation
                said = False
    seen[key] = said
    return said


def _two_qubit(circuit):
    return [item for item in circuit.data if item.operation.num_qubits == 2 and item.operation.name != "barrier"]


def _two_qubit_depth(circuit):
    return circuit.depth(lambda item: item.operation.num_qubits == 2 and item.operation.name != "barrier")


class _Working:
    """The device as Paulice's NoiseModel.from_backend reads it: its target, with only the edges that work."""

    def __init__(self, target, edges):
        self.target = target
        self.num_qubits = target.num_qubits
        self.coupling_map = edges


def _edges(target):
    """Each working edge, each way the device runs it, with its mean reported two-qubit error: the edges every
    two-qubit instruction has, as Paulice's NoiseModel.from_backend reads them, with an error under BROKEN."""
    names = [o.name for o in target.operations if getattr(o, "num_qubits", None) == 2]
    errors = {}
    for name in names:
        for qargs, properties in (target[name] or {}).items():
            if qargs is not None and len(qargs) == 2:
                errors.setdefault(tuple(qargs), []).append(None if properties is None else properties.error)
    return {edge: sum(said) / len(said) for edge, said in errors.items()
            if len(said) == len(names) and all(e is not None for e in said) and sum(said) / len(said) < BROKEN}


def _busy(circuit):
    """The qubits the item joins with two-qubit operations, measures, resets or uses with a classical bit."""
    index = {bit: n for n, bit in enumerate(circuit.qubits)}
    busy = set()
    for item in circuit.data:
        name = item.operation.name
        if name in ("barrier", "delay"):
            continue
        if item.operation.num_qubits >= 2 or name in ("measure", "reset") or item.clbits:
            busy.update(index[q] for q in item.qubits)
    return busy


def _pairs(payload, busy, edges, target):
    """(target qubit, ancilla) pairs on the device: each payload qubit with its best free neighbour, best edge first."""
    readout = target["measure"] if "measure" in target.operation_names else {}
    free = {}
    for (a, b), error in edges.items():
        if a in payload and b not in payload and b not in busy:
            figures = readout.get((b,)) if readout else None
            if figures is not None and figures.error is not None and figures.error < BROKEN:
                free.setdefault(a, []).append((error, b))
    offered = sorted((error, a, b) for a, options in free.items() for error, b in options)
    targeted, used, pairs = set(), set(), []
    for error, a, b in offered:
        if a in targeted or b in used:
            continue
        pairs.append((a, b, error))
        targeted.add(a)
        used.add(b)
        if len(pairs) == MOST_CHECKS:
            break
    return pairs


def _noise(target, edges, payload, pairs):
    """Paulice's own model of the device's figures (NoiseModel.from_backend) on the payload and the ancillas, on
    their working edges, with each target's ancilla edge under every number Paulice may give that ancilla: it
    numbers them by the checks it has added so far (n + j for the j-th), not by the targets it was offered."""
    from qiskit_paulice import NoiseModel

    physical = payload + [b for _, b, _ in pairs]
    inside = set(physical)
    model = NoiseModel.from_backend(_Working(target, [e for e in edges if e[0] in inside and e[1] in inside]),
                                    physical)
    gates = dict(model.gate_noise or {})
    n = len(payload)
    position = {q: k for k, q in enumerate(payload)}
    for j, (a, _, _) in enumerate(pairs):
        t = position[a]
        own, back = gates.get((t, n + j)), gates.get((n + j, t))
        for m in range(len(pairs)):
            if own is not None:
                gates[(t, n + m)] = own
            if back is not None:
                gates[(n + m, t)] = back
    return NoiseModel(gate_noise=gates, readout_noise=model.readout_noise)


def _plain(piece):
    """The cut circuit as Paulice takes it: its gates without waits, and its measurements at the end."""
    from qiskit import ClassicalRegister, QuantumCircuit

    small = QuantumCircuit(piece.circuit.num_qubits)
    small.add_register(ClassicalRegister(piece.clbits, "c"))
    for item in piece.circuit.data:
        if item.operation.name in ("delay", "barrier"):
            continue
        small.append(item.operation, [piece.circuit.find_bit(q).index for q in item.qubits])
    for qubit, clbit in piece.measured:
        small.measure(qubit, clbit)
    return small


def _seconds(operation, target):
    unit, length = operation.unit, float(operation.duration)
    if unit == "dt":
        return length * target.dt
    return length * {"s": 1.0, "ms": 1e-3, "us": 1e-6, "ns": 1e-9, "ps": 1e-12}[unit]


def _schedule(circuit, physical, target):
    """CIRCUIT on the device, its qubit k on PHYSICAL[k], each qubit it does not measure measured at the end (as an
    estimator's are, in their bases), scheduled as late as possible as QBuddy's simulations are. Its steps on
    CIRCUIT's own qubits, (operation, qubits, seconds of a wait or None), and its length in seconds; None, None when
    the device's figures do not time an instruction in it."""
    from qiskit import QuantumCircuit

    from ..slow import simulate

    whole = QuantumCircuit(target.num_qubits, circuit.num_clbits + circuit.num_qubits)
    measured = set()
    for item in circuit.data:
        qubits = [physical[circuit.find_bit(q).index] for q in item.qubits]
        whole.append(item.operation, qubits, [circuit.find_bit(c).index for c in item.clbits])
        if item.operation.name == "measure":
            measured.update(qubits)
    for k, qubit in enumerate(physical):
        if qubit not in measured:
            whole.measure(qubit, circuit.num_clbits + k)
    try:
        done, length = simulate.scheduled(whole, target)
    except Exception:  # an instruction the device's figures do not time: no schedule, and said so
        return None, None
    back = {qubit: k for k, qubit in enumerate(physical)}
    steps = []
    for item in done.data:
        qubits = [done.find_bit(q).index for q in item.qubits]
        if not all(q in back for q in qubits):
            continue    # a wait on a qubit the circuit does not use
        seconds = _seconds(item.operation, target) if item.operation.name == "delay" else None
        steps.append((item.operation, [back[q] for q in qubits], seconds))
    return steps, length


def _row(variant, plain, payload, ancillas, keep, length, plain_length, costed, rep_delay_s):
    """What a number of checks adds and keeps, and the QPU time to keep as many shots: a variant's row."""
    row = {"checks": len(variant.check_qubits), "ancillas": ancillas,
           "targets": [payload[t] for t in variant.target_qubits],
           "qubits_added": variant.circuit.num_qubits - plain.num_qubits,
           "two_qubit_gates_added": len(_two_qubit(variant.circuit)) - len(_two_qubit(plain)),
           "two_qubit_depth_added": _two_qubit_depth(variant.circuit) - _two_qubit_depth(plain),
           "keep": round(keep, 4), "keep_stderr": round(math.sqrt(keep * (1 - keep) / SHOTS), 4),
           "length_added_ns": None if length is None or plain_length is None
           else round((length - plain_length) * 1e9, 1)}
    executions = None if costed is None else costed.get("executions")
    item_length = None if costed is None or costed.get("length_ns") is None else costed["length_ns"] * 1e-9
    if (executions is not None and item_length is not None and rep_delay_s is not None and keep > 0
            and row["length_added_ns"] is not None):
        before = executions * (rep_delay_s + item_length)
        after = executions / keep * (rep_delay_s + item_length + row["length_added_ns"] * 1e-9)
        row["qpu_s_added"] = round(after - before, 3)
    return row


def check(item, target, costed=None, rep_delay_s=None):
    """One item's checks, or why it is not checked: a dict for the reading."""
    from qiskit_paulice import add_pauli_checks

    from ..slow import simulate

    circuit = flattened(item.circuit)
    if not compiled_for(circuit, target):
        raise simulate.NotShown("it is not compiled for the device")
    sets, total = simulate.parameter_sets(item)
    circuit = simulate.bound(circuit, sets[0])
    piece = simulate.cut(circuit)
    if not piece.measured:
        raise simulate.NotShown("it measures nothing")
    seen = {}
    outside = sum(1 for i in piece.circuit.data if i.operation.name not in ("delay", "barrier")
                  and not _clifford(i.operation, seen))
    said = {"qubits": piece.qubits, "parameter_sets": total}
    if outside:
        gates = sum(1 for i in piece.circuit.data if i.operation.name not in ("delay", "barrier"))
        raise simulate.NotShown(f"{outside} of its {gates} gates are outside the Clifford group, and Paulice checks "
                                f"Clifford circuits only")
    plain = _plain(piece)
    if not _two_qubit(plain):
        raise simulate.NotShown("it has no two-qubit gate for a check to protect")
    edges = _edges(target)
    payload = list(piece.physical)
    pairs = _pairs(set(payload), _busy(circuit), edges, target)
    if not pairs:
        raise simulate.NotShown("no qubit it uses has a free neighbour on a working edge")
    position = {q: n for n, q in enumerate(payload)}
    noise = _noise(target, edges, payload, pairs)
    variants = add_pauli_checks(plain, [position[a] for a, _, _ in pairs], noise, seed=SEED)
    ancilla_of = {position[a]: b for a, b, _ in pairs}
    _, plain_length = _schedule(plain, payload, target)
    measured = sorted({qubit for qubit, _ in piece.measured})
    # An outcome is wrong when a fault flips one of its bits: Z on each measured qubit, at the end.
    terms = ["I" * (len(payload) - 1 - q) + "Z" + "I" * q for q in measured]
    rows = []
    for variant in variants:
        # Paulice numbers a variant's ancillas by the checks it added, not by the targets offered: the j-th is
        # joined to its j-th target, whose ancilla QBuddy chose.
        ancillas = [ancilla_of[t] for t in variant.target_qubits]
        kept, flipped, length, waited = _sampled(variant, terms, noise, payload + ancillas, target, read_out=measured)
        keep = float(kept.mean())
        row = _row(variant, plain, payload, ancillas, keep, length, plain_length, costed, rep_delay_s)
        if flipped.shape[0]:
            error = float(flipped.any(axis=1).mean())
            row |= {"error": round(error, 4),
                    "error_stderr": round(math.sqrt(error * (1 - error) / flipped.shape[0]), 4)}
        else:
            row |= {"error": None, "error_stderr": None}
        rows.append(row)
    said["waiting"] = waited
    said |= {"checked": True, "payload": payload, "offered": len(pairs), "variants": rows}
    return said


# ------------------------------------------------------------ an estimator's observables


def _odd_quarter(operation):
    """Whether a rotation is an odd number of quarter turns, so that it swaps two Paulis; None if it is not quarter
    turns at all."""
    turns = float(operation.params[0]) / (math.pi / 2)
    whole = round(turns)
    if abs(turns - whole) > 1e-9:
        return None
    return whole % 2 == 1


def _conjugate(x, z, operation, qubits):
    """X and Z, the observables' bits (one row each, one column for each qubit), carried back through OPERATION on
    QUBITS: P becomes U†PU, as it is before the operation. Signs are not kept: only which errors flip which
    observables is read, and a sign does not change that."""
    name = operation.name
    if name in ("id", "x", "y", "z"):
        return x, z
    if name in ("rz", "p", "u1", "s", "sdg", "rx", "sx", "sxdg", "ry", "h"):
        q = qubits[0]
        odd = True if name in ("s", "sdg", "sx", "sxdg", "h") else _odd_quarter(operation)
        if odd is False:
            return x, z
        if odd is True:
            if name in ("rz", "p", "u1", "s", "sdg"):
                z[:, q] ^= x[:, q]
            elif name in ("rx", "sx", "sxdg"):
                x[:, q] ^= z[:, q]
            else:
                x[:, q], z[:, q] = z[:, q].copy(), x[:, q].copy()
            return x, z
    elif name == "cz":
        a, b = qubits
        z[:, a] ^= x[:, b]
        z[:, b] ^= x[:, a]
        return x, z
    elif name == "cx":
        c, t = qubits
        x[:, t] ^= x[:, c]
        z[:, c] ^= z[:, t]
        return x, z
    elif name == "swap":
        a, b = qubits
        x[:, [a, b]] = x[:, [b, a]]
        z[:, [a, b]] = z[:, [b, a]]
        return x, z
    from qiskit.quantum_info import PauliList

    carried = PauliList.from_symplectic(z, x).evolve(operation, qargs=list(qubits), frame="h")
    return carried.x.copy(), carried.z.copy()


def _faults(steps, x, z, noise, relaxing):
    """Each fault in STEPS, with its rate and which observables it flips at the end. The observables (X and Z, one
    row each) are carried back through the circuit, and a fault flips one when the two anticommute where it happens.
    Each fault fires an odd number of times with chance (1 − e^(−2·rate))/2, as in Paulice's own estimate.

    - After each two-qubit gate, each generator of the edge's channel in Paulice's model.
    - In each wait on a qubit after its first gate, Pauli X and Y at t/4T1 and Z at t/2T2 − t/4T1, from RELAXING
      (qubit: T1, T2): relaxation for t seconds made a Pauli channel, which keeps ⟨X⟩ and ⟨Y⟩ to e^(−t/T2) and ⟨Z⟩
      to e^(−t/T1), as Aer's relaxation on a twirled circuit does. A qubit waits in |0⟩ before its first gate, which
      relaxation leaves alone."""
    import numpy

    rates, flips = [], []
    gates = noise.gate_noise or {}
    first = {}
    for k, (operation, qubits, _) in enumerate(steps):
        if operation.name not in ("delay", "barrier"):
            for q in qubits:
                first.setdefault(q, k)
    for k in range(len(steps) - 1, -1, -1):
        operation, qubits, seconds = steps[k]
        name = operation.name
        if name == "delay":
            q = qubits[0]
            if seconds and q in relaxing and first.get(q, k) < k:
                t1, t2 = relaxing[q]
                t2 = min(t2, 2 * t1)
                x_rate = seconds / (4 * t1)
                ox, oz = x[:, q].astype(numpy.uint8), z[:, q].astype(numpy.uint8)
                flips.extend([oz[None, :], (ox ^ oz)[None, :], ox[None, :]])    # X, Y, Z
                rates.extend([x_rate, x_rate, max(seconds / (2 * t2) - x_rate, 0.0)])
            continue
        if name in ("measure", "barrier"):
            continue
        if len(qubits) == 2:
            generators = gates.get((qubits[0], qubits[1]), [])
            if generators:
                gx = numpy.array([[p[0] in "XY", p[1] in "XY"] for p, _ in generators], dtype=numpy.uint8)
                gz = numpy.array([[p[0] in "ZY", p[1] in "ZY"] for p, _ in generators], dtype=numpy.uint8)
                ox, oz = x[:, qubits].astype(numpy.uint8), z[:, qubits].astype(numpy.uint8)
                flips.append(((ox @ gz.T + oz @ gx.T) % 2).T)
                rates.extend(rate for _, rate in generators)
        x, z = _conjugate(x, z, operation, qubits)
    if not rates:
        return numpy.zeros(0), numpy.zeros((0, x.shape[0]), dtype=numpy.uint8)
    return numpy.array(rates, dtype=float), numpy.concatenate(flips).astype(numpy.uint8)


def _sampled(checked, terms, noise, physical, target, read_out=(), waiting=True):
    """QBuddy's own estimate of a circuit Paulice checked, its qubit k on PHYSICAL[k]: which of SHOTS shots its
    checks keep, which of TERMS (Paulis on the payload, Qiskit's labels) each kept shot's faults flip, the circuit's
    length in seconds (None if not known) and whether its waiting is in. A check reads the parity of the outcomes
    of the qubits in its support: its ancilla, and for a sampler's checks some of the payload's measured qubits
    (Paulice's `check_support`). The faults: Paulice's model of the gates' errors; the device's waiting, when
    WAITING and the device's figures time the circuit; and the readout's errors at the rate of Paulice's model, on
    the checks' ancillas and on the payload qubits in READ_OUT, where one flips each check and each term that acts
    on its qubit. Sampled as Paulice samples them: each fault fires a Poisson number of times in all, spread over
    the shots."""
    import numpy
    from qiskit.quantum_info import PauliList

    circuit = checked.circuit
    total = circuit.num_qubits
    ancillas = list(checked.check_qubits)
    rows = []
    for support in checked.check_support:
        label = ["I"] * total
        for q in support:
            label[total - 1 - q] = "Z"
        rows.append("".join(label))
    rows += ["I" * (total - len(label)) + label for label in terms]
    observed = PauliList(rows)
    steps, length = _schedule(circuit, physical, target)
    relaxing = {}
    if waiting and steps is not None:
        for k, qubit in enumerate(physical):
            figures = target.qubit_properties[qubit] if target.qubit_properties else None
            if figures is not None and figures.t1 and figures.t2:
                relaxing[k] = (figures.t1, figures.t2)
    waited = bool(relaxing)
    if steps is None or not waited:
        steps = [(item.operation, [circuit.find_bit(q).index for q in item.qubits], None) for item in circuit.data]
    rates, flips = _faults(steps, observed.x.copy(), observed.z.copy(), noise, relaxing)
    if noise.readout_noise:
        readout = -math.log(1 - 2 * noise.readout_noise) / 2
        extra = [(observed.x[:, q] | observed.z[:, q]).astype(numpy.uint8)
                 for q in sorted(set(ancillas) | set(read_out))]
        if extra:
            rates = numpy.concatenate([rates, numpy.full(len(extra), readout)])
            flips = numpy.concatenate([flips, numpy.array(extra, dtype=numpy.uint8)])
    rng = numpy.random.default_rng(SEED)
    fired = numpy.repeat(numpy.arange(len(rates)), rng.poisson(SHOTS * rates)) if len(rates) else numpy.zeros(0, int)
    shot = rng.integers(0, SHOTS, len(fired))
    seen = numpy.zeros((SHOTS, len(rows)), dtype=numpy.uint8)
    numpy.bitwise_xor.at(seen, shot, flips[fired])
    kept = ~seen[:, :len(ancillas)].any(axis=1)
    return kept, seen[kept][:, len(ancillas):], length, waited


def _local(label, position, width):
    """A term on the device's qubits (Qiskit's order: qubit 0 rightmost), written on the payload's."""
    local = ["I"] * width
    for q, p in enumerate(reversed(label)):
        if p != "I":
            local[position[q]] = p
    return "".join(reversed(local))


def _stabilisers(plain, elements, position):
    """The observables' terms on the payload, with their ideal values in the state PLAIN prepares (±1 for a
    stabiliser of it, 0 otherwise), each element's coefficients for the stabilisers, and the stabilisers, the
    largest first, at most MOST_TERMS."""
    from qiskit.quantum_info import Pauli, StabilizerState

    state = StabilizerState(plain)
    width = plain.num_qubits
    ideal, weight = {}, {}
    for element in elements:
        for label, coefficient in element.items():
            local = _local(label, position, width)
            if set(local) == {"I"}:
                continue
            if local not in ideal:
                ideal[local] = int(round(complex(state.expectation_value(Pauli(local))).real))
            weight[local] = weight.get(local, 0.0) + abs(complex(coefficient))
    stabilisers = sorted((t for t, v in ideal.items() if v), key=lambda t: -weight[t])
    return ideal, stabilisers[:MOST_TERMS], len(stabilisers)


def check_pub(pub, target, costed=None, rep_delay_s=None, readout_mitigated=False):
    """One estimator PUB's checks, or why it is not checked: a dict for the reading. For each number of checks,
    the most the noise moves an observable's value among the shots kept (its 'shift'), and each one's. The payload's
    readout errors are left out when READOUT_MITIGATED (by TREX)."""
    import numpy
    from qiskit import ClassicalRegister
    from qiskit_paulice import add_pauli_checks

    from ..slow import simulate

    circuit = flattened(pub.circuit)
    if not compiled_for(circuit, target):
        raise simulate.NotShown("it is not compiled for the device")
    values = pub.parameter_values
    if circuit.num_parameters:
        first = values.as_array(circuit.parameters).reshape(-1, circuit.num_parameters)[0]
        circuit = circuit.assign_parameters(first)
    total = int(math.prod(values.shape)) if values.shape else 1
    every = pub.observables.ravel().tolist()
    elements = every[:MOST_OBSERVABLES]
    support = sorted({q for element in elements for label in element
                      for q, p in enumerate(reversed(label)) if p != "I"})
    if not support:
        raise simulate.NotShown("its observables are the identity alone")
    measured = circuit.copy()
    register = ClassicalRegister(len(support), "qbuddy_observed")
    measured.add_register(register)
    for clbit, qubit in zip(register, support):
        measured.measure(qubit, clbit)
    piece = simulate.cut(measured)
    seen = {}
    gates = [i for i in piece.circuit.data if i.operation.name not in ("delay", "barrier")]
    outside = sum(1 for i in gates if not _clifford(i.operation, seen))
    if outside:
        raise simulate.NotShown(f"{outside} of its {len(gates)} gates are outside the Clifford group, and Paulice "
                                f"checks Clifford circuits only")
    plain = piece.circuit.copy_empty_like()
    for item in gates:
        plain.append(item)
    if not _two_qubit(plain):
        raise simulate.NotShown("it has no two-qubit gate for a check to protect")
    payload = list(piece.physical)
    position = {q: n for n, q in enumerate(payload)}
    ideal, stabilisers, how_many = _stabilisers(plain, elements, position)
    if not stabilisers:
        raise simulate.NotShown("none of its observables' terms is a stabiliser of the state it prepares: a Pauli "
                                "error leaves each one's value at 0, so a check has nothing to protect")
    edges = _edges(target)
    pairs = _pairs(set(payload), _busy(circuit), edges, target)
    if not pairs:
        raise simulate.NotShown("no qubit it uses has a free neighbour on a working edge")
    noise = _noise(target, edges, payload, pairs)
    variants = add_pauli_checks(plain, [position[a] for a, _, _ in pairs], noise, stabilizers=stabilisers, seed=SEED)
    ancilla_of = {position[a]: b for a, b, _ in pairs}
    # What each kept shot adds to each observable's shift: 2·c·ideal for each stabiliser it flips.
    weights = numpy.zeros((len(stabilisers), len(elements)))
    for e, element in enumerate(elements):
        for label, coefficient in element.items():
            local = _local(label, position, len(payload))
            if local in stabilisers:
                weights[stabilisers.index(local), e] += 2 * complex(coefficient).real * ideal[local]

    _, plain_length = _schedule(plain, payload, target)
    read_out = [] if readout_mitigated else [position[q] for q in support if q in position]
    rows = []
    for variant in variants:
        ancillas = [ancilla_of[t] for t in variant.target_qubits]
        kept, flipped, length, waited = _sampled(variant, stabilisers, noise, payload + ancillas, target,
                                                 read_out=read_out)
        row = _row(variant, plain, payload, ancillas, float(kept.mean()), length, plain_length, costed, rep_delay_s)
        if flipped.shape[0]:
            per_shot = flipped @ weights
            shifts = per_shot.mean(axis=0)
            stderrs = per_shot.std(axis=0) / math.sqrt(flipped.shape[0])
            worst = int(numpy.argmax(numpy.abs(shifts)))
            row |= {"error": round(abs(float(shifts[worst])), 4), "error_stderr": round(float(stderrs[worst]), 4),
                    "observable": worst, "shifts": [round(abs(float(v)), 4) for v in shifts]}
        else:
            row |= {"error": None, "error_stderr": None, "observable": None, "shifts": []}
        rows.append(row)
    return {"qubits": piece.qubits, "parameter_sets": total, "observables": len(elements),
            "observables_left_out": len(every) - len(elements), "stabilisers": len(stabilisers),
            "stabilisers_left_out": how_many - len(stabilisers),
            "terms_at_zero": sum(1 for v in ideal.values() if not v), "checked": True, "payload": payload,
            "offered": len(pairs), "waiting": waited, "readout": not readout_mitigated, "variants": rows}


def _pub_items(program, pubs):
    """The program's item for each PUB: its items but TREX's calibration, in order, when there is one for each."""
    passthrough = getattr(program.quantum_program, "passthrough_data", None) or {}
    calibration = {task.get("program_item_index") for task in (passthrough.get("qiskit_mitigation") or [])
                   if isinstance(task, dict) and task.get("mitigation") == "trex"}
    others = [index for index in range(len(program.items)) if index not in calibration]
    return others if len(others) == pubs else [None] * pubs


def chosen(rows, accuracy=None):
    """The fewest checks that matter by this module's rule, or None."""
    if not rows or rows[0].get("error") is None:
        return None
    bare = rows[0]["error"]
    for row in rows[1:]:
        if row["error"] is None or row["keep"] < KEEP_AT_LEAST:
            continue
        under = accuracy is not None and row["error"] <= accuracy < bare
        if under or row["error"] <= bare / 2:
            return row | {"under_accuracy": under}
    return None


WEIGHED = ("by QBuddy's sampling of Paulice's model of the gates' errors on {device}'s figures, with the readout's "
           "errors{readout} and the device's waiting (T1 and T2, the circuit scheduled as late as possible); crosstalk "
           "is left out")


def _caveats(entries, techniques):
    """What the estimate leaves out beyond crosstalk, said once for a reading."""
    said = []
    untimed = [str(entry.get("pub", entry.get("item"))) for entry in entries
               if entry.get("checked") and not entry.get("waiting")]
    if untimed:
        said.append(f"the device's figures do not time {'it' if len(untimed) == 1 else 'them'} "
                    f"({', '.join(untimed)}), so the waiting is left out there")
    if "dynamical-decoupling" in techniques:
        said.append("the waiting is reckoned without the program's dynamical decoupling, which takes part of it away")
    return "".join(f" {part[0].upper()}{part[1:]}." for part in said)


def _sampler(program, costs, accuracy):
    from ..mitigation.reading import what_it_does
    from ..slow.simulate import NotShown

    techniques = what_it_does(program)["techniques"]
    rep_delay_s = costs["rep_delay_us"] * 1e-6
    began = time.monotonic()
    items, parts, findings = [], [], []
    for index, item in enumerate(program.items):
        if index >= MOST_ITEMS or time.monotonic() - began > SPENT_S:
            items.append({"item": index, "checked": False, "why": "not read: QBuddy reads at most "
                          f"{MOST_ITEMS} items, within its time"})
            continue
        try:
            said = {"item": index} | check(item, program.target, costs["items"][index], rep_delay_s)
        except NotShown as reason:
            items.append({"item": index, "checked": False, "why": str(reason)})
            parts.append(f"item {index} is not checked: {reason}")
            continue
        items.append(said)
        rows = said["variants"]
        if len(rows) == 1:
            parts.append(f"item {index}: Paulice found no check for it, of {said['offered']} offered")
            continue
        best = min(rows[1:], key=lambda row: (row["error"] if row["error"] is not None else 1.0))
        parts.append(f"item {index}: with no check, an error of {rows[0]['error']:.3g} among its shots; with "
                     f"{best['checks']}, {best['error']:.3g} among the {best['keep']:.0%} kept")
        picked = chosen(rows, accuracy)
        if picked is None:
            continue
        more = picked.get("qpu_s_added")
        findings.append({
            "kind": "error_checks", "primitive": "sampler", "item": index, "matters": True,
            "checks": picked["checks"], "ancillas": picked["ancillas"], "targets": picked["targets"],
            "keep": picked["keep"], "error": picked["error"], "error_without": rows[0]["error"], "accuracy": accuracy,
            "two_qubit_gates_added": picked["two_qubit_gates_added"], "qpu_s_added": more,
            "says": f"In item {index}, {picked['checks']} error check{'s' if picked['checks'] != 1 else ''} found by "
                    f"Qiskit Paulice on {program.device}'s figures (ancillas on qubits "
                    f"{', '.join(str(q) for q in picked['ancillas'])}) would leave an error of {picked['error']:.3g} "
                    f"among the shots kept, against {rows[0]['error']:.3g} with none, keeping {picked['keep']:.0%} "
                    f"of them"
                    + (f", within the goal's {accuracy:g}" if picked["under_accuracy"] else "")
                    + f". They add {picked['qubits_added']} qubits and {picked['two_qubit_gates_added']} two-qubit "
                      f"gates"
                    + (f"; keeping as many shots would take about {more:.1f} s more QPU time" if more is not None
                       else "")
                    + ". Found by Qiskit Paulice; weighed "
                    + WEIGHED.format(device=program.device, readout="") + "."})
    checked = any(entry.get("checked") for entry in items)
    says = (("Error checks found by Qiskit Paulice and weighed " + WEIGHED.format(device=program.device, readout="")
             + ": ") if checked else "Not checked: ") + "; ".join(parts) + "." + (_caveats(items, techniques)
                                                                                    if checked else "")
    return {"reading": {"strength": "estimated" if checked else "not shown", "primitive": "sampler", "items": items,
                        "says": says, "shots": SHOTS}, "findings": findings}


def _estimator(program, given, costs, accuracy):
    from ..mitigation.reading import what_it_does
    from ..slow.simulate import NotShown
    from .mitigation import TITLES

    rep_delay_s = costs["rep_delay_us"] * 1e-6
    does = what_it_does(program)["techniques"]
    mitigated = [name for name in ("zne-gate-folding", "zne-pea", "pec") if name in does]
    trex = "trex" in does
    readout = " (the payload's left to TREX)" if trex else ""
    item_of = _pub_items(program, len(given.pubs))
    began = time.monotonic()
    pubs, parts, findings = [], [], []
    for index, pub in enumerate(given.pubs):
        item = item_of[index]
        if index >= MOST_ITEMS or time.monotonic() - began > SPENT_S:
            pubs.append({"pub": index, "item": item, "checked": False, "why": "not read: QBuddy reads at most "
                         f"{MOST_ITEMS} PUBs, within its time"})
            continue
        try:
            said = {"pub": index, "item": item} | check_pub(
                pub, program.target, None if item is None else costs["items"][item], rep_delay_s, trex)
        except NotShown as reason:
            pubs.append({"pub": index, "item": item, "checked": False, "why": str(reason)})
            parts.append(f"PUB {index} is not checked: {reason}")
            continue
        pubs.append(said)
        rows = said["variants"]
        if len(rows) == 1:
            parts.append(f"PUB {index}: Paulice found no check for it, of {said['offered']} offered")
            continue
        best = min(rows[1:], key=lambda row: (row["error"] if row["error"] is not None else math.inf))
        what = "its value" if said["observables"] == 1 else "a value"
        parts.append(f"PUB {index}: with no check, the noise moves {what} by up to {rows[0]['error']:.3g}; "
                     f"with {best['checks']}, {best['error']:.3g} among the {best['keep']:.0%} of shots kept")
        picked = chosen(rows, accuracy)
        if picked is None or mitigated:
            continue
        more = picked.get("qpu_s_added")
        findings.append({
            "kind": "error_checks", "primitive": "estimator", "item": item, "pub": index, "matters": True,
            "checks": picked["checks"], "ancillas": picked["ancillas"], "targets": picked["targets"],
            "keep": picked["keep"], "shift": picked["error"], "shift_without": rows[0]["error"],
            "accuracy": accuracy, "two_qubit_gates_added": picked["two_qubit_gates_added"], "qpu_s_added": more,
            "says": f"In PUB {index}, {picked['checks']} error check{'s' if picked['checks'] != 1 else ''} found by "
                    f"Qiskit Paulice for the stabilisers among its observables' terms, on {program.device}'s figures "
                    f"(ancillas on qubits {', '.join(str(q) for q in picked['ancillas'])}), would leave the noise "
                    f"moving {what} by up to {picked['error']:.3g} among the shots kept, against "
                    f"{rows[0]['error']:.3g} with none, keeping {picked['keep']:.0%} of them"
                    + (f", within the goal's {accuracy:g}" if picked["under_accuracy"] else "")
                    + f". They add {picked['qubits_added']} qubits and {picked['two_qubit_gates_added']} two-qubit "
                      f"gates"
                    + (f"; keeping as many shots would take about {more:.1f} s more QPU time" if more is not None
                       else "")
                    + ". The client-side Estimator throws no shot away: the checked circuit is run as a sampler, "
                      "each observable's terms measured in their bases beside the checks, and each shot whose checks "
                      "do not all read 0 dropped. Weighed " + WEIGHED.format(device=program.device, readout=readout)
                    + "."})
    checked = any(entry.get("checked") for entry in pubs)
    says = (("Error checks for the estimator's observables, found by Qiskit Paulice and weighed "
             + WEIGHED.format(device=program.device, readout=readout) + ": ") if checked else "Not checked: ") \
        + "; ".join(parts) + "." + (_caveats(pubs, does) if checked else "")
    if checked and mitigated:
        says += (f" The program already mitigates the gates' errors with "
                 f"{' and '.join(TITLES.get(name, name) for name in mitigated)}; checks beside it are not judged.")
    return {"reading": {"strength": "estimated" if checked else "not shown", "primitive": "estimator",
                        "pubs": pubs, "items": [], "says": says, "shots": SHOTS, "mitigated": mitigated},
            "findings": findings}


def analyse(program):
    from .. import pubs as pubs_module
    from . import cost

    goal_key = getattr(program, "goal_key", None)
    if program.target is None:
        return {"reading": {"strength": "not shown", "items": [], "goal_key": goal_key,
                            "says": "Not read: the device's figures are not known."}, "findings": []}
    accuracy = (getattr(program, "goal", None) or {}).get("accuracy")
    costs = cost.analyse(program)["reading"]
    if program.role == "sampler_v2":
        said = _sampler(program, costs, accuracy)
    else:
        given_bytes = getattr(program, "given", None)
        given = None if given_bytes is None else pubs_module.read(given_bytes)
        if given is None or given.primitive != "estimator":
            return {"reading": {"strength": "not shown", "items": [], "goal_key": goal_key,
                                "says": "Not read: error checks are found for a sampler's measurements, and for an "
                                        "estimator's observables from the PUBs its code gave the client-side "
                                        "Estimator, which were not seen."}, "findings": []}
        said = _estimator(program, given, costs, accuracy)
    said["reading"]["goal_key"] = goal_key
    return said
