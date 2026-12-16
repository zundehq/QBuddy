"""Every use of the `openshell` program is in this file.

QBuddy's sandbox is made with QBuddy's sandbox policy and no provider, so
it has no way out. What the sandbox runtime makes of the policy is read back
and compared with sandbox/effective-policy.yaml before anything runs in it.
"""

import json
import subprocess
import time

from . import REPOSITORY

PROGRAM = "openshell"
REVIEWED_RELEASE = "openshell 0.1.10"
POLICY = REPOSITORY / "sandbox" / "policy.yaml"
EFFECTIVE_POLICY = REPOSITORY / "sandbox" / "effective-policy.yaml"
WAIT = 60
WAIT_FOR_A_SANDBOX = 120


class SandboxError(Exception):
    pass


def run(args, wait=WAIT):
    """Runs openshell with these arguments; returns (succeeded, output, errors)."""
    try:
        done = subprocess.run([PROGRAM, *args], capture_output=True, text=True, timeout=wait,
                              stdin=subprocess.DEVNULL)
    except FileNotFoundError:
        raise SandboxError("the sandbox runtime, openshell, is not installed") from None
    except subprocess.TimeoutExpired:
        raise SandboxError(f"openshell {' '.join(args[:2])} did not finish in {wait} s") from None
    return done.returncode == 0, done.stdout, done.stderr


def _why(output, errors):
    said = (errors.strip() or output.strip()).splitlines()
    return said[-1] if said else "nothing"


def check_release():
    succeeded, output, errors = run(["--version"])
    release = output.strip()
    if not succeeded or release != REVIEWED_RELEASE:
        raise SandboxError(f"QBuddy is made for {REVIEWED_RELEASE}; this machine has {release or _why(output, errors)}")


def exists(name):
    succeeded, _, _ = run(["sandbox", "get", name, "-o", "json"])
    return succeeded


def names():
    """The names of the sandboxes that exist."""
    succeeded, output, errors = run(["sandbox", "list"])
    if not succeeded:
        raise SandboxError(f"the sandboxes could not be listed: {_why(output, errors)}")
    found = []
    for line in output.splitlines():
        words = line.split()
        if words:
            found.append(words[0])
    return found


def _is_ready(described):
    try:
        conditions = json.loads(described).get("conditions") or []
    except (ValueError, AttributeError):
        return False
    return any(isinstance(c, dict) and c.get("type") == "Ready" and c.get("status") == "True" for c in conditions)


def create(name, image, lifetime_seconds, cpu=None, memory=None):
    """Creates the sandbox, waits until it is ready, and checks its policy. Takes it down if anything fails."""
    args = ["sandbox", "create", "--name", name, "--from", image, "--policy", str(POLICY),
            # No provider is attached, and none is offered: the runtime would
            # otherwise offer to make one from credentials it finds here.
            "--no-tty", "--no-auto-providers", "--detach"]
    if cpu:
        args += ["--cpu", cpu]
    if memory:
        args += ["--memory", memory]
    args += ["--", "sleep", str(lifetime_seconds)]
    succeeded, output, errors = run(args, WAIT_FOR_A_SANDBOX)
    if not succeeded:
        delete(name, quietly=True)
        raise SandboxError(f"the sandbox could not be created: {_why(output, errors)}")
    try:
        _wait_until_ready(name)
        check_policy(name)
    except SandboxError:
        delete(name, quietly=True)
        raise


def _wait_until_ready(name):
    began = time.monotonic()
    while True:
        succeeded, output, errors = run(["sandbox", "get", name, "-o", "json"])
        if succeeded and _is_ready(output):
            return
        if time.monotonic() - began > WAIT_FOR_A_SANDBOX:
            raise SandboxError("the sandbox did not become ready in time")
        time.sleep(0.25)


def effective_policy(name):
    succeeded, output, errors = run(["sandbox", "get", name, "--policy-only"])
    if not succeeded:
        raise SandboxError(f"the sandbox's policy could not be read: {_why(output, errors)}")
    return output


def _lines(text):
    lines = [line.rstrip() for line in text.splitlines()]
    while lines and not lines[-1]:
        lines.pop()
    return lines


def check_policy(name):
    """The policy the runtime will enforce must be the reviewed one, line for line."""
    reported = _lines(effective_policy(name))
    reviewed = [line for line in _lines(EFFECTIVE_POLICY.read_text()) if not line.startswith("#")]
    for number, (said, agreed) in enumerate(zip(reported, reviewed), start=1):
        if said != agreed:
            raise SandboxError(f"the sandbox's policy differs from sandbox/effective-policy.yaml at line {number}: "
                               f"the runtime says {said!r}, the reviewed policy {agreed!r}")
    if len(reported) != len(reviewed):
        raise SandboxError(f"the sandbox's policy has {len(reported)} lines; the reviewed policy has {len(reviewed)}")


def upload(name, local, destination):
    """Sends a file or a folder into the sandbox, unfiltered: QBuddy has chosen what goes."""
    succeeded, output, errors = run(["sandbox", "upload", "--no-git-ignore", name, str(local), destination])
    if not succeeded:
        raise SandboxError(f"the upload failed: {_why(output, errors)}")


def start(name, command):
    """Starts a command in the sandbox with its standard input, output and error kept open to this process.

    In a process group of its own, as zunde's gateway is: a signal to the watch's whole group, as `timeout` or a
    service manager sends SIGTERM, reaches the watch alone, which ends what it started in order. `openshell sandbox
    exec` outlives SIGINT and SIGHUP but not SIGTERM, and the watch found its builder gone and said it had failed.
    If the watch itself is killed, the command's standard input closes, and it ends."""
    return subprocess.Popen([PROGRAM, "sandbox", "exec", "-n", name, "--no-tty", "--no-login-shell", "--", *command],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, encoding="utf-8", bufsize=1, process_group=0)


def execute(name, command, wait=WAIT):
    """Runs a command in the sandbox to its end: (succeeded, output, errors)."""
    return run(["sandbox", "exec", "-n", name, "--no-tty", "--no-login-shell", "--", *command], wait)


def delete(name, quietly=False):
    """Takes the sandbox down and waits until the runtime no longer lists it."""
    succeeded, output, errors = run(["sandbox", "delete", name])
    began = time.monotonic()
    while time.monotonic() - began < WAIT:
        try:
            if name not in names():
                return
        except SandboxError:
            pass
        time.sleep(0.5)
    if not quietly:
        raise SandboxError(f"the sandbox {name} could not be taken down: {_why(output, errors)}; "
                           f"see `openshell sandbox list`")
