"""zunde, as QBuddy uses it: its two programs and its Claude session image, at the pinned commit, and one gateway.

zunde is used as it is and never changed (decision 0006). It reaches QBuddy
one of two ways, and every use of zunde's programs is in this file:

**From its checkout,** at the pinned commit, as it was committed. QBuddy
builds the gateway and the session runner from it into a folder of its own,
so that nothing is written in the checkout, and asks zunde's own script for
the name of the Claude adapter's session image and to build it.

**As it came with QBuddy** inside an editor's extension (decision 0029): the
folder `zunde-dist/` holds the two programs, built from the pinned commit
for one kind of machine, and the files the session image is built from, each
named in MANIFEST.json with its SHA-256. Nothing of it is run or built from
until every file is as the manifest says. The session image is then built
with Podman alone, under the name zunde's script gives the same files; no
checkout, no Rust and no Node.js are needed on the machine. `qbuddy zunde
dist` makes that folder, from a checkout, for the packers.

A checkout that QBUDDY_ZUNDE names comes first; then zunde as it came with
QBuddy, if it is for this machine; then a checkout beside QBuddy's, or at
~/zunde.
"""

import hashlib
import json
import os
import platform
import re
import shutil
import signal
import socket
import stat
import subprocess
import sys
import threading
import time

from . import REPOSITORY, state

# zunde's published commit: the `main` of github.com/zundehq/zunde on 15 December 2026.
PINNED = "b362047b873bef33f5d6a680b58a35c620987e14"
WAIT_FOR_THE_GATEWAY = 30
# zunde as it came with this QBuddy, if it did; and its manifest.
DIST = REPOSITORY / "zunde-dist"
MANIFEST = "MANIFEST.json"
PROGRAMS = ("gateway", "session-runner")
# The Claude adapter's session image: its recipe, and the adapter's files it is built from, as zunde's
# sandbox/session-image.sh lists them. The image's name ends in a hash of them all.
RECIPE = "sandbox/image/Dockerfile"
ADAPTER = "adapters/claude"
ADAPTER_FILES = (".containerignore", "package.json", "package-lock.json", "tsconfig.json")
ADAPTER_FOLDERS = ("src", "test")
IMAGE = "localhost/platform-session"


class ZundeError(Exception):
    pass


# ------------------------------------------------------------- zunde as it came with QBuddy


