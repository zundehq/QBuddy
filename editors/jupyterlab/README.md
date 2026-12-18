# QBuddy for JupyterLab

**A code evaluator for quantum programs that watches your Qiskit code, reads the exact program on every save, and
proposes evidence-backed changes with their cost and risk.** It never writes the experiment, and no change or
hardware job happens without your yes.

[![PyPI: qbuddy-jupyterlab](https://img.shields.io/pypi/v/qbuddy-jupyterlab?label=PyPI&color=f37626)](https://pypi.org/project/qbuddy-jupyterlab/)
![JupyterLab 4.5+](https://img.shields.io/badge/JupyterLab-4.5%2B-f37626)
![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776ab)
[![Licence: Apache 2.0](https://img.shields.io/badge/licence-Apache%202.0-2f81f7)](../../LICENSE)
[![Qiskit 2.6](https://img.shields.io/badge/Qiskit-2.6-6929c4)](https://www.ibm.com/quantum/qiskit)
[![Linux x86-64](https://img.shields.io/badge/Linux-x86--64-2b8a3e)](../../docs/getting-started.md)
[![Code on GitHub](https://img.shields.io/badge/code-GitHub-24292f)](https://github.com/zundehq/QBuddy)

![QBuddy in JupyterLab, on its tour: a Sampler that measures nothing is marked where it is made, the mark says why, and QBuddy's panel lists what every lesson was found to have](../../assets/tour.png)

## 🚀 Try it: about ten minutes, no account, no key, no cost

**① Install it,** with JupyterLab, into an environment of its own. QBuddy itself comes inside the package.

    sudo apt install -y python3-venv                 # on Ubuntu, for Python's environments
    python3 -m venv ~/qbuddy-lab && . ~/qbuddy-lab/bin/activate
    pip install qbuddy-jupyterlab && jupyter lab

**② Follow the notice.** On a machine not set up yet, it offers **Get started**, in QBuddy's panel (the beaker), and
each step is ticked once the machine has it:

| | Button | What it does |
|---|---|---|
| 🧰 | **Install them** | Podman and OpenShell, in one command QBuddy types into a terminal: press Enter, give your password once |
| 📦 | **Build it** | QBuddy's sandbox, once, in a few minutes |
| 🎓 | **Open the tour** | Six short lessons, five with a beginner's slip, copied beside your notebooks as `qbuddy-tour/` |

On a machine set up already, the notice offers the tour straight away.

**③ Look.** A lesson opens beside QBuddy's panel; within seconds its slip is marked. Hover over it.

> **Your own project:** open a notebook or a Python file from a folder with a `qbuddy.toml`
> ([Getting started](../../docs/getting-started.md) says how to write one). **QBuddy: Get started** says what this
> machine is missing, at any time.

## ✨ Where QBuddy shows what it finds

| | Where | What |
|---|---|---|
| 〰️ | **Mark** | Each finding that matters, in the cell or the Python file where the program is made; an error when IBM would refuse it |
| 💬 | **Tooltip** | QBuddy's line about it and, once a card is written, the edit, QBuddy's own check, **Apply**, **Show more** and **Dismiss** |
| 📋 | **Panel** | Every finding, the whole card, the goal (**Edit goal**), the day's spend on cards, and the jobs with the project's accuracy |
| ▶️ | **Row above the program** | With the **Hardware** setting on, **Run on ibm_fez…**, then the job and its result |

The extension decides nothing itself: **Apply** sends your yes, and the checked edit is written through zunde, to the
notebook as it is saved, its outputs kept. An edit can be undone from the notice that says it was written, or with
**QBuddy: Undo an edit QBuddy wrote…**.

## 🃏 Cards and ⚛️ jobs, when you want them

| | Needs | Costs |
|---|---|---|
| 🔬 **Readings** | Nothing more | Nothing |
| 🃏 **Cards** | **Set up cards**, in Get started or the command palette: who writes them (Anthropic or OpenAI), that provider's key, and a daily limit | What your model provider bills your key, capped by the limit |
| ⚛️ **Jobs** | **Set up IBM's hardware**: IBM's key, your instance's CRN and a ceiling of QPU time; then the **Hardware** setting on | QPU time from your own IBM plan, after your yes for each job |

QBuddy itself charges nothing, and there is nothing more to install: zunde, which every card, edit and job goes
through, comes inside the package. Each **Set up** opens a terminal where QBuddy asks for one thing at a time; a key is
typed there, where it is not shown, never in a page. Until what a part needs is there,
QBuddy reads your programs all the same and says what is missing. [Getting started](../../docs/getting-started.md)
says how to set up each.

## ⚙️ Settings and good to know

- **Settings → Settings Editor → QBuddy:** **Hardware** (jobs on IBM's hardware, each after your yes) and
  **Telemetry**.
- **The `qbuddy` it runs:** `c.QBuddy.command` in a Jupyter server config file, else `QBUDDY_COMMAND`, else the QBuddy
  that came with the package, else your `PATH`. Its server part answers only through the Jupyter server's own login.
- **Get started is for JupyterLab on your own machine,** the one whose code QBuddy reads: on a JupyterHub, a terminal's
  `sudo` is someone else's to give.
- **A watch stops** with **QBuddy: Stop**, when no page has asked about it for ten minutes, and with the Jupyter
  server.

## 🛠️ From QBuddy's code

    cd ~/qbuddy/editors/jupyterlab && npm ci
    PATH=/path/to/jupyterlab/env/bin:$PATH npm run build   # `jupyter labextension build`, from JupyterLab itself
    python3 -I package.py                                    # writes qbuddy_jupyterlab-VERSION-py3-none-any.whl
    /path/to/jupyterlab/env/bin/pip install qbuddy_jupyterlab-VERSION-py3-none-any.whl

## 🧪 Tests

    python3 -I tests/test_watches.py        # the server's part, against a stand-in qbuddy
    python3 -I tests/test_machine.py        # Get started's server part, against a stand-in qbuddy
    npm test                                # where a mark goes, with CodeMirror's own lint, headless
    python3 -I tests/test_package.py        # the wheel, and QBuddy inside it, installed by pip on its own

## 📈 Telemetry

QBuddy sends anonymous telemetry, on by default: counts, timings, versions and kinds, never code, file names, card
text, IBM ids or keys. It is off with QBuddy's **Telemetry** setting unticked, and after `qbuddy telemetry off`.
[TELEMETRY.md](../../TELEMETRY.md) lists every event and field sent.

## 💬 Tell us how it went

What worked, what got in the way, what QBuddy missed or got wrong: [open an issue on
GitHub](https://github.com/zundehq/QBuddy/issues/new). QBuddy asks once itself, in a notice: on the third day it marks
findings in your own code, never for the tour. **Not now** asks once more, two weeks later; **Don't ask again** ends
it. Your browser keeps when it asked, and nothing of it is sent anywhere.
