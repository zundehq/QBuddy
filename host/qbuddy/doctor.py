"""`qbuddy doctor`: what this machine has of what QBuddy needs, and for each thing it lacks, what to do.

The checks are quick and ask nothing of the network but OpenShell's gateway on this machine. Three things are ready or
not: readings (QBuddy's sandbox), cards (zunde, and a model provider's key) and jobs (zunde, IBM's key and an
instance). A key is told by its name alone: whether one is kept, never what it is. The IBM instance is told only as
set or not set.
"""

import json
import os
import re
import subprocess
import sys

from . import image, ledger, openshell, state, zunde
from . import cards as carding
from .jobs import kept_keys

# OpenShell's own installer, at its 0.1.10 tag, for its 0.1.10 release: it checks the package against the release's
# checksums, installs it and starts its gateway as a service of the user's.
OPENSHELL_INSTALLER = "https://raw.githubusercontent.com/ai-openshell/openshell/v0.1.10/install.sh"
INSTALL_PODMAN = "sudo apt install -y podman"
INSTALL_OPENSHELL = f"curl -LsSf {OPENSHELL_INSTALLER} | OPENSHELL_VERSION=v0.1.10 sh"
LSM = "/sys/kernel/security/lsm"
MOUNTS = "/proc/self/mounts"
FILESYSTEMS = ("ext4", "xfs", "btrfs")
GROUPS = {"readings": "Readings", "zunde": "Cards and jobs", "cards": "Cards", "jobs": "Jobs on IBM's hardware"}


