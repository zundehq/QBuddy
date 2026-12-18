#!/usr/bin/env python3
"""The packer's tests: what the wheel holds, its metadata for PyPI, and its record; and QBuddy inside it, installed by
pip into an environment of its own, where its `qbuddy` command runs it.

    python3 -I editors/jupyterlab/tests/test_package.py

The wheel holds the page's part as `npm run build` made it, so these are skipped, and say why, when it is not built.
zunde, here, is a stand-in for what `bin/qbuddy zunde dist` makes (editors/vscode/test/standin_dist.py).
"""
import base64
import email.parser
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
EXTENSION = HERE.parent
REPOSITORY = EXTENSION.parents[1]
spec = importlib.util.spec_from_file_location("package", EXTENSION / "package.py")
package = importlib.util.module_from_spec(spec)
spec.loader.exec_module(package)
VERSION = json.loads((EXTENSION / "package.json").read_text())["version"]
sys.path.insert(0, str(REPOSITORY / "editors" / "vscode" / "test"))
import standin_dist  # noqa: E402

STANDIN = None


def setUpModule():
    global STANDIN
    STANDIN = Path(tempfile.mkdtemp(prefix="qbuddy-standin-"))
    standin_dist.make(STANDIN / "dist")
    os.environ["QBUDDY_ZUNDE_DIST"] = str(STANDIN / "dist")


def tearDownModule():
    os.environ.pop("QBUDDY_ZUNDE_DIST", None)
    shutil.rmtree(STANDIN, ignore_errors=True)


def contents():
    try:
        return package.contents(VERSION, package.vscode_packer().zunde_dist())
    except SystemExit as stopped:
        raise unittest.SkipTest(f"the wheel cannot be packed here: {stopped}")


