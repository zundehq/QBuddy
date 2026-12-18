# Getting started with QBuddy

QBuddy watches your Qiskit code and notebooks. On every save it builds the exact program your code makes and reads
it: its size and depth on the device, gates that cannot change what you measure, time spent idle, the outcomes it
should give, what it would cost. When a reading matters, it can ask a model to write a card: what it saw, a change,
its predicted effect, the evidence, the cost and the risk. **It never changes your code, and never sends a job to IBM,
unless you say yes.**

This page is for someone who has not used it before. The [README](../README.md) explains how it is built.

## What you need

QBuddy 0.1 is tried on Linux only: Ubuntu 26.04 on x86-64.

| For | You need |
|---|---|
| Readings | Python 3.11 or later; Podman 5; OpenShell 0.1.10 with its gateway service running; a kernel with Landlock (Ubuntu's has it) |
| Cards and jobs, as well | With an editor's extension, nothing more to install: zunde, the agent platform QBuddy runs on, comes inside it, built for Linux on x86-64 with glibc 2.28 or later (Ubuntu 20.04, Debian 10, RHEL 8, and what came after them). From a checkout of QBuddy's, or on another machine: zunde checked out at commit `b362047` beside QBuddy; Rust, through rustup; Node.js. Either way, QBuddy's state folder on ext4, xfs or btrfs (`~/.local/share/qbuddy`) |
| Cards | An API key from a model provider: Anthropic (the default) or OpenAI |
| Jobs on IBM's hardware | An IBM Cloud API key, and the CRN of an IBM Quantum instance, such as one on the Open Plan |
| An editor | VS Code 1.90 or later, or JupyterLab 4.5 or later; or none, in a terminal |

## Installing it

**In VS Code or JupyterLab, the extension does this for you.** Install **QBuddy** from VS Code's Extensions view:
QBuddy comes inside it, and **Get started with QBuddy** opens, to install Podman and OpenShell, build the sandbox and
open the tour ([its README](../editors/vscode/README.md#installing-it)). In JupyterLab, QBuddy comes inside the
`qbuddy-jupyterlab` package, and **Get started**, in QBuddy's panel, does the same
([its README](../editors/jupyterlab/README.md#installing-it)):

    sudo apt install -y python3-venv           # Ubuntu's Python makes environments with it
    python3 -m venv ~/qbuddy-lab && . ~/qbuddy-lab/bin/activate
    pip install qbuddy-jupyterlab && jupyter lab

Below is the same by hand, for the terminal.

**1. Podman and OpenShell,** in one command: Podman from your distribution, and OpenShell 0.1.10 by OpenShell's own
installer, at its v0.1.10 tag, which downloads the release's package, checks it against the release's checksums,
installs it, and starts and registers its gateway as a service of yours. It asks for your password once:

    sudo apt install -y podman && curl -LsSf https://raw.githubusercontent.com/ai-openshell/openshell/v0.1.10/install.sh | OPENSHELL_VERSION=v0.1.10 sh

Or OpenShell by hand, from its releases on GitHub, `ai-openshell/openshell`: download `openshell_0.1.10-1_amd64.deb`,
check that its SHA-256 is the one in the release's file of checksums, install it, and start its gateway:

    sha256sum openshell_0.1.10-1_amd64.deb             # the same as the release's file of checksums says
    sudo apt install ./openshell_0.1.10-1_amd64.deb
    systemctl --user enable --now openshell-gateway
    openshell --version                                  # openshell 0.1.10

**2. QBuddy's code**, and, for cards and jobs, zunde's beside it:

    git clone https://github.com/zundehq/QBuddy.git ~/qbuddy
    git clone https://github.com/zundehq/zunde.git ~/zunde     # for cards and jobs
    git -C ~/zunde checkout b362047
    mkdir -p ~/.local/bin && ln -s ~/qbuddy/bin/qbuddy ~/.local/bin/qbuddy

zunde can be elsewhere if `QBUDDY_ZUNDE` names it. QBuddy never changes it, and refuses a checkout that
is not that commit, or that has changes.

**3. QBuddy's sandbox image.** It is built from a Python image pinned by its digest, and packages pinned by their
hashes. This takes a few minutes, once, and again only when QBuddy's image changes:

    qbuddy image build

**4. For cards and jobs: zunde's gateway, its session runner and its session image,** built from the checkout into
`~/.cache/qbuddy`, with the Rust zunde names, 1.100.1. This takes several minutes, once:

    rustup toolchain install 1.100.1 --profile minimal   # if rustup has not fetched it already
    qbuddy zunde build

With an editor's extension, steps 2 and 4 are not needed: QBuddy and zunde's two programs come inside it, and
`qbuddy key model` and `qbuddy key ibm` build zunde's session image themselves the first time, with Podman alone, in
a few minutes (`qbuddy zunde build` does the same by itself). `QBUDDY_ZUNDE` still names a checkout to use instead.

**Then, or whenever something does not work:** `qbuddy doctor` says what the machine has of what QBuddy needs, for
readings, for cards and for jobs, and the command for each thing it lacks. It tells a key by its name alone.

## Your first reading

QBuddy comes with a tour to try it on, in `~/qbuddy/tour`: six short lessons for `ibm_fez`, five of them with a slip
a beginner makes ([its README](../tour/README.md) lists what QBuddy finds in each). In a terminal:

    qbuddy watch ~/qbuddy/tour

It makes a sandbox for the folder and builds each program that `qbuddy.toml` names. Then it prints one JSON line for
each thing it does ([docs/events.md](events.md) says what each means). Within about 15 seconds you will see a
`reading` line for each analyser and each program, and those that find a slip carry it in `findings`. Or open the
folder in an editor (below) and see the same beside the code. Change a file and save it: its new readings follow in about a second. Press
Ctrl-C to stop; the sandbox is taken down.

For your own project, add a `qbuddy.toml` to its folder:

```toml
[goal]
device = "ibm_fez"     # the device you mean to run on
accuracy = 0.05        # how close to the ideal is close enough; may be left out
budget_resource_units = 1  # the QPU minutes one program may use, at most; may be left out
want = "learn"         # or "apply"; may be left out

[build]
run = ["bell.py", "notebooks/vqe.ipynb"]   # the files whose programs QBuddy reads
```

QBuddy runs those files in its sandbox, with IBM replaced, to find the programs they make. Nothing you run there can
reach the network. The accuracy and the budget are what the mitigation analyser chooses by: whether the device's noise
can move a value further than the accuracy, and which of IBM's techniques fit the budget. The error-checks analyser
reads the accuracy too: whether checks would bring a sampler's error, or how far the noise moves an estimator's value,
under it. Change either, and each program is read
again under the new goal.

You need not write the file by hand: `qbuddy goal FOLDER` prints the goal as the file has it, and each editor has a
form for it (below). VS Code also offers to make the file for a folder with Qiskit programs and none, in four
questions. The form writes only the lines you change, so your comments stay. With jobs on IBM's hardware on (below),
the form also lists the devices your instance offers, with the jobs waiting at each, and ranks them for your
programs: which device they would run on with the fewest errors, under the figures IBM reports now. In a terminal,
type `rank` into a watch for the same.

## In an editor

**VS Code:** install the QBuddy extension from VS Code's Extensions view (search for QBuddy), or with
`code --install-extension qbuddy.qbuddy`, then open a folder with a `qbuddy.toml` and trust it, or a folder of
Qiskit programs, which QBuddy offers to set up. Findings are underlined in your code. Hover over one to see its card,
with **Apply**, **Show more** and **Dismiss**. The status bar shows the goal, which a click changes, and the day's
spend on cards. The [extension's README](../editors/vscode/README.md) has the rest.

**JupyterLab:** install the `qbuddy-jupyterlab` package from PyPI into the Python environment JupyterLab runs from
(`pip install qbuddy-jupyterlab`), and restart JupyterLab; it carries QBuddy, and puts its `qbuddy` command in the
environment's `bin`. Open a notebook or a file in a folder with a `qbuddy.toml`. Its marks and cards appear beside your code, and in QBuddy's panel, which has the goal, with
**Edit goal**. The [extension's README](../editors/jupyterlab/README.md) has the rest.

Both editors start `qbuddy` from your `PATH`, which is why step 2 links it into `~/.local/bin`.

## Cards

A card is written by a model, on your key. One command asks for everything, a question at a time: who writes the
cards (Anthropic's Claude, or OpenAI's GPT), how much cards may cost in a day ($1 unless you say otherwise), and that
provider's key. In VS Code and JupyterLab, **Set up cards** runs it for you in a terminal:

    qbuddy key model

Each answer can be given, or changed later, by its own command:

    qbuddy model                          # who writes the cards now: Anthropic's claude-opus-5-5, as QBuddy comes
    qbuddy model openai                   # OpenAI's, with the model QBuddy suggests; --name MODEL --price IN OUT for another
    qbuddy cards --daily-usd 1.00         # cards are asked for by themselves, while the day's cost is under $1

For OpenAI's suggested model, QBuddy counts each card at its own note of OpenAI's prices, which `qbuddy model` shows:
check them against OpenAI's own page, and give others with `--price`. They are what the daily limit counts.

The key is read from your keyboard, where it is not shown, never from the command line. With Anthropic it must be an API key from the Claude
Console. With no daily limit set, no card is asked for by itself. `qbuddy watch PROJECT --cards 3` asks for at most
three in one watch, and `--no-cards` asks for none.

QBuddy 0.1 writes cards with Anthropic's and OpenAI's models. `qbuddy model compatible URL --name MODEL` names a
server that speaks OpenAI's API, such as Ollama, but no open-weights model has written a card in QBuddy's trials:
on a machine with four CPU cores and no GPU, the one able to was too slow for the 300 s a card may take, and the ones
fast enough did not call the tool that writes it. Such a server needs a context of at least 8,192 tokens.

## Answering

A card that proposes a change shows a diff: QBuddy's own, made from the card's edit, built in the sandbox and checked
there before you see it.

- **In VS Code or JupyterLab:** **Apply** writes it; **Dismiss** puts the card away.
- **In a terminal,** type into the watch, on a line of its own:
  - `yes CARD` writes the change;
  - `no CARD` declines it;
  - `dismiss CARD` puts the card away;
  - `undo CARD` puts the file back as it was, if it has not changed since.

**A change is written only if the file is still the one that was checked.** If you have edited it since, the yes is
refused, and nothing is written.

## Jobs on IBM's hardware

    qbuddy key ibm                                   # asks for your IBM Cloud API key, your instance's CRN, and a ceiling
    qbuddy watch PROJECT --hardware

`qbuddy key ibm` asks for one thing at a time: the key, typed or pasted where it is not shown; the CRN of your IBM
Quantum instance, from the instance's page at quantum.cloud.ibm.com; and the most QPU time QBuddy may use in any 28
days, 120 seconds unless you say otherwise. In VS Code and JupyterLab, **Set up IBM's hardware** runs it for you in a
terminal. `qbuddy hardware` asks again for whichever of the instance and the ceiling is not set, and
`qbuddy hardware --instance CRN --ceiling 120`, with your CRN in place of the word, sets both with no question.

A device is sometimes offline. With jobs on, the goal's form lists your instance's devices with which are online, how
many jobs wait at each, and which is best for your programs. If the goal's device is offline, QBuddy says so and
offers the least busy one online; a new folder starts on a device that is online.

In the watch, type `run bell.py` to be offered a job for the program `bell.py` makes. The offer comes with QBuddy's
estimate of its QPU time, and a ceiling. `yes JOB` sends it, once. QBuddy then follows it until IBM is done, and reads
its results in the sandbox, beside what it predicted. `qbuddy jobs PROJECT` lists the jobs.

## What it costs

- **QBuddy itself charges nothing.**
- **A card costs what your model provider bills your key** for writing it. Anthropic's `claude-opus-5-5` wrote QBuddy's
  first real cards for 4 to 10 cents each. The daily limit caps the total; a model you serve yourself costs nothing.
- **Checking a card's change** runs on a simulator in QBuddy's sandbox, at no cost.
- **A job uses QPU time from your IBM plan,** only after your yes, and never more than the ceiling you set for any
  28 days. The Open Plan has about 10 minutes in each 28 days.

How fast it is, measured on 15 December 2026 on a machine with four processors: a save's first reading in under a
second at the median; a card in about 20 s.

## What it never does

- **It never changes your code without your yes,** and writes only the change you were shown.
- **It never sends a job to IBM without your yes,** and never more than once for one yes.
- **It never runs your code outside its sandbox,** which has no network and can write only to its own folders.
- **It sends no code anywhere except the lines a card quotes,** 20 on each side of what it found, to the model provider
  you chose, and, on your yes to a job, the program it runs, to IBM. A file whose name says it may hold a secret, such
  as `.env`, is never sent into the sandbox, nor quoted.
- **It never puts a key on a command line, in an environment variable, or in a sandbox.** Keys are kept in one file,
  readable by your account alone, and zunde's gateway adds each to the calls it is for.
- **Its telemetry carries no code, names, card text, IBM ids or keys:** only anonymous counts and timings. It is on by
  default. `qbuddy telemetry off` turns it off for good; `DO_NOT_TRACK=1` turns it off while it is set; `qbuddy
  telemetry show` shows what it would send ([TELEMETRY.md](../TELEMETRY.md)).

How to report a vulnerability is in [SECURITY.md](../SECURITY.md).

## When something goes wrong

- `qbuddy watch` says on standard error which files it withholds, and why.
- If a watch ends badly and leaves a sandbox behind, `qbuddy down` takes down every sandbox of QBuddy's.
- `openshell sandbox list` shows the sandboxes there are; QBuddy's are named `qbuddy-…`.