def _digest(path):
    with open(path, "rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def session_inputs(root):
    """The files the session image is built from, under ROOT, by their paths in zunde, in the order zunde's script
    hashes them: every file of the adapter's sources and tests, the recipe, and the four files the recipe copies,
    sorted by their bytes."""
    found = [RECIPE] + [f"{ADAPTER}/{name}" for name in ADAPTER_FILES]
    for part in ADAPTER_FOLDERS:
        for folder, _, names in os.walk(os.path.join(root, ADAPTER, part)):
            found += [os.path.relpath(os.path.join(folder, name), root).replace(os.sep, "/") for name in names]
    return sorted(found, key=lambda name: name.encode())


def session_image_name(root):
    """The session image's name for the files under ROOT, as zunde's `sandbox/session-image.sh name` makes it: the
    first 12 digits of the SHA-256 of what `sha256sum` prints of them."""
    listed = "".join(f"{_digest(os.path.join(root, name))}  {name}\n" for name in session_inputs(root))
    return f"{IMAGE}:{hashlib.sha256(listed.encode()).hexdigest()[:12]}"


def _libc():
    """This machine's C library, as (name, (major, minor)): ("glibc", (2, 43))."""
    name, version = platform.libc_ver()
    found = re.match(r"(\d+)\.(\d+)", version or "")
    return name, (int(found.group(1)), int(found.group(2))) if found else None


def dist_manifest():
    """The manifest of zunde as it came with this QBuddy, or None if none came, or it cannot be read."""
    try:
        with open(DIST / MANIFEST) as file:
            said = json.load(file)
    except (OSError, ValueError):
        return None
    return said if isinstance(said, dict) and isinstance(said.get("files"), dict) else None


def dist_problem():
    """Why zunde as it came with this QBuddy is not used on this machine; None if it is, or if none came."""
    manifest = dist_manifest()
    if manifest is None:
        return None
    if manifest.get("zunde") != PINNED:
        return (f"the zunde that came with QBuddy is {str(manifest.get('zunde'))[:7]}, and QBuddy is pinned to "
                f"{PINNED[:7]}")
    if not sys.platform.startswith("linux") or platform.machine() != manifest.get("machine"):
        return (f"the zunde that came with QBuddy is built for Linux on {manifest.get('machine')}, and this machine is "
                f"{sys.platform} on {platform.machine()}")
    needs = re.match(r"(\d+)\.(\d+)$", str(manifest.get("needs_glibc") or ""))
    name, version = _libc()
    if needs and (name != "glibc" or version is None or version < (int(needs.group(1)), int(needs.group(2)))):
        has = f"{name} {'.'.join(map(str, version))}" if name and version else "another C library"
        return (f"the zunde that came with QBuddy needs glibc {manifest['needs_glibc']} or later, and this machine has "
                f"{has}")
    return None


def uses_dist():
    """Whether zunde is used as it came with this QBuddy: not when QBUDDY_ZUNDE names a checkout, when none came, or
    when what came is for another machine."""
    return not os.environ.get("QBUDDY_ZUNDE") and dist_manifest() is not None and dist_problem() is None


_verified = {}


def check_dist():
    """Every file of zunde as it came with QBuddy is the one its manifest names, and no other file is there: nothing
    is run or built from it otherwise. Checked once in a process for the files as they are."""
    manifest = dist_manifest()
    if manifest is None:
        raise ZundeError(f"no zunde came with this QBuddy ({DIST})")
    files = manifest["files"]
    there = {}
    for folder, _, names in os.walk(DIST):
        for name in names:
            path = os.path.join(folder, name)
            relative = os.path.relpath(path, DIST).replace(os.sep, "/")
            if relative != MANIFEST:
                details = os.lstat(path)
                there[relative] = (details.st_mtime_ns, details.st_size, stat.S_ISREG(details.st_mode))
    key = json.dumps([sorted(there.items()), os.stat(DIST / MANIFEST).st_mtime_ns])
    if _verified.get("key") != key:
        extra, missing = sorted(set(there) - set(files)), sorted(set(files) - set(there))
        if extra or missing:
            raise ZundeError("the zunde that came with QBuddy is not as its manifest says: "
                             + (f"{', '.join(missing[:3])} missing" if missing else f"{', '.join(extra[:3])} added"))
        for name, wanted in sorted(files.items()):
            if not there[name][2] or _digest(DIST / name) != wanted:
                raise ZundeError(f"the zunde that came with QBuddy is not as its manifest says: {name} has changed")
        if session_image_name(DIST) != manifest.get("session_image"):
            raise ZundeError("the zunde that came with QBuddy names another session image than its files make")
        _verified["key"] = key
    return manifest


def check():
    """zunde is as QBuddy takes it: as it came with QBuddy, every file as its manifest says; or its checkout at the
    pinned commit, as it was committed. Returns the commit."""
    if uses_dist():
        return check_dist()["zunde"]
    return check_checkout()


def checkout():
    """zunde's checkout: where QBUDDY_ZUNDE names; or beside this one; or, for a QBuddy that came inside an editor's
    extension (it has the mark .bundled), with nothing of the developer's beside it, at ~/zunde."""
    if os.environ.get("QBUDDY_ZUNDE"):
        return os.path.realpath(os.environ["QBUDDY_ZUNDE"])
    if (REPOSITORY / ".bundled").is_file():
        return os.path.realpath(os.path.join(os.path.expanduser("~"), "zunde"))
    return os.path.realpath(REPOSITORY.parent / "zunde")


def _git(*args):
    done = subprocess.run(["git", "-C", checkout(), *args], capture_output=True, text=True)
    if done.returncode != 0:
        raise ZundeError(f"git in {checkout()}: {done.stderr.strip()[:300]}")
    return done.stdout


def check_checkout():
    """zunde's checkout is the pinned commit, as it was committed; that commit."""
    if not os.path.isdir(checkout()):
        raise ZundeError(f"zunde is not at {checkout()}; set QBUDDY_ZUNDE to its checkout")
    head = _git("rev-parse", "HEAD").strip()
    if head != PINNED:
        raise ZundeError(f"zunde's checkout is at {head[:12]}, and QBuddy is pinned to {PINNED[:12]}")
    if _git("status", "--porcelain", "--untracked-files=no").strip():
        raise ZundeError("zunde's checkout has changes; QBuddy uses zunde only as it was committed")
    return head


def _cache():
    """Where QBuddy builds zunde's programs: a folder for the commit checked out, so that a build is never used
    for another."""
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    head = _git("rev-parse", "HEAD").strip()
    return os.path.join(base, "qbuddy", f"zunde-{head[:7]}")


def _others_can_change(path):
    """The first of PATH and the folders above it that another account could change, or None."""
    path = os.path.realpath(path)
    while True:
        details = os.stat(path)
        sticky = details.st_mode & stat.S_ISVTX
        if details.st_uid not in (0, os.getuid()) or (details.st_mode & 0o022 and not sticky):
            return path
        if path == "/":
            return None
        path = os.path.dirname(path)


def _kept_programs():
    """Where the programs that came with QBuddy are run from: a folder of QBuddy's own that only this account can
    change. An editor unpacks its extensions with the account's umask, which on many machines leaves their folders
    open to the account's group; QBuddy's cache is not."""
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, "qbuddy", f"zunde-{PINNED[:7]}-came")


