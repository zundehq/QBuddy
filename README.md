# QBuddy

A quantum companion. It watches a developer's Qiskit code and notebooks, shows readings of the exact program on every save, and proposes changes, each with what it saw, the change, its predicted effect, the evidence, the cost and the risk. **It never writes the experiment.** A change lands only on the developer's yes, and so does every hardware job.

A public preview: the formats and the commands may still change.

QBuddy runs on the zunde agent platform ([github.com/zundehq/zunde](https://github.com/zundehq/zunde)), at commit `b362047`, from a checkout beside this repository (`../zunde`, or wherever `QBUDDY_ZUNDE` names), used as it is and never changed. The developer's code runs in QBuddy's own sandbox, which has no way out; the companion runs in zunde's sealed sessions, one for each card; and every edit and every hardware job goes through zunde's gateway, which checks it, records it and makes sure it happens at most once.

**New to QBuddy?** [docs/getting-started.md](docs/getting-started.md) says what it needs, how to install it, how to see a first reading and a card, how to answer, what it costs and what it never does.

## Try it

QBuddy's first part reads your programs on your own machine: no account, no key and no cost. Three steps show it at
work in VS Code or JupyterLab, on a tour of six short lessons. Cards and IBM's hardware can come later.

**What you need:** Linux (QBuddy 0.1 is tried on Ubuntu 26.04, x86-64), Python 3.11 or later, Podman, and OpenShell
0.1.10 with its gateway running. Step 1 of [getting started](docs/getting-started.md#installing-it) installs Podman
and OpenShell.

**1. QBuddy, and its sandbox image.** Podman builds the image once, in a few minutes:

    git clone https://github.com/zundehq/QBuddy.git ~/qbuddy
    mkdir -p ~/.local/bin && ln -s ~/qbuddy/bin/qbuddy ~/.local/bin/qbuddy
    qbuddy image build

If `qbuddy` is not found, `~/.local/bin` is not on your `PATH` yet: on Ubuntu, logging in again puts it there.

**2. The extension, and the tour.** In VS Code:

    code --install-extension qbuddy.qbuddy
    code ~/qbuddy/tour                      # and trust the folder when VS Code asks

or in JupyterLab, in an environment of its own; the extension brings JupyterLab with it:

    python3 -m venv ~/.cache/qbuddy/jupyterlab-venv
    ~/.cache/qbuddy/jupyterlab-venv/bin/pip install qbuddy-jupyterlab
    ~/.cache/qbuddy/jupyterlab-venv/bin/jupyter lab ~/qbuddy/tour

**3. Look.** Open `2_not_compiled.py` in VS Code, or `3_no_measurement.ipynb` in JupyterLab. Within about 15 seconds
QBuddy marks the slip on the line where the program is made; hover over the mark for what QBuddy saw.
[tour/README.md](tour/README.md) lists what it finds in each lesson, and what to try next.

**For your own project,** add a `qbuddy.toml` to its folder that names the device and the files to read
([getting started](docs/getting-started.md#your-first-reading)). **Cards,** written by a model on your own Anthropic
or OpenAI key, and **jobs on IBM's hardware,** on your own IBM Quantum plan (the Open Plan is free), each need a
little more setting up: [docs/getting-started.md](docs/getting-started.md) says what, what they cost, and what QBuddy
never does.

## What it costs

**QBuddy charges nothing.** It is open source under the Apache 2.0 licence and has no fee. Two things it uses can cost money. Each is billed to the developer by someone else, and only within a limit the developer sets:

- **Cards.** A card is written by a model, on the developer's own key (`qbuddy key model`) with the model provider QBuddy is set up with, and that provider bills the key for the model's work. As QBuddy comes, the provider is Anthropic and the model Claude. With `qbuddy model`, a card can be written instead by one of OpenAI's models, through QBuddy's model bridge. The daily limit (`qbuddy cards --daily-usd`) caps what the day's cards may cost; with no limit set, no card is asked for by itself. A watch that is stopped while a card is being written lets the card's session end first, for at most a minute: zunde counts a model call it did not hear the end of at the most it could cost, which is what the day's limit is then charged. The first eleven real cards cost $0.67 in all.
- **Running on IBM's hardware.** A job uses QPU time from the developer's own IBM Quantum plan; the Open Plan is free, with up to 10 minutes in each rolling 28 days. A job is sent only after the developer's yes, with QBuddy's estimate and a ceiling.

Checking a card's edit runs on a simulator in QBuddy's sandbox, on the developer's machine, at no cost. Wherever the editor or the command line shows what cards cost, it says who is paid: Anthropic, OpenAI, the address of any other provider, or no one, for a model served on the developer's own machine.

## Telemetry

**QBuddy sends anonymous telemetry, on by default, and you can turn it off.** It is counts, timings, versions and kinds: never your code, file names, card text, IBM ids or keys. QBuddy says so once, the first time it starts on your machine.

- `bin/qbuddy telemetry off` turns it off, and deletes what was kept for sending and the installation's id.
- `DO_NOT_TRACK=1` turns it off too, and so, in VS Code, does turning off VS Code's own telemetry or QBuddy's setting, **QBuddy: Telemetry**.
- `bin/qbuddy telemetry show` prints exactly what would be sent.

[TELEMETRY.md](TELEMETRY.md) lists every event and field sent, what is never sent, where it goes, and why.

## The life of one proposal

1. **The developer states the goal:** an accuracy target, a budget, a deadline and a device, and whether to learn a technique or have it applied. Every later suggestion is shaped by it.
2. **The developer saves a change.** The program builder runs the code once, sealed, and writes down the exact program and its digest.
3. **Readings appear at once.** The fast analysers read that program. No model and no network are involved.
4. **A finding that matters becomes a card.** Only now is the model called. The slower analysers supply the evidence and the predicted effect. The model ranks and explains; it quotes the analysers and does not measure.
5. **The developer says yes to one exact program,** on one device and calibration set, up to a stated number of Resource Units. If the code or the calibration moves on, the card is void.
6. **The gateway lets the job through once, and those exact bytes are submitted.** The bytes never pass the gateway: a call names the program's digest, and QBuddy's execution adapter, behind the gateway, submits the bytes under it. The job carries its key as a tag. With no receipt, it is looked up before anything is tried again.
7. **Results come back.** Predicted and measured values are filed side by side under the same digest, and the next proposal starts from them.

## Three speeds

| When | What runs | What it waits for |
|---|---|---|
| On every save | The program builder, the fast analysers | Nothing outside the sandbox |
| When a finding matters | The slower analysers, one model call | The model |
| On a yes | The gateway's checks, the job | The developer, then the device's queue: minutes to hours, on the Open Plan often longer |

The slowest path never holds up the other two. The aims, and what was measured on 15 December 2026, on circuits up to 156 qubits and about 4,000 two-qubit gates once compiled, whose programs run in under 3 s, on a machine with four processors:

| From | To | Aim | Measured: median, 90th, 99th, most |
|---|---|---|---|
| A save | the first reading | median under 1 s, 99th under 4 s | 0.82 s, 3.34 s, 3.60 s, 3.63 s, of 160 saves |
| A save that changes the circuit | every fast reading | median under 3 s, 99th under 7 s | 2.59 s, 6.43 s, 6.62 s, 6.64 s, of 80 |
| A save that leaves the circuit as it was | every reading | median under 1 s, 99th under 4 s | 0.79 s, 3.32 s, 3.48 s, 3.63 s, of 80 |
| A card asked for | the card written | median under 20 s, 90th under 30 s, the model's own time included | 17.0 s, 26.7 s, —, 51.1 s, of 14 cards by real models |
| A yes | IBM's job number | median under 2 s, 90th under 10 s | 1.76 s, 8.95 s, —, 27.5 s, of 19 jobs at IBM |

On a large circuit, most of a save's time is the program's own run and two analysers, `light_cone` and `outcomes`; a circuit already read is said again from what was kept. About 4 s of a card is QBuddy's and zunde's own, and the rest the model's.

## How strong the evidence on a card is

**Proven:** the two circuits are shown to be equivalent. **Simulated:** checked on a smaller version. **Estimated:** from a noise model of the device, reported or learned. **From the literature:** reported elsewhere, not checked here. On the Open Plan every cost is estimated: there is no dry run.

## Three contracts, owned here

Qiskit sits behind three small contracts, and only the Qiskit adapters import it:

- **The program envelope.** The exact bytes of one program, its digest, the format the bytes are in, and the device and calibration set it was compiled for. Three classes share the name `QuantumProgram` (Samplomatic's, `qiskit-ibm-runtime`'s and the SDK's), so the envelope always names its format.
- **The finding.** What one analyser says about one program: the analyser and its version, how long it took, the strength of its evidence.
- **The execution port.** Check, estimate, submit once, look up, fetch. Behind it: the Executor today; the server-side primitives while IBM keeps them, as a legacy fallback; BackendV3 when it is released; QRMI for other vendors.

Adapters are chosen by what is installed and working, not by a version number.

## The analysers

Eleven are built: eight run on every program built from each save, and three check an edit a card proposes. Each is a plug-in with its own version and time limit, can fail on its own, and keeps its results under the program's identity and its version. They read the program the developer's code builds, in the sandbox, with IBM replaced.

| Analyser | When | What it tells the developer | Built on |
|---|---|---|---|
| Size and depth | Every save | Qubits, depth, two-qubit gates and their depth, each gate's count; for a circuit compiled for the device, whether compiling it again finds one with at least 10% fewer two-qubit gates. That the shorter one is the same circuit is the transpiler's word, and a card says so | The Qiskit transpiler, at optimisation level 3, with a fixed seed |
| Light cone | Every save | Gates that cannot change what is measured | Qiskit's `LightCone` pass |
| Idle time | Every save | Where qubits wait, by the device's durations, and the gaps long enough for a decoupling sequence, in a circuit not yet decoupled | Scheduling as late as possible |
| Correctness | Every save | Whether the device would take the program as it is: a gate it does not run, more qubits than it has, a sampler's item that measures nothing, a program compiled for another device than the goal's | The device's figures |
| Cost | Every save | QBuddy's estimate of the QPU time a job would use, shown in a job's offer | IBM's published formula for workload usage |
| Outcomes | Every save, and again in a job's offer | What each sampler item should measure: ideally, up to 20 qubits; under the device's reported noise, up to 10; and by the digital error model, up to 20. Set beside what the job measured when its results come back | Qiskit Aer; in a job's offer, the figures IBM reports for the device that day |
| Equivalence | On a proposed edit | Whether the program after the edit measures what it measured before: exact ideal outcome probabilities, up to 20 qubits and 16 parameter sets, said as proven, simulated or not shown | Qiskit Aer's state vector |
| Noise estimate | On a proposed edit | What the edit is estimated to do to the results, as the Hellinger fidelity before and after, up to 10 qubits | Qiskit Aer's density matrix, with the figures of the device's fake in `qiskit-ibm-runtime` |
| Mitigation | Every save | The error mitigation IBM's table leads to for this program's problem, circuit and goal, each step with the condition that chose it, the techniques it avoids and why, and the QPU time of each; the calibration set IBM recommends with it, which an Open Plan account cannot choose. It speaks up when the noise can move a value further than the goal accepts and the program does not mitigate it, when the program pays for more than the goal needs, when it is past the goal's budget, when an optimiser's loop repeats a costly technique, and when the table says to set an option | IBM's `select-error-mitigation` skill, release 0.2.1, its table run without the model; the client's own programs for each candidate; IBM's calibration page |
| Error checks | Every save | Where error checks fit in a Clifford circuit: for each number of checks, its ancillas, the gates and length they add, the shots kept, and the QPU time to keep as many shots; for a sampler, the error among the shots kept; for an estimator, checks for the stabilisers among its observables' terms, and how far the gates' errors move each value among the shots kept. It speaks up when checks bring that under the goal's accuracy, or halve it, keeping at least a tenth of the shots. A circuit outside the Clifford group is said as not checked | Qiskit Paulice 0.3 finds the checks; QBuddy weighs them by sampling Paulice's model of the gates' errors on the device's figures, with the readout's errors and the device's waiting (T1 and T2); crosstalk is left out |
| Mitigation trial | On a proposed edit to the options | The error against the exact value before and after the edit, and its spread, with the program run as IBM would run it on a simulator and read by the client's own post-processing; the edit is held back when it makes the error worse or passes the goal's budget. Up to 10 qubits joined | The programs the client makes, sampled by samplomatic, simulated with the figures of the device's fake |

**What they read:** mostly sampler programs. The mitigation and error-checks analysers read estimators too, from the PUBs the developer's code passed (each one's observables, parameters and precision), which the builder keeps beside the program. Light cone, equivalence and noise do not read an estimator yet, and an item with control flow is not read by light cone or idle time.

**Not built yet:**

- **The cost of a calibration set's slower gates,** from IBM's figures for that calibration. The mitigation analyser names the set, and says its cost is not known.
- **Correctness by IBM's `migrate-qiskit-ibm-runtime` skill:** outdated calls. The correctness analyser does not read calls today.
- **Error checks tried on a simulator** as a proposed edit is, and checks for circuits outside the Clifford group.
- **A learned-noise trial:** `NoiseLearnerV3` as a hardware job. Off by default on the Open Plan.
- **The device schedule:** not available on the Open Plan.

IBM's `select-error-mitigation` skill is in QBuddy's sandbox image as data: its decision table, release 0.2.1, each condition quoted as IBM wrote it beside the test QBuddy uses for it, with its source, the archive's digest and an expiry (`worker/qbuddy_worker/mitigation/`). Its prompt and scripts are not, and no model runs it. Other skills, `migrate-qiskit-ibm-runtime` among them, are not in the image yet. The IBM token never enters the sandbox, and the gateway, not a skill, is what asks before any hardware run.

## Where each part runs

| Where | What |
|---|---|
| **The developer's machine** | The editor's own surfaces, in VS Code and in JupyterLab: findings underlined in the code, cards on hover and in a panel, answered there; each editor runs `qbuddy watch` and talks to it through pipes |
| **QBuddy's sandbox,** one per project session, with no way out | The developer's code; the program builder; the analysis engine and the Qiskit adapters; IBM's table of mitigation techniques and its calibration sets, as data, each entry with a source and an expiry. Its image is QBuddy's own. Files go in by upload; readings come out on standard output |
| **zunde's sealed sessions,** short | One for each card: the companion agent, on zunde's Claude adapter, given the goal, the finding, the evidence and the code as text. One for each job or edit the developer has said yes to: a single tool call, with no model |
| **Beside zunde's gateway,** reached only through it, on 127.0.0.1 | The execution adapter, in a process of its own, which keeps the plan's budget and submits a program's bytes by their digest; the service that writes approved edits to the developer's repository, only if the file is unchanged |
| **Outside** | The model's provider, reached only through the gateway's model door; IBM Quantum; the knowledge sources |

## What the machine needs

| Needed | How to see that it is there |
|---|---|
| Linux; QBuddy 0.1 is tried on Ubuntu 26.04 on x86-64 | `uname -sm` |
| Python 3.11 or later | `python3 --version` |
| Podman | `podman --version` |
| The sandbox runtime, [OpenShell](https://github.com/ai-openshell/openshell) 0.1.10, with its gateway service running, and a kernel with Landlock | `openshell --version` and `openshell status` |
| For cards and jobs: zunde's checkout at `b362047` beside this one, the Rust toolchain from rustup, Node.js, and QBuddy's state folder (`~/.local/share/qbuddy`) on ext4, xfs or btrfs | `git -C ../zunde rev-parse --short HEAD`, `cargo --version`, `node --version`, `df -T ~` |
| For an editor: VS Code 1.90 or later, or JupyterLab 4.5 or later | |

## Running it

```
bin/qbuddy image build            # QBuddy's sandbox image, once for each change to it
bin/qbuddy watch PATH/TO/PROJECT  # a sandbox for the project; one JSON line for each event (docs/events.md), until Ctrl-C
                                  # (a session under way in zunde's sandbox is let end, for at most 60 s; Ctrl-C again stops at once)
```

The project says what to build in `qbuddy.toml`:

```toml
[goal]
device = "ibm_fez"     # needed
accuracy = 0.05        # the rest may be left out
budget_resource_units = 1
want = "learn"         # or "apply"

[build]
run = ["bell.py", "notebooks/vqe.ipynb"]
```

For cards, each a model call that costs money:

```
bin/qbuddy zunde build                                # zunde's gateway, session runner and Claude session image, for QBuddy
bin/qbuddy model                                      # who writes the cards: Anthropic's claude-opus-5-5, as QBuddy comes
bin/qbuddy model openai --name MODEL --price IN OUT   # or one of OpenAI's models, at its prices in US dollars a million tokens
bin/qbuddy key model                                  # that provider's API key, typed or piped in, after choosing the provider; it is asked once whether it takes it, then it is kept in zunde's vault
bin/qbuddy watch PATH/TO/PROJECT --cards 3            # at most three cards in this watch
bin/qbuddy watch PATH/TO/PROJECT --no-cards           # none, and no model called, whatever the daily limit
bin/qbuddy cards PATH/TO/PROJECT                      # the cards written, with their proposals
```

A card that proposes an edit is checked in the sandbox and printed as a `proposal` event, with its diff and the evidence. To answer it, type into the watch, on a line of its own, `yes CARD` or `no CARD`, where CARD is the card's name. On a yes, the edit is written into the project through zunde's gateway, if the file has not changed since the card was written.

For hardware jobs, each of which uses QPU time from the IBM plan:

```
bin/qbuddy key ibm                                              # the IBM Cloud API key, typed or piped in, kept in zunde's vault
bin/qbuddy hardware --instance CRN --ceiling 120                # the instance, and at most 120 s of QPU time in any 28 days
bin/qbuddy watch PATH/TO/PROJECT --hardware                     # the execution adapter beside zunde's gateway
bin/qbuddy jobs PATH/TO/PROJECT                                 # the jobs, with what IBM said of each
bin/qbuddy accuracy                                             # how often QBuddy's prediction was the right size
```

Type `run bell.py` into the watch to be offered a job for the program `bell.py` makes, with QBuddy's estimate of its QPU time and a ceiling (or `run bell.py 30` for a ceiling of 30 s). Then `yes JOB` submits it once; it is looked up until IBM is done, and its results are kept in QBuddy's state folder under their digest. `look JOB` looks now. If the answer to a submission is lost, the job is unsettled until QBuddy learns from IBM whether it was made: the watch asks by itself, and `settle JOB` asks now. Every offer files QBuddy's prediction of what the job will measure, under the noise IBM reports for the device: the watch fetches the device's figures from IBM through zunde when it starts and every hour, at no cost and with no QPU time. Once the job is completed, its results are read in the sandbox and put beside the prediction, and the job is predicted again under the figures IBM reported when it was sent. `qbuddy accuracy` says how often each prediction was the right size, with its exact interval. The fixed circuits in [circuits/](circuits/README.md) are a project for checking it. To try it all at no cost, run `bin/qbuddy fake-ibm` and give its key, instance and addresses: `bin/qbuddy hardware --instance CRN --ceiling 120 --api API --iam IAM`.

`watch` says on standard error which files it withholds and why. If it ends badly, `bin/qbuddy down` takes down every sandbox of QBuddy's.

## Where things are

| Path | What it is |
|---|---|
| [docs/getting-started.md](docs/getting-started.md) | For someone new: what it needs, installing it, a first reading and a card, answering, what it costs, what it never does |
| [docs/events.md](docs/events.md) | The events `qbuddy watch` prints, one JSON line each |
| [TELEMETRY.md](TELEMETRY.md) | Every telemetry event and field sent, what is never sent, where it goes, and why |
| [SECURITY.md](SECURITY.md) | How to report a vulnerability |
| `bin/qbuddy` | The program: `watch PROJECT [--cards N \| --no-cards] [--hardware]`, `cards`, `jobs`, `accuracy`, `hardware`, `model`, `key model\|ibm`, `telemetry`, `fake-ibm`, `zunde build`, `image name\|build`, `down` |
| `host/qbuddy/` | The host service, in Python's standard library. Every use of `openshell` is in `openshell.py`; what goes into the sandbox is decided in `project.py`; every use of zunde's programs is in `zunde.py`; the builder's queue is `programs.py`, QBuddy's record `record.py`, the cards and the edit service `cards.py`, the checking of proposals `proposals.py`, the making of an edit `edits.py`, QBuddy as zunde's operator `operator.py`, job offers and look-ups `jobs.py`, the execution adapter `adapter.py` and its ledger `ledger.py`, IBM's REST service `ibm.py`, the model bridge `bridge.py`, and the fake IBM `fake_ibm.py` |
| [`worker/`](worker/qbuddy_worker/protocol.md) | The worker and the program builder in QBuddy's sandbox, the fast analysers (`analysers/`), the slow ones (`slow/`), and their protocols |
| `zunde/` | What QBuddy gives zunde's gateway: the `write_card`, `apply_edit`, `submit_job`, `look_up_job` and `list_devices` contracts, the command of a session of one call, and the model provider's file |
| `companion/` | The companion's instructions, given to the model in each card's session |
| [`sandbox/`](sandbox/README.md) | QBuddy's sandbox: its image, its pinned packages, its policy and the reviewed policy |
| [`editors/vscode/`](editors/vscode/README.md), [`editors/jupyterlab/`](editors/jupyterlab/README.md) | QBuddy in VS Code and in JupyterLab, each with its own tests |
| [`server/telemetry/`](server/telemetry/README.md) | QBuddy's telemetry server: a Cloudflare Worker and its D1 database, how to deploy them, and their tests |
| [`tour/`](tour/README.md) | A tour of QBuddy: six short lessons, five with a beginner's slip, as a project |
| [`circuits/`](circuits/README.md) | Three fixed circuits whose ideal outcomes are known, as a project |
| `assets/` | QBuddy's logo, `logo.svg`; the VS Code extension's icon is the same, at 256 pixels |

## Licence

Open core, under the Apache License 2.0. See [LICENSE](LICENSE).