class TheWheel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files = contents()
        cls.info = f"qbuddy_jupyterlab-{VERSION}.dist-info"
        cls.metadata = email.parser.Parser().parsestr(cls.files[f"{cls.info}/METADATA"].decode())

    def test_its_metadata_is_what_pypi_shows(self):
        metadata = self.metadata
        self.assertEqual(metadata["Metadata-Version"], "2.4")
        self.assertEqual(metadata["Name"], "qbuddy-jupyterlab")
        self.assertEqual(metadata["Version"], VERSION)
        self.assertEqual(metadata["License-Expression"], "Apache-2.0")
        self.assertEqual(metadata["License-File"], "LICENSE")
        self.assertEqual(metadata.get_all("Classifier"), package.CLASSIFIERS)
        self.assertFalse([c for c in package.CLASSIFIERS if c.startswith("License ::")],
                         "PyPI refuses a licence classifier beside License-Expression")
        self.assertEqual(metadata["Description-Content-Type"], "text/markdown")
        self.assertEqual(metadata["Requires-Python"], ">=3.11", "QBuddy itself needs Python 3.11")
        urls = dict(url.split(", ", 1) for url in metadata.get_all("Project-URL"))
        self.assertEqual(urls["Getting started"], f"{package.ADDRESS}/blob/main/docs/getting-started.md")

    def test_its_description_is_the_readme_with_every_link_absolute(self):
        description = self.metadata.get_payload()
        self.assertTrue(description.startswith("# QBuddy for JupyterLab\n"))
        links = re.findall(r"\]\(([^)\s]+)\)", description)
        self.assertTrue(links)
        self.assertEqual([link for link in links if not link.startswith(("https://", "#"))], [])

    def test_it_holds_both_parts_the_setting_and_the_licence(self):
        data = f"qbuddy_jupyterlab-{VERSION}.data/data"
        names = set(self.files)
        for name in package.CODE:
            self.assertIn(f"qbuddy_jupyterlab/{name}", names)
        self.assertIn(f"{data}/share/jupyter/labextensions/qbuddy-jupyterlab/package.json", names)
        self.assertIn(f"{data}/share/jupyter/labextensions/qbuddy-jupyterlab/install.json", names)
        self.assertIn(f"{data}/etc/jupyter/jupyter_server_config.d/qbuddy_jupyterlab.json", names)
        self.assertIn(f"{self.info}/licenses/LICENSE", names)
        outside = [name for name in names if not name.startswith(("qbuddy_jupyterlab/", data + "/", self.info + "/"))]
        self.assertEqual(outside, [])

    def test_it_holds_qbuddy_as_vs_codes_extension_does_and_its_command(self):
        packer = package.vscode_packer()
        inside = {name[len("qbuddy_jupyterlab/qbuddy/"):] for name in self.files
                  if name.startswith("qbuddy_jupyterlab/qbuddy/")}
        zunde = {name for name in inside if name.startswith("zunde-dist/")}
        self.assertEqual(inside - zunde, set(packer.bundle()) | {".bundled"})
        # zunde, as VS Code's extension carries it: the files its manifest names, and the manifest.
        manifest = json.loads(self.files["qbuddy_jupyterlab/qbuddy/zunde-dist/MANIFEST.json"])
        self.assertEqual(zunde, {f"zunde-dist/{name}" for name in manifest["files"]} | {"zunde-dist/MANIFEST.json"})
        self.assertEqual(manifest["zunde"], packer.pinned())
        for name, digest in manifest["files"].items():
            self.assertEqual(hashlib.sha256(self.files[f"qbuddy_jupyterlab/qbuddy/zunde-dist/{name}"]).hexdigest(),
                             digest, name)
        self.assertFalse([name for name in package.contents(VERSION) if "zunde-dist" in name], "none unless given")
        for name in ("bin/qbuddy", "host/qbuddy/cli.py", "host/qbuddy/doctor.py", "worker/qbuddy_worker/__init__.py",
                     "sandbox/Containerfile", "sandbox/effective-policy.yaml", "tour/3_no_measurement.ipynb", "LICENSE"):
            self.assertIn(name, inside)
        self.assertFalse([name for name in inside if "__pycache__" in name or name.endswith(".pyc")])
        self.assertEqual(self.files[f"{self.info}/entry_points.txt"].decode(),
                         "[console_scripts]\nqbuddy = qbuddy_jupyterlab.launcher:main\n")

    def test_its_record_names_every_file_by_its_digest_and_size(self):
        lines = self.files[f"{self.info}/RECORD"].decode().splitlines()
        record = {path: (digest, size) for path, digest, size in (line.split(",") for line in lines)}
        self.assertEqual(record.pop(f"{self.info}/RECORD"), ("", ""))
        self.assertEqual(set(record), set(self.files) - {f"{self.info}/RECORD"})
        for path, (digest, size) in record.items():
            data = self.files[path]
            expected = "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
            self.assertEqual((digest, int(size)), (expected, len(data)), path)

    def test_the_same_files_make_the_same_wheel(self):
        made = []
        for _ in range(2):
            with tempfile.TemporaryDirectory() as folder:
                out = Path(folder) / f"qbuddy_jupyterlab-{VERSION}-py3-none-any.whl"
                with unittest.mock.patch("sys.argv", ["package.py", str(out)]), \
                        unittest.mock.patch("sys.stdout", io.StringIO()):
                    package.main()
                made.append(out.read_bytes())
        self.assertEqual(made[0], made[1])
        with zipfile.ZipFile(io.BytesIO(made[0])) as wheel:
            self.assertIsNone(wheel.testzip())


