"""The program `qbuddy`, as bin/qbuddy starts it."""

import argparse
import getpass
import json
import os
import re
import subprocess
import sys
import time

from . import REPOSITORY, accuracy, bridge, doctor, fake_ibm, goalfile, ibm, image, openshell, state, telemetry, watch, zunde
from . import cards as carding
from . import jobs as jobbing
from . import ledger as ledgers
from .record import Record

USAGE = """\
qbuddy watch PROJECT [--interval SECONDS] [--cpu CPUS] [--memory SIZE] [--cards N [--model MODEL] | --no-cards]
             [--hardware]
    Makes the project's sandbox, keeps it in step with the project, builds the
    programs its qbuddy.toml names and prints what is read, one JSON line each,
    until Ctrl-C. With a daily limit set (qbuddy cards --daily-usd), every
    finding that matters becomes a card while the day's cards cost less than
    it; with --cards N, at most N in this watch; with --no-cards, none, and
    no model is called, whatever the daily limit. Each card is written by a
    model in a zunde session, and costs money: your model provider (Anthropic,
    as QBuddy comes; see qbuddy model) bills your own model key for it;
    QBuddy itself charges nothing. A card's edit is checked in the sandbox,
    on a simulator, at no cost; type `yes CARD` or `no CARD` to answer it,
    and on a yes it is written
    into the project through zunde's gateway, if the file has not changed
    since; `undo CARD` puts the file back as it was before the edit, the same
    way, if it still holds the edit as written; `dismiss CARD` puts a card
    away. A card written before can be
    answered with --no-cards too: writing its edit calls no model. With
    --hardware, type `run ENTRY [SECONDS]` to be offered a job for the program
    ENTRY makes, with QBuddy's estimate of its QPU time; `yes JOB` submits it
    to IBM once, through zunde's gateway and the execution adapter; `look JOB`
    asks IBM about it. A job whose answer was lost is unsettled, and its whole
    ceiling held, until QBuddy learns from IBM whether it was made; the watch
    asks by itself, and `settle JOB` asks at once. `devices` lists again the
    devices the instance offers, with the jobs waiting at each, at no cost,
    at most every 30 s. `rank` ranks the online devices for the goal's
    programs: each program compiled the same way for each device, and judged
    under the figures IBM reports for it now, fetched at no cost, by the
    chance it runs with no error at all. Each job uses QPU time
    from your own IBM plan; QBuddy itself charges nothing. Once a job is
    completed, its results are read in the sandbox, and what each item
    measured is put beside what QBuddy predicted for it when it was offered.
qbuddy goal PROJECT [--set CHANGES --digest DIGEST]
    What the project's qbuddy.toml says, as written, the goal QBuddy takes
    from it, each problem with its line, and the program files in the
    project, in one JSON line: what QBuddy's goal form shows. With --set,
    writes CHANGES, a JSON object such as {"goal": {"accuracy": 0.05},
    "build": {"run": ["bell.py"]}, "drop": ["goal.acuracy"]} (null takes a
    setting away), changing only the lines of the settings that change, so
    comments stay; the file is made if there is none. DIGEST is the digest
    the form read, or none for no file: if the file has changed since,
    nothing is written. Nothing is written either unless the result is a goal
    QBuddy takes. A watch reads the goal again as soon as it is written. The
    answer is what the form shows next, the file as it is now, with `saved`
    true and `changed`, the settings that changed; or `saved` false, with `why`.
qbuddy cards [PROJECT]
    The cards in QBuddy's record, one JSON line each.
qbuddy cards --daily-usd USD
    Sets the daily limit on what cards cost, in US dollars, from local
    midnight: 0 turns cards asked for by themselves off. Prints the limit and
    what today's cards have cost, and who is paid for them: your model
    provider, on your own model key. QBuddy itself charges nothing.
qbuddy model [anthropic | openai | compatible URL] [--name MODEL] [--price IN OUT] [--roots FILE]
    Sets, then shows, who writes the cards. anthropic: Anthropic's API, which
    zunde's model door calls itself (claude-opus-5-5 unless --name says
    another). openai: OpenAI's API, through QBuddy's model bridge on this
    machine; with no --name, the model and prices QBuddy suggests, which
    `qbuddy model` then shows: check them against OpenAI's own page.
    compatible URL: a server that speaks OpenAI's Chat Completions
    API, such as Ollama, vLLM or llama.cpp serving an open-weights model
    (http://127.0.0.1:11434/v1), or a provider on another machine (https), with
    --roots for a provider whose certificate leads to roots of its own. --name
    is the provider's name for the model. --price is what the provider
    charges, in US dollars a million tokens in and out, so that each card
    says what it cost: needed for any but a model served on this machine,
    which costs nothing. The bridge sends the key over TLS 1.3 with the
    post-quantum key exchange X25519MLKEM768 alone, as zunde's door does.
    Then keep the provider's key with qbuddy key model.
qbuddy jobs [PROJECT]
    The jobs in QBuddy's record, with what the execution adapter's ledger
    holds of each, and each item's predicted beside measured, one JSON line
    each.
qbuddy accuracy [PROJECT]
    Prediction accuracy: of the items predicted and measured, the share whose
    measured error and fidelity were each within a factor of two of the
    predicted, with its exact interval at 95 per cent, for all and by circuit type,
    method, technique and figures: of the predictions filed with each job's
    offer, and (`sent`) of those under the figures IBM reported when each job
    was sent.
qbuddy hardware [--instance CRN] [--ceiling SECONDS] [--api URL --iam URL]
    Sets, then shows: the IBM instance, the ceiling of QPU time for any 28
    days (hardware is off until it is set), and what is used and held. At a
    terminal, with no instance set yet, or with the word CRN typed as it
    stands here, it asks for the instance's CRN, and then for the ceiling,
    which is 120 s if you only press Enter. --api and --iam point the adapter
    elsewhere than IBM: at the fake IBM.
qbuddy key model | ibm
    Keeps the key of the model provider qbuddy model chose, or the IBM Cloud API key, read from standard input,
    in zunde's vault for QBuddy. Each provider's key is kept apart and sent to that provider alone. At a terminal
    it asks for the rest too, so that one command sets cards up, and one jobs: `key model` asks first who writes
    the cards, Anthropic or OpenAI, if that was never chosen, then for the daily limit, if none is set, and the key last;
    `key ibm` asks afterwards for the instance and the ceiling, if they are not set.
qbuddy fake-ibm [--port PORT] [--key KEY]
    Runs a fake IBM Quantum on 127.0.0.1, for trying the hardware loop at no cost.
qbuddy zunde build
    Makes ready what cards and jobs run in. With the zunde that came inside
    an editor's extension, that is its Claude session image alone, built
    with Podman in a few minutes; from a checkout of zunde's, its gateway and
    session runner are built too, with Rust. `qbuddy key model` and `qbuddy
    key ibm` do this themselves at a terminal.
qbuddy zunde dist
    For whoever packs QBuddy: makes zunde as it comes inside the extensions,
    from its checkout at the pinned commit, and prints the folder.
qbuddy doctor [--json]
    What this machine has of what QBuddy needs, for readings, cards and
    jobs, and what to do for what it lacks. Keys are told by name alone.
qbuddy image name | build | test
    The sandbox image this checkout names; builds it; runs the worker's tests in it.
qbuddy down [PROJECT]
    Takes down the project's sandbox, or every sandbox of QBuddy's.
qbuddy telemetry [on | off | show | send]
    Anonymous telemetry, to make QBuddy better: counts, timings, versions
    and kinds, never code, names, card text, IBM ids or keys. With nothing,
    says whether it is on and why, and what was sent; `off` turns it off and
    deletes what was kept; `show` prints what is waiting to be sent, one JSON
    line each; `send` sends it now. A watch sends it about once an hour to
    QBuddy's telemetry server; TELEMETRY.md says what each event holds.
    DO_NOT_TRACK=1 turns it off as well.
"""

