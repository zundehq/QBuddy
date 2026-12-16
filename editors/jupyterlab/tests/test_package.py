#!/usr/bin/env python3
"""The packer's tests: what the wheel holds, its metadata for PyPI, and its record.

    python3 -I editors/jupyterlab/tests/test_package.py

The wheel holds the page's part as `npm run build` made it, so these are skipped, and say why, when it is not built.
"""
import base64
import email.parser
import hashlib
import importlib.util
import io
import json
import re
import tempfile
import unittest
import unittest.mock
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
EXTENSION = HERE.parent
spec = importlib.util.spec_from_file_location("package", EXTENSION / "package.py")
package = importlib.util.module_from_spec(spec)
spec.loader.exec_module(package)
VERSION = json.loads((EXTENSION / "package.json").read_text())["version"]


def contents():
    try:
        return package.contents(VERSION)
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


if __name__ == "__main__":
    unittest.main()
