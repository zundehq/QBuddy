# QBuddy for VS Code

**A quantum companion that watches your Qiskit code, reads the exact program on every save, and proposes
evidence-backed changes with their cost and risk.** It never writes the experiment, and no change or hardware job
happens without your yes.

[![Licence: Apache 2.0](https://img.shields.io/badge/licence-Apache%202.0-2f81f7)](../../LICENSE)
[![Qiskit 2.6](https://img.shields.io/badge/Qiskit-2.6-6929c4)](https://www.ibm.com/quantum/qiskit)
[![Linux x86-64](https://img.shields.io/badge/Linux-x86--64-2b8a3e)](../../docs/getting-started.md)
![Public preview](https://img.shields.io/badge/status-public%20preview-e8590c)
[![Code on GitHub](https://img.shields.io/badge/code-GitHub-24292f)](https://github.com/zundehq/QBuddy)

![QBuddy in VS Code, on its tour: a program sent without being compiled for its device is underlined where it is made, the hover says why, and QBuddy's panel lists what every lesson was found to have](../../assets/vscode-tour.png)

## 🚀 Try it: about ten minutes, no account, no key, no cost

**① Install it.** Search for **QBuddy** in VS Code's Extensions view, or:

    code --install-extension qbuddy.qbuddy

QBuddy itself comes inside the extension.

**② Follow *Get started with QBuddy*.** It opens by itself, or from VS Code's Welcome page, and each step is
ticked once the machine has it:

| | Button | What it does |
|---|---|---|
| 🧰 | **Install them** | Podman and OpenShell, in one command QBuddy types into a terminal: press Enter, give your password once |
| 📦 | **Build it** | QBuddy's sandbox, once, in a few minutes |
| 🎓 | **Open the tour** | Six short lessons, five with a beginner's slip. VS Code asks whether you trust their folder: say yes |

![Get started with QBuddy, in VS Code: four steps, each ticked once the machine has what it needs](../../assets/vscode-get-started.png)

**③ Look.** The tour's first lesson with a slip opens for you; within seconds the slip is underlined. Hover over it.

> **Your own project:** open a folder of Qiskit programs and QBuddy offers to set itself up, in four questions; or add a
> `qbuddy.toml` yourself. **QBuddy: Check this machine** says what is missing, and the command for it.

## ✨ Where QBuddy shows what it finds

| | Where | What |
|---|---|---|
| 〰️ | **Underline** | Each finding that matters, where the program is made; an error when IBM would refuse the program |
| 💬 | **Hover** | QBuddy's line about it and, once a card is written, the edit, QBuddy's own check, **Apply**, **Show more** and **Dismiss**; also as quick fixes (Ctrl+.) |
| 📋 | **Panel** | Every finding, the whole card (evidence, cost, risk, the diff), the goal as a form, and the jobs |
| 📊 | **Status bar** | The goal (`ibm_fez · within 0.05 · learn`), which opens it as a form; the cards written; the jobs out |
| ▶️ | **Lens** | With **QBuddy: Hardware** on, **Run on ibm_fez…** above each program, then the job and its result |

The extension decides nothing itself: **Apply** sends your yes, and the checked edit is written through zunde. An edit
can be undone from the notice that says it was written, or with **QBuddy: Undo an edit QBuddy wrote…**.

## 🃏 Cards and ⚛️ jobs, when you want them

| | Needs | Costs |
|---|---|---|
| 🔬 **Readings** | Nothing more | Nothing |
| 🃏 **Cards** | zunde, a model's key (`qbuddy key model`) and a daily limit (**QBuddy: Set the daily limit on cards**) | What your model provider bills your key, capped by the limit |
| ⚛️ **Jobs** | zunde, IBM's key (`qbuddy key ibm`), your instance and a ceiling (`qbuddy hardware`), and **QBuddy: Hardware** on | QPU time from your own IBM plan, after your yes for each job |

QBuddy itself charges nothing. Keys are typed in a terminal, never in VS Code: its terminals find the extension's own
`qbuddy`. Until what a part needs is there, QBuddy
reads your programs all the same and says what is missing. [Getting started](../../docs/getting-started.md) says how
to set up each.

## ⚙️ Settings

| Setting | |
|---|---|
| `qbuddy.hardware` | Offer jobs on IBM's hardware, each sent only after your yes |
| `qbuddy.command` | Run another `qbuddy` than the extension's own, such as a checkout's `~/qbuddy/bin/qbuddy` |
| `qbuddy.telemetry` | Anonymous telemetry, below |

QBuddy runs a folder's programs, in its sandbox, to find the circuits they make: it starts only in a folder you trust,
and is off in VS Code's Restricted Mode.

## 🛠️ From QBuddy's code

    code --extensionDevelopmentPath="$HOME/qbuddy/editors/vscode" PROJECT     # runs that checkout's QBuddy
    python3 -I ~/qbuddy/editors/vscode/package.py                             # or pack it: qbuddy-VERSION.vsix
    cd ~/qbuddy/editors/vscode && npm test && python3 -I test/test_package.py  # its tests

## 📈 Telemetry

QBuddy sends anonymous telemetry, on by default: counts, timings, versions and kinds, never code, file names, card
text, IBM ids or keys. It is off whenever VS Code's own telemetry is off, or with **QBuddy: Telemetry** unticked.
[TELEMETRY.md](../../TELEMETRY.md) lists every event and field sent.
