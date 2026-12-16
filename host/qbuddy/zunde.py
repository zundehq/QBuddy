"""zunde, as QBuddy uses it: its checkout at the pinned commit, its two programs, its Claude session image, and one gateway.

zunde is used as it is and never changed (decision 0006). QBuddy builds the
gateway and the session runner from zunde's checkout into a folder of its
own, so that nothing is written in the checkout, and asks zunde's own script
for the name of the Claude adapter's session image. Every use of zunde's
programs is in this file.
"""

import json
import os
import signal
import socket
import stat
import subprocess
import threading
import time

from . import REPOSITORY, state

# zunde's published commit: the `main` of github.com/zundehq/zunde on 15 December 2026.
PINNED = "b362047b873bef33f5d6a680b58a35c620987e14"
WAIT_FOR_THE_GATEWAY = 30


class ZundeError(Exception):
    pass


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


def program(name):
    """The path of one of zunde's programs as QBuddy built it; refused if anyone else could change it."""
    path = os.path.join(_cache(), "debug", name)
    if not os.path.isfile(path):
        raise ZundeError(f"zunde's {name} is not built for QBuddy: bin/qbuddy zunde build")
    weak = _others_can_change(path)
    if weak is not None:
        raise ZundeError(f"{weak} can be changed by others on this machine, so zunde's {name} is not run from it;"
                         f" run: chmod -R go-w {weak}")
    return path


def session_image():
    """The Claude adapter's session image, by the name zunde's script gives it; it must be built."""
    done = subprocess.run([os.path.join(checkout(), "sandbox", "session-image.sh"), "name"],
                          capture_output=True, text=True)
    if done.returncode != 0:
        raise ZundeError(f"zunde's session-image.sh: {done.stderr.strip()[:300]}")
    name = done.stdout.strip()
    if subprocess.run(["podman", "image", "exists", name]).returncode != 0:
        raise ZundeError(f"zunde's session image {name} is not built: bin/qbuddy zunde build")
    return name


def build():
    """Builds the gateway and the session runner into QBuddy's cache, and the Claude session image, from the pinned checkout."""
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
        check_checkout()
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
