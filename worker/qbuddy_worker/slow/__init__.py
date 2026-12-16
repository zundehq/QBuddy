"""The slow analysers: each compares the program the code makes now with the one a proposed edit makes.

They run only when a card proposes an edit, in the builder that checks
proposals, never on a save. Each is a module with a NAME, a VERSION, a
TIME_LIMIT in seconds and `compare(before, after)`, which returns

    {"reading": …, "evidence": {"strength": …, "says": …, …}, "findings": […]}

`strength` is one of the concept's words: "proven", "simulated",
"estimated", "from the literature", or "not shown" when it could not be
said. Each runs in a process of its own, forked from the builder, and is
stopped if it passes its time limit.
"""

import json
import os
import time
import warnings

NAMES = ("equivalence", "noise", "mitigation")
ALL = []
BY_NAME = {}


def import_all():
    global ALL, BY_NAME
    import qiskit_aer  # noqa: F401
    import qiskit_aer.noise  # noqa: F401

    from . import equivalence, mitigation, noise

    ALL = [equivalence, noise, mitigation]
    BY_NAME = {analyser.NAME: analyser for analyser in ALL}


def run(before_data, after_data, context, names, write):
    """In a forked process: decodes both programs and runs the named slow analysers in order, writing one JSON line for each step."""
    from .. import envelope
    from ..analysers import Program

    def tell(message):
        line = (json.dumps(message, separators=(",", ":")) + "\n").encode()
        view = memoryview(line)
        while view:
            view = view[os.write(write, view):]

    pair = {"before": envelope.digest(before_data), "after": envelope.digest(after_data)}
    began = time.monotonic()
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            before = Program(before_data, context.get("device_before"), context.get("goal_device"),
                             context.get("pubs_before"), context.get("goal"))
            after = Program(after_data, context.get("device_after"), context.get("goal_device"),
                            context.get("pubs_after"), context.get("goal"))
    except Exception as error:  # a program that cannot be read is said, not raised
        tell({"kind": "compared", **pair, "failed": f"a program could not be read: "
              f"{type(error).__name__}: {str(error)[:300]}"})
        return
    tell({"kind": "pair", **pair, "identity_before": before.identity, "identity_after": after.identity,
          "same_identity": before.identity == after.identity,
          "decoded_ms": round((time.monotonic() - began) * 1000, 1)})
    for name in names:
        analyser = BY_NAME[name]
        tell({"kind": "starting", "analyser": name, "limit": analyser.TIME_LIMIT})
        began = time.monotonic()
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                said = analyser.compare(before, after)
            answer = {"reading": said["reading"], "evidence": said["evidence"], "findings": said["findings"]}
        except Exception as error:  # one analyser's fault is its own reading
            answer = {"failed": f"{type(error).__name__}: {str(error)[:300]}", "findings": [],
                      "evidence": {"strength": "not shown", "says": f"The {name} analyser failed."}}
        tell({"kind": "comparison", **pair, "analyser": name, "version": analyser.VERSION,
              "took_ms": round((time.monotonic() - began) * 1000, 1)} | answer)
    tell({"kind": "compared", **pair})
