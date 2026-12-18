# QBuddy

**A code evaluator for quantum programs that watches your Qiskit code, reads the exact program on every save, and
proposes evidence-backed changes with their cost and risk.** It never writes the experiment, and no change or
hardware job happens without your yes.

[![Licence: Apache 2.0](https://img.shields.io/badge/licence-Apache%202.0-2f81f7)](LICENSE)
[![VS Code: qbuddy.qbuddy](https://img.shields.io/badge/VS%20Code-qbuddy.qbuddy-0078d4)](editors/vscode/README.md)
[![JupyterLab: qbuddy-jupyterlab](https://img.shields.io/pypi/v/qbuddy-jupyterlab?label=JupyterLab&color=f37626)](https://pypi.org/project/qbuddy-jupyterlab/)
[![Qiskit 2.6](https://img.shields.io/badge/Qiskit-2.6-6929c4)](https://www.ibm.com/quantum/qiskit)
[![Linux x86-64](https://img.shields.io/badge/Linux-x86--64-2b8a3e)](docs/getting-started.md#installing-it)
![Public preview](https://img.shields.io/badge/status-public%20preview-e8590c)

![QBuddy in JupyterLab, on the tour: a Sampler that measures nothing is underlined where it is made, the mark says why, and QBuddy's panel lists what each lesson was found to have](assets/tour.png)

<a id="try-it"></a>
## 🚀 Try it

> [!TIP]
> **About ten minutes, on your own machine: no account, no key, no cost.** QBuddy reads a tour of six short
> lessons, five with a beginner's slip, and shows you each one where it was made. Linux, with Python 3.11 or later.

**① Install QBuddy.** In VS Code, from its Extensions view, or:

```bash
code --install-extension qbuddy.qbuddy
```

Or in JupyterLab, which comes with it:

```bash
sudo apt install -y python3-venv                 # on Ubuntu, for Python's environments
python3 -m venv ~/qbuddy-lab && . ~/qbuddy-lab/bin/activate
pip install qbuddy-jupyterlab && jupyter lab
```

**② Follow *Get started*.** VS Code opens it by itself; in JupyterLab, a notice offers it, in QBuddy's panel (the
beaker). Three buttons:

| | Button | What it does |
|---|---|---|
| 🧰 | **Install them** | Podman and OpenShell, in one command QBuddy types into a terminal: press Enter, give your password once |
| 📦 | **Build it** | QBuddy's sandbox, in a few minutes, once |
| 🎓 | **Open the tour** | Six short lessons, in a folder of your own |

**③ Look.** Open `2_not_compiled.py` (JupyterLab opens `3_no_measurement.ipynb` for you). Within about 15 seconds
the slip is underlined; hover over it. [The tour](tour/README.md) says what each lesson has, and what to try next.

> [!NOTE]
> Something not working? **QBuddy: Check this machine** in VS Code, **QBuddy: Get started** in JupyterLab, or
> `qbuddy doctor` in a terminal says what is missing and the command for it. For your own project, add a [`qbuddy.toml`](#run-it-from-a-terminal) to its folder.

## 🧭 How it works

```mermaid
flowchart TB
    you(["🧑‍💻 You: save, then say yes or no"])
    editor["🖥️ VS Code or JupyterLab<br/>marks · cards · jobs"]
    watch["⚙️ qbuddy watch"]
    subgraph sandbox["🔒 QBuddy's sandbox, with no way out"]
        builder["Program builder<br/>runs your code once, IBM replaced"]
        analysers["11 analysers<br/>Qiskit · Aer"]
    end
    subgraph gateway["🛡️ zunde's gateway"]
        card["A card's session"]
        adapter["Execution adapter"]
    end
    model(["🤖 Anthropic or OpenAI, on your key"])
    ibm(["⚛️ IBM Quantum, on your plan"])

    you --> editor <--> watch
    watch -- "① each save" --> builder --> analysers
    analysers -- "② readings, in about a second" --> watch
    watch -- "③ a finding that matters" --> card --> model
    watch -- "④ your yes" --> adapter -- "one exact program, once" --> ibm

    classDef person fill:#fff3bf,stroke:#f08c00,color:#000
    classDef local fill:#e7f5ff,stroke:#1971c2,color:#000
    classDef safe fill:#ebfbee,stroke:#2f9e44,color:#000
    classDef gate fill:#f3f0ff,stroke:#7048e8,color:#000
    classDef outside fill:#fff0f6,stroke:#c2255c,color:#000
    class you person
    class editor,watch local
    class builder,analysers safe
    class card,adapter gate
    class model,ibm outside
    style sandbox fill:#f4fce3,stroke:#2f9e44,color:#000
    style gateway fill:#f8f0fc,stroke:#7048e8,color:#000
    linkStyle default stroke:#868e96,stroke-width:1.5px
```

Readings need no model and no network. Every edit and every job passes [zunde](https://github.com/zundehq/zunde)'s
gateway: once, and on the record.

## 🔬 The analysers

| | Analyser | What it tells you |
|---|---|---|
| 💾 | Size and depth | Qubits, depth, two-qubit gates; whether compiling again finds 10% fewer |
| 💾 | Light cone | Gates that cannot change what is measured |
| 💾 | Idle time | Where qubits wait, and the gaps long enough to decouple |
| 💾 | Correctness | Whether the device would take the program as it is |
| 💾 | Cost | The QPU time a job would use |
| 💾 | Outcomes | What each item should measure, ideally and under the device's noise |
| 💾 | Mitigation | The error mitigation IBM's table leads to for your goal, and its QPU time |
| 💾 | Error checks | Where error checks fit in a Clifford circuit, and what they cost |
| ✏️ | Equivalence | Whether an edit still measures what the program did |
| ✏️ | Noise estimate | What an edit does to the results under the device's noise |
| ✏️ | Mitigation trial | The error before and after an edit to the options, on a simulator |

💾 on every save · ✏️ on an edit a card proposes

## 💰 What it costs

**QBuddy is free and open source.** Two things it uses can cost money, billed by someone else, within limits you set:

- **Cards:** a model on your own Anthropic or OpenAI key, up to a daily limit you set. With no limit, no card is
  asked for by itself. The first eleven real cards cost $0.67 in all.
- **Jobs on IBM's hardware:** QPU time from your own IBM Quantum plan, each job only after your yes and under a
  ceiling. The Open Plan is free, with up to 10 minutes in each rolling 28 days.

Checking an edit runs on a simulator on your machine, at no cost.

<a id="run-it-from-a-terminal"></a>
## ⌨️ Run it from a terminal

A project names its device and the files to read in `qbuddy.toml`:

```toml
[goal]
device = "ibm_fez"      # the rest may be left out
accuracy = 0.05
budget_resource_units = 1
want = "learn"          # or "apply"

[build]
run = ["bell.py", "notebooks/vqe.ipynb"]
```

```bash
qbuddy doctor                     # what this machine lacks, and the command for it
qbuddy watch PROJECT              # readings as JSON lines, until Ctrl-C

# Cards: zunde at b362047 in ../zunde, the Rust toolchain and Node.js
qbuddy zunde build                # zunde's gateway, once
qbuddy model                      # who writes cards: Anthropic, or OpenAI
qbuddy key model                  # the provider's key, kept in zunde's vault
qbuddy watch PROJECT --cards 3    # at most 3 cards; answer `yes CARD`

# Jobs on IBM's hardware
qbuddy key ibm                    # your IBM Cloud API key
qbuddy hardware --instance CRN --ceiling 120  # at most 120 s of QPU time in 28 days
qbuddy watch PROJECT --hardware   # then `run bell.py`, and `yes JOB`
qbuddy jobs PROJECT               # the jobs, and what IBM said of each
```

[Getting started](docs/getting-started.md) takes you through each step, and what QBuddy never does.

## 📊 Telemetry

**Anonymous, on by default, and easy to turn off:** `qbuddy telemetry off`, `DO_NOT_TRACK=1`, or VS Code's own
telemetry setting. It is counts, timings, versions and kinds: never your code, file names, card text, IBM ids or keys.
`qbuddy telemetry show` prints exactly what would be sent; [TELEMETRY.md](TELEMETRY.md) lists every field.

---

Apache License 2.0 ([LICENSE](LICENSE)) · [Reporting a vulnerability](SECURITY.md) · A public preview: the formats
and the commands may still change.
