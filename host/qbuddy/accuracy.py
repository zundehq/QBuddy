"""Predicted beside measured, and the first statistic: how often QBuddy's prediction was the right size (decision 0017).

**The prediction** is the outcomes analyser's, for each item of a sampler
program: the Hellinger fidelity of the item's outcomes to its ideal ones
under the device's reported noise, computed exactly or by the digital error
model, and said which. A job's offer files it, before anything is sent.
**The measurement** is the same fidelity, of the outcomes the job measured,
read in the sandbox from IBM's results.

**A prediction is right** when the measured error, 1 − fidelity, is within
a factor of two of the predicted error, and the measured fidelity within a
factor of two of the predicted fidelity. Where the fidelity is high, the
first is the test; where it is low, the second. The rule was set after the
first two jobs' results were seen: a Bell pair on ibm_fez, measured errors
1.99 and 1.83 times the predicted one.

**The statistic** is the share of predictions that were right, with its
exact 95% interval (Clopper and Pearson's), for each circuit type (the
qubits an item uses: up to 2, 3 to 10, 11 to 20), method, and technique
(the analyser and finding behind the applied card whose program ran, or
none), and for all of them. Each item of a job is one prediction. With it
goes the median of measured error over predicted error: above 1, QBuddy
predicts too little error. The figures a prediction was made from are a
group too: the fake device's (`snapshot`), or those IBM reported
(`reported`, decision 0018).

**Two statistics** are kept. The prediction filed with each job's offer is
what QBuddy said before anything ran. The prediction under the figures IBM
reported when each job was sent (`sent`) is made after the job, from what
could have been known before it: it tells how right the model is with the
figures of the day.
"""

import math
import statistics
import time

RULE = ("right when the measured error (1 − fidelity) is within a factor of two of the predicted error, and the "
        "measured fidelity within a factor of two of the predicted fidelity")
FACTOR = 2.0
CONFIDENCE = 0.95
MOST_PARENTS = 3   # programs a card's task goes back through, by applied cards
MOST_JOBS = 3      # of each program, the newest jobs said


def circuit_type(qubits):
    if qubits <= 2:
        return "up to 2 qubits"
    if qubits <= 10:
        return "3 to 10 qubits"
    return "11 to 20 qubits"


def _within(measured, predicted):
    if predicted <= 0:
        return measured <= 0
    return 1 / FACTOR <= measured / predicted <= FACTOR


def is_right(predicted, measured):
    return _within(1 - measured, 1 - predicted) and _within(measured, predicted)


def compare(predicted, measured, technique=None):
    """Each item predicted and measured, side by side: [{item, method, predicted, measured, error_ratio, right, …}]."""
    if not predicted or not measured:
        return []
    by_item = {item["item"]: item for item in (predicted.get("reading") or {}).get("items", [])}
    found = []
    for item in measured.get("items", []):
        guess = by_item.get(item["item"])
        if not guess or not guess.get("predicted") or not item.get("read") or item.get("fidelity") is None:
            continue
        p, m = guess["fidelity"], item["fidelity"]
        found.append({"item": item["item"], "method": guess["method"], "qubits": guess["qubits"],
                      "type": circuit_type(guess["qubits"]), "technique": technique or "none",
                      "figures": figures_of(predicted),
                      "predicted": p, "measured": m, "shots": item["shots"],
                      "error_ratio": None if p >= 1 else round((1 - m) / (1 - p), 4),
                      "right": is_right(p, m)})
    return found


def figures_of(predicted):
    """Which figures a prediction was made from: "reported" (IBM's, for the device) or "snapshot" (the fake device's)."""
    said = (predicted.get("reading") or {}).get("figures") or {}
    return "reported" if said.get("source") == "reported" else "snapshot"


# ------------------------------------------------------------ the exact interval


def _tail_at_least(k, n, p):
    """P(X ≥ k) for X binomial(n, p)."""
    if k <= 0:
        return 1.0
    if p <= 0:
        return 0.0
    if p >= 1:
        return 1.0
    return min(1.0, sum(math.exp(math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1)
                                 + i * math.log(p) + (n - i) * math.log1p(-p)) for i in range(k, n + 1)))


def _solve(goal, rising):
    """The p in [0, 1] at which RISING(p), which rises with p, equals GOAL, by halving."""
    low, high = 0.0, 1.0
    for _ in range(100):
        middle = (low + high) / 2
        if rising(middle) < goal:
            low = middle
        else:
            high = middle
    return (low + high) / 2


