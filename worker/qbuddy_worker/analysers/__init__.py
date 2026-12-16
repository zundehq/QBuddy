"""The fast analysers: each reads one program, from its bytes, on every save.

Each is a module with a NAME, a VERSION, a TIME_LIMIT in seconds and
`analyse(program)`, which returns `{"reading": …, "findings": […]}`. A finding
is one thing an analyser says about the program:

    {"kind": …, "item": index or None, "matters": bool, "says": text, …numbers}

`matters` is the analyser's own judgement, by a rule written in its module,
of whether the finding is worth a card. Each runs in a process of its own,
forked from the builder, and is stopped if it passes its time limit
(builder.py); one that fails or is stopped does not keep the others from
saying theirs.
"""

import json
import os
import time
import warnings

from .. import envelope

NAMES = ("correctness", "size", "idle", "light_cone", "cost", "outcomes", "mitigation", "checks")


def import_all():
    global ALL, BY_NAME
    from . import checks, correctness, cost, idle, light_cone, mitigation, outcomes, size

    ALL = [correctness, size, idle, light_cone, cost, outcomes, mitigation, checks]
    BY_NAME = {analyser.NAME: analyser for analyser in ALL}


ALL = []
BY_NAME = {}


class Program:
    """One program as the analysers see it: decoded from its bytes, with the device's figures.

    GIVEN: the bytes of the PUBs it was made from (pubs.py), or None. GOAL: the goal's fields, and GOAL_KEY the
    host's name for them, which an analyser that reads the goal says back. CALIBRATION_ID: the calibration set the
    program asked for, or None for the device's default."""

    def __init__(self, data, device, goal_device, given=None, goal=None, goal_key=None, calibration_id=None):
        from ..standins import fake_of

        self.given = given
        self.goal = dict(goal or {})
        self.goal_key = goal_key
        self.calibration_id = calibration_id

        self.inputs, self.quantum_program, self.options = envelope.decode(data)
        self.identity = envelope.identity(self.inputs)
        self.role = self.inputs["quantum_program"].get("semantic_role")
        self.items = list(self.quantum_program.items)
        self.device = device
        self.goal_device = goal_device
        self.backend = fake_of(device) if device else None
        self.target = None if self.backend is None else self.backend.target

    def item_kind(self, item):
        return "samplex" if hasattr(item, "samplex") else "circuit"


def run(data, context, names, write):
    """In a forked process: decodes the program and runs the named analysers in order, writing one JSON line for each step."""

    def tell(message):
        line = (json.dumps(message, separators=(",", ":")) + "\n").encode()
        view = memoryview(line)
        while view:
            view = view[os.write(write, view):]

    digest = envelope.digest(data)
    began = time.monotonic()
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            program = Program(data, context.get("device"), context.get("goal_device"), context.get("pubs"),
                              context.get("goal"), context.get("goal_key"), context.get("calibration_id"))
    except Exception as error:  # a program that cannot be read is said, not raised
        tell({"kind": "analysed", "sha256": digest, "failed": f"the program could not be read: "
              f"{type(error).__name__}: {str(error)[:300]}"})
        return
    tell({"kind": "program", "sha256": digest, "identity": program.identity, "role": program.role,
          "items": [{"type": program.item_kind(item), "name": item.circuit.name,
                     "qubits": item.circuit.num_qubits} for item in program.items],
          "figures": program.target is not None,
          "decoded_ms": round((time.monotonic() - began) * 1000, 1)})
    if program.identity in context.get("known", ()):
        tell({"kind": "analysed", "sha256": digest, "identity": program.identity, "cached": True})
        return
    for name in names:
        analyser = BY_NAME[name]
        tell({"kind": "starting", "analyser": name, "limit": analyser.TIME_LIMIT})
        began = time.monotonic()
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                said = analyser.analyse(program)
            answer = {"reading": said["reading"], "findings": said["findings"]}
        except Exception as error:  # one analyser's fault is its own reading
            answer = {"failed": f"{type(error).__name__}: {str(error)[:300]}", "findings": []}
        tell({"kind": "reading", "sha256": digest, "identity": program.identity, "analyser": name,
              "version": analyser.VERSION, "took_ms": round((time.monotonic() - began) * 1000, 1)} | answer)
    tell({"kind": "analysed", "sha256": digest, "identity": program.identity})


# ------------------------------------------------- what analysers share


def flattened(circuit):
    """The circuit with the body of each box written out in its place, so that gates in a box count as gates."""
    from qiskit import QuantumCircuit

    if not any(item.operation.name == "box" for item in circuit.data):
        return circuit
    flat = QuantumCircuit(*circuit.qregs, *circuit.cregs, name=circuit.name, global_phase=circuit.global_phase)
    for qubit in circuit.qubits:
        if qubit not in flat.qubits:
            flat.add_bits([qubit])
    for clbit in circuit.clbits:
        if clbit not in flat.clbits:
            flat.add_bits([clbit])

    def write_out(source, qubits, clbits):
        for item in source.data:
            q = [qubits[source.find_bit(bit).index] for bit in item.qubits]
            c = [clbits[source.find_bit(bit).index] for bit in item.clbits]
            if item.operation.name == "box":
                write_out(item.operation.blocks[0], q, c)
            else:
                flat.append(item.operation, q, c, copy=False)

    write_out(circuit, list(circuit.qubits), list(circuit.clbits))
    flat._layout = circuit.layout
    return flat


NOT_GATES = frozenset({"barrier", "measure", "delay", "reset"})


def is_gate(operation):
    return operation.name not in NOT_GATES and not getattr(operation, "blocks", None)


def two_qubit_gates(circuit):
    return sum(1 for item in circuit.data if is_gate(item.operation) and item.operation.num_qubits == 2)


def gates(circuit):
    return sum(1 for item in circuit.data if is_gate(item.operation))


def has_control_flow(circuit):
    return any(getattr(item.operation, "blocks", None) for item in circuit.data)


def compiled_for(circuit, target):
    """Whether every instruction of the circuit is one the device runs, on those qubits, by its figures. Each
    instruction and qubits is asked of the target once (a 156-qubit program asked it 6 million times before)."""
    index = {bit: position for position, bit in enumerate(circuit.qubits)}
    asked = set()
    for item in circuit.data:
        name = item.operation.name
        if name == "barrier":
            continue
        key = (name, tuple(index[bit] for bit in item.qubits))
        if key in asked:
            continue
        if not target.instruction_supported(operation_name=name, qargs=key[1]):
            return False
        asked.add(key)
    return True