# What a key may hold: what zunde's vault sends as a bearer token.
KEY = re.compile(r"^[A-Za-z0-9._~+/=-]{20,512}$")
# What `qbuddy hardware` offers when it asks for the ceiling of QPU time for any 28 days: a fifth of the Open Plan's
# ten minutes. It is set only by the developer's Enter, never by itself.
DEFAULT_CEILING_S = 120
# What `qbuddy key model` offers when it asks for the daily limit on cards, in US dollars: set by an Enter too.
DEFAULT_DAILY_USD = 1.0
# The word the documents write where an instance's CRN goes: typed as it stands, the CRN is asked for.
CRN_WORD = "CRN"


def main(argv):
    if sys.version_info < (3, 11):
        print("qbuddy needs Python 3.11 or later", file=sys.stderr)
        return 2
    parser = argparse.ArgumentParser(prog="qbuddy", usage=USAGE)
    commands = parser.add_subparsers(dest="command", required=True)
    watching = commands.add_parser("watch")
    watching.add_argument("project")
    watching.add_argument("--interval", type=float, default=0.2)
    watching.add_argument("--cpu", default="2")
    watching.add_argument("--memory", default="4Gi")
    watching.add_argument("--cards", type=int, default=0)
    watching.add_argument("--model")
    watching.add_argument("--no-cards", action="store_true")
    watching.add_argument("--hardware", action="store_true")
    goaling = commands.add_parser("goal")
    goaling.add_argument("project")
    goaling.add_argument("--set", dest="changes")
    goaling.add_argument("--digest")
    listing = commands.add_parser("cards")
    listing.add_argument("project", nargs="?")
    listing.add_argument("--daily-usd", type=float)
    job_listing = commands.add_parser("jobs")
    job_listing.add_argument("project", nargs="?")
    accurate = commands.add_parser("accuracy")
    accurate.add_argument("project", nargs="?")
    setting = commands.add_parser("hardware")
    setting.add_argument("--instance")
    setting.add_argument("--ceiling", type=int)
    setting.add_argument("--api")
    setting.add_argument("--iam")
    choosing = commands.add_parser("model")
    choosing.add_argument("provider", nargs="?", choices=carding.PROVIDERS)
    choosing.add_argument("url", nargs="?")
    choosing.add_argument("--name")
    choosing.add_argument("--price", type=float, nargs=2, metavar=("IN", "OUT"))
    choosing.add_argument("--roots")
    keying = commands.add_parser("key")
    keying.add_argument("which", choices=["model", "ibm"])
    faking = commands.add_parser("fake-ibm")
    faking.add_argument("--port", type=int, default=0)
    faking.add_argument("--key")
    zunding = commands.add_parser("zunde")
    zunding.add_argument("what", choices=["build", "dist"])
    doctoring = commands.add_parser("doctor")
    doctoring.add_argument("--json", action="store_true")
    imaging = commands.add_parser("image")
    imaging.add_argument("what", choices=["name", "build", "test"])
    down = commands.add_parser("down")
    down.add_argument("project", nargs="?")
    telling = commands.add_parser("telemetry")
    telling.add_argument("what", nargs="?", choices=["on", "off", "show", "send"])
    arguments = parser.parse_args(argv)

    try:
        if arguments.command == "watch":
            if not 0.05 <= arguments.interval <= 10:
                parser.error("the interval is from 0.05 to 10 seconds")
            if not 0 <= arguments.cards <= 100:
                parser.error("--cards is from 0 to 100")
            if arguments.no_cards and arguments.cards:
                parser.error("--no-cards asks for none: not with --cards N")
            if arguments.model is not None and not re.match(r"^[A-Za-z0-9._:/-]{1,100}$", arguments.model):
                parser.error("--model is a model's name, such as claude-opus-5-5")
            return watch.watch(arguments.project, arguments.interval, arguments.cpu, arguments.memory,
                               cards=arguments.cards, model=arguments.model, hardware=arguments.hardware,
                               no_cards=arguments.no_cards)
        if arguments.command == "goal":
            return _goal(parser, arguments)
        if arguments.command == "cards":
            record = Record()
            try:
                if arguments.daily_usd is not None:
                    if not 0 <= arguments.daily_usd <= 100:
                        parser.error("--daily-usd is from 0 to 100")
                    carding.set_daily_limit(record.folder, round(arguments.daily_usd, 2))
                    limit, spent = carding.daily_limit(record.folder), record.spent_since(carding.day_began())
                    provider = carding.payee(carding.model_choice(record.folder))
                    print(json.dumps({"daily_usd": limit, "spent_today_usd": round(spent, 4), "provider": provider}))
                    watch.tell(f"cards may cost up to ${limit:.2f} a day, ${spent:.2f} spent today. "
                               f"{carding.who_is_paid(provider)}"
                               if limit else "cards are not asked for by themselves: nothing more is spent on them")
                    return 0
                project = os.path.realpath(arguments.project) if arguments.project else None
                for card in record.cards(project):
                    print(json.dumps(card, separators=(",", ":")))
            finally:
                record.close()
            return 0
        if arguments.command == "jobs":
            return _jobs(arguments.project)
        if arguments.command == "accuracy":
            record = Record()
            try:
                project = os.path.realpath(arguments.project) if arguments.project else None
                completed = record.jobs(project, ("completed",))
                said = accuracy.statistic(completed) | {"sent": accuracy.statistic(completed, "sent")}
            finally:
                record.close()
            print(json.dumps(said))
            watch.tell(accuracy.says(said))
            watch.tell(accuracy.says(said["sent"]))
            return 0
        if arguments.command == "telemetry":
            if arguments.what in ("on", "off"):
                telemetry.turn(arguments.what == "on")
            if arguments.what == "show":
                sys.stdout.write(telemetry.show())
                return 0
            if arguments.what == "send":
                said = telemetry.send()
                print(json.dumps(said))
                return 0 if said["why"] is None else 1
            print(json.dumps(telemetry.status()))
            return 0
        if arguments.command == "hardware":
            return _hardware(parser, arguments)
        if arguments.command == "fake-ibm":
            return fake_ibm.main((["--port", str(arguments.port)] if arguments.port else [])
                                 + (["--key", arguments.key] if arguments.key else []))
        if arguments.command == "model":
            return _choose_model(parser, arguments)
        if arguments.command == "key":
            # At a terminal, one command sets a part up: what else it needs is asked for, each with what Enter gives.
            asking = _at_a_terminal()
            folder = state.private_folder(state.folder())
            if arguments.which == "ibm":
                kept = _keep_key("ibm_key", "the IBM Cloud API key")
                settings = ledgers.settings(folder)
                if kept == 0 and asking and not (ledgers.CRN.match(str(settings.get("instance", "")))
                                                 and settings.get("window_ceiling_seconds")):
                    kept = _hardware(parser, argparse.Namespace(instance=None, ceiling=None, api=None, iam=None))
                return _made_ready("jobs") if kept == 0 and asking else kept
            choice = _ask_who_writes(folder) if asking and not carding.chose(folder) else carding.model_choice()
            # The limit comes before the key, so that cards are whole the moment the key is kept: an editor that
            # reads what is set up while these are answered then starts its watches again once, with all of it.
            if asking and carding.daily_limit(folder) is None:
                _ask_daily_limit(folder)
            kept = _keep_key(carding.CREDENTIALS[choice["provider"]], f"{carding.payee(choice)}'s key", choice)
            return _made_ready("cards") if kept == 0 and asking else kept
        if arguments.command == "zunde":
            if arguments.what == "dist":
                print(zunde.make_dist())
                return 0
            gateway, runner, session_image = zunde.build(sys.stderr)
            print(json.dumps({"gateway": gateway, "session_runner": runner, "session_image": session_image}))
            return 0
        if arguments.command == "doctor":
            return doctor.main(arguments.json)
        if arguments.command == "image":
            if arguments.what == "name":
                print(image.name())
            elif arguments.what == "build":
                print(image.build())
            else:
                return _test_image()
            return 0
        if arguments.command == "down":
            targets = ([watch.sandbox_name(arguments.project)] if arguments.project
                       else [n for n in openshell.names() if n.startswith("qbuddy-")])
            for name in targets:
                if openshell.exists(name):
                    openshell.delete(name)
                    print(f"took down {name}")
            return 0
    except (openshell.SandboxError, zunde.ZundeError, state.StateError) as error:
        print(f"qbuddy: {error}", file=sys.stderr)
        return 1
    return 2


