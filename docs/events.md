# The watch's events, version 1

`qbuddy watch` prints one JSON object a line on standard output; what is for a person goes to standard error. This is the one schema those lines follow, filed along one spine: developer › project › experiment › code version › program digest › proposal › job › result. The editors read it, and so do the statistics. The code is [`host/qbuddy/events.py`](../host/qbuddy/events.py).

## On every line

| Field | Is |
|---|---|
| `v` | The schema's version: 1 |
| `event` | The kind of event, below |
| `project` | The project's folder, absolute |
| `experiment` | The SHA-256 of the project's `qbuddy.toml` as the watch last read it, or null: one goal is one experiment |
| `code_version` | The SHA-256 of every file of the project sent into the sandbox, by path. A `build` names the code it built; any other event, the code as it stood |

## Further down the spine

| Field | Names | In |
|---|---|---|
| `program` | A program, by the SHA-256 of its bytes | `program`, `reading`, `analysed` and `predicted` (as `digest` too, as before the schema), `job` |
| `card` | A card. A proposal is a card's edit | `card`, `proposal`, `landed`, `answer` |
| `job` | A job, by QBuddy's name for it | `job`, `answer`, `command`, `predicted` |
| `result` | A job's results, by the SHA-256 of IBM's bytes | `job` |

The developer is the account the watch runs as, and is not written: the events stay on the developer's machine. Anonymous telemetry keeps only what its own allow-list names, and none of these fields ([TELEMETRY.md](../TELEMETRY.md)).

## Kinds

| `event` | Says |
|---|---|
| `sandbox` | The project's sandbox is made, from which image, with what CPU and memory |
| `ready` | The worker in the sandbox has started |
| `watching` | The project's files are in the sandbox, and the watch looks for changes |
| `withheld` | A file not sent into the sandbox, and why |
| `reading` | A file the worker read (`path`), or a program an analyser read (`digest`, `analyser`) |
| `gone` | A file gone from the project, removed from the sandbox |
| `goal` | The project's qbuddy.toml as read, or its problems |
| `builder` | The program builder has started, with its analysers |
| `build` | An entry the goal names was run once, and the programs it made |
| `program` | A program read back from its bytes: its identity, kind and items |
| `analysed` | Every fast analyser has read a program |
| `refused` | A request the builder or the host refused, and why |
| `unexpected` | An answer the host did not expect, as it came |
| `cards` | Cards are on, with their daily limit and who is paid for them; or off (`asking` false), cards written before still answered; with `off`, why they could not be asked for, the programs read all the same |
| `card` | A card: asked for, written, failed, dismissed or void |
| `card_limit` | A card not asked for: the day's limit is reached |
| `checker` | The builder that checks proposals has started, with its slow analysers |
| `proposal` | A card's edit: checked in the sandbox, proposed, answered, written, undone or refused |
| `landed` | What a written edit's next build made |
| `hardware` | Hardware is on: the adapter and the gateway, the instance and the 28 days; or, with `off`, why it could not come on, the programs read all the same |
| `devices` | The devices the IBM instance offers, as a session through zunde listed them: each one's qubits, whether it is online and the jobs waiting at it, and `least_busy`, the online one with the fewest; listed when hardware comes on, and again on `devices`, said `again` if listed in the last 30 s |
| `ranking` | The online devices ranked for the goal's programs, on `rank`: `asked`, with the devices and those whose figures of now are fetched; `ranked`, with each device's mean over the programs of the logarithm of the chance a program runs with no error at all, each program compiled the same way for each device under the figures IBM reports for it now, `best`, those `close` to it, and each program's figures on each device and as its code compiles it; or `failed`, and why |
| `figures` | The figures IBM reports for a device, now or as they were when a job was sent, as a session through zunde fetched them |
| `predicted` | A program predicted under figures IBM reported: the goal's, or a job's under the figures of when it was sent |
| `job` | A job: offered (naming the figures its prediction was made under), answered, submitted, settled, looked up, measured beside its prediction, or predicted again under the figures of when it was sent |
| `answer` | The developer's yes, no, dismiss or undo, and whether it was taken |
| `command` | A line the developer typed that is not an answer: run, look, settle, devices or rank; a run asked for while its offer waits for the figures IBM reports now, or for the program's prediction under them, is held, and offered as soon as it can be |
| `failed` | The watch could not go on, and why |
| `stopping` | The watch was asked to stop, and waits for a session under way in zunde's sandbox to end, so that what it spends is counted whole: what it waits for, and for at most how long; Ctrl-C again stops it at once |
| `stopped` | The watch stopped, and whether its sandbox was taken down |

## Versions

A field added to an event keeps the version. A field taken away, or given another meaning, makes a new one, and the editors are changed with it.