def _kept(name):
    """One of the programs that came with QBuddy, copied where only this account can change it: the copy is the file
    the manifest names, by its SHA-256, or it is made again."""
    wanted = check_dist()["files"].get(f"bin/{name}")
    if wanted is None:
        raise ZundeError(f"the zunde that came with QBuddy has no {name}")
    folder = _kept_programs()
    state.private_folder(os.path.dirname(folder))
    state.private_folder(folder)
    path = os.path.join(folder, name)
    if not (os.path.isfile(path) and not os.path.islink(path) and _digest(path) == wanted):
        fresh = f"{path}.{os.getpid()}"
        with open(DIST / "bin" / name, "rb") as source, \
                open(os.open(fresh, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o700), "wb") as copy:
            shutil.copyfileobj(source, copy)
        os.chmod(fresh, 0o700)
        if _digest(fresh) != wanted:
            os.unlink(fresh)
            raise ZundeError(f"the zunde that came with QBuddy is not as its manifest says: bin/{name} has changed")
        os.replace(fresh, path)
    return path


def program(name):
    """The path of one of zunde's programs: as it came with QBuddy, copied where only this account can change it; or
    as QBuddy built it from the checkout. Refused if anyone else could change it."""
    path = _kept(name) if uses_dist() else os.path.join(_cache(), "debug", name)
    if not os.path.isfile(path):
        raise ZundeError(f"zunde's {name} is not built for QBuddy: qbuddy zunde build")
    weak = _others_can_change(path)
    if weak is not None:
        raise ZundeError(f"{weak} can be changed by others on this machine, so zunde's {name} is not run from it;"
                         f" run: chmod -R go-w {weak}")
    return path


def session_image():
    """The Claude adapter's session image, by the name zunde's script gives it; it must be built."""
    if uses_dist():
        name = check_dist()["session_image"]
    else:
        done = subprocess.run([os.path.join(checkout(), "sandbox", "session-image.sh"), "name"],
                              capture_output=True, text=True)
        if done.returncode != 0:
            raise ZundeError(f"zunde's session-image.sh: {done.stderr.strip()[:300]}")
        name = done.stdout.strip()
    try:
        built = subprocess.run(["podman", "image", "exists", name]).returncode == 0
    except OSError:
        raise ZundeError("Podman is not installed: zunde's session image is built with it") from None
    if not built:
        raise ZundeError(f"zunde's session image {name} is not built: qbuddy zunde build")
    return name


def session_image_built():
    """Whether the session image is there, so that nothing needs building."""
    try:
        session_image()
        return True
    except ZundeError:
        return False


