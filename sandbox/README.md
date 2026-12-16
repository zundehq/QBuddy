# sandbox

What QBuddy's sandbox is made from, and what it is allowed. The developer's code is held and read here, never in a zunde session's sandbox.

| File | What it is |
|---|---|
| `Containerfile` | The image: Python 3.13, Qiskit 2.6.3, `qiskit-ibm-runtime` 0.52.1, Qiskit Aer 0.18.4, `qiskit-mitigation` 0.1.1, Qiskit Paulice 0.3, and the worker, the program builder and the slow analysers from [`worker/`](../worker/qbuddy_worker/protocol.md) |
| `requirements.txt` | Each package the image installs, at one release and one file, by its hash |
| `policy.yaml` | The sandbox policy: what the sandbox may touch in its own file system. It opens no address, and no provider is attached |
| `effective-policy.yaml` | What the sandbox runtime must report for a sandbox made from `policy.yaml`. **This is the reviewed policy**: the host service compares the runtime's report with it line for line, and runs nothing in a sandbox whose report differs |

## The image

`bin/qbuddy image name` says the image this checkout names: `localhost/qbuddy-sandbox:` and twelve digits of a digest of the recipe, the requirements and the worker's code and data; its documents are not in the image. `bin/qbuddy image build` builds it, from a copy of exactly those files. The host service runs only with the image its checkout names.

**To change a package,** download the new files for Linux on x86-64 and CPython 3.13, in a container, and write each with its hash:

```
podman run --rm -v "$PWD:/w" docker.io/library/python:3.13-slim \
  sh -c 'pip download --only-binary=:all: --dest /w/dl qiskit==VERSION && sha256sum /w/dl/*.whl'
```

Every file the download brings goes in `requirements.txt` as `name==version --hash=sha256:…`. The image installs with `--require-hashes --no-deps`: anything not listed exactly is refused. A new release of `qiskit-ibm-runtime` is read before it is used: the builder replaces its `Executor.run` and its service.

## When the policy or the sandbox runtime changes

1. Make a sandbox by hand with `policy.yaml` and no provider, read `openshell sandbox get NAME --policy-only`, and delete it again.
2. Read the report. Bring `effective-policy.yaml` in line with it only if it still opens nothing.
3. For a new release of the sandbox runtime, change `REVIEWED_RELEASE` in `host/qbuddy/openshell.py`. QBuddy runs no sandbox on another release.
