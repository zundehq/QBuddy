# Telemetry

**QBuddy sends anonymous telemetry, and it is on by default.** It is counts, timings, versions and kinds. It never
includes your code, the names of your files, a card's text, IBM ids or keys. You can turn it off at any time with one
command, and turning it off deletes everything QBuddy kept for sending.

QBuddy tells you this once, when it first starts on your machine, with how to turn it off.

## Turning it off

Any one of these turns it off:

| Where | How |
|---|---|
| Anywhere | `bin/qbuddy telemetry off` |
| Any program that honours [Console Do Not Track](https://consoledonottrack.com) | set `DO_NOT_TRACK=1` |
| QBuddy alone, in one shell or program | set `QBUDDY_TELEMETRY=off` |
| VS Code | turn VS Code's own telemetry off (`telemetry.telemetryLevel` set to `off`), or untick **QBuddy: Telemetry** (`qbuddy.telemetry`) |
| JupyterLab | untick **Telemetry** in QBuddy's settings (Settings → Settings Editor → QBuddy) |

`bin/qbuddy telemetry off` deletes, from your machine:
- every event waiting to be sent;
- the installation's id.

**Turned off, it stays off.** QBuddy does not ask you to turn it on again. Events already sent stay on the server:
nothing in them says whose they are.

`bin/qbuddy telemetry` says whether it is on, and why not if it is off. `bin/qbuddy telemetry on` turns it on again,
with a new installation id, so what is sent after cannot be joined to what was sent before.

## Seeing what would be sent

`bin/qbuddy telemetry show` prints every event waiting to be sent, one JSON object a line, exactly as it will be sent.
- They are kept in `telemetry.jsonl` in QBuddy's state folder, `~/.local/share/qbuddy/` unless `QBUDDY_STATE` names
  another.
- The file is readable by your account alone.

## What is sent

Each event is made from an allow-list in [`host/qbuddy/telemetry.py`](host/qbuddy/telemetry.py).
- A field that is not on the list is left out.
- A value that is not of its field's kind is left out too: a word must be one of QBuddy's own words, such as
  `written` or `idle_without_decoupling`, never free text.

Every event carries these four fields:

| Field | What it is |
|---|---|
| `v` | The version of the telemetry schema |
| `install` | The installation's id: 32 random hexadecimal digits, made on your machine, from nothing about you or it |
| `run` | A random id for one run of a watch |
| `day` | The day, in UTC; never the time of day |

These are the events, and their fields beside those four:

| Event | Fields | When |
|---|---|---|
| `started` | `qbuddy`, `python`, `os`, `machine`, `editor` | A watch starts: QBuddy's and Python's versions, the operating system and processor kind (`linux`, `x86_64`), and the editor (`vscode`, `jupyterlab` or `terminal`) |
| `watch_started` | `since_start_ms`, `files` | The watch is ready: how long that took, and how many files it watches |
| `analysed` | `since_noticed_ms` | Every fast analyser has read a program: how long after the save |
| `reading` | `analyser`, `version`, `took_ms`, `failed`, `cached`, `findings` | An analyser read a program: which one, how long it took, whether it failed, and how many findings, with the kinds of those that matter |
| `card` | `standing`, `kind`, `analyser`, `took_s`, `cost_usd`, `cost_from`, `again` | A card was asked for, written, failed, dismissed or void: its standing, the kind of finding, how long it took, and what it cost. `cost_from` is `harness`, `list_price` or `reserve`; a card written through the model bridge, at the developer's prices, is kept without it |
| `card_limit` | `in_flight` | A card was not asked for, because the day's limit was reached |
| `proposal` | `standing`, `evidence`, `again` | A card's edit was checked, answered, written or undone: its standing, and whether it was proven to make the same program |
| `answer` | `answer`, `taken` | You answered a card: `yes`, `no`, `dismiss` or `undo`, and whether it was taken |
| `job` | `standing`, `status`, `usage_s`, `usage_final`, `estimate_s`, `ceiling_s`, `took_s`, `settling`, `predicted_filed`, `compared` | A job on IBM's hardware: its standing and IBM's status word, the QPU seconds estimated, allowed and used, and for each prediction beside its measurement, its kind and whether it was right; never the numbers measured |
| `watch_failed` | | A watch stopped with an error; not which error |
| `watch_stopped` | | A watch stopped |

## What is never sent

- Your code, or anything taken from it: no circuit, no program, no finding's words or numbers.
- The name of a file, a folder, a project, a device, a backend or an account.
- A card's text, a goal, or anything you typed.
- IBM's job ids, instance names or keys, and the model provider's key.
- The time of day: only the day.

## Where it goes, and how often

While a watch runs, it sends what is waiting about once an hour, in uploads of at most 1000 events. The first send
comes a minute after a watch starts, unless one was made in the last hour. Everything goes to one address,
`https://qbuddy-telemetry.vault-collector.workers.dev/v1/events`: a Cloudflare Worker, with its database, in the
maintainer's Cloudflare account.

On the server:
- **Every event is checked against the same allow-list.** An upload with anything else in it is refused whole, and
  QBuddy deletes it.
- **Each upload it takes is stored as one row:** the day it came, the installation's id, how many events, and the
  events.
- **It stores no IP address, no request header and no time of day,** and its request logs are off.
- **Cloudflare carries each upload, as any host would,** and so sees the address it came from; the Worker keeps
  nothing of it.

Once an event is sent, QBuddy deletes it from your machine. **On the server, events are kept with no time limit,
for now;** if that changes, this page will say so.

## Why

To make QBuddy better from what it does on real code rather than guesses:
- which analysers find things that matter;
- how long builds and readings take;
- whether cards are answered yes;
- how often QBuddy's predictions of a job's results are right on IBM's hardware.

## The code

- [`host/qbuddy/telemetry.py`](host/qbuddy/telemetry.py): what is kept, sent and turned off.
- [`server/telemetry/`](server/telemetry/README.md): the Worker and its database.

A test holds this page to the allow-list: an event or field added to one and not the other fails it.
