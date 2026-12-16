"""The programs the client would make from the developer's PUBs with other options, and the QPU time of each.

Each candidate is a set of option changes over the options the developer set
(pubs.py). It is made by qiskit-ibm-runtime's own `prepare`, for the device's
fake, so it is the program the same client code would send to IBM with those
options: its QPU time is the cost analyser's estimate of that program. Its
bytes are written as the stand-ins write a program (envelope.py), so that a
trial can run it exactly (trial.py).

PEA and PEC need noise learned on the device first: the client-side Estimator
refuses them without `resilience.layer_noise_model`, which the developer gets
from a NoiseLearnerV3 job on the layers `Estimator.find_unique_layers` returns.
A build cannot have that model, so their programs are not made. The layers are
counted by the client's own code (`find_combined_unique_layers`, as
`find_unique_layers` calls it), and learning is priced at IBM's skill's minute
for each, which NoiseLearnerV3's defaults agree with: 6 depths × 32
randomisations × 128 shots × 9 bases, near 60 s at a 250 µs repetition delay.
Their QPU time is then the ZNE program's (PEA) or the TREX-and-twirling
program's times γ² up to PEC's cap of 100 (PEC), plus the learning.
"""

import types

from .. import envelope

LEARNING_PER_LAYER_S = 60.0  # NoiseLearnerV3's defaults, by IBM's skill
PEC_CAP = 100.0             # PecOptions.max_overhead's default

# Option changes, over the developer's own, by candidate. Each starts from resilience level 0, so that only the
# techniques named change (as the skill's verification does).
ESTIMATOR = {
    "none": {"resilience_level": 0},
    "trex": {"resilience_level": 0, "resilience.measure_mitigation": True, "twirling.enable_measure": True},
    "trex_twirl": {"resilience_level": 0, "resilience.measure_mitigation": True, "twirling.enable_measure": True,
                   "twirling.enable_gates": True},
    "zne": {"resilience_level": 0, "resilience.measure_mitigation": True, "twirling.enable_measure": True,
            "twirling.enable_gates": True, "resilience.zne_mitigation": True,
            "resilience.zne.amplifier": "gate_folding"},
}
SAMPLER = {
    "none": {},
    "twirl": {"twirling.enable_gates": True, "twirling.enable_measure": True},
}
DECOUPLED = {"dynamical_decoupling.enable": True}
PEC_CHANGES = {"resilience_level": 0, "resilience.measure_mitigation": True, "twirling.enable_measure": True,
               "twirling.enable_gates": True, "resilience.pec_mitigation": True}


def _options(given, changes):
    from qiskit_ibm_runtime.options_models.estimator import EstimatorOptions
    from qiskit_ibm_runtime.options_models.sampler import SamplerOptions

    kind = EstimatorOptions if given.primitive == "estimator" else SamplerOptions
    options = kind.model_validate(given.options or {})
    for path, value in changes.items():
        *parents, last = path.split(".")
        holder = options
        for part in parents:
            holder = getattr(holder, part)
        setattr(holder, last, value)
    return options


def made(given, changes, backend):
    """The program the client makes from GIVEN's PUBs with CHANGES: (QuantumProgram, ExecutorOptions)."""
    if given.primitive == "estimator":
        from qiskit_ibm_runtime.executor_estimator.prepare import prepare

        program, options = prepare(given.pubs, _options(given, changes), given.precision, add_tags=False,
                                   backend=backend)
        program._semantic_role = "estimator_v2"
    else:
        from qiskit_ibm_runtime.executor_sampler.prepare import prepare

        program, options = prepare(given.pubs, _options(given, changes), given.shots, add_tags=False,
                                   backend=backend)
        program._semantic_role = "sampler_v2"
    return program, options