def build_session_image(said=None):
    """Builds the Claude session image from zunde as it came with QBuddy, with Podman alone, under the name zunde's
    script gives the same files. SAID: where Podman's progress is written (a terminal's standard error); None for
    nowhere. The adapter's packages are fetched and compiled inside the build's containers, as the recipe says:
    nothing is installed on this machine."""
    name = check_dist()["session_image"]
    try:
        if subprocess.run(["podman", "image", "exists", name]).returncode == 0:
            return name
        made = subprocess.run(["podman", "build", "--tag", name, "--file", str(DIST / RECIPE), str(DIST / ADAPTER)],
                              stdin=subprocess.DEVNULL, stdout=said if said is not None else subprocess.DEVNULL,
                              stderr=said if said is not None else subprocess.PIPE, text=True)
    except OSError:
        raise ZundeError("Podman is not installed: zunde's session image is built with it") from None
    if made.returncode != 0:
        raise ZundeError("zunde's session image could not be built"
                         + (f": {made.stderr.strip()[-500:]}" if made.stderr else ""))
    check_dist()   # the files it was built from are still the manifest's
    return name


def build(said=None):
    """What QBuddy runs of zunde, made ready: (the gateway, the session runner, the session image). As zunde came with
    QBuddy, only the session image is built; from a checkout, the two programs are built into QBuddy's cache too."""
    if uses_dist():
        image = build_session_image(said)
        return program("gateway"), program("session-runner"), image
    check_checkout()
    state.private_folder(os.path.dirname(_cache()))
    state.private_folder(_cache())
    # Built under a umask that lets nobody else change what is built.
    done = subprocess.run(["cargo", "build", "--locked", "-p", "platform-gateway", "-p", "platform-session-runner",
                           "--target-dir", _cache()], cwd=checkout(), umask=0o077)
    if done.returncode != 0:
        raise ZundeError("zunde's gateway and session runner could not be built")
    made = subprocess.run([os.path.join(checkout(), "sandbox", "session-image.sh"), "build"],
                          capture_output=True, text=True)
    if made.returncode != 0:
        raise ZundeError(f"zunde's session image could not be built: {made.stderr.strip()[-500:]}")
    check_checkout()  # nothing was written in it
    return program("gateway"), program("session-runner"), made.stdout.strip()