class TheQBuddyInside(unittest.TestCase):
    """The wheel, installed by pip with nothing else into a Python environment of its own."""

    @classmethod
    def setUpClass(cls):
        contents()
        cls.folder = Path(tempfile.mkdtemp(prefix="qbuddy-wheel-"))
        wheel = cls.folder / f"qbuddy_jupyterlab-{VERSION}-py3-none-any.whl"
        with unittest.mock.patch("sys.argv", ["package.py", str(wheel)]), \
                unittest.mock.patch("sys.stdout", io.StringIO()):
            package.main()
        # pip is the JupyterLab environment's, installing into a new environment with nothing else in it.
        pip = Path(os.environ.get("QBUDDY_JUPYTER_VENV") or Path.home() / ".cache" / "qbuddy" / "jupyterlab-venv")
        if not (pip / "bin" / "python").exists():
            shutil.rmtree(cls.folder, ignore_errors=True)
            raise unittest.SkipTest(f"no pip to install the wheel with: no Python environment at {pip}")
        cls.env = cls.folder / "env"
        subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(cls.env)], check=True)
        subprocess.run([str(pip / "bin" / "python"), "-m", "pip", "--python", str(cls.env / "bin" / "python"),
                        "install", "-q", "--no-deps", "--no-index", "--disable-pip-version-check", str(wheel)],
                       check=True)
        found = subprocess.run([str(cls.env / "bin" / "python"), "-I", "-c",
                                "import qbuddy_jupyterlab, os; print(os.path.dirname(qbuddy_jupyterlab.__file__))"],
                               capture_output=True, text=True, check=True)
        cls.package = Path(found.stdout.strip())

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.folder, ignore_errors=True)

    def qbuddy(self, *args, **environment):
        return subprocess.run([str(self.env / "bin" / "qbuddy"), *args], capture_output=True, text=True, timeout=60,
                              env={**os.environ, **environment})

    def test_its_qbuddy_command_runs_the_qbuddy_inside_and_names_the_same_image(self):
        sys.path.insert(0, str(REPOSITORY / "host"))
        from qbuddy import image
        said = self.qbuddy("image", "name")
        self.assertEqual(said.returncode, 0, said.stderr)
        self.assertEqual(said.stdout.strip(), image.name())

    def test_the_server_part_runs_the_qbuddy_inside(self):
        said = subprocess.run([str(self.env / "bin" / "python"), "-I", "-c",
                               "from qbuddy_jupyterlab import launcher; print(launcher.command()[-1])"],
                              capture_output=True, text=True, check=True)
        self.assertEqual(said.stdout.strip(), str(self.package / "qbuddy" / "host"))
        self.assertTrue((self.package / "qbuddy" / ".bundled").is_file())

    def test_only_the_launcher_and_zundes_two_programs_inside_may_be_run(self):
        inside = self.package / "qbuddy"
        runnable = sorted(str(p.relative_to(inside)) for p in inside.rglob("*")
                          if p.is_file() and p.stat().st_mode & 0o100)
        self.assertEqual(runnable, ["bin/qbuddy", "zunde-dist/bin/gateway", "zunde-dist/bin/session-runner"])

    def test_it_uses_the_zunde_that_came_with_it_with_no_checkout_anywhere(self):
        code = ("from qbuddy import zunde; print(zunde.uses_dist()); print(zunde.check()); "
                "print(zunde.program('gateway'))")
        cache = self.folder / "cache"
        cache.mkdir(mode=0o700, exist_ok=True)
        environment = {k: v for k, v in os.environ.items() if k != "QBUDDY_ZUNDE"}
        said = subprocess.run([str(self.env / "bin" / "python"), "-I", "-c",
                               f"import sys; sys.path.insert(0, sys.argv[1]); {code}",
                               str(self.package / "qbuddy" / "host")], capture_output=True, text=True,
                              env={**environment, "HOME": str(self.folder), "XDG_CACHE_HOME": str(cache)})
        self.assertEqual(said.returncode, 0, said.stderr)
        used, commit, gateway = said.stdout.split()
        self.assertEqual((used, commit), ("True", package.vscode_packer().pinned()))
        self.assertEqual(subprocess.run([gateway], capture_output=True, text=True).stdout.strip(),
                         "a stand-in for zunde's gateway")
        self.assertTrue(gateway.startswith(str(cache)))

    def test_it_looks_for_zunde_at_home_and_where_qbuddy_zunde_names(self):
        code = "from qbuddy import zunde; print(zunde.checkout())"
        python = [str(self.env / "bin" / "python"), "-I", "-c", f"import sys; sys.path.insert(0, sys.argv[1]); {code}",
                  str(self.package / "qbuddy" / "host")]
        environment = {k: v for k, v in os.environ.items() if k != "QBUDDY_ZUNDE"}
        said = subprocess.run(python, capture_output=True, text=True, env={**environment, "HOME": "/home/someone"})
        self.assertEqual(said.stdout.strip(), "/home/someone/zunde", said.stderr)
        said = subprocess.run(python, capture_output=True, text=True, env={**environment, "QBUDDY_ZUNDE": "/z"})
        self.assertEqual(said.stdout.strip(), "/z", said.stderr)


if __name__ == "__main__":
    unittest.main()