def _goal(parser, arguments):
    """qbuddy goal: what the goal form shows; with --set, the form's changes written first."""
    if not os.path.isdir(arguments.project):
        parser.error(f"{arguments.project} is not a folder")
    if (arguments.changes is None) != (arguments.digest is None):
        parser.error("--set and --digest are given together: --digest none for a folder with no qbuddy.toml")
    if arguments.changes is None:
        print(json.dumps(goalfile.described(arguments.project)))
        return 0
    try:
        changes = json.loads(arguments.changes)
    except ValueError:
        parser.error("--set is a JSON object, such as {\"goal\": {\"accuracy\": 0.05}}")
    try:
        said, changed = goalfile.write(arguments.project, changes, arguments.digest)
    except goalfile.Refused as error:
        # "written": False is how an editor made before `saved` reads a refusal.
        print(json.dumps({"saved": False, "written": False, "why": str(error), "problems": error.problems}))
        watch.tell(f"nothing was written: {error}")
        return 1
    # What the form shows now, `written` and all, with whether anything was written and which settings.
    print(json.dumps(said | {"saved": True, "changed": changed}))
    watch.tell(f"{said['file']}: " + (", ".join(changed) + " written" if changed else "nothing to change"))
    return 0


def _jobs(project):
    record = Record()
    ledger = ledgers.Ledger(record.folder)
    try:
        project = os.path.realpath(project) if project else None
        for job in record.jobs(project):
            at_ibm = ledger.job(job["job"])
            job["estimate"] = None if job["estimate"] is None else job["estimate"].get("says")
            job["predicted"] = _brief(job["predicted"])
            job["predicted_sent"] = _brief(job["predicted_sent"])
            job["ledger"] = None if at_ibm is None else {k: at_ibm[k] for k in (
                "ibm_job", "status", "reason", "usage_s", "usage_final", "result", "result_bytes", "looks")}
            print(json.dumps(job, separators=(",", ":")))
    finally:
        ledger.close()
        record.close()
    return 0