class Gateway:
    """One zunde gateway, run by QBuddy as its operator, with QBuddy's contracts, policy and vault."""

    def __init__(self, folder, contracts, policy, vault, model_provider=None, outside_wait_ms=None):
        self.folder = state.private_folder(folder)
        self.contracts = contracts            # name -> contract, as JSON text
        self.policy = policy                  # JSON text
        self.vault = vault                    # JSON text
        self.model_provider = model_provider  # JSON text, or None for a gateway with no model door
        self.outside_wait_ms = outside_wait_ms  # how long the gateway waits for an outside system; zunde's default if None
        self.door = os.path.join(state.private_folder(os.path.join(self.folder, "door")), "operator.sock")
        self.process = None
        self.port = None
        self.runner = None

    def start(self):
        check()
        contracts = os.path.join(self.folder, "contracts")
        state.private_folder(contracts)
        for name in os.listdir(contracts):
            if name.endswith(".json") and name[:-5] not in self.contracts:
                os.remove(os.path.join(contracts, name))
        for name, text in self.contracts.items():
            state.write_private(os.path.join(contracts, f"{name}.json"), text.encode())
        for name, text in (("policy.json", self.policy), ("vault.json", self.vault),
                           ("model-provider.json", self.model_provider)):
            if text is not None:
                state.write_private(os.path.join(self.folder, name), text.encode())
        command = [program("gateway"), "serve", "--store", os.path.join(self.folder, "store.sqlite"),
                   "--contracts", contracts, "--policy", os.path.join(self.folder, "policy.json"),
                   "--vault", os.path.join(self.folder, "vault.json"), "--listen", "127.0.0.1:0",
                   "--operator-door", self.door]
        if self.model_provider is not None:
            command += ["--model-door", "127.0.0.1:0",
                        "--model-provider", os.path.join(self.folder, "model-provider.json")]
        if self.outside_wait_ms is not None:
            command += ["--outside-wait-ms", str(self.outside_wait_ms)]
        log = os.open(os.path.join(self.folder, "gateway.log"), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            # In a process group of its own, as the session runner is: Ctrl-C in a terminal signals the watch's
            # group, and the watch lets a session under way end before it stops them (operator.py). The watch stops
            # them on Ctrl-C, SIGTERM and SIGHUP alike (watch.STOP_SIGNALS).
            self.process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=log,
                                            text=True, process_group=0)
        finally:
            os.close(log)
        line = self.process.stdout.readline().strip()
        if not line.startswith("listening on 127.0.0.1:"):
            self.stop()
            raise ZundeError("zunde's gateway did not start: " + self.log_tail())
        self.port = int(line.rsplit(":", 1)[1])
        return self.port

    def log_tail(self, most=1500):
        try:
            with open(os.path.join(self.folder, "gateway.log"), errors="replace") as file:
                return file.read()[-most:].strip()
        except OSError:
            return ""

    def running(self):
        return self.process is not None and self.process.poll() is None

    def stop(self):
        if self.process is None:
            return
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        self.process.stdout.close()

    def session(self, policy, lifetime_seconds, command, task, wait, on_sealed=None):
        """Seals one session under POLICY, runs COMMAND in it with TASK on its standard input, and takes it down.

        ON_SEALED(session) is called, from another thread, as soon as the
        runner says the session is sealed. Returns (session name or None,
        exit code, what COMMAND printed, what the runner said, seconds taken).
        """
        began = time.monotonic()
        runner = subprocess.Popen(
            [program("session-runner"), "run", "--operator-door", self.door, "--tenant", "qbuddy",
             "--policy", policy, "--lifetime-seconds", str(lifetime_seconds), "--image", session_image(),
             "--", *command],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, process_group=0)
        self.runner = runner
        printed, said, named = [], [], []

        def read_errors():
            for line in runner.stderr:
                said.append(line)
                if line.startswith("session-runner: session ") and " is sealed in sandbox " in line and not named:
                    named.append(line.split()[2])
                    if on_sealed is not None:
                        on_sealed(named[0])

        readers = [threading.Thread(target=lambda: printed.extend(runner.stdout), daemon=True),
                   threading.Thread(target=read_errors, daemon=True)]
        for reader in readers:
            reader.start()
        try:
            try:
                runner.stdin.write(task)
                runner.stdin.close()
            except (BrokenPipeError, OSError):
                pass
            try:
                runner.wait(timeout=wait)
            except subprocess.TimeoutExpired:
                runner.send_signal(signal.SIGINT)  # the runner takes its session down
                runner.wait()
            for reader in readers:
                reader.join(timeout=10)
        finally:
            self.runner = None
        return (named[0] if named else None), runner.returncode, "".join(printed), "".join(said), \
            round(time.monotonic() - began, 2)

    def at_the_door(self, command, wait=10):
        """Sends one command to the gateway's operator door and returns its answer (contracts/operator-door.md in zunde)."""
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as door:
            door.settimeout(wait)
            door.connect(self.door)
            door.sendall(json.dumps(command, separators=(",", ":")).encode() + b"\n")
            door.shutdown(socket.SHUT_WR)
            received = b""
            while True:
                chunk = door.recv(1 << 16)
                if not chunk:
                    break
                received += chunk
        try:
            return json.loads(received)
        except ValueError:
            raise ZundeError(f"the operator door's answer could not be read: {received[:200]!r}") from None

    def session_record(self, session):
        """The events zunde's record holds for one session, as its `export-record` gives them."""
        exported = subprocess.run([program("gateway"), "export-record", "--store", os.path.join(self.folder, "store.sqlite"),
                                   "--session", session], capture_output=True, text=True, timeout=60)
        if exported.returncode != 0:
            raise ZundeError(f"zunde's record could not be read: {exported.stderr.strip()[-300:]}")
        return [json.loads(line) for line in exported.stdout.splitlines() if line.strip()]

    def stop_session(self):
        """Stops a session under way: its runner takes it down."""
        runner = self.runner
        if runner is not None and runner.poll() is None:
            runner.send_signal(signal.SIGINT)


