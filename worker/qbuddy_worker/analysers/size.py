"""Size and depth: how big each circuit of the program is, and whether the transpiler finds a shorter one.

For each item: its qubits, the qubits it uses, its depth, its two-qubit gates
and their depth, and the count of each gate, with the gates in a box counted
as gates. For an item that is a plain circuit compiled for the device, the
circuit is compiled again for the same device at optimisation level 3, with
no approximation and a fixed seed.

**A shorter version matters** when it has at least 10% fewer two-qubit gates,
and at least one fewer. It is the transpiler's word that the two are the same
circuit: that is not shown here, and a card says so.
"""

NAME = "size"
VERSION = 1
TIME_LIMIT = 20

from . import compiled_for, flattened, gates, is_gate, two_qubit_gates  # noqa: E402

SEED = 11
SHORTER_SHARE = 0.10


def _two_qubit(instruction):
    return is_gate(instruction.operation) and instruction.operation.num_qubits == 2


def _used(circuit):
    used = set()
    for item in circuit.data:
        if item.operation.name != "barrier":
            used.update(circuit.find_bit(bit).index for bit in item.qubits)
    return used


def analyse(program):
    from qiskit.transpiler import generate_preset_pass_manager

    findings = []
    items = []
    for index, item in enumerate(program.items):
        circuit = flattened(item.circuit)
        two = two_qubit_gates(circuit)
        reading = {
            "item": index, "type": program.item_kind(item), "name": circuit.name,
            "qubits": circuit.num_qubits, "qubits_used": len(_used(circuit)),
            "depth": circuit.depth(), "gates": gates(circuit), "two_qubit_gates": two,
            "two_qubit_depth": circuit.depth(_two_qubit),
            "count": dict(sorted(circuit.count_ops().items())),
        }
        if (program.item_kind(item) == "circuit" and program.target is not None
                and not any(getattr(i.operation, "blocks", None) for i in circuit.data)
                and compiled_for(circuit, program.target)):
            manager = generate_preset_pass_manager(optimization_level=3, target=program.target,
                                                   seed_transpiler=SEED, approximation_degree=1.0)
            again = manager.run(circuit)
            two_again = two_qubit_gates(again)
            reading["at_level_3"] = {"two_qubit_gates": two_again, "depth": again.depth(),
                                     "two_qubit_depth": again.depth(_two_qubit)}
            fewer = two - two_again
            if fewer >= 1 and fewer >= SHORTER_SHARE * two:
                findings.append({
                    "kind": "shorter", "item": index, "matters": True,
                    "two_qubit_gates": two, "two_qubit_gates_shorter": two_again,
                    "depth": reading["depth"], "depth_shorter": again.depth(),
                    "how": f"generate_preset_pass_manager(optimization_level=3, seed_transpiler={SEED}) "
                           f"for {program.device}",
                    "equivalence": "not shown",
                    "says": f"Compiled again at optimisation level 3 for {program.device}, item {index} has "
                            f"{two_again} two-qubit gates where it has {two} ({fewer} fewer), and depth "
                            f"{again.depth()} where it has {reading['depth']}. That the two are the same "
                            f"circuit is the transpiler's word; it was not shown here."})
        items.append(reading)
    return {"reading": {"items": items}, "findings": findings}
