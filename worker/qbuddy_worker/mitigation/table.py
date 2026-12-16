"""IBM's decision table for error mitigation, run on a program's readings without a model (decision 0024, 2).

IBM's skill `select-error-mitigation` is a prompt over a table: for each
technique, when to use it, when to avoid it, what it needs and what it cannot
be combined with. QBuddy runs the same table, in the skill's order:

- phase 2, the primitive: a technique made for another primitive is set aside;
  one that needs the Executor or another package is kept and marked so;
- phase 4a, eliminate: a technique any of whose avoid-conditions holds is
  avoided, with IBM's words and the reading that made it hold;
- phase 4b, score: the use-conditions that hold, against the QPU time;
- phase 4c, compose: a gate-error technique (ZNE or PEC) if the goal's accuracy
  needs one, then TREX, then twirling and decoupling, then post-selection;
  incompatible pairs are refused, and configuration the table warns about
  (twirling strategy, twirling group) is said.

Each condition's test is QBuddy's (TESTS below), and so are the thresholds
in LIMITS: where IBM's words give a number, it is IBM's; where they say
"many" or "small", the number is QBuddy's, and said as QBuddy's. A condition
no reading decides is counted as undecided, and left to the developer.
"""

import importlib.util
import math

from . import catalogue

# The import name of each package a technique may need, to tell whether the sandbox's image has it.
MODULES = {"qiskit-mitigation": "qiskit_mitigation", "mthree": "mthree", "qiskit-addon-slc": "qiskit_addon_slc",
           "qiskit-addon-obp": "qiskit_addon_obp", "qiskit-addon-pna": "qiskit_addon_pna",
           "qiskit-addon-sqd": "qiskit_addon_sqd"}


def installed(package):
    module = MODULES.get(package)
    return module is not None and importlib.util.find_spec(module) is not None

# QBuddy's thresholds for IBM's words. Where IBM gives a number, it is noted.
LIMITS = {
    "readout_matters": 0.005,    # a median measurement error from 0.5% is "non-trivial"
    "idle_share": 0.05,          # a median idle share under 5% is "very dense"
    "idle_long": 0.01,           # the longest idle window from 1% of T2 is "long relative to T2"
    "idle_short": 0.001,         # under 0.1% of T2 is "very short" (IBM: tens of ns against tens-to-hundreds of µs)
    "many_layers": 10,           # sequential entangling layers from which twirling's active-accum is said to harm
    "high_weight": 3,            # a term acting on 3 qubits or more is of "high Pauli weight"
    "very_high_weight": 6,       # a median term on 6 qubits or more is "high-weight / highly non-local"
    "m3_many": 16,               # measured qubits from which a full 2^n readout matrix is not inverted
    "m3_few": 10,                # IBM: "< ~10 qubits"
    "peaked": 0.25,              # an outcome this likely makes a "peaked" sampling experiment
    "little_signal": 0.1,        # under a tenth of a term's ideal value surviving is "little of the signal"
    "utility": 100,              # qubits from which a circuit is "utility-scale"
    "small": 20, "shallow": 20,  # qubits and two-qubit depth under which a circuit is "small or shallow"
    "pec_gates": 300,            # IBM: "~300 two-qubit gates, is close to the current practical ceiling"
    "pec_cap": 100.0,            # IBM: PecOptions.max_overhead's default
    "modest_error": 1.0,         # expected two-qubit errors per shot in the light cone, at most, for "modest"
    "many_observables": 20,      # distinct observable terms from which there are "many observables"
    "near_clifford": 0.1,        # gates outside the Clifford group, as a share, at most, for "near-Clifford"
    "high_magic": 0.25,          # from this share, "high-magic"
    "rotations_moderate": 30,    # non-Clifford rotations, at most, for a "moderate" Pauli rotation depth
    "rotations_deep": 60,        # from this many, "very deep Pauli rotation stacks"
    "discard": 4,                # IBM: the edge strategy needs "roughly 4–25× more shots"
}