# ------------------------------------------------------------- making zunde-dist, for the packers


def dist_cache():
    """Where `qbuddy zunde dist` makes the folder the packers put in a package: one for the pinned commit."""
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, "qbuddy", "zunde-dist", PINNED[:7])


def _needs_glibc(paths):
    """The newest glibc a symbol of PATHS must have, as "2.38": weak symbols, which a program does without, are left
    out. From `objdump -T`."""
    newest = (0, 0)
    for path in paths:
        listed = subprocess.run(["objdump", "-T", path], capture_output=True, text=True)
        if listed.returncode != 0:
            raise ZundeError(f"objdump could not read {path}: {listed.stderr.strip()[:200]}")
        for line in listed.stdout.splitlines():
            fields = line.split()
            found = re.search(r"\(?GLIBC_(\d+)\.(\d+)", line)
            if found and "w" not in fields[1:3]:
                newest = max(newest, (int(found.group(1)), int(found.group(2))))
    return f"{newest[0]}.{newest[1]}"


# zunde's two programs are built in a container of an older Linux, so that they run on that Linux's glibc and on every
# later one: PyPA's manylinux_2_28 (AlmaLinux 8, glibc 2.28, with a current gcc), named by its digest.
BUILD_IMAGE = ("quay.io/pypa/manylinux_2_28_x86_64"
               "@sha256:a68affc83eb85ea2d53c3ae9a72166148da53633b0a0e78b09b4ada08d958f5e")
BUILD_GLIBC = "2.28"


def _toolchain(root):
    """The folder of the Rust toolchain the checkout pins (its rust-toolchain.toml), as rustup holds it on this
    machine."""
    try:
        found = subprocess.run(["rustup", "which", "cargo"], cwd=root, capture_output=True, text=True)
    except OSError:
        raise ZundeError("rustup is not installed: zunde's programs are built with the Rust toolchain its checkout "
                         "pins") from None
    cargo = found.stdout.strip()
    if found.returncode != 0 or not os.path.isfile(cargo):
        raise ZundeError("the Rust toolchain zunde's checkout pins is not installed on this machine: "
                         + (found.stderr.strip()[-300:] or "rustup named none"))
    return os.path.dirname(os.path.dirname(cargo))


def build_programs(root, target):
    """Builds zunde's gateway and session runner for release into TARGET, inside BUILD_IMAGE, and starts each once
    there: (the folder that holds them, the compiler's version). The compiler is the one the checkout pins, as rustup
    holds it here, and the crates are the ones its lock file names, fetched on this machine first; the container
    has no network, sees the checkout and the compiler read-only, and writes in TARGET alone (the crates through a
    layer of its own, thrown away with it). Built there, the programs ask for no glibc newer than that Linux's."""
    toolchain = _toolchain(root)
    tools = os.path.join(toolchain, "bin")
    fetched = subprocess.run([os.path.join(tools, "cargo"), "fetch", "--locked"], cwd=root,
                             env=dict(os.environ, PATH=tools + os.pathsep + os.environ.get("PATH", "")))
    if fetched.returncode != 0:
        raise ZundeError("the crates zunde's lock file names could not be fetched")
    registry = os.path.join(os.environ.get("CARGO_HOME") or os.path.join(os.path.expanduser("~"), ".cargo"), "registry")
    inside = ["podman", "run", "--rm", "--network", "none"]
    try:
        built = subprocess.run([*inside, "--volume", f"{root}:/src:ro", "--volume", f"{toolchain}:/rust:ro",
                                "--volume", f"{registry}:/cargo/registry:O", "--volume", f"{target}:/target",
                                "--env", "CARGO_HOME=/cargo", "--env", "CARGO_PROFILE_RELEASE_STRIP=symbols",
                                "--workdir", "/src", BUILD_IMAGE, "sh", "-c",
                                "umask 077; PATH=/rust/bin:$PATH exec cargo build --locked --offline --release "
                                "-p platform-gateway -p platform-session-runner --target-dir /target"],
                               stdin=subprocess.DEVNULL)
    except OSError:
        raise ZundeError("Podman is not installed: zunde's programs are built in a container") from None
    if built.returncode != 0:
        raise ZundeError("zunde's gateway and session runner could not be built")
    made = os.path.join(target, "release")
    for name in PROGRAMS:
        started = subprocess.run([*inside, "--volume", f"{made}:/made:ro", BUILD_IMAGE, f"/made/{name}"],
                                 stdin=subprocess.DEVNULL, capture_output=True, text=True)
        if "usage:" not in started.stdout + started.stderr:   # started with nothing, each says how it is used
            raise ZundeError(f"zunde's {name}, as built, does not start on glibc {BUILD_GLIBC}: "
                             + (started.stderr.strip()[-300:] or f"it ended with {started.returncode}"))
    compiler = subprocess.run([os.path.join(tools, "rustc"), "--version"], capture_output=True, text=True)
    return made, compiler.stdout.strip()


