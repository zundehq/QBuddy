"""A job's results, read in QBuddy's sandbox and never on the host: what each item of a sampler program measured, beside its ideal outcomes.

The bytes are what IBM answered for the job's results, as the execution
adapter kept them. They are decoded by qiskit-ibm-runtime's own decoder for
the Executor's results and the sampler's post-processor, which undoes
measurement twirling, into each item's classical registers. For each item,
with its first parameter set, which is the one the outcomes analyser
predicts, the outcomes over all its classical bits are counted and compared
with its ideal outcomes by the Hellinger fidelity, the ideal computed as the
outcomes analyser computes it (analysers/outcomes.py). The fidelity of
counted outcomes is the fidelity of their shares: with few shots it is a
little low, as a share of a few shots is a rough estimate of a probability.
"""

VERSION = 2
MOST_RESULT_BYTES = 32 * 1024 * 1024
MOST_CLBITS = 63  # outcomes are counted as 64-bit integers
TOP = 8           # outcomes said for each item, the commonest first


class NotRead(Exception):
    """Why results could not be read: said as the reason, not as a fault."""


def _decoded(result_data):
    from qiskit_ibm_runtime.decoders.executor.decoder import ExecutorResultDecoder
    from qiskit_ibm_runtime.decoders.executor_sampler.decoder import ClientSideSamplerResultDecoder

    try:
        text = result_data.decode("utf-8")
    except UnicodeDecodeError:
        raise NotRead("the results are not text") from None
    try:
        raw = ExecutorResultDecoder.decode(text)
    except Exception as error:
        raise NotRead(f"the results are not the Executor's: {type(error).__name__}: {str(error)[:200]}") from None
    role = getattr(raw, "_semantic_role", None)
    if role != ClientSideSamplerResultDecoder.SEMANTIC_ROLE:
        raise NotRead(f"only a sampler's results are read; these are for {role!r}")
    try:
        return ClientSideSamplerResultDecoder.decode(raw)
    except Exception as error:
        raise NotRead(f"the sampler's post-processor could not read them: {type(error).__name__}: "
                      f"{str(error)[:200]}") from None


def counted(registers, circuit):
    """{outcome over all the circuit's classical bits: shots}, for the first parameter set, and the shots in all."""
    import numpy

    if circuit.num_clbits > MOST_CLBITS:
        raise NotRead(f"it has {circuit.num_clbits} classical bits, more than {MOST_CLBITS}")
    values = None
    for register in circuit.cregs:
        bits = registers.get(register.name)
        if bits is None:
            raise NotRead(f"the results have no register {register.name}")
        if bits.ndim:
            bits = bits[(0,) * bits.ndim]
        if bits.num_bits != len(register):
            raise NotRead(f"the results' register {register.name} has {bits.num_bits} bits, not {len(register)}")
        array = bits.to_bool_array(order="little")
        if values is None:
            values = numpy.zeros(array.shape[0], dtype=numpy.uint64)
        if array.shape[0] != values.shape[0]:
            raise NotRead("the registers have different numbers of shots")
        for position, clbit in enumerate(register):
            index = numpy.uint64(circuit.find_bit(clbit).index)
            values |= array[:, position].astype(numpy.uint64) << index
    if values is None:
        raise NotRead("it has no classical register")
    outcomes, shots = numpy.unique(values, return_counts=True)
    return {int(outcome): int(n) for outcome, n in zip(outcomes, shots)}, int(values.shape[0])


def _item(item, pub):
    from .analysers import flattened
    from .analysers.outcomes import NEGLIGIBLE, bitstring
    from .slow import simulate

    circuit = flattened(item.circuit)
    sets, total = simulate.parameter_sets(item)
    found, shots = counted(dict(pub.data.items()), circuit)
    clbits = circuit.num_clbits
    commonest = sorted(found.items(), key=lambda pair: (-pair[1], pair[0]))[:TOP]
    said = {"read": True, "shots": shots, "parameter_sets": total, "clbits": clbits, "outcomes": len(found),
            "top": {bitstring(outcome, clbits): n for outcome, n in commonest}}
    try:
        ideal = {k: p for k, p in simulate.ideal(simulate.cut(simulate.bound(circuit, sets[0]))).items()
                 if p > NEGLIGIBLE}
    except simulate.NotShown as reason:
        said["fidelity"] = None
        said["why"] = f"its ideal outcomes are not computed: {reason}"
        return said
    shares = {outcome: n / shots for outcome, n in found.items()}
    said["fidelity"] = round(simulate.hellinger_fidelity(shares, ideal), 6)
    said["ideal_outcomes"] = len(ideal)
    return said


def read(program_data, result_data):
    """What each item measured: {"items": [...], "says": ...}. Raises NotRead."""
    from . import envelope
    from .slow.simulate import NotShown

    if len(result_data) > MOST_RESULT_BYTES:
        raise NotRead(f"the results are {len(result_data)} bytes, more than {MOST_RESULT_BYTES}")
    inputs, quantum_program, _ = envelope.decode(program_data)
    if inputs["quantum_program"].get("semantic_role") != "sampler_v2":
        raise NotRead("only a sampler program's results are read")
    result = _decoded(result_data)
    items = list(quantum_program.items)
    if len(result) != len(items):
        raise NotRead(f"the results have {len(result)} items and the program {len(items)}")
    said, parts = [], []
    for index, (item, pub) in enumerate(zip(items, result)):
        try:
            one = {"item": index} | _item(item, pub)
        except (NotRead, NotShown) as reason:
            one = {"item": index, "read": False, "why": str(reason)}
            parts.append(f"item {index} is not read: {reason}")
        else:
            parts.append(f"item {index}: {one['shots']} shots"
                         + (f", Hellinger fidelity to the ideal outcomes {one['fidelity']:.3f}"
                            if one["fidelity"] is not None else f"; {one['why']}"))
        said.append(one)
    return {"items": said, "says": "Measured: " + "; ".join(parts) + "."}