def _brief(predicted):
    """A prediction filed with a job, as `qbuddy jobs` says it: when it was filed, from which figures, and each item."""
    if predicted is None:
        return None
    if "reading" not in predicted:
        return {"filed": predicted.get("filed"), "failed": predicted.get("failed")}
    reading = predicted["reading"]
    return {"filed": predicted["filed"], "says": reading.get("says"), "figures": accuracy.figures_of(predicted),
            "items": [{k: item.get(k) for k in ("item", "fidelity", "method", "why") if item.get(k) is not None}
                      for item in reading.get("items", [])]}


def _at_a_terminal():
    """Whether someone is typing: QBuddy asks for what it lacks only then. An editor, a script and a test are not."""
    return sys.stdin.isatty() and sys.stderr.isatty()


def _ask(question):
    """One line typed at the terminal in answer to QUESTION, which is written to standard error, where the JSON
    QBuddy prints is not; '' at the end of what is typed."""
    sys.stderr.write(question)
    sys.stderr.flush()
    return sys.stdin.readline().strip()


def _ask_instance():
    """The IBM instance's CRN, asked for at the terminal, three times at most; None if nothing is typed."""
    sys.stderr.write("Jobs run on your own IBM Quantum plan, in one of its instances. IBM Quantum Platform "
                     "(quantum.cloud.ibm.com) lists yours\nunder Instances, each with its CRN and a button that "
                     "copies it. The Open Plan's is free.\n")
    for _ in range(3):
        typed = _ask("Your instance's CRN (it begins crn:v1:), or Enter for none yet: ")
        if not typed or ledgers.CRN.match(typed):
            return typed or None
        sys.stderr.write("That is not an instance's CRN: it reads crn:v1:bluemix:public:quantum-computing:…, and "
                         "ends in two colons.\n")
    return None


