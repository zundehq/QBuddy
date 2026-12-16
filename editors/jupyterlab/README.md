# QBuddy for JupyterLab

QBuddy's findings, cards and jobs beside your Qiskit code, in JupyterLab 4.5 and later: in notebooks' cells and in
Python files. QBuddy comes inside the package, and **Get started**, in its panel, sets up the rest.

    sudo apt install -y python3-venv           # Ubuntu's Python makes environments with it
    python3 -m venv ~/qbuddy-lab && . ~/qbuddy-lab/bin/activate
    pip install qbuddy-jupyterlab && jupyter lab

Open a notebook or a Python file from a folder with a `qbuddy.toml`, and the extension starts `qbuddy watch FOLDER`
on the Jupyter server and shows what it says where you work:

- **A mark** at each finding that matters, in the cell, on the line where the program is made, or on the code a card
  would change. A correctness finding (the program IBM would refuse) is an error; the rest are information.
- **A tooltip** on the mark, with QBuddy's one line about the finding and, once its card is written, the card's short
  version: the edit in one line, QBuddy's own check of it, and **Apply**, **Show more** and **Dismiss**.
- **A panel** in the right sidebar (the beaker), with every finding, the whole of the chosen card, the day's spend
  on cards, and the project's jobs and accuracy.

The words, and what is shown when, are VS Code's: the two extensions share the code that follows the watch's events
and says them (`editors/vscode/lib`). The extension decides nothing itself. **Apply** sends `yes CARD` to the watch,
which writes the checked edit through zunde; **Dismiss** sends `dismiss CARD`.

**An edit QBuddy wrote can be undone:** from the notice that says it was written, or with **QBuddy: Undo an edit
QBuddy wrote…**, the same way as in VS Code.

**Notebooks and their outputs.** JupyterLab saves a notebook by itself every two minutes, with its outputs. A card's
edit, or its undo, is made again on the notebook as it is now, as long as its cells still hold the code the edit was
checked on, and outputs saved since are kept. If the open notebook has changes not saved, and only its outputs or
kernel details changed, the extension saves it before answering, as JupyterLab would itself. If its code changed,
it asks you to save or revert it first: QBuddy's edit is to the file as saved. After QBuddy writes, an open copy of the
file is reloaded to show it.

## The goal

Each project in QBuddy's panel shows its goal, `ibm_fez · within 0.1 · learn`, with **Edit goal**; or, when the goal
has a problem, such as a misspelt setting, what is wrong and where, with **Fix the goal**. Either opens the goal in a
dialog: the device, how close is close enough, the budget, the deadline, whether you want to learn the techniques or
have them applied, and the files to read, with what saving will do. Saving writes only the lines you changed, through
`qbuddy goal`, so your comments in `qbuddy.toml` stay; nothing is written if the file changed since the dialog read
it. **QBuddy: Change the goal…** opens it from the command palette.

With **QBuddy: Hardware** on, the dialog offers the devices your IBM instance offers, with the jobs waiting at each,
and ranks them for your programs: each compiled the same way for each device, under the figures IBM reports for it
now, and judged by the chance it runs with no error at all. The best is named, with a button to choose it; it is a
prediction, not a measurement, and costs nothing.

## Jobs on IBM's hardware

With the **Hardware** setting on (Settings → Settings Editor → QBuddy), the watch runs with `--hardware`. Above the
line where each program is made, in its cell or its Python file, a row says what can be done there, as VS Code's lenses
do: **Run on DEVICE…**, then the offer waiting for your answer, the job while it is at IBM, and its last result beside
the prediction. The panel lists the same for every program. **Run on DEVICE…** asks QBuddy for an offer; if QBuddy is still
getting the figures IBM reports for the device now, or predicting the program under them, it says so, and offers the
job as soon as it has. The offer is a question with QBuddy's own figures: what the job should use of your own IBM
plan, the ceiling at which IBM stops it, and what that costs. **Send to IBM** sends it; **Don't send** declines it;
**Not now** leaves it in the panel to answer later. Nothing is sent without your yes. Once the job is measured, a
notice says what it measured against what was predicted and the QPU time it used, and the panel keeps it, with the
project's accuracy. IBM's job ids are not shown.

