#!/usr/bin/env python3
"""Packs the JupyterLab extension into a wheel with nothing but the standard library, from what `npm run build` made.

    python3 -I editors/jupyterlab/package.py [OUT]   writes OUT, by default editors/jupyterlab/qbuddy_jupyterlab-VERSION-py3-none-any.whl

Then, in the Python environment JupyterLab runs from: pip install qbuddy_jupyterlab-VERSION-py3-none-any.whl

The wheel holds:
- the server's part, the package qbuddy_jupyterlab;
- the page's part, built, where JupyterLab looks for prebuilt extensions: share/jupyter/labextensions/qbuddy-jupyterlab;
- the setting that turns the server's part on: etc/jupyter/jupyter_server_config.d/qbuddy_jupyterlab.json.

It is the package PyPI takes: its metadata names the repository, its issues and the getting-started guide, and its
description is the README, with its links to other files of the repository made links to them on GitHub, as the VS
Code extension's packer makes them (editors/vscode/package.py). A link to a file this checkout does not hold stops
the packing: a package is made from a checkout of the public repository.
"""

import base64
import hashlib
import importlib.util
import json
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPOSITORY = HERE.parents[1]
NAME = "qbuddy_jupyterlab"
LAB_NAME = "qbuddy-jupyterlab"
CODE = ["__init__.py", "handlers.py", "watches.py"]
WHEN = (2026, 12, 14, 0, 0, 0)   # every file's time, so that the same files make the same wheel
ADDRESS = "https://github.com/zundehq/QBuddy"
CLASSIFIERS = [
    "Development Status :: 3 - Alpha",
    "Framework :: Jupyter",
    "Framework :: Jupyter :: JupyterLab",
    "Framework :: Jupyter :: JupyterLab :: 4",
    "Framework :: Jupyter :: JupyterLab :: Extensions",
    "Framework :: Jupyter :: JupyterLab :: Extensions :: Prebuilt",
    "Intended Audience :: Developers",
    "Intended Audience :: Science/Research",
    "Operating System :: POSIX :: Linux",
    "Programming Language :: Python :: 3",
    "Topic :: Scientific/Engineering :: Physics",
]


def absolute_links(text):
    """The README's text with its links to the repository's files made links to them on GitHub, by the VS Code
    extension's packer."""
    spec = importlib.util.spec_from_file_location("vscode_package", HERE.parent / "vscode" / "package.py")
    packer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(packer)
    return packer.absolute_links(text, REPOSITORY, HERE.relative_to(REPOSITORY).as_posix(), ADDRESS)


def digest(data):
    return "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()


def contents(version):
    built = HERE / NAME / "labextension"
    if not (built / "package.json").exists():
        sys.exit(f"{built} is not built: run `npm run build` in {HERE} first")
    if json.loads((built / "package.json").read_text())["version"] != version:
        sys.exit(f"{built} was built from another version: run `npm run build` again")
    made = (built / "package.json").stat().st_mtime
    sources = [*HERE.glob("src/*"), *HERE.glob("style/*"), *HERE.glob("schema/*"), HERE / "package.json",
               *(HERE.parent / "vscode" / "lib").glob("*.js")]
    newer = [str(path.relative_to(HERE.parent)) for path in sources if path.stat().st_mtime > made]
    if newer:
        sys.exit(f"{', '.join(newer)} changed since the extension was built: run `npm run build` again")
    data = f"{NAME}-{version}.data/data"
    files = {f"{NAME}/{name}": (HERE / NAME / name).read_bytes() for name in CODE}
    for path in sorted(built.rglob("*")):
        if path.is_file():
            files[f"{data}/share/jupyter/labextensions/{LAB_NAME}/{path.relative_to(built).as_posix()}"] = path.read_bytes()
    files[f"{data}/share/jupyter/labextensions/{LAB_NAME}/install.json"] = json.dumps({
        "packageManager": "python", "packageName": LAB_NAME,
        "uninstallInstructions": f"pip uninstall {LAB_NAME}"}, indent=2).encode() + b"\n"
    files[f"{data}/etc/jupyter/jupyter_server_config.d/{NAME}.json"] = \
        (HERE / "jupyter-config" / "server-config" / f"{NAME}.json").read_bytes()
    info = f"{NAME}-{version}.dist-info"
    classifiers = "".join(f"Classifier: {classifier}\n" for classifier in CLASSIFIERS)
    files[f"{info}/METADATA"] = (f"""Metadata-Version: 2.4
Name: {LAB_NAME}
Version: {version}
Summary: QBuddy in JupyterLab: its findings marked in the cells, its cards, edits and jobs in a side panel
Keywords: quantum,qiskit,jupyter,jupyterlab,jupyterlab-extension
Project-URL: Homepage, {ADDRESS}
Project-URL: Getting started, {ADDRESS}/blob/main/docs/getting-started.md
Project-URL: Source, {ADDRESS}/tree/main/editors/jupyterlab
Project-URL: Issues, {ADDRESS}/issues
{classifiers}License-Expression: Apache-2.0
License-File: LICENSE
Requires-Python: >=3.9
Requires-Dist: jupyter_server>=2.0,<3
Requires-Dist: jupyterlab>=4.5,<5
Description-Content-Type: text/markdown

""" + absolute_links((HERE / "README.md").read_text())).encode()
    files[f"{info}/WHEEL"] = b"Wheel-Version: 1.0\nGenerator: qbuddy package.py\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
    files[f"{info}/licenses/LICENSE"] = (REPOSITORY / "LICENSE").read_bytes()
    record = [f"{path},{digest(data)},{len(data)}" for path, data in files.items()]
    files[f"{info}/RECORD"] = ("\n".join(record + [f"{info}/RECORD,,"]) + "\n").encode()
    return files


def main():
    version = json.loads((HERE / "package.json").read_text())["version"]
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / f"{NAME}-{version}-py3-none-any.whl"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as wheel:
        for path, data in contents(version).items():
            entry = zipfile.ZipInfo(path, WHEN)
            entry.external_attr = 0o644 << 16
            entry.compress_type = zipfile.ZIP_DEFLATED
            wheel.writestr(entry, data)
    print(out)


if __name__ == "__main__":
    main()