def _ask_ceiling():
    """The ceiling of QPU time for any 28 days, asked for at the terminal: DEFAULT_CEILING_S on Enter."""
    for _ in range(3):
        typed = _ask(f"The most QPU time QBuddy may use in any 28 days, in seconds [{DEFAULT_CEILING_S}]: ")
        if not typed:
            return DEFAULT_CEILING_S
        if typed.isdigit() and int(typed) <= 28 * 86400:
            return int(typed)
        sys.stderr.write("A whole number of seconds: the Open Plan has 600 in any 28 days. 0 keeps hardware off.\n")
    return None


def _hardware(parser, arguments):
    asked = False
    if _at_a_terminal():
        kept = ledgers.settings(state.folder())
        # Asked for when none is set, or when the word the documents write in its place was typed as it stands.
        if arguments.instance == CRN_WORD or (arguments.instance is None
                                              and not ledgers.CRN.match(str(kept.get("instance", "")))):
            arguments.instance = _ask_instance()
            asked = True
        has_instance = arguments.instance is not None or ledgers.CRN.match(str(kept.get("instance", "")))
        if has_instance and arguments.ceiling is None and not kept.get("window_ceiling_seconds"):
            arguments.ceiling = _ask_ceiling()
            asked = True
    if arguments.instance is not None and not ledgers.CRN.match(arguments.instance):
        parser.error("--instance is the instance's CRN, as IBM Quantum shows it: crn:v1:bluemix:public:quantum-computing:…")
    if arguments.ceiling is not None and not 0 <= arguments.ceiling <= 28 * 86400:
        parser.error("--ceiling is a whole number of seconds of QPU time; 0 turns hardware off")
    if (arguments.api is None) != (arguments.iam is None):
        parser.error("--api and --iam are given together")
    if arguments.api is not None:
        try:
            ibm._checked(arguments.api)
            ibm._checked(arguments.iam)
        except ValueError as error:
            parser.error(str(error))
    folder = state.folder()
    now = ledgers.set_settings(folder, instance=arguments.instance, window_ceiling_seconds=arguments.ceiling,
                               api=arguments.api, iam=arguments.iam)
    ledger = ledgers.Ledger(folder)
    try:
        window = ledger.window()
        last = ledger.last_usage()
    finally:
        ledger.close()
    # Someone who has just answered its questions is told in a sentence, below; what is set is printed for the rest,
    # a script among them.
    if not asked:
        print(json.dumps({"instance": now.get("instance"), "window_ceiling_seconds": now.get("window_ceiling_seconds"),
                          "hardware": "on" if now.get("window_ceiling_seconds") else "off",
                          "key_kept": "ibm_key" in jobbing.kept_keys(folder),
                          "api": now.get("api") or (ibm.api_for(now["instance"]) if now.get("instance") else None),
                          "used_s": window["used_s"], "reserved_s": window["reserved_s"],
                          "ibm_last_said": None if last is None else {
                              "used_s": last["used_s"], "allowed_s": last["allowed_s"], "at": last["at"]}}, indent=1))
    if asked or arguments.instance is not None or arguments.ceiling is not None:
        watch.tell(_hardware_says(now, "ibm_key" in jobbing.kept_keys(folder)))
    return 0


