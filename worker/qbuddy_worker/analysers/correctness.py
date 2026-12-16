"""Correctness: whether the program can run on the device it is meant for, as it is.

It says, for each item of the program:

- **not compiled for the device:** an instruction the device does not run, on
  the qubits it names, by the device's figures. IBM refuses such a program.
- **wider than the device:** more qubits than the device has.
- **nothing measured:** a Sampler's item with no measurement, whose result
  would hold no bits.

And for the program: **another device than the goal's**, when the program
was compiled for one device and the developer's goal names another.

Every finding here matters: each is a program that would be refused, or that
would not run what the developer meant.
"""

NAME = "correctness"
VERSION = 1
TIME_LIMIT = 5

from . import flattened  # noqa: E402

# Instructions a device's figures never list, which are not sent as such.
NOT_LISTED = frozenset({"barrier"})
# How many instructions that are not the device's are named in a finding.
NAMED = 3


def _unsupported(circuit, target):
    count = 0
    named = []
    for item in circuit.data:
        operation = item.operation
        if operation.name in NOT_LISTED:
            continue
        qubits = tuple(circuit.find_bit(bit).index for bit in item.qubits)
        if not target.instruction_supported(operation_name=operation.name, qargs=qubits):
            count += 1
            if len(named) < NAMED:
                named.append({"instruction": operation.name, "qubits": list(qubits)})
        for block in getattr(operation, "blocks", ()) or ():
            # A block's qubits are its instruction's, in order. Only one level
            # of control flow is looked into.
            for inner_item in block.data:
                inner_qubits = tuple(qubits[block.find_bit(bit).index] for bit in inner_item.qubits)
                if inner_item.operation.name in NOT_LISTED:
                    continue
                if not target.instruction_supported(operation_name=inner_item.operation.name,
                                                    qargs=inner_qubits):
                    count += 1
                    if len(named) < NAMED:
                        named.append({"instruction": inner_item.operation.name, "qubits": list(inner_qubits)})
    return count, named


def _measures(circuit):
    for item in circuit.data:
        if item.operation.name == "measure":
            return True
        for block in getattr(item.operation, "blocks", ()) or ():
            if _measures(block):
                return True
    return False


def analyse(program):
    findings = []
    items = []
    if program.goal_device and program.device and program.device != program.goal_device:
        findings.append({"kind": "another_device", "item": None, "matters": True,
                         "device": program.device, "goal_device": program.goal_device,
                         "says": f"The program was compiled for {program.device}; the goal names "
                                 f"{program.goal_device}."})
    for index, item in enumerate(program.items):
        circuit = flattened(item.circuit)
        reading = {"item": index}
        if program.target is None:
            reading["figures"] = False
        else:
            reading["figures"] = True
            wider = circuit.num_qubits > program.target.num_qubits
            reading["wider_than_device"] = wider
            if wider:
                findings.append({"kind": "wider_than_device", "item": index, "matters": True,
                                 "qubits": circuit.num_qubits, "device_qubits": program.target.num_qubits,
                                 "says": f"Item {index} has {circuit.num_qubits} qubits; {program.device} "
                                         f"has {program.target.num_qubits}."})
            else:
                count, named = _unsupported(circuit, program.target)
                reading["not_the_devices"] = count
                if count:
                    first = named[0]
                    findings.append({
                        "kind": "not_compiled_for_device", "item": index, "matters": True,
                        "instructions": count, "first": named,
                        "says": f"Item {index} is not compiled for {program.device}: {count} of its "
                                f"instructions are not ones the device runs on those qubits, the first "
                                f"{first['instruction']} on qubits {first['qubits']}. IBM refuses such a "
                                f"program; it must be transpiled for the device first."})
        if program.role == "sampler_v2":
            measured = _measures(circuit)
            reading["measures"] = measured
            if not measured:
                findings.append({"kind": "nothing_measured", "item": index, "matters": True,
                                 "says": f"Item {index} is run by a Sampler and measures nothing: its "
                                         f"result would hold no bits."})
        items.append(reading)
    return {"reading": {"items": items}, "findings": findings}
