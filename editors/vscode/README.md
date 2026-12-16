# QBuddy for VS Code

QBuddy's findings, cards and jobs beside your Qiskit code, as you write it.

For each folder of the workspace with a `qbuddy.toml`, the extension runs `qbuddy watch FOLDER` and shows what it
says where you work:

- **An underline** at each finding that matters, on the line where the program is made, or on the code a card
  would change. A correctness finding (the program IBM would refuse) is an error; the rest are information.
- **A hover** with QBuddy's one line about the finding and, once its card is written, the card's short version: the
  edit in one line (`optimization_level=0 → optimization_level=3`), QBuddy's own check of it (`✓ Proven the same ·
  fidelity 0.979 → 1.000 (simulated)`), and **Apply**, **Show more** and **Dismiss**.
- **Quick fixes** (Ctrl+.) for the same three.
- **A counter** in the status bar: the cards written, and in its tooltip, what today's cards cost against your
  daily limit, and who is paid. A click opens the panel.
- **A panel** beside the editor with every finding and the whole of the chosen card: what QBuddy saw, the change,
  what it should do, the evidence, what the change costs to run, what could go wrong, the edit as a diff, and
  QBuddy's check.

The extension decides nothing itself. **Apply** sends `yes CARD` to the watch, which writes the checked edit
through zunde; **Dismiss** sends `dismiss CARD`.

**An edit QBuddy wrote can be undone:** from the notice that says it was written, or with **QBuddy: Undo an edit
QBuddy wrote…**, which lists the edits still as QBuddy wrote them, those of earlier watches too. Undo sends
`undo CARD`, and the watch puts the file back as it was before the edit, through zunde the same way, only if the
file still holds the edit exactly; if you have changed the file since, it is left as it is, and you are told why.
Undone, the finding is back, and its card can be applied again. The card's text is the model's: it is shown escaped, and the only
links in a hover or the panel are the extension's own.

## The goal, from a form

The panel's **Goal** tab is a form in front of `qbuddy.toml`: the device, how close is close enough (Rough 0.1,
Good 0.05, Strict 0.01, or any number), the budget, the deadline, whether you want to learn the techniques or have
them applied, and the files to read. Before you save, it says what saving does: each line it writes, and what QBuddy
then reads again. Saving writes only the lines of the settings you changed, so your comments stay, and writes nothing
if you changed the file since the form read it.
The goal's button in the status bar shows the goal, `ibm_fez · within 0.05 · learn`, and opens the form; so does
**QBuddy: Change the goal**. With **QBuddy: Hardware** on, the form lists the devices your IBM instance offers, with
the jobs waiting at each and the least busy named, and ranks them for your programs: each program compiled by QBuddy
the same way for each device, under the figures IBM reports for it now, and judged by the chance it runs with no
error at all. The best is named, with a button to choose it, beside the share of runs with no error on each device
and on yours as your code compiles them; it is a prediction, not a measurement, and costs nothing. The form warns you when
the device you choose is not the one your code compiles for: the code must change too.

**A goal with a problem,** such as a misspelt setting, is shown above the findings, with what is wrong and where; the
form mends it in its line.

**A folder with no `qbuddy.toml`:** if its files use Qiskit's Sampler or Estimator, QBuddy offers once to set itself
up, in four questions, and shows the file it will make. **QBuddy: Set up this folder** does it at any time.

**Cards & hardware,** the third tab, sets the daily limit on cards, says who writes them and whether their key is kept,
turns **QBuddy: Hardware** on or off, and shows the QPU time used of the ceiling you set. Keys are never typed there:
`qbuddy key model` and `qbuddy key ibm`, in a terminal.

## Jobs on IBM's hardware

With **QBuddy: Hardware** (`qbuddy.hardware`) on, the watch runs with `--hardware`, and each program your code makes
has a lens above the line that makes it:

- **Run on ibm_fez…** asks QBuddy for an offer: a job for that program, with QBuddy's estimate of its QPU time and a
  ceiling. Nothing is sent yet. If QBuddy is still predicting the program under the figures IBM reports now, it says
  so, and offers the job as soon as it has. **QBuddy: Run a program on IBM's hardware…** does the same from the command palette.
- **The offer is a question:** what the job should use of your own IBM plan, the ceiling at which IBM stops it, what
  QBuddy predicts it will measure and under which figures, what is left of the QPU time you allow QBuddy in 28 days,
  and that QBuddy itself charges nothing. Every word of it is QBuddy's own figures, never a card's text. **Send to
  IBM** sends the yes; **Don't send** the no. Closing it answers nothing: the lens then says **Offered… answer…**.
- **While the job is at IBM,** the lens says so (queued, running), and the status bar counts the jobs out.
- **Once it is measured,** a notice says what it measured against what was predicted, and the lens keeps it:
  **Last on ibm_fez: measured 0.947 · predicted 0.953 · error 1.13× the predicted · right**. A prediction is right when
  the measured error is within a factor of two of the predicted.
- **The panel** (**QBuddy: Show the jobs and their results**) lists the project's jobs, from QBuddy's record, with
  each one's state, estimate, QPU time used, and result beside the prediction; and the project's accuracy, as filed with
  each job and under the figures IBM reported when each was sent.

The extension sends nothing to IBM itself: **Send to IBM** writes `yes JOB` to the watch, which submits the job
through zunde's gateway. IBM's job ids are never shown.

## Cards are asked for by themselves, up to a daily limit

With a daily limit set, every finding that matters gets a card, while the day's cards cost less than the limit.
Set it with **QBuddy: Set the daily limit on cards**, or in a terminal:

    qbuddy cards --daily-usd 1.00      # 0 turns cards off

**QBuddy itself charges nothing.** What cards cost is what your model provider bills your own key for the model that
writes them (Anthropic, as QBuddy comes, or another chosen with `qbuddy model`), and the limit caps it. The extension
says so, naming the provider the watch names, wherever it shows that cost: in the status bar, the panel, the question
that sets the limit, and the message when the day's limit is reached. Checking a card's edit runs on a simulator in
QBuddy's sandbox, at no cost. A job on IBM's hardware, with **QBuddy: Hardware** on, uses QPU time from your own IBM
plan, and only after your yes.

## Installing it

Search for **QBuddy** in VS Code's Extensions view and install it, or

    code --install-extension qbuddy.qbuddy

**QBuddy comes inside the extension,** and **Get started with QBuddy** opens, to set up the machine in three steps,
each marked done when QBuddy finds it so:

1. **Install Podman and OpenShell.** QBuddy types one command into a terminal, for what the machine lacks: Podman from
   your distribution, and OpenShell 0.1.10 by OpenShell's own installer, which checks its package against the
   release's checksums and starts its gateway. Read it, press Enter, and give your password when `sudo` asks.
2. **Build QBuddy's sandbox,** once, in a few minutes, with a notice that shows how far it has got.
3. **Take the tour:** six short lessons, copied to `~/qbuddy-tour`, and opened.

**QBuddy: Get started** opens it again, and **QBuddy: Check this machine** writes to QBuddy's output what the machine
has and the command for what it lacks (`qbuddy doctor`). VS Code's terminals find the extension's own `qbuddy`, for
cards and jobs: [getting started](../../docs/getting-started.md) says what they need.

It then starts in any folder with a `qbuddy.toml` that you trust, and offers to set itself up in one with Qiskit
programs and no `qbuddy.toml`. QBuddy runs the folder's programs, in its
sandbox, to find the circuits they make, so in VS Code's Restricted Mode it is off, and its settings are hidden with
it: trust the folder from **Restricted Mode** in the status bar. **QBuddy: Command** (`qbuddy.command`) runs another
`qbuddy` instead of the extension's own, such as a checkout's: `~/qbuddy/bin/qbuddy`.

**QBuddy: Hardware** (`qbuddy.hardware`) watches with `--hardware`: jobs can then be offered to IBM, each with your
yes first (see above).

**From QBuddy's code,** to try a change to the extension, which then runs that checkout's QBuddy:

    code --extensionDevelopmentPath="$HOME/qbuddy/editors/vscode" PROJECT

or pack it and install the package, then run **Developer: Reload Window**:

    python3 -I ~/qbuddy/editors/vscode/package.py      # writes qbuddy-VERSION.vsix, with no npm and no network
    code --install-extension ~/qbuddy/editors/vscode/qbuddy-VERSION.vsix

## Telemetry

QBuddy sends anonymous telemetry, on by default: counts, timings, versions and kinds, never code, file names, card
text, IBM ids or keys. It is off whenever VS Code's own telemetry is off, or when **QBuddy: Telemetry**
(`qbuddy.telemetry`) is. `qbuddy telemetry show` prints every line waiting to be sent. About once an hour, a watch
sends them to QBuddy's telemetry server, a Cloudflare Worker that checks each against the same allow-list.
[TELEMETRY.md](../../TELEMETRY.md) lists every event and field sent, and every way to turn it off.

## Tests

    cd editors/vscode && npm test     # node --test, no dependencies
    python3 -I test/test_package.py   # the package: what it holds, QBuddy inside it, its manifest, its README's links
