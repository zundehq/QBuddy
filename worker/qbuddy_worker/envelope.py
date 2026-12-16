"""The program envelope: the exact bytes of one program, the format they are in, and how a program is named.

A program is what qiskit-ibm-runtime's Executor would send to IBM: the
`inputs` of an Executor job, as `Executor.run` makes them from a
`QuantumProgram` and the Executor's options, written as canonical JSON. Its
**digest** is the SHA-256 of those bytes. Its **identity** is the SHA-256 of
the same JSON with the circuits, which QPY writes in more than one way,
replaced by their instructions: two programs with the same identity run the
same instructions, whichever way their circuits were written down.

Three classes are named QuantumProgram (Samplomatic's, qiskit-ibm-runtime's
and the SDK's), so the format names the one meant.
"""

import base64
import hashlib
import io
import json
import math
import warnings

# The Executor's schema version this envelope reads, as qiskit-ibm-runtime
# 0.52.1 writes it.
SCHEMA_VERSIONS = ("v2.0",)


def format_name(schema_version):
    return f"qiskit-ibm-runtime/executor-inputs/{schema_version}"


def canonical(value):
    """JSON with its members in byte order, no spaces, ASCII only. Refuses a number that is not finite."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True,
                      allow_nan=False).encode("ascii")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def _float(value):
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("a number that is not finite")
        return repr(value)
    return str(value)


def _params(operation):
    return [_float(param) if isinstance(param, (float, int)) else str(param) for param in operation.params
            if not hasattr(param, "data")]


def _instructions(circuit):
    """Each instruction as [name, qubit indices, clbit indices, parameters, blocks]."""
    qubit = {bit: index for index, bit in enumerate(circuit.qubits)}
    clbit = {bit: index for index, bit in enumerate(circuit.clbits)}
    listed = []
    for item in circuit.data:
        operation = item.operation
        blocks = [_instructions(block) for block in getattr(operation, "blocks", ())]
        entry = [operation.name, [qubit[bit] for bit in item.qubits], [clbit[bit] for bit in item.clbits],
                 _params(operation), blocks]
        annotations = getattr(operation, "annotations", None)
        if annotations:
            entry.append([str(annotation) for annotation in annotations])
        condition = getattr(operation, "condition", None)
        if condition is not None:
            entry.append(str(condition))
        listed.append(entry)
    return listed


def _layout(circuit):
    layout = circuit.layout
    if layout is None:
        return None
    return {"initial": layout.initial_index_layout(filter_ancillas=False),
            "final": layout.final_index_layout(filter_ancillas=False)}


def circuit_form(circuit):
    """One circuit as its instructions, its registers and its layout: the same for every way QPY writes it."""
    return {
        "qubits": circuit.num_qubits,
        "clbits": circuit.num_clbits,
        "qregs": [[register.name, register.size] for register in circuit.qregs],
        "cregs": [[register.name, register.size] for register in circuit.cregs],
        "global_phase": _float(circuit.global_phase) if isinstance(circuit.global_phase, (int, float))
        else str(circuit.global_phase),
        "layout": _layout(circuit),
        "instructions": _instructions(circuit),
    }


def circuits_of(inputs):
    """The circuits a program's inputs hold, read from their QPY."""
    from qiskit import qpy

    holder = inputs["quantum_program"]["circuits"]
    data = base64.b64decode(holder["b64_data"])
    try:
        import zlib

        data = zlib.decompress(data)
    except Exception:  # not compressed: QPY as it is
        pass
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return qpy.load(io.BytesIO(data))


def _qpy_circuits(text):
    from qiskit import qpy

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return qpy.load(io.BytesIO(base64.b64decode(text)))


def _settled(value):
    """A samplex's JSON with every QPY in it, at any depth and in JSON written into a string, read as instructions.

    A samplex keeps circuits of its own as QPY under `circuit_base64`, in JSON
    that is itself a string; their parameters carry a UUID that is new in
    each process. Read as instructions, a parameter is its name.
    """
    if isinstance(value, dict):
        settled = {key: _settled(member) for key, member in value.items()}
        if isinstance(value.get("circuit_base64"), str):
            settled["circuit_base64"] = [circuit_form(circuit) for circuit in _qpy_circuits(value["circuit_base64"])]
        return settled
    if isinstance(value, list):
        return [_settled(member) for member in value]
    if isinstance(value, str) and value.startswith(("{", "[")):
        try:
            inner = json.loads(value)
        except ValueError:
            return value
        return {"json": _settled(inner)}
    return value


def identity(inputs):
    """The program's identity: its digest with every circuit's bytes replaced by its instructions.

    A parameter is named by its name, not by the UUID QPY writes for it.
    """
    named = json.loads(canonical(inputs))
    holder = named["quantum_program"]["circuits"]
    holder["b64_data"] = [circuit_form(circuit) for circuit in circuits_of(inputs)]
    for item in named["quantum_program"].get("items", []):
        samplex = item.get("samplex")
        if isinstance(samplex, dict) and isinstance(samplex.get("samplex_json"), str):
            samplex["samplex_json"] = _settled(json.loads(samplex["samplex_json"]))
    return digest(canonical(named))


def decode(data):
    """The program in the bytes: (inputs, QuantumProgram, ExecutorOptions). Refuses a format it does not read.

    The model is read from the JSON text, as qiskit-ibm-runtime reads a job's results: read from a dict instead, a
    tensor in the passthrough data stays a dict, and the client's post-processing cannot read it (ZNE's
    `extrapolated_noise_factors`, seen on 15 December 2026)."""
    from qiskit_ibm_runtime.quantum_program.params_converters import QUANTUM_PROGRAM_PARAMS_CONVERTERS

    inputs = json.loads(data)
    version = inputs.get("schema_version")
    if version not in SCHEMA_VERSIONS:
        raise ValueError(f"a program in schema version {version!r}, which this envelope does not read")
    converter = QUANTUM_PROGRAM_PARAMS_CONVERTERS[version]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        program, options = converter.decoder(converter.model.model_validate_json(data))
    return inputs, program, options