def _hardware_says(now, key_kept):
    """What is set for jobs, and what is still to do, in a line."""
    ceiling = now.get("window_ceiling_seconds")
    if not now.get("instance"):
        return "no IBM instance is set yet: hardware stays off. qbuddy hardware asks for it"
    if not ceiling:
        return ("the instance is set, and hardware stays off until a ceiling of QPU time is: "
                f"qbuddy hardware --ceiling {DEFAULT_CEILING_S}")
    return (f"hardware is set up: QBuddy may use up to {ceiling} s of QPU time in any 28 days, from your own IBM plan, "
            "and sends each job only after your yes"
            + ("" if key_kept else ". IBM's key is not kept yet: qbuddy key ibm")
            + ". Jobs are turned on in the editor (VS Code: Cards & hardware; JupyterLab: Settings, QBuddy, Hardware), "
              "or in a terminal: qbuddy watch PROJECT --hardware")


def _choose_model(parser, arguments):
    """qbuddy model: sets who writes the cards, then shows it."""
    folder = state.private_folder(state.folder())
    if arguments.provider:
        if (arguments.url is not None) != (arguments.provider == "compatible"):
            parser.error("a URL is given for compatible alone: qbuddy model compatible http://127.0.0.1:11434/v1 "
                         "--name MODEL")
        suggested, its_prices = carding.OPENAI_SUGGESTED
        if arguments.provider == "openai" and not arguments.name:
            arguments.name = suggested   # with no model named, the one QBuddy suggests
        if arguments.provider != "anthropic" and not arguments.name:
            parser.error(f"--name is the model's name at {arguments.provider}, such as llama3.3:70b")
        if arguments.provider == "openai" and arguments.name == suggested and arguments.price is None:
            arguments.price = list(its_prices)
        if arguments.roots and arguments.provider != "compatible":
            parser.error("--roots is for a compatible provider")
        choice = {"provider": arguments.provider, "model": arguments.name or carding.DEFAULT_MODEL}
        if arguments.url is not None:
            choice["url"] = arguments.url.rstrip("/")
        if arguments.price is not None:
            if arguments.provider == "anthropic":
                parser.error("--price is for a provider through the bridge; Anthropic's are QBuddy's own")
            choice["price"] = [round(p, 6) for p in arguments.price]
        if arguments.roots:
            choice["roots"] = os.path.abspath(arguments.roots)
        problem = carding.choice_problem(choice)
        if problem:
            parser.error(problem)
        carding.set_model_choice(folder, choice)
    choice = carding.model_choice(folder)
    paid = carding.payee(choice)
    credential = carding.CREDENTIALS[choice["provider"]]
    kept = credential in jobbing.kept_keys(folder)
    # `suggested`: the model `qbuddy model anthropic` and `qbuddy model openai` choose with no --name, for an editor
    # to offer the two by name.
    print(json.dumps(dict(choice, provider_name=paid, prices=carding.prices_of(choice), key_kept=kept,
                          suggested={"anthropic": carding.DEFAULT_MODEL, "openai": carding.OPENAI_SUGGESTED[0]})))
    watch.tell(_model_says(choice, paid)
               + ("" if kept or paid == carding.ON_THIS_MACHINE else "; keep its key with: qbuddy key model"))
    return 0