## Cards are asked for by themselves, up to a daily limit

With a daily limit set, every finding that matters gets a card, while the day's cards cost less than the limit. Set it
with **QBuddy: Set the daily limit for cards…**, or in a terminal with `qbuddy cards --daily-usd 1.00` (0 turns cards
off). **QBuddy itself charges nothing.** What cards cost is what your model provider bills your own key for the model
that writes them, and the limit caps it.

## Installing it

**From PyPI, with QBuddy inside.** From 0.1.1 the package carries QBuddy itself, as VS Code's extension does. Install
it into the Python environment JupyterLab runs from, or into one of its own, where JupyterLab comes with it (the three
lines above). It is one package with the extension's two parts and QBuddy: the server's part, which runs the watches;
the page's, built; and QBuddy, with the `qbuddy` command in the environment's `bin`. `jupyter labextension list` then
lists `qbuddy-jupyterlab`, and `jupyter server extension list` lists `qbuddy_jupyterlab`. Restart JupyterLab.

**Then Get started,** in QBuddy's panel. A notice offers it while QBuddy cannot read programs on this machine, and
**QBuddy: Get started** shows it at any time. Each of its three steps is ticked when what it needs is there:

1. **Install them** types the one command that installs Podman and OpenShell into a terminal of JupyterLab's. Read
   it, press Enter, and give your password when `sudo` asks. The step is ticked by itself once they are installed.
2. **Build it** builds QBuddy's sandbox, once, in a few minutes; a notice shows how it goes.
3. **Open the tour** copies QBuddy's tour into the folder JupyterLab serves, as `qbuddy-tour`, and opens its first
   lesson. It is kept as you change it.

Get started is for JupyterLab running on your own machine, the one whose code QBuddy reads. On a JupyterHub, a
terminal's `sudo` is someone else's to give. Cards and IBM's hardware need a little more, typed into a terminal:
[getting started](../../docs/getting-started.md) says how, and `qbuddy doctor` says what this machine lacks.

The server's part starts `qbuddy` from, in order: `c.QBuddy.command` in a Jupyter server config file, the
`QBUDDY_COMMAND` environment variable, the QBuddy that came with the package, or your `PATH`. It answers only through
the Jupyter server's own login, and starts a watch only for a folder inside what the server serves.

**From QBuddy's code,** build the package, then install it the same way:

    cd ~/qbuddy/editors/jupyterlab
    npm ci
    PATH=/path/to/jupyterlab/env/bin:$PATH npm run build   # `jupyter labextension build`, from JupyterLab itself
    python3 -I package.py                                    # writes qbuddy_jupyterlab-VERSION-py3-none-any.whl
    /path/to/jupyterlab/env/bin/pip install qbuddy_jupyterlab-VERSION-py3-none-any.whl

**A watch stops** when you choose **QBuddy: Stop**, when no page has asked about it for ten minutes (opening a file of
the project starts it again), and when the Jupyter server stops. If the server dies without a word, the watch sees its
standard input close, and stops and takes its sandbox down. **QBuddy: Restart** starts each watch again; so does a
change to a setting.

## Telemetry

QBuddy sends anonymous telemetry, on by default: counts, timings, versions and kinds, never code, file names, card
text, IBM ids or keys. It is off when QBuddy's **Telemetry** setting is unticked (Settings → Settings Editor →
QBuddy), and after `qbuddy telemetry off`. About once an hour, a watch sends it to QBuddy's telemetry server.
[TELEMETRY.md](../../TELEMETRY.md) lists every event and field sent, and every way to turn it off.

## Tests

    python3 -I tests/test_watches.py        # the server's part, against a stand-in qbuddy
    python3 -I tests/test_machine.py        # Get started's server part, against a stand-in qbuddy
    npm test                                 # where a mark goes, with CodeMirror's own lint, headless
    python3 -I tests/test_package.py        # the wheel: what it holds, its metadata for PyPI, its record, and
                                             # QBuddy inside it, installed by pip into an environment of its own
