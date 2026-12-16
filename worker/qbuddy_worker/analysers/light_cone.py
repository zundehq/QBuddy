"""Light cone: gates that cannot change what is measured.

For each item that measures, Qiskit's `LightCone` pass is run on it with no
observable, so that it keeps what can affect the measurements in the
circuit; the gates it takes away cannot. Measurements, barriers, delays and
resets are not counted as gates. An item that measures nothing, or that has
control flow, is not read.

**An item with a samplex is not read.** An estimator's item measures what
its samplex adds for its observables, not what its circuit holds; read as a
circuit, every gate seemed outside the light cone (795 of 795, in a program
made on 14 December 2026). Reading the samplex is still to come.

**It matters** when at least one gate is taken away.
"""

NAME = "light_cone"
VERSION = 2
TIME_LIMIT = 10

from . import flattened, gates, has_control_flow  # noqa: E402


def analyse(program):
    from qiskit.transpiler import PassManager
    from qiskit.transpiler.passes import LightCone

    findings = []
    items = []
    for index, item in enumerate(program.items):
        if program.item_kind(item) == "samplex":
            items.append({"item": index, "read": False,
                          "why": "its samplex sets what it measures, and is not read yet"})
            continue
        circuit = flattened(item.circuit)
        if has_control_flow(circuit):
            items.append({"item": index, "read": False, "why": "control flow"})
            continue
        if not any(i.operation.name == "measure" for i in circuit.data):
            items.append({"item": index, "read": False, "why": "it measures nothing"})
            continue
        kept = PassManager([LightCone()]).run(circuit)
        before, after = gates(circuit), gates(kept)
        items.append({"item": index, "read": True, "gates": before, "gates_that_can_matter": after})
        if after < before:
            findings.append({
                "kind": "outside_light_cone", "item": index, "matters": True,
                "gates": before, "gates_outside": before - after,
                "says": f"In item {index}, {before - after} of {before} gates cannot change what is "
                        f"measured (Qiskit's LightCone pass)."})
    return {"reading": {"items": items}, "findings": findings}