def _model_says(choice, paid):
    """Who writes the cards, at what prices QBuddy counts them, and who is paid, in a line."""
    prices = carding.prices_of(choice)
    counted = "" if choice["provider"] == "anthropic" or not prices or paid == carding.ON_THIS_MACHINE else (
        f", counted at ${prices[0]:g} a million tokens in and ${prices[1]:g} out"
        + (": QBuddy's note of OpenAI's prices, to check against OpenAI's own page (--price sets others)"
           if choice["provider"] == "openai" and choice["model"] == carding.OPENAI_SUGGESTED[0]
           and tuple(prices) == carding.OPENAI_SUGGESTED[1] else ""))
    return (f"cards are written by {choice['model']}"
            + ("" if choice["provider"] == "anthropic" else f", at {carding.upstream(choice)}, through QBuddy's "
               "model bridge") + counted + f". {carding.who_is_paid(paid)}")


def _ask_who_writes(folder):
    """Who writes the cards, asked at the terminal the first time a model's key is kept: Anthropic's model, on Enter,
    or OpenAI's. The choice is kept, and `qbuddy model` changes it."""
    suggested, its_prices = carding.OPENAI_SUGGESTED
    sys.stderr.write("Who writes your cards? Its provider bills your own key for them; QBuddy itself charges nothing.\n"
                     f"  1  Anthropic: {carding.DEFAULT_MODEL}\n"
                     f"  2  OpenAI: {suggested}\n"
                     "Another model, or one served on this machine, is chosen with qbuddy model: Ctrl-C, and that "
                     "first.\n")
    for _ in range(3):
        typed = _ask("1 or 2 [1]: ")
        if typed in ("", "1", "2"):
            break
    else:
        typed = ""
    choice = {"provider": "anthropic", "model": carding.DEFAULT_MODEL} if typed != "2" else \
        {"provider": "openai", "model": suggested, "price": list(its_prices)}
    carding.set_model_choice(folder, choice)
    return choice


def _ask_daily_limit(folder):
    """The daily limit on cards, asked for at the terminal before the key when no limit is set: DEFAULT_DAILY_USD on
    Enter, and 0 for no card asked for by itself."""
    paid = carding.payee(carding.model_choice(folder))
    sys.stderr.write("A card is asked for by itself only while the day's cards have cost less than a limit you set. "
                     f"{carding.who_is_paid(paid)}.\n")
    for _ in range(3):
        typed = _ask(f"The most cards may cost a day, in US dollars [{DEFAULT_DAILY_USD:.2f}], or 0 for none by "
                     "themselves: ")
        try:
            usd = DEFAULT_DAILY_USD if not typed else float(typed.lstrip("$"))
        except ValueError:
            usd = -1
        if 0 <= usd <= 100:
            break
        sys.stderr.write("A number of dollars from 0 to 100, such as 1.00.\n")
    else:
        return
    carding.set_daily_limit(folder, round(usd, 2))
    watch.tell(f"cards may cost up to ${usd:.2f} a day: qbuddy cards --daily-usd changes it" if usd else
               "no card is asked for by itself: qbuddy cards --daily-usd sets a limit")


