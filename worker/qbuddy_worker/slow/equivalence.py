"""Equivalence: whether the program after an edit measures what the program before it measures.

For each item of a sampler program, and for each of its parameter sets (at
most 16, evenly spread, of all it has), the exact ideal outcome
probabilities of its classical bits are computed for both programs, from
|0…0⟩, and compared by their total variation distance. The circuits may be
laid out on different qubits and written with different gates: what is
compared is what the program measures.

**Proven** when every item and every parameter set was computed and the
largest distance is at most 1e-9: the two programs give the same ideal
outcomes. **Simulated** when an item has more parameter sets than were
computed: the sets that were, agree. **Not shown** when an item could not be
computed (simulate.py says when), or when the program is an estimator's,
whose measurements are chosen when it runs.

A difference larger than 1e-9 is a finding that matters: the edit changes
what the program measures.
"""

NAME = "equivalence"
VERSION = 2
TIME_LIMIT = 30
SAME = 1e-9

from .simulate import NotShown, bound, cut, distance, ideal, parameter_sets  # noqa: E402


def compare(before, after):
    items = []
    findings = []
    largest = 0.0
    partial = False
    why_not = None
    if before.role != "sampler_v2" or after.role != "sampler_v2":
        why_not = "only sampler programs are compared; an estimator program's measurements are chosen when it runs"
    elif len(before.items) != len(after.items):
        why_not = f"the programs have {len(before.items)} and {len(after.items)} items"
    else:
        for index, (first, second) in enumerate(zip(before.items, after.items)):
            try:
                sets, total = parameter_sets(first)
                other_sets, other_total = parameter_sets(second)
                if total != other_total:
                    raise NotShown(f"the items have {total} and {other_total} parameter sets")
                worst = 0.0
                qubits = None
                for values, other_values in zip(sets, other_sets):
                    one = cut(bound(first.circuit, values))
                    two = cut(bound(second.circuit, other_values))
                    if one.clbits != two.clbits:
                        raise NotShown(f"the items write {one.clbits} and {two.clbits} classical bits")
                    qubits = (one.qubits, two.qubits)
                    worst = max(worst, distance(ideal(one), ideal(two)))
                largest = max(largest, worst)
                partial = partial or len(sets) < total
                items.append({"item": index, "computed": True, "distance": worst, "qubits": qubits,
                              "parameter_sets": len(sets), "of": total})
                if worst > SAME:
                    findings.append({"kind": "changes_outcomes", "item": index, "matters": True,
                                     "distance": worst,
                                     "says": f"The edit changes what item {index} measures: the ideal outcome "
                                             f"probabilities differ by a total variation distance of {worst:.3g}."})
            except NotShown as reason:
                items.append({"item": index, "computed": False, "why": str(reason)})
                why_not = why_not or f"item {index}: {reason}"
    if why_not is not None and not findings:
        evidence = {"strength": "not shown", "equivalent": None,
                    "says": f"Whether the two programs measure the same was not shown: {why_not}."}
    elif findings:
        evidence = {"strength": "proven", "equivalent": False,
                    "says": " ".join(finding["says"] for finding in findings)}
    elif partial:
        computed = sum(item["parameter_sets"] for item in items)
        evidence = {"strength": "simulated", "equivalent": True,
                    "says": f"The two programs give the same ideal outcome probabilities for the {computed} parameter "
                            f"sets computed, not for every set (largest difference {largest:.1e})."}
    else:
        evidence = {"strength": "proven", "equivalent": True,
                    "says": f"The two programs give the same ideal outcome probabilities, computed exactly from "
                            f"|0…0⟩ for every item and parameter set (largest difference {largest:.1e})."}
    return {"reading": {"items": items, "largest_distance": largest}, "evidence": evidence, "findings": findings}