GATE_ERROR = ("zne-gate-folding", "zne-pea", "pec")


def _any(values):
    """True if any is True; else None if any is None; else False."""
    values = list(values)
    if any(v is True for v in values):
        return True
    if any(v is None for v in values):
        return None
    return False


class Context:
    """What the tests read: the readings, the candidates' prices, the stack being composed, the device's names."""

    def __init__(self, readings, priced, stack=(), xslow_families=()):
        self.readings = readings
        self.pubs = readings["pubs"]
        self.priced = priced or {}
        self.stack = set(stack)
        goal = readings.get("goal") or {}
        units = goal.get("budget_resource_units")
        self.budget_s = None if units is None else 60.0 * float(units)
        self.accuracy = goal.get("accuracy")
        self.xslow_families = set(xslow_families)

    def price(self, name):
        return (self.priced.get(name) or {}).get("qpu_s")

    def own_s(self):
        for name in ("own", "none"):
            if self.price(name) is not None:
                return self.price(name)
        return None


def _c(pub):
    return pub["circuit"]


def _n(pub, key):
    return (pub.get("noise") or {}).get(key)


def _i(pub, key):
    return (pub.get("idle") or {}).get(key)


def _o(pub, key):
    return (pub.get("observables") or {}).get(key)


def _per_pub(test):
    def program_wide(context):
        said = [test(pub, context) for pub in context.pubs]
        return _any(v for v, _ in said), "; ".join(e for v, e in said if e and v is not None)
    return program_wide


def _program(test):
    return test


def _budget(context, name, times=1.0):
    price = context.price(name)
    if context.budget_s is None or price is None:
        return None, None
    need = price * times
    return context.budget_s >= need, f"{need:.1f} s against the goal's budget of {context.budget_s:.0f} s"


def _refuses(context, name):
    fits, said = _budget(context, name)
    return (None if fits is None else not fits), said


def _active_accum(context):
    return context.readings["does"].get("twirl_strategy") in (None, "active-accum")