def make_dist():
    """Makes zunde as it comes with QBuddy, from the pinned checkout, in dist_cache(): the two programs built for
    release in a container of an older Linux (build_programs), the files the session image is built from, zunde's
    licence, and the manifest. The adapter's lock file must be the one zunde's owner agreed to, as zunde's own script
    asks before it builds. Nothing is written in the checkout. Returns the folder."""
    check_checkout()
    root = checkout()
    agreed = subprocess.run(["node", os.path.join("tools", "adapter-lock.mjs"), ADAPTER], cwd=root,
                            capture_output=True, text=True)
    if agreed.returncode != 0:
        raise ZundeError("the adapter's packages are not as agreed, so nothing is made from them: "
                         + (agreed.stdout + agreed.stderr).strip()[:500])
    # What is compiled against one Linux's headers is not used for another's: a folder for each image.
    target = os.path.join(os.path.dirname(dist_cache()), "build-" + BUILD_IMAGE.rsplit(":", 1)[1][:12])
    state.private_folder(os.path.dirname(os.path.dirname(target)))
    state.private_folder(os.path.dirname(target))
    state.private_folder(target)
    programs, compiler = build_programs(root, target)
    made = dist_cache()
    shutil.rmtree(made, ignore_errors=True)
    files = {}
    for name in PROGRAMS:
        files[f"bin/{name}"] = (os.path.join(programs, name), 0o755)
    for name in session_inputs(root):
        files[name] = (os.path.join(root, name), 0o644)
    files["LICENSE"] = (os.path.join(root, "LICENSE"), 0o644)
    for name, (source, mode) in files.items():
        path = os.path.join(made, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        shutil.copyfile(source, path)
        os.chmod(path, mode)
    needs = _needs_glibc([os.path.join(made, "bin", name) for name in PROGRAMS])
    if tuple(map(int, needs.split("."))) > tuple(map(int, BUILD_GLIBC.split("."))):
        raise ZundeError(f"the programs ask for glibc {needs}, newer than the {BUILD_GLIBC} they were to be built "
                         "against: nothing is made")
    manifest = {"zunde": PINNED, "machine": platform.machine(), "made_with": compiler, "built_in": BUILD_IMAGE,
                "needs_glibc": needs,
                "session_image": session_image_name(made),
                "files": {name: _digest(os.path.join(made, name)) for name in sorted(files)}}
    theirs = subprocess.run([os.path.join(root, "sandbox", "session-image.sh"), "name"], capture_output=True, text=True)
    if theirs.stdout.strip() != manifest["session_image"]:
        raise ZundeError(f"QBuddy names the session image {manifest['session_image']}, and zunde's script "
                         f"{theirs.stdout.strip() or theirs.stderr.strip()[:200]}: nothing is made")
    with open(os.path.join(made, MANIFEST), "w") as file:
        json.dump(manifest, file, indent=1, sort_keys=True)
        file.write("\n")
    check_checkout()  # nothing was written in it
    return made