def interval(k, n, confidence=CONFIDENCE):
    """Clopper and Pearson's exact interval for a share of k in n: (low, high)."""
    if n <= 0:
        return 0.0, 1.0
    tail = (1 - confidence) / 2
    low = 0.0 if k == 0 else _solve(tail, lambda p: _tail_at_least(k, n, p))
    high = 1.0 if k == n else _solve(1 - tail, lambda p: _tail_at_least(k + 1, n, p))
    return low, high


# ------------------------------------------------------------ the statistic


def _group(rows):
    right = sum(1 for row in rows if row["right"])
    low, high = interval(right, len(rows))
    ratios = [row["error_ratio"] for row in rows if row["error_ratio"] is not None]
    return {"predictions": len(rows), "right": right, "share": round(right / len(rows), 4),
            "interval": [round(low, 4), round(high, 4)],
            "median_error_ratio": round(statistics.median(ratios), 4) if ratios else None}


def statistic(jobs, which="filed"):
    """Prediction accuracy over JOBS, each a record's job: of the prediction filed with its offer (`compared`), or,
    WHICH "sent", of the one under the figures IBM reported when it was sent (`compared_sent`). For all, and by type,
    method, technique and figures."""
    column, filed = ("compared_sent", "predicted_sent") if which == "sent" else ("compared", "predicted")
    rows = [dict(row, job=job["job"], filed=(job.get(filed) or {}).get("filed"), figures=row.get("figures", "snapshot"))
            for job in jobs for row in job.get(column) or []]
    said = {"rule": RULE, "confidence": CONFIDENCE, "which": which, "jobs": len({row["job"] for row in rows}),
            "filed_before_results": sum(1 for row in rows if row["filed"] == "at_offer"),
            "all": _group(rows) if rows else None, "groups": []}
    keys = sorted({(row["type"], row["method"], row["technique"], row["figures"]) for row in rows})
    for key in keys:
        group = [row for row in rows if (row["type"], row["method"], row["technique"], row["figures"]) == key]
        said["groups"].append(dict(zip(("type", "method", "technique", "figures"), key)) | _group(group))
    return said


def says(said):
    """The statistic in words, for a person."""
    if not said["all"]:
        return "No job has a prediction and a measurement side by side yet." if said.get("which") != "sent" else \
            "No job has been predicted again under the figures IBM reported when it was sent."
    a = said["all"]
    words = "Under the figures IBM reported when each job was sent: " if said.get("which") == "sent" else ""
    words += (f"{a['right']} of {a['predictions']} predictions right, from {said['jobs']} jobs: "
              f"{a['share']:.0%}, {said['confidence']:.0%} interval {a['interval'][0]:.0%} to {a['interval'][1]:.0%}")
    if a["median_error_ratio"] is not None:
        words += f"; measured error {a['median_error_ratio']:.2f} times the predicted, at the median"
    if said.get("which") != "sent" and said["filed_before_results"] < a["predictions"]:
        words += (f". {a['predictions'] - said['filed_before_results']} of the predictions were filed after their "
                  "job's results came back")
    return words + "."


# ------------------------------------------------------------ for the next card


def history(record, identity):
    """What was measured of the program of IDENTITY, and of the programs applied cards' edits changed into it, newest
    program first: [{"relation", "jobs"}]."""
    found, seen = [], set()
    relation = "this program"
    for _ in range(MOST_PARENTS + 1):
        if identity is None or identity in seen:
            break
        seen.add(identity)
        jobs = [job for job in record.measured_of(identity) if job.get("compared")][-MOST_JOBS:]
        if jobs:
            found.append({"relation": relation, "jobs": jobs})
        parent = record.parent_of(identity)
        if parent is None:
            break
        card, identity = parent
        relation = f"the program card {card}'s edit changed"
    return found


def task_lines(record, identity):
    """What a card's session is told of results: predicted beside measured for the program and those it came from,
    and how QBuddy's predictions have done."""
    lines = []
    for entry in history(record, identity):
        for job in entry["jobs"]:
            day = time.strftime("%Y-%m-%d", time.localtime(job.get("measured_at") or 0))
            for row in job["compared"]:
                ratio = "" if row["error_ratio"] is None else f"; measured error {row['error_ratio']:.2f} times the predicted"
                lines.append(f"- {entry['relation']}, on {job['device']}, {day}, item {row['item']}: Hellinger fidelity "
                             f"to the ideal outcomes predicted {row['predicted']:.3f} ({row['method']}), measured "
                             f"{row['measured']:.3f} over {row['shots']} shots{ratio}: "
                             + ("the right size" if row["right"] else "not the right size"))
    if not lines:
        lines.append("- nothing yet: no job of this program, or of a program it came from, has been measured")
    return lines + [f"QBuddy's predictions so far ({RULE}): {says(statistic(record.jobs(None, ('completed',))))}"]
