# A tour of QBuddy

Six short lessons, five of them with a slip a beginner makes. Open this folder in VS Code or JupyterLab with QBuddy
installed ([Try it](../README.md#try-it)), and QBuddy marks each slip on the line where the program is made, within
about 15 seconds of the folder opening.

Nothing here runs on IBM, and no account is needed. QBuddy runs each file in its own sandbox, with IBM replaced and
no way out to the network, and reads the exact program the file makes, under the snapshot of the device's figures
that comes with Qiskit's IBM client, `qiskit-ibm-runtime`. With IBM's hardware set up, QBuddy predicts under the
figures IBM reports for the device now.

No lesson names a device: each asks IBM for the least busy one, `service.least_busy(operational=True, simulator=False)`.
In QBuddy's sandbox that is the goal's device, `ibm_fez` in `qbuddy.toml`, and the table below is what QBuddy finds for
it; on another device a number or two differs. A device is sometimes offline: with jobs on, QBuddy says so and offers
the least busy one online, and changing the goal's device is then all it takes, with no lesson to edit.

| File | The slip | What QBuddy finds |
|---|---|---|
| `1_bell.ipynb` | none: written correctly | nothing |
| `2_not_compiled.py` | sent as written, not compiled for the device | an **error**: IBM would refuse it; 3 of its instructions are not ones the device runs |
| `3_no_measurement.ipynb` | never measured | an **error**: a Sampler that measures nothing, so its result would hold no bits |
| `4_leftover_gates.py` | gates left on a qubit that is not measured | 5 of its 15 gates cannot change what is measured |
| `5_ghz_chain.ipynb` | qubits wait for their turn | 6 idle gaps on 6 qubits, long enough to protect, and nothing protects them |
| `6_cancelling_layers.py` | layers that undo each other, compiled with the least optimisation | compiled at level 3, it has 0 two-qubit gates, not 18; 12 idle gaps; 4 of 146 gates cannot change what is measured |

## Then try

- **Hover over a mark** for what QBuddy saw. In VS Code, the panel (**QBuddy: Show the cards**, or the counter in the
  status bar) lists every finding; in JupyterLab, the panel is the beaker in the right sidebar.
- **Fix a slip yourself.** In `3_no_measurement.ipynb`, add `qc.measure_all()` after the loop, and save. The error
  goes within about 3 seconds. Now that the circuit is measured, QBuddy has something smaller to say about it: 2 idle
  gaps.
- **Change a lesson.** In `5_ghz_chain.ipynb`, set `n = 8` to `n = 5`, and save. The idle gaps go from 6 to 3.
- **The goal** in `qbuddy.toml` says what QBuddy reads the programs for: the device, how close to the ideal is close
  enough, the QPU time a program may use, and whether you want to learn a technique or have it applied.

## Further

Readings like these are QBuddy's first part, and cost nothing. [Getting started](../docs/getting-started.md) sets up
the other two:

- **Cards.** A model, on your own Anthropic or OpenAI key, turns a finding into a card: what QBuddy saw, a change,
  its predicted effect, the evidence, the cost and the risk. QBuddy checks the change in its sandbox before you see
  it, and writes it only on your yes.
- **IBM's hardware.** `1_bell.ipynb` is the one to run: QBuddy offers the job with its estimate of the QPU time and
  what it predicts you will measure, sends it only on your yes, and files the result beside the prediction. IBM's
  Open Plan is free, with up to 10 minutes of QPU time in each 28 days.