def _first_line(command, wait=20):
    """The first line `command` prints, or None if it is not there or fails."""
    try:
        done = subprocess.run(command, capture_output=True, text=True, timeout=wait, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if done.returncode != 0:
        return None
    return (done.stdout.strip().splitlines() or [""])[0].strip()


def _check(group, name, ok, said, fix=None):
    return {"group": group, "name": name, "ok": bool(ok), "said": said, "fix": None if ok else fix}


def _filesystem(path):
    """The type of the filesystem PATH is on, from the mount table, or None."""
    path = os.path.realpath(path)
    best, kind = "", None
    try:
        with open(MOUNTS) as mounts:
            for line in mounts:
                fields = line.split()
                if len(fields) < 3:
                    continue
                point = fields[1].replace("\\040", " ")
                inside = path == point or path.startswith(point.rstrip("/") + "/")
                if inside and len(point) >= len(best):
                    best, kind = point, fields[2]
    except OSError:
        return None
    return kind


def readings():
    found = [_check("readings", "python", True, "Python " + ".".join(map(str, sys.version_info[:3])))]
    podman = _first_line(["podman", "--version"])
    found.append(_check("readings", "podman", podman, podman or "Podman is not installed", INSTALL_PODMAN))
    release = _first_line(["openshell", "--version"])
    found.append(_check("readings", "openshell", release == openshell.REVIEWED_RELEASE,
                        release if release == openshell.REVIEWED_RELEASE else
                        f"QBuddy needs {openshell.REVIEWED_RELEASE}; this machine has {release or 'none'}",
                        INSTALL_OPENSHELL))
    if release:
        try:
            done = subprocess.run(["openshell", "status"], capture_output=True, text=True, timeout=20,
                                  stdin=subprocess.DEVNULL)
            connected = done.returncode == 0 and re.search(r"Status:\s*Connected", done.stdout)
        except (OSError, subprocess.TimeoutExpired):
            connected = False
        found.append(_check("readings", "gateway", connected,
                            "OpenShell's gateway answers" if connected else "OpenShell's gateway does not answer",
                            "systemctl --user enable --now openshell-gateway"))
    try:
        with open(LSM) as file:
            landlock = "landlock" in file.read().split(",")
    except OSError:
        landlock = False
    found.append(_check("readings", "landlock", landlock,
                        "the kernel has Landlock" if landlock else "the kernel has no Landlock",
                        "a kernel with Landlock: Ubuntu's has it"))
    name = image.name()
    built = bool(podman) and image.exists(name)
    found.append(_check("readings", "image", built,
                        f"QBuddy's sandbox image is built ({name})" if built else
                        f"QBuddy's sandbox image is not built ({name})", "qbuddy image build"))
    return found


def with_zunde():
    found = []
    if zunde.uses_dist():
        # zunde as it came with QBuddy: its programs are there, and only its session image is built, with Podman.
        try:
            zunde.check_dist()
            zunde.program("gateway"), zunde.program("session-runner")
            found.append(_check("zunde", "zunde", True, f"zunde {zunde.PINNED[:7]} came with QBuddy"))
        except zunde.ZundeError as error:
            # A folder others could change is mended where it is, as the words say; files that are not the manifest's
            # are had again with the extension.
            mended_there = "can be changed by others" in str(error)
            found.append(_check("zunde", "zunde", False, str(error),
                                None if mended_there else "install QBuddy's extension again"))
            return found
        try:
            zunde.session_image()
            built = True, "zunde's session image is built"
        except zunde.ZundeError as error:
            built = False, str(error)
        found.append(_check("zunde", "zunde-built", built[0], built[1], "qbuddy zunde build"))
    else:
        try:
            zunde.check_checkout()
            found.append(_check("zunde", "zunde", True, f"zunde at {zunde.PINNED[:7]} in {zunde.checkout()}"))
        except zunde.ZundeError as error:
            place = zunde.checkout()
            fix = (f"git clone https://github.com/zundehq/zunde.git {place} && git -C {place} checkout {zunde.PINNED[:7]}"
                   if not os.path.isdir(place) else f"git -C {place} checkout {zunde.PINNED[:7]}")
            # Why the zunde that came with QBuddy is not used here, if one came: it is for another machine.
            why = zunde.dist_problem() if not os.environ.get("QBUDDY_ZUNDE") else None
            found.append(_check("zunde", "zunde", False, f"{why}; and {error}" if why else str(error), fix))
            return found
        try:
            zunde.program("gateway"), zunde.program("session-runner"), zunde.session_image()
            built = True, "zunde's gateway, session runner and session image are built"
        except zunde.ZundeError as error:
            built = False, str(error)
        found.append(_check("zunde", "zunde-built", built[0], built[1], "qbuddy zunde build"))
        if not built[0]:
            cargo = _first_line(["cargo", "--version"])
            found.append(_check("zunde", "rust", cargo, cargo or "Rust's cargo is not installed, to build zunde",
                                "rustup, from https://rustup.rs; then: rustup toolchain install 1.100.1 --profile minimal"))
        # zunde's own script reads the adapter's lock file with Node.js before it builds the session image.
        node = _first_line(["node", "--version"])
        found.append(_check("zunde", "node", node, f"Node.js {node}" if node else "Node.js is not installed",
                            "sudo apt install -y nodejs"))
    kind = _filesystem(state.folder())
    found.append(_check("zunde", "filesystem", kind in FILESYSTEMS,
                        f"QBuddy's state folder is on {kind}" if kind in FILESYSTEMS else
                        f"QBuddy's state folder is on {kind or 'a filesystem not known'}, not ext4, xfs or btrfs",
                        "set QBUDDY_STATE to a folder on ext4, xfs or btrfs"))
    return found


def for_cards(keys):
    choice = carding.model_choice()
    paid = carding.payee(choice)
    needed = paid != carding.ON_THIS_MACHINE
    kept = carding.CREDENTIALS[choice["provider"]] in keys
    return [_check("cards", "model-key", kept or not needed,
                   f"cards are written by {choice['model']}; " +
                   ("no key is needed" if not needed else "its key is kept" if kept else "its key is not kept"),
                   "qbuddy key model")]


def for_jobs(keys):
    settings = ledger.settings()
    # As a watch with hardware on asks: an instance that is a CRN, and a ceiling of QPU time for any 28 days.
    instance = bool(ledger.CRN.match(str(settings.get("instance", ""))))
    ceiling = settings.get("window_ceiling_seconds")
    set_up = instance and isinstance(ceiling, int) and ceiling > 0
    return [_check("jobs", "ibm-key", "ibm_key" in keys,
                   "IBM's key is kept" if "ibm_key" in keys else "IBM's key is not kept", "qbuddy key ibm"),
            _check("jobs", "instance", set_up,
                   f"an IBM instance is set, and a ceiling of {ceiling} s in any 28 days" if set_up else
                   "no IBM instance is set" if not instance else "no ceiling of QPU time is set",
                   "qbuddy hardware")]


def examine():
    """Every check, and what is ready."""
    keys = set(kept_keys())
    found = readings() + with_zunde() + for_cards(keys) + for_jobs(keys)

    def ready(*groups):
        return all(c["ok"] for c in found if c["group"] in groups)
    return {"checks": found, "ready": {"readings": ready("readings"), "cards": ready("readings", "zunde", "cards"),
                                       "jobs": ready("readings", "zunde", "jobs")},
            # What a watch takes from the state as it starts, for an editor to see that it has changed: the daily
            # limit on cards (None: no card is asked for by itself), and when a key was last kept, never a key.
            "daily_usd": carding.daily_limit(state.folder()), "keys_kept_at": keys_kept_at()}


KEYS_KEPT_AT = "keys-kept-at.json"   # beside the vault: when `qbuddy key` last kept each key, by the key's name


def _kept_at(folder):
    try:
        with open(os.path.join(folder, KEYS_KEPT_AT)) as file:
            said = json.load(file)
    except (OSError, ValueError):
        return {}
    return {name: at for name, at in said.items() if isinstance(at, int) and not isinstance(at, bool)} \
        if isinstance(said, dict) else {}


def note_key_kept(folder, name, at_ms):
    """Writes down, in zunde's FOLDER of QBuddy's state, that the key NAME was kept at AT_MS: when, never the key."""
    state.write_private(os.path.join(folder, KEYS_KEPT_AT), json.dumps(dict(_kept_at(folder), **{name: at_ms})).encode())


def keys_kept_at(folder=None):
    """When `qbuddy key` last kept a key for cards (any model provider's), and for jobs (IBM's), in milliseconds
    since 1970, as it wrote it down: {"cards", "jobs"}, each None if it never did, or did before it wrote this."""
    kept = _kept_at(os.path.join(folder or state.folder(), "zunde"))
    cards = [at for name, at in kept.items() if name != "ibm_key"]
    return {"cards": max(cards) if cards else None, "jobs": kept.get("ibm_key")}


def main(as_json=False):
    said = examine()
    if as_json:
        print(json.dumps(said))
    else:
        group = None
        for check in said["checks"]:
            if check["group"] != group:
                group = check["group"]
                print(f"\n{GROUPS[group]}")
            print(f"  {'✓' if check['ok'] else '✗'} {check['said']}")
            if check["fix"]:
                print(f"      {check['fix']}")
        print("\nReady: " + " · ".join(f"{what} {'yes' if ok else 'no'}" for what, ok in said["ready"].items()))
        if said["ready"]["cards"]:
            print(f"Cards may cost up to ${said['daily_usd']:.2f} a day." if said["daily_usd"] else
                  "No card is asked for by itself: no daily limit is set (qbuddy cards --daily-usd 1).")
    return 0 if said["ready"]["readings"] else 1