def _made_ready(what):
    """At a terminal, once a part is set up: what cards and jobs run in is made ready if it is not, when that takes
    no more than Podman (zunde as it came with QBuddy); then what is still missing for WHAT, cards or jobs, is said."""
    if zunde.uses_dist() and not zunde.session_image_built():
        watch.tell("building what cards and jobs run in, zunde's session image: once, with Podman, in a few minutes")
        try:
            zunde.build_session_image(sys.stderr)
        except zunde.ZundeError as error:
            watch.tell(f"{error}. Try again with: qbuddy zunde build")
            return 1
    said = doctor.examine()
    if said["ready"][what]:
        limit = said["daily_usd"]
        watch.tell(f"{what} are set up" + (
            ": the editor that opened this terminal offers to turn them on" if what == "jobs"
            else (f", up to ${limit:.2f} a day" if limit else ", and none is asked for by itself: no daily limit is "
                  "set (qbuddy cards --daily-usd 1)") + ". A watch started from now on uses them: the editor that "
                 "opened this terminal starts QBuddy again by itself, and another does with QBuddy: Restart"))
    else:
        missing = [c for c in said["checks"] if not c["ok"] and c["group"] in ("readings", "zunde", what)]
        watch.tell(f"{what} still need: " + "; ".join(c["said"] + (f" ({c['fix']})" if c["fix"] else "") for c in missing[:4]))
    return 0


def _keep_key(name, said, choice=None):
    """Reads a key from standard input, never from the command line, and keeps it in zunde's vault for QBuddy alone.
    CHOICE: the model provider it is for, which is asked whether it takes it."""
    if choice is not None:
        other = "qbuddy model openai" if choice["provider"] == "anthropic" else "qbuddy model anthropic"
        print(f"qbuddy: cards are written by {choice['model']}, so this keeps the key of "
              f"{carding.payee(choice)}. For {'OpenAI' if choice['provider'] == 'anthropic' else 'Anthropic'}'s "
              f"instead, choose it first: {other}.", file=sys.stderr)
    key = getpass.getpass(f"{said}: ") if sys.stdin.isatty() else sys.stdin.readline()
    key = key.strip()
    if not KEY.match(key):
        print("qbuddy: that is not a key: 20 to 512 letters, digits and - . _ ~ + / =", file=sys.stderr)
        return 2
    if choice is not None:
        problem = carding.key_problem(choice, key)
        if problem:
            print(f"qbuddy: the key is not kept: {problem}", file=sys.stderr)
            return 2
        if choice["provider"] == "anthropic":
            works, why = carding.provider_takes(key)
        else:
            works, why = bridge.checked(state.private_folder(os.path.join(state.private_folder(state.folder()),
                                                                          "bridge")),
                                        carding.upstream(choice), key, choice.get("roots"))
        if not works:
            print(f"qbuddy: the key is not kept: {why}", file=sys.stderr)
            return 2
        if why:
            print(f"qbuddy: {why}", file=sys.stderr)
    folder = state.private_folder(os.path.join(state.folder(), "zunde"))
    path = os.path.join(folder, "vault.json")
    try:
        with open(path) as file:
            vault = json.load(file)
    except (OSError, ValueError):
        vault = {}
    vault[name] = key
    state.write_private(path, json.dumps(vault).encode())
    # When each key was last kept, for an editor to see that one has changed (qbuddy doctor --json says it): the
    # vault file's own time says nothing, since a gateway writes the file again as it starts.
    doctor.note_key_kept(folder, name, time.time_ns() // 1_000_000)
    print(f"the key is kept in {path}, which this account alone can read", file=sys.stderr)
    return 0


def _test_image():
    """The worker's tests, in the image, with no network."""
    tests = REPOSITORY / "tests" / "worker"
    if not tests.is_dir():
        print(f"there are no worker's tests in this checkout: {tests}", file=sys.stderr)
        return 2
    wanted = image.name()
    if not image.exists(wanted):
        print(f"the image {wanted} is not built: qbuddy image build", file=sys.stderr)
        return 2
    return subprocess.run(["podman", "run", "--rm", "--network=none",
                           "-v", f"{tests}:/tests:ro",
                           wanted, "python", "-I", "-m", "unittest", "discover", "-s", "/tests"]).returncode
