# Security policy

## Reporting a vulnerability

Report a vulnerability privately, through GitHub's form for this repository: [report a vulnerability](https://github.com/zundehq/QBuddy/security/advisories/new). A report sent there is seen only by the maintainers. Do not open a public issue, pull request or discussion about it.

Include as much of this as you can:

- The part affected (the host service, the worker or the program builder in QBuddy's sandbox, the sandbox's image or policy, the execution adapter, the edit service, the model bridge, an editor's extension, or the telemetry server) and the commit you found it on.
- What an attacker can do with it, and what they need first.
- How to reproduce it, or the code that shows the path.
- The files that matter, such as the project's `qbuddy.toml`, the code it builds or the card, with every credential and any personal information removed.

The maintainers acknowledge a report, assess it, ask for more if they need it, and agree a date of disclosure with you. Keep the details private until that date.

## What matters most

QBuddy runs a developer's code, and reads what a model wrote and what IBM sent back. A report matters most when:

- code run in QBuddy's sandbox can reach a network address, the machine it runs on, or a file it was not given;
- an edit is written to the developer's files, or a job is sent to IBM, without the developer's yes to that exact edit or program, more than once, or past the ceiling the developer set;
- an IBM key or a model's key leaves zunde's vault, or reaches the sandbox, a card, the events or the telemetry;
- a card's text, a job's results or a device's figures can make an editor run code, follow a link or show what QBuddy did not say;
- the telemetry carries anything of the developer's project, or the telemetry server keeps what its allow-list does not name.

A vulnerability in zunde belongs with [zunde](https://github.com/zundehq/zunde/security/advisories/new). One in the sandbox runtime, OpenShell, or in Podman, Qiskit, VS Code, JupyterLab or a library QBuddy uses, belongs with that project. Tell us too if it affects QBuddy.

## Supported versions

Nothing is released yet. Reports are taken against the latest commit of `main`.