def written(program, options):
    """The program's bytes, as the stand-ins write them for the Executor (standins.py)."""
    from qiskit_ibm_runtime.executor import Executor
    from qiskit_ibm_runtime.quantum_program.params_converters import QUANTUM_PROGRAM_PARAMS_CONVERTERS

    converter = QUANTUM_PROGRAM_PARAMS_CONVERTERS[Executor._SCHEMA_VERSION]
    return envelope.canonical(converter.encoder(program, options).model_dump(mode="json"))


def costed(program, options, device, backend):
    """The cost analyser's reading of a program: its QPU time, and each item's executions and length."""
    from ..analysers import cost

    seen = types.SimpleNamespace(quantum_program=program, options=options, items=list(program.items),
                                 backend=backend, target=None if backend is None else backend.target, device=device)
    return cost.analyse(seen)["reading"]


def seconds(program, options, device, backend):
    """The cost analyser's estimate of a program's QPU time, in seconds."""
    return costed(program, options, device, backend)["estimate_s"]


def noise_factors(given, changes):
    """The noise factors the client would amplify by with CHANGES, by its own resolution of "auto"."""
    from qiskit_ibm_runtime.executor_estimator.finalize_options import finalize_estimator_options
    from qiskit_ibm_runtime.executor_estimator.utils import resolve_noise_factors

    options = finalize_estimator_options(_options(given, changes))
    return [float(factor) for factor in resolve_noise_factors(options.resilience.zne)[0]]


def amplified(program, reading, factors, folded):
    """The QPU time, at most, of the program the client makes to amplify noise from PROGRAM, the twirled TREX one,
    whose cost reading is READING: each item but TREX's calibration run once for each noise factor, each run's
    length at most the factor times its own when the gates are FOLDED (ZNE by gate folding: each two-qubit gate U
    becomes U(U†U)ⁿ, and only part of a circuit is two-qubit gates), its own when they are not (PEA amplifies by
    the noise it injects). Building ZNE's program took 85 s for a 156-qubit estimator, past the fast analyser's
    time; this takes none, and the repetition delay is most of each execution's time, so it is within 1.4% of the
    exact build's on the programs tests/worker/test_mitigation.py makes, and never under it. None when an item's
    length could not be read."""
    calibration = {task.get("program_item_index") for task in
                   ((program.passthrough_data or {}).get("qiskit_mitigation") or [])
                   if isinstance(task, dict) and task.get("mitigation") == "trex"}
    rep_delay = reading["rep_delay_us"] * 1e-6
    total = reading["overhead_s"]
    for item in reading["items"]:
        if item["length_ns"] is None:
            return None
        if item["item"] in calibration:
            total += item["seconds"]
            continue
        length = item["length_ns"] * 1e-9
        total += sum(item["executions"] * (rep_delay + (factor if folded else 1.0) * length) for factor in factors)
    return total


def layers_to_learn(given, changes):
    """The boxed layers NoiseLearnerV3 would learn for the program made with CHANGES, by the client's own code."""
    from qiskit.primitives.containers.estimator_pub import EstimatorPub
    from qiskit_ibm_runtime.executor_estimator.finalize_options import finalize_estimator_options
    from qiskit_ibm_runtime.executor_estimator.prepare import choose_task_class
    from qiskit_ibm_runtime.executor_estimator.utils import estimator_options_to_boxing_options
    from qiskit_mitigation import PEA, PEC, find_combined_unique_layers

    options = finalize_estimator_options(_options(given, changes))
    task_class = choose_task_class(options.resilience)
    boxing = estimator_options_to_boxing_options(options.twirling,
                                                 measure_mitigation=bool(options.resilience.measure_mitigation),
                                                 inject_noise=task_class in (PEC, PEA), add_tags=True)
    pubs = [EstimatorPub.coerce(pub, None) for pub in given.pubs]
    return len(find_combined_unique_layers(circuits=[pub.circuit for pub in pubs],
                                           mitigation_types=[task_class() for _ in pubs],
                                           custom_boxing_options=boxing, box_types="gates"))