# Each test: (holds: True, False or None for not known, the numbers that decided it).
TESTS = {
    "true": _program(lambda c: (True, None)),
    "false": _program(lambda c: (False, None)),
    "estimator": _program(lambda c: (c.readings["primitive"] == "estimator", None)),
    "sampler": _program(lambda c: (c.readings["primitive"] == "sampler", None)),
    "accuracy_asked_of_an_estimator": _program(lambda c: (
        c.readings["primitive"] == "estimator" and c.accuracy is not None,
        None if c.accuracy is None else f"the goal accepts an error of {c.accuracy:g}")),
    "estimator_with_readout_errors": _per_pub(lambda p, c: (
        None, None) if _n(p, "readout_error_median") is None else (
        p["primitive"] == "estimator" and _n(p, "readout_error_median") >= LIMITS["readout_matters"],
        f"median measurement error {_n(p, 'readout_error_median'):.2%}")),
    "idle_windows_fit_decoupling": _per_pub(lambda p, c: (None, None) if p["idle"] is None else (
        _i(p, "fit_decoupling") > 0, f"{_i(p, 'fit_decoupling')} idle windows long enough for a decoupling "
                                     f"sequence")),
    "not_all_active": _per_pub(lambda p, c: (None, None) if p["idle"] is None else (
        _i(p, "idle_fraction_median") >= LIMITS["idle_share"],
        f"qubits idle {_i(p, 'idle_fraction_median'):.1%} of their time, the median")),
    "mid_circuit_measurement": _per_pub(lambda p, c: (_c(p)["mid_circuit_measurement"],
                                                      "measurements before the end" if
                                                      _c(p)["mid_circuit_measurement"] else None)),
    "long_idle_against_t2": _per_pub(lambda p, c: (None, None) if _i(p, "longest_against_t2") is None else (
        _i(p, "longest_against_t2") >= LIMITS["idle_long"],
        f"longest idle window {_i(p, 'longest_ns'):g} ns, {_i(p, 'longest_against_t2'):.2%} of the median "
        f"T2 of {_i(p, 'median_t2_us'):g} µs")),
    "dense": _per_pub(lambda p, c: (None, None) if p["idle"] is None else (
        _i(p, "idle_fraction_median") < LIMITS["idle_share"] and _i(p, "fit_decoupling") == 0,
        f"qubits idle {_i(p, 'idle_fraction_median'):.1%} of their time, the median, and "
        f"{_i(p, 'fit_decoupling')} windows long enough for a decoupling sequence")),
    "short_idle_against_t2": _per_pub(lambda p, c: (None, None) if _i(p, "longest_against_t2") is None else (
        _i(p, "longest_against_t2") < LIMITS["idle_short"],
        f"longest idle window {_i(p, 'longest_ns'):g} ns, {_i(p, 'longest_against_t2'):.3%} of the median "
        f"T2 of {_i(p, 'median_t2_us'):g} µs")),
    "clifford_two_qubit_gates": _per_pub(lambda p, c: (
        bool(_c(p)["two_qubit_names"]) and set(_c(p)["two_qubit_names"]) <= {"cx", "cz", "ecr"},
        f"two-qubit gates: {', '.join(_c(p)['two_qubit_names']) or 'none'}")),
    "non_clifford_two_qubit_gates": _per_pub(lambda p, c: (
        bool(set(_c(p)["two_qubit_names"]) - {"cx", "cz", "ecr", "cy", "swap", "iswap", "dcx", "rzz"}),
        f"two-qubit gates: {', '.join(_c(p)['two_qubit_names'])}")),
    "stretches": _per_pub(lambda p, c: (_c(p)["stretches"], "stretches in the circuit" if _c(p)["stretches"]
                                        else None)),
    "dynamic": _per_pub(lambda p, c: (_c(p)["dynamic"], "control flow in the circuit" if _c(p)["dynamic"]
                                      else None)),
    "store_instruction": _per_pub(lambda p, c: (_c(p)["store"], "a store instruction" if _c(p)["store"] else None)),
    "budget_is_tight": _program(lambda c: _refuses(c, "zne")),
    "high_weight_observables": _per_pub(lambda p, c: (None, None) if p["observables"] is None else (
        _o(p, "most_weight") >= LIMITS["high_weight"], f"observable terms of weight up to {_o(p, 'most_weight')}")),
    "many_measured_qubits": _per_pub(lambda p, c: (None, None) if _c(p)["measured_qubits"] is None else (
        _c(p)["measured_qubits"] >= LIMITS["m3_many"], f"{_c(p)['measured_qubits']} qubits measured")),
    "few_measured_qubits": _per_pub(lambda p, c: (None, None) if _c(p)["measured_qubits"] is None else (
        _c(p)["measured_qubits"] < LIMITS["m3_few"], f"{_c(p)['measured_qubits']} qubits measured")),
    "peaked_outcomes": _per_pub(lambda p, c: (None, None) if p.get("peak") is None else (
        p["peak"] >= LIMITS["peaked"], f"the likeliest outcome has an ideal probability of {p['peak']:.2f}")),
    "foldable_two_qubit_gates": _per_pub(lambda p, c: (
        bool(_c(p)["two_qubit_names"]) and set(_c(p)["two_qubit_names"]) <= {"cz", "ecr", "cx", "cy", "swap"},
        f"two-qubit gates: {', '.join(_c(p)['two_qubit_names']) or 'none'}")),
    "budget_allows_three_times": _program(lambda c: _budget(c, "zne")),
    "moderate_scale": _per_pub(lambda p, c: (_c(p)["qubits_used"] < LIMITS["utility"],
                                             f"{_c(p)['qubits_used']} qubits")),
    "mostly_rzz": _per_pub(lambda p, c: (_c(p)["rzz_share"] > 0.5,
                                         f"{_c(p)['rzz_share']:.0%} of the two-qubit gates are rzz")),
    "little_signal": _per_pub(lambda p, c: (None, None) if _n(p, "signal_median") is None else (
        _n(p, "signal_median") < LIMITS["little_signal"],
        f"{_n(p, 'signal_median'):.1%} of an observable term's ideal value survives, the median, by the device's "
        f"reported errors")),
    "utility_scale": _per_pub(lambda p, c: (_c(p)["qubits_used"] >= LIMITS["utility"],
                                            f"{_c(p)['qubits_used']} qubits")),
    "budget_allows_learning": _program(lambda c: _budget(c, "pea")),
    "layers_repeat": _program(lambda c: (None, None) if (c.priced.get("pea") or {}).get("layers") is None else (
        sum(_c(p)["two_qubit_depth"] for p in c.pubs) >= 2 * c.priced["pea"]["layers"],
        f"{c.priced['pea']['layers']} unique layers to learn, for a two-qubit depth of "
        f"{sum(_c(p)['two_qubit_depth'] for p in c.pubs)}")),
    "low_weight_observables": _per_pub(lambda p, c: (None, None) if p["observables"] is None else (
        _o(p, "median_weight") <= 2, f"observable terms of median weight {_o(p, 'median_weight')}")),
    "modest_total_error": _per_pub(lambda p, c: (None, None) if _n(p, "two_qubit_error_sum") is None else (
        _n(p, "two_qubit_error_sum") <= LIMITS["modest_error"],
        f"{_n(p, 'two_qubit_error_sum'):.2f} two-qubit errors expected in a shot, in the light cone")),
    "small_and_shallow": _per_pub(lambda p, c: (
        _c(p)["qubits_used"] < LIMITS["small"] and _c(p)["two_qubit_depth"] < LIMITS["shallow"],
        f"{_c(p)['qubits_used']} qubits, two-qubit depth {_c(p)['two_qubit_depth']}")),
    "fractional_rzz": _per_pub(lambda p, c: ("rzz" in _c(p)["fractional"],
                                             "fractional rzz gates" if "rzz" in _c(p)["fractional"] else None)),
    "very_high_weight_observables": _per_pub(lambda p, c: (None, None) if p["observables"] is None else (
        _o(p, "median_weight") >= LIMITS["very_high_weight"],
        f"observable terms of median weight {_o(p, 'median_weight')}")),
    "pec_sized": _per_pub(lambda p, c: (None, None) if _n(p, "gamma_squared") is None else (
        _c(p)["two_qubit_gates"] <= LIMITS["pec_gates"] and _n(p, "gamma_squared") <= LIMITS["pec_cap"],
        f"{_c(p)['two_qubit_gates']} two-qubit gates, γ² about {_n(p, 'gamma_squared'):.3g}")),
    "budget_allows_pec": _program(lambda c: _budget(c, "pec")),
    "many_observables": _per_pub(lambda p, c: (None, None) if p["observables"] is None else (
        _o(p, "distinct") >= LIMITS["many_observables"], f"{_o(p, 'distinct')} distinct observable terms")),
    "beyond_pec": _per_pub(lambda p, c: (_c(p)["two_qubit_gates"] > LIMITS["pec_gates"],
                                         f"{_c(p)['two_qubit_gates']} two-qubit gates")),
    "budget_refuses_pec": _program(lambda c: _refuses(c, "pec")),
    "gamma_cap_hit": _per_pub(lambda p, c: (None, None) if _n(p, "gamma_squared") is None else (
        _n(p, "gamma_squared") > LIMITS["pec_cap"], f"γ² about {_n(p, 'gamma_squared'):.3g}")),
    "causal_structure": _per_pub(lambda p, c: (None, None) if p["observables"] is None else (
        _o(p, "support") < _c(p)["qubits_used"],
        f"observables act on {_o(p, 'support')} of the {_c(p)['qubits_used']} qubits used")),
    "local_observables": _per_pub(lambda p, c: (None, None) if p["observables"] is None else (
        _o(p, "most_weight") <= max(2, _c(p)["qubits_used"] // 4),
        f"observable terms of weight up to {_o(p, 'most_weight')} on {_c(p)['qubits_used']} qubits")),
    "observables_span_the_width": _per_pub(lambda p, c: (None, None) if p["observables"] is None else (
        _c(p)["qubits_used"] > 0 and _o(p, "most_weight") >= 0.9 * _c(p)["qubits_used"],
        f"observable terms of weight up to {_o(p, 'most_weight')} on {_c(p)['qubits_used']} qubits")),
    "near_clifford": _per_pub(lambda p, c: (_c(p)["non_clifford_share"] <= LIMITS["near_clifford"],
                                            f"{_c(p)['non_clifford_share']:.0%} of the gates outside the Clifford "
                                            f"group")),
    "high_magic": _per_pub(lambda p, c: (_c(p)["non_clifford_share"] >= LIMITS["high_magic"],
                                         f"{_c(p)['non_clifford_share']:.0%} of the gates outside the Clifford "
                                         f"group")),
    "moderate_rotations": _per_pub(lambda p, c: (_c(p)["non_clifford_rotations"] <= LIMITS["rotations_moderate"],
                                                 f"{_c(p)['non_clifford_rotations']} non-Clifford rotations")),
    "deep_rotations": _per_pub(lambda p, c: (_c(p)["non_clifford_rotations"] >= LIMITS["rotations_deep"],
                                             f"{_c(p)['non_clifford_rotations']} non-Clifford rotations")),
    "budget_absorbs_discards": _program(lambda c: (None, None) if c.budget_s is None or c.own_s() is None else (
        c.budget_s >= LIMITS["discard"] * c.own_s(),
        f"{LIMITS['discard']}× the program's {c.own_s():.1f} s against the goal's budget of {c.budget_s:.0f} s")),
    "budget_refuses_discards": _program(lambda c: (None, None) if c.budget_s is None or c.own_s() is None else (
        c.budget_s < LIMITS["discard"] * c.own_s(),
        f"{LIMITS['discard']}× the program's {c.own_s():.1f} s against the goal's budget of {c.budget_s:.0f} s")),
    "no_xslow_nor_rx": _program(lambda c: (
        c.readings.get("family") not in c.xslow_families and "rx" not in (c.readings.get("instructions") or ()),
        f"{c.readings['device']} is a {c.readings.get('family') or 'device of unknown family'}")),
    "no_terminal_measurements": _per_pub(lambda p, c: (not _c(p)["terminal_measurements"],
                                                       "no measurements at the end" if not
                                                       _c(p)["terminal_measurements"] else None)),
}

# Configuration the table warns about: not a reason to avoid a technique, but a setting to change.
CONFIGURE = {
    "configure:many_sequential_layers": _per_pub(lambda p, c: (
        _c(p)["two_qubit_depth"] >= LIMITS["many_layers"] and _active_accum(c),
        f"two-qubit depth {_c(p)['two_qubit_depth']}, twirling strategy "
        f"{c.readings['does'].get('twirl_strategy') or 'active-accum'}")),
    "configure:fractional_rzz_group": _per_pub(lambda p, c: (
        "rzz" in _c(p)["fractional"] and c.readings["does"].get("twirl_group") != "local_pauli",
        f"fractional rzz gates, twirling group {c.readings['does'].get('twirl_group') or 'pauli'}")),
}

# What each configuration condition asks to be set instead.
SETTINGS = {"configure:many_sequential_layers": {"twirling.strategy": "active"},
            "configure:fractional_rzz_group": {"twirling.group": "local_pauli"}}


def test(name, context):
    """A condition's test, run: (True, False or None, the numbers)."""
    if name is None:
        return None, None
    if name.startswith("with:"):
        wanted = set(name[5:].split("|"))
        named = sorted(wanted & context.stack)
        return bool(named), (f"with {', '.join(named)}" if named else None)
    if name.startswith("configure:"):
        return CONFIGURE[name](context)
    return TESTS[name](context)


def _conditions(technique, kind, context, configuration=False):
    said = []
    for condition in technique[kind]:
        name = condition["test"]
        if name is not None and name.startswith("configure:") != configuration:
            continue
        holds, numbers = test(name, context)
        said.append({"says": condition["says"], "test": name, "holds": holds, "numbers": numbers})
    return said


def judged(technique, context):
    """One technique, judged on the readings: its status, IBM's avoid-conditions that hold, its uses that hold.

    The status is "kept", "needs" (the Executor, or a package the sandbox's image does not have), "avoided", "for
    another primitive" (by the registry's primitives or its category, IBM's: an expectation-value technique for a
    sampler, a sampling one for an estimator; or by an avoid-condition that names the other primitive), or "outside
    the table" (a technique the registry names without a page)."""
    primitive = context.readings["primitive"]
    entry = {"id": technique["id"], "name": technique["name"], "overhead": technique["overhead_class"],
             "bias": technique["estimate_bias"], "needs": []}
    if technique["page"] is None:
        entry.update(status="outside the table", needs=[technique["needs_package"]])
        return entry
    other = {"sampler": "expectation-value-mitigation", "estimator": "sampling-mitigation"}[primitive]
    if technique["category"] == other or (primitive not in technique["primitives"]
                                          and "executor" not in technique["primitives"]):
        entry["status"] = "for another primitive"
        return entry
    if primitive not in technique["primitives"]:
        entry["needs"].append("the Executor")
    package = technique["needs_package"] or technique.get("executor_package")
    if package and not installed(package):
        entry["needs"].append(package)
    avoid = _conditions(technique, "avoid_when", context)
    use = _conditions(technique, "use_when", context)
    entry["avoided_because"] = [a for a in avoid if a["holds"]]
    entry["uses"] = [u for u in use if u["holds"]]
    entry["undecided"] = sum(1 for c in avoid + use if c["holds"] is None)
    entry["configure"] = [c for c in _conditions(technique, "avoid_when", context, configuration=True) if c["holds"]]
    if any(a["test"] in ("estimator", "sampler") for a in entry["avoided_because"]):
        entry["status"] = "for another primitive"
    elif entry["avoided_because"]:
        entry["status"] = "avoided"
    elif entry["needs"]:
        entry["status"] = "needs"
    else:
        entry["status"] = "kept"
    return entry


def _bound(context, key):
    values = [((p.get("noise") or {}).get("bound") or {}).get(key) for p in context.pubs]
    values = [v for v in values if v is not None]
    return max(values) if values else None


def _error_free(context):
    values = [_n(p, "error_free") for p in context.pubs]
    values = [v for v in values if v is not None]
    return min(values) if values else None


def compose(readings, priced, techniques, xslow_families=()):
    """Phase 4c: the stack IBM's table leads to for this program and this goal, with the reasons for each step."""
    context = Context(readings, priced, (), xslow_families)
    judgements = {t["id"]: judged(t, context) for t in techniques}
    kept = {name for name, j in judgements.items() if j.get("status") == "kept"}
    primitive = readings["primitive"]
    stack, steps = [], []
    if primitive == "estimator":
        unmitigated = _bound(context, "unmitigated")
        after_readout = _bound(context, "after_readout")
        accuracy = context.accuracy
        if "trex" in kept:
            stack.append("trex")
            steps.append({"technique": "trex", "why": "the readout's errors, at the lowest cost"})
        need_gates = None if accuracy is None or after_readout is None else after_readout > accuracy
        if need_gates:
            choices = []
            for name in GATE_ERROR:
                if name not in kept:
                    continue
                cost = context.price({"zne-gate-folding": "zne", "zne-pea": "pea", "pec": "pec"}[name])
                fits = None if context.budget_s is None or cost is None else context.budget_s >= cost
                if fits is False:
                    continue
                choices.append((-len(judgements[name]["uses"]), cost if cost is not None else math.inf, name))
            if choices:
                _, cost, name = sorted(choices)[0]
                stack.insert(0, name)
                steps.insert(0, {"technique": name, "why": "the gates' errors: the noise can move a value by up to "
                                                         f"{after_readout:.3g} with readout errors taken away, and "
                                                         f"the goal accepts {accuracy:g}"})
        if any(name in stack for name in GATE_ERROR) and "pauli-twirling" in kept:
            stack.append("pauli-twirling")
            steps.append({"technique": "pauli-twirling", "why": "ZNE and PEC assume Pauli noise, which twirling "
                                                                "makes of the gates' noise"})
        not_known = [(p.get("noise") or {}).get("bound_not_known") for p in context.pubs]
        gate_need = {"needed": need_gates, "unmitigated": unmitigated, "after_readout": after_readout,
                     "accuracy": accuracy, "not_known": next((why for why in not_known if why), None)}
    else:
        gate_need = {"error_free": _error_free(context), "accuracy": context.accuracy}
    decoupling = judgements.get("dynamical-decoupling", {})
    if decoupling.get("status") == "kept":
        long_idle = test("long_idle_against_t2", context)[0] or test("mid_circuit_measurement", context)[0]
        if long_idle:
            stack.append("dynamical-decoupling")
            steps.append({"technique": "dynamical-decoupling", "why": "idle windows long against T2"})
    # Uses that hold only beside others ("with:") are read again on the stack, and incompatible pairs refused.
    context = Context(readings, priced, stack, xslow_families)
    for name in stack:
        incompatible = set(next(t for t in techniques if t["id"] == name)["incompatible_with"]) & set(stack)
        if incompatible:
            raise AssertionError(f"QBuddy composed {name} with {sorted(incompatible)}, which IBM's table refuses")
    judgements = {t["id"]: judged(t, context) for t in techniques}
    configure = []
    for name in stack:
        for condition in judgements[name].get("configure", []):
            configure.append({"technique": name, "set": SETTINGS[condition["test"]], **condition})
    return {"stack": stack, "steps": steps, "gate_noise": gate_need, "judged": list(judgements.values()),
            "configure": configure}


def calibration_for(stack, family, calibrations):
    """The calibration IBM's page recommends for the stack on this device's family, or None for the default."""
    gate_error = next((name for name in stack if name in GATE_ERROR), None)
    if gate_error is None or family is None:
        return None
    for entry in calibrations["calibrations"]:
        if entry["id"] and family in entry["families"] and gate_error in entry["with"]:
            return entry
    return None


def run(readings, priced, today=None):
    """The table run on READINGS: each technique judged, the stack composed, the calibration recommended.

    Says why instead when the catalogue has expired or the program's PUBs were not seen."""
    try:
        techniques = catalogue.techniques(today)
        calibrations = catalogue.calibrations(today)
    except catalogue.Expired as expired:
        return {"run": False, "why": str(expired)}
    if not readings.get("from_pubs") or readings.get("primitive") not in ("estimator", "sampler"):
        return {"run": False, "why": "the program was not made by the client-side Estimator or Sampler, whose "
                                     "PUBs the table is run on"}
    xslow = next((entry["families"] for entry in calibrations["instructions"] if entry["name"] == "xslow"), [])
    composed = compose(readings, priced, techniques["techniques"], xslow)
    composed["calibration"] = calibration_for(composed["stack"], readings.get("family"), calibrations)
    composed["run"] = True
    composed["source"] = techniques["source"] | {"expires": techniques["expires"]}
    return composed

