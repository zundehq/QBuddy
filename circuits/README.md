# The fixed circuits

Three programs whose ideal outcomes are known, for `ibm_fez`: QBuddy's predictions are checked against what they
measure.

| Entry | Circuit | Ideal outcomes |
|---|---|---|
| `bell.py` | A Bell pair: the file of QBuddy's first job on the Open Plan, byte for byte | 00 and 11, half each |
| `ghz5.py` | GHZ on 5 qubits | 00000 and 11111, half each |
| `mirror20.py` | The mirrored 20-qubit Ising circuit of IBM's tutorial "PEC with shaded lightcones", measured by the Sampler: ten Trotter steps, undone, then done again | all 0, so X₆Z₁₃ is 1 |

Each is compiled at optimisation level 1 with seed 7 and run for 1,000 shots. QBuddy's estimate is about 2.3 s of
QPU time for each.

To run them, with hardware set up as the [README](../README.md) says:

    qbuddy watch ~/qbuddy/circuits --hardware

then `run ghz5.py`, and `yes JOB` to the offer. Once a job is completed, the watch reads its results in the sandbox
and files them beside the prediction made when it was offered; `qbuddy jobs` and `qbuddy accuracy` show them.
