"""Idle time: where qubits wait, by the device's figures, and whether a decoupling sequence would fit there.

Each item is scheduled as late as possible (ALAP) with the durations in the
device's figures. On each qubit, a gap is time between two of its own
instructions in which it does nothing; the time before its first and after
its last is not counted. **A gap fits a decoupling sequence** when it is at
least four times as long as the device's `x` on that qubit: room for two `x`
pulses, each with its own length of space.

**It matters** when at least one gap fits and the circuit has no `delay` in
it, which is how a decoupling pass leaves a circuit: nothing has decoupled
it. An item with control flow, or not compiled for the device, is not read.
"""

NAME = "idle"
VERSION = 1
TIME_LIMIT = 10

from . import compiled_for, flattened, has_control_flow  # noqa: E402

FITS = 4  # times the length of an x


def analyse(program):
    from qiskit.transpiler import PassManager
    from qiskit.transpiler.passes import ALAPScheduleAnalysis

    findings = []
    items = []
    if program.target is None:
        return {"reading": {"figures": False, "items": []}, "findings": []}
    target = program.target
    durations = target.durations()
    dt = target.dt
    for index, item in enumerate(program.items):
        circuit = flattened(item.circuit)
        if has_control_flow(circuit):
            items.append({"item": index, "read": False, "why": "control flow"})
            continue
        if not compiled_for(circuit, target):
            items.append({"item": index, "read": False, "why": "not compiled for the device"})
            continue
        manager = PassManager([ALAPScheduleAnalysis(target=target)])
        manager.run(circuit)
        starts = manager.property_set["node_start_time"]
        busy = {}
        for node, start in starts.items():
            if node.op.name == "barrier":
                continue
            qubits = [circuit.find_bit(bit).index for bit in node.qargs]
            if node.op.name == "delay":
                length = node.op.duration if node.op.unit == "dt" else round(node.op.duration / dt)
            else:
                length = durations.get(node.op, qubits, unit="dt")
            for qubit in qubits:
                busy.setdefault(qubit, []).append((start, start + length))
        gaps = []
        for qubit, spans in busy.items():
            spans.sort()
            x_length = durations.get("x", [qubit], unit="dt") if target.instruction_supported("x", (qubit,)) else None
            for (_, end), (start, _) in zip(spans, spans[1:]):
                if start > end:
                    fits = x_length is not None and (start - end) >= FITS * x_length
                    gaps.append((start - end, qubit, end, fits))
        total = max((end for spans in busy.values() for _, end in spans), default=0)
        fitting = [gap for gap in gaps if gap[3]]
        longest = max(gaps, default=None)
        has_delay = any(i.operation.name == "delay" for i in circuit.data)
        reading = {
            "item": index, "read": True, "duration_ns": round(total * dt * 1e9, 1),
            "qubits_used": len(busy), "gaps": len(gaps),
            "idle_ns": round(sum(gap[0] for gap in gaps) * dt * 1e9, 1),
            "gaps_that_fit": len(fitting),
            "idle_in_gaps_that_fit_ns": round(sum(gap[0] for gap in fitting) * dt * 1e9, 1),
            "longest_gap": None if longest is None else {
                "qubit": longest[1], "ns": round(longest[0] * dt * 1e9, 1),
                "from_ns": round(longest[2] * dt * 1e9, 1)},
            "has_delay": has_delay,
        }
        items.append(reading)
        if fitting and not has_delay:
            on = sorted({gap[1] for gap in fitting})
            findings.append({
                "kind": "idle_without_decoupling", "item": index, "matters": True,
                "gaps": len(fitting), "qubits": on, "longest_ns": reading["longest_gap"]["ns"],
                "longest_on_qubit": reading["longest_gap"]["qubit"],
                "idle_ns": reading["idle_in_gaps_that_fit_ns"],
                "says": f"In item {index}, {len(fitting)} idle gaps on {len(on)} qubits are long enough for a "
                        f"decoupling sequence, {reading['idle_in_gaps_that_fit_ns']} ns in all; the longest is "
                        f"{reading['longest_gap']['ns']} ns on qubit {reading['longest_gap']['qubit']}. "
                        f"Nothing in the circuit decouples them. (Scheduled as late as possible with "
                        f"the durations in {program.device}'s figures.)"})
    return {"reading": {"figures": True, "items": items}, "findings": findings}
