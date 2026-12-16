# Podman and OpenShell

QBuddy runs your code in a sandbox with no way out to the network: [OpenShell](https://github.com/ai-openshell/openshell)'s,
on Podman. **Install them** types one command into a terminal for you. Read it, press Enter, and give your password
when `sudo` asks:

```
sudo apt install -y podman && curl -LsSf https://raw.githubusercontent.com/ai-openshell/openshell/v0.1.10/install.sh | OPENSHELL_VERSION=v0.1.10 sh
```

OpenShell's own installer checks its package against the release's checksums, installs it, and starts its gateway as
a service of yours. When it is done, **Check this machine**.

QBuddy 0.1 is tried on Ubuntu 26.04, on x86-64.