def gamma_squared(readings):
    values = [(r.get("noise") or {}).get("gamma_squared") for r in readings["pubs"]]
    values = [v for v in values if v is not None]
    return max(values) if values else None


# The programs the fast analyser makes: ZNE's, PEA's and PEC's QPU time follow from the twirled TREX program's, and
# decoupling adds none that the cost formula sees (each decoupled candidate priced as its plain one, 15 December 2026).
NEEDED = {"estimator": ("trex", "trex_twirl"), "sampler": ("none",)}
AMPLIFIED = "the twirled TREX program once for each noise factor ({factors}), "


def priced(given, readings, backend, decoupling=True, keep=False, only=None):
    """Each candidate's QPU time in seconds, or why it was not made; and, with KEEP, each one's bytes. ONLY: the
    names to make, of ESTIMATOR or SAMPLER (each "+dd" too, with DECOUPLING); all when None."""
    said, kept = {}, {}
    table = ESTIMATOR if given.primitive == "estimator" else SAMPLER
    wanted = dict(table)
    if decoupling:
        wanted.update({f"{name}+dd": dict(changes, **DECOUPLED) for name, changes in table.items()})
    if only is not None:
        wanted = {name: changes for name, changes in wanted.items() if name in only}
    twirled = None
    for name, changes in wanted.items():
        try:
            program, options = made(given, changes, backend)
            reading = costed(program, options, readings["device"], backend)
            said[name] = {"qpu_s": round(reading["estimate_s"], 3)}
            if name == "trex_twirl":
                twirled = program, reading
            if keep:
                kept[name] = written(program, options)
        except Exception as error:  # a candidate the client refuses: said, not raised
            said[name] = {"qpu_s": None, "why": f"{type(error).__name__}: {str(error)[:200]}"}
    factors = {}
    if given.primitive == "estimator":
        for name, changes in (("zne", ESTIMATOR["zne"]), ("pea", PEC_CHANGES)):
            try:
                factors[name] = noise_factors(given, changes)
            except Exception as error:  # said, not raised
                said.setdefault(name, {"qpu_s": None, "why": f"{type(error).__name__}: {str(error)[:200]}"})
        if "zne" not in said and twirled is not None:
            at_most = amplified(*twirled, factors["zne"], folded=True)
            said["zne"] = {"qpu_s": None if at_most is None else round(at_most, 3), "at_most": True,
                           "how": AMPLIFIED.format(factors=", ".join(f"{f:g}" for f in factors["zne"]))
                           + "each at most that many times as long: the client's program is not built here"}
    if given.primitive == "estimator":
        try:
            layers = layers_to_learn(given, PEC_CHANGES)
        except Exception as error:  # said, not raised
            layers = None
            said["pec"] = said["pea"] = {"qpu_s": None, "why": f"{type(error).__name__}: {str(error)[:200]}"}
            return said, kept
        learning = layers * LEARNING_PER_LAYER_S
        pea = None if twirled is None or "pea" not in factors else amplified(*twirled, factors["pea"], folded=False)
        base = (said.get("trex_twirl") or {}).get("qpu_s")
        gamma = gamma_squared(readings)
        said["pea"] = {"qpu_s": None if pea is None else round(pea + learning, 3), "learning_s": learning,
                       "layers": layers,
                       "how": AMPLIFIED.format(factors=", ".join(f"{f:g}" for f in factors.get("pea", [])))
                       + "at its own length, and a minute of learning for each unique layer"}
        overhead = 0.0 if twirled is None else twirled[1]["overhead_s"]
        said["pec"] = {"qpu_s": None if base is None or gamma is None else
                       round(min(gamma, PEC_CAP) * (base - overhead) + overhead + learning, 3),
                       "learning_s": learning, "layers": layers,
                       "gamma_squared": gamma, "capped": gamma is not None and gamma > PEC_CAP,
                       "how": "the twirled TREX program's executions times γ², up to its cap of 100, and a minute "
                              "of learning for each unique layer"}
    return said, kept
