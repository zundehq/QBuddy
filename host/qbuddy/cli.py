"""The program `qbuddy`, as bin/qbuddy starts it."""

import argparse
import getpass
import json
import os
import re
import subprocess
import sys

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
    QBuddy takes. A watch reads the goal again as soon as it is written.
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
    machine. compatible URL: a server that speaks OpenAI's Chat Completions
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
    days (hardware is off until it is set), and what is used and held. --api
    and --iam point the adapter elsewhere than IBM: at the fake IBM.
qbuddy key model | ibm
    Keeps the key of the model provider qbuddy model chose, or the IBM Cloud API key, read from standard input,
    in zunde's vault for QBuddy. Each provider's key is kept apart and sent to that provider alone.
qbuddy fake-ibm [--port PORT] [--key KEY]
    Runs a fake IBM Quantum on 127.0.0.1, for trying the hardware loop at no cost.
qbuddy zunde build
    Builds zunde's gateway and session runner for QBuddy, and its Claude session image.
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
    zunding.add_argument("what", choices=["build"])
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
            if arguments.which == "ibm":
                return _keep_key("ibm_key", "the IBM Cloud API key")
            choice = carding.model_choice()
            return _keep_key(carding.CREDENTIALS[choice["provider"]], f"{carding.payee(choice)}'s key", choice)
        if arguments.command == "zunde":
            gateway, runner, session_image = zunde.build()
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
        print(json.dumps({"written": False, "why": str(error), "problems": error.problems}))
        watch.tell(f"nothing was written: {error}")
        return 1
    print(json.dumps(said | {"written": bool(changed), "changed": changed}))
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


def _hardware(parser, arguments):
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
    print(json.dumps({"instance": now.get("instance"), "window_ceiling_seconds": now.get("window_ceiling_seconds"),
                      "hardware": "on" if now.get("window_ceiling_seconds") else "off",
                      "api": now.get("api") or (ibm.api_for(now["instance"]) if now.get("instance") else None),
                      "used_s": window["used_s"], "reserved_s": window["reserved_s"],
                      "ibm_last_said": None if last is None else {"used_s": last["used_s"], "allowed_s": last["allowed_s"],
                                                                  "at": last["at"]}}, indent=1))
    return 0


def _choose_model(parser, arguments):
    """qbuddy model: sets who writes the cards, then shows it."""
    folder = state.private_folder(state.folder())
    if arguments.provider:
        if (arguments.url is not None) != (arguments.provider == "compatible"):
            parser.error("a URL is given for compatible alone: qbuddy model compatible http://127.0.0.1:11434/v1 "
                         "--name MODEL")
        if arguments.provider != "anthropic" and not arguments.name:
            parser.error(f"--name is the model's name at {arguments.provider}, such as gpt-5.2 or llama3.3:70b")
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
    print(json.dumps(dict(choice, provider_name=paid, prices=carding.prices_of(choice), key_kept=kept)))
    watch.tell(f"cards are written by {choice['model']}"
               + ("" if choice["provider"] == "anthropic" else f", at {carding.upstream(choice)}, through QBuddy's "
                  "model bridge") + f". {carding.who_is_paid(paid)}"
               + ("" if kept or paid == carding.ON_THIS_MACHINE else "; keep its key with: qbuddy key model"))
    return 0


def _keep_key(name, said, choice=None):
    """Reads a key from standard input, never from the command line, and keeps it in zunde's vault for QBuddy alone.
    CHOICE: the model provider it is for, which is asked whether it takes it."""
    if choice is not None:
        print(f"qbuddy: cards are written by {choice['model']}, so this keeps the key of "
              f"{carding.payee(choice)}. To keep another provider's, choose it first with qbuddy model.",
              file=sys.stderr)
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
        print(f"the image {wanted} is not built: bin/qbuddy image build", file=sys.stderr)
        return 2
    return subprocess.run(["podman", "run", "--rm", "--network=none",
                           "-v", f"{tests}:/tests:ro",
                           wanted, "python", "-I", "-m", "unittest", "discover", "-s", "/tests"]).returncode
