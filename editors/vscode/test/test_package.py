#!/usr/bin/env python3
"""The packer's tests: what the .vsix holds, its manifest, and the README's links.

    python3 -I editors/vscode/test/test_package.py
"""
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
import unittest.mock
import zipfile
import xml.dom.minidom
from pathlib import Path

HERE = Path(__file__).resolve().parent
EXTENSION = HERE.parent
spec = importlib.util.spec_from_file_location("package", EXTENSION / "package.py")
package = importlib.util.module_from_spec(spec)
spec.loader.exec_module(package)

ADDRESS = "https://github.com/owner/name"


class TheReadmesLinks(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        (self.root / "docs").mkdir()
        (self.root / "docs" / "guide.md").write_text("guide\n")
        (self.root / "editors" / "vscode").mkdir(parents=True)
        (self.root / "TELEMETRY.md").write_text("telemetry\n")

    def made(self, text):
        return package.absolute_links(text, self.root, "editors/vscode", ADDRESS)

    def test_a_link_to_a_file_of_the_repository_leads_to_it_on_github(self):
        self.assertEqual(self.made("[it](../../TELEMETRY.md) and [guide](../../docs/guide.md#start)"),
                         f"[it]({ADDRESS}/blob/main/TELEMETRY.md) and [guide]({ADDRESS}/blob/main/docs/guide.md#start)")

    def test_a_link_to_a_folder_leads_to_the_folder(self):
        self.assertEqual(self.made("[docs](../../docs)"), f"[docs]({ADDRESS}/tree/main/docs)")

    def test_a_picture_leads_to_the_file_itself_so_that_it_is_shown(self):
        (self.root / "editors" / "vscode" / "a.png").write_bytes(b"png")
        self.assertEqual(self.made("![a](a.png) and [a](a.png)"),
                         f"![a]({ADDRESS}/raw/main/editors/vscode/a.png) and [a]({ADDRESS}/blob/main/editors/vscode/a.png)")

    def test_a_badge_a_link_around_a_picture_is_made_absolute_both_ways(self):
        (self.root / "editors" / "vscode" / "a.svg").write_bytes(b"svg")
        self.assertEqual(self.made("[![licence](https://img.example/x)](../../TELEMETRY.md) [![a](a.svg)](../../docs)"),
                         f"[![licence](https://img.example/x)]({ADDRESS}/blob/main/TELEMETRY.md) "
                         f"[![a]({ADDRESS}/raw/main/editors/vscode/a.svg)]({ADDRESS}/tree/main/docs)")

    def test_links_to_the_web_and_within_the_page_are_kept(self):
        text = "[web](https://example.org/x) [mail](mailto:a@example.org) [here](#telemetry)"
        self.assertEqual(self.made(text), text)

    def test_a_link_to_a_file_the_checkout_does_not_hold_stops_the_packing(self):
        with self.assertRaises(SystemExit) as stopped:
            self.made("[decision](../../docs/decisions/0001.md)")
        self.assertIn("does not hold", str(stopped.exception))

    def test_a_link_outside_the_repository_stops_the_packing(self):
        with self.assertRaises(SystemExit) as stopped:
            self.made("[out](../../../elsewhere.md)")
        self.assertIn("outside the repository", str(stopped.exception))


class ThePackage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.json = json.loads((EXTENSION / "package.json").read_text())
        cls.entries = package.contents(cls.json)

    def test_it_holds_the_extension_its_icon_readme_and_licence_and_qbuddy_and_nothing_else(self):
        self.assertEqual(sorted(e for e in self.entries if not e.startswith("extension/qbuddy/")), sorted([
            "[Content_Types].xml", "extension.vsixmanifest", "extension/package.json", "extension/extension.js",
            "extension/lib/model.js", "extension/lib/present.js", "extension/lib/goalform.js", "extension/lib/install.js",
            "extension/walkthrough/machine.md", "extension/walkthrough/image.md", "extension/walkthrough/more.md",
            "extension/images/icon.png", "extension/images/tour.png", "extension/README.md", "extension/LICENSE.txt"]))
        bundled = sorted(e[len("extension/qbuddy/"):] for e in self.entries if e.startswith("extension/qbuddy/"))
        self.assertEqual(bundled, sorted([*package.bundle(), ".bundled"]))
        for needed in ("bin/qbuddy", "host/qbuddy/cli.py", "host/qbuddy/doctor.py", "sandbox/Containerfile",
                       "sandbox/requirements.txt", "sandbox/policy.yaml", "worker/qbuddy_worker/__init__.py",
                       "zunde/write_card.json", "companion/instructions.md", "tour/qbuddy.toml", "LICENSE"):
            self.assertIn(needed, bundled)
        self.assertEqual([e for e in bundled if "__pycache__" in e or e.endswith(".pyc")], [])

    def test_every_file_the_walkthrough_shows_is_in_the_package(self):
        steps = self.json["contributes"]["walkthroughs"][0]["steps"]
        shown = [step["media"].get("markdown") or step["media"].get("image") for step in steps]
        self.assertEqual([name for name in shown if f"extension/{name}" not in self.entries], [])
        commands = {c["command"] for c in self.json["contributes"]["commands"]}
        linked = {link for step in steps for link in re.findall(r"\(command:([\w.]+)\)", step["description"])}
        self.assertTrue(linked)
        self.assertEqual(linked - commands, set())

    def test_every_kind_of_file_has_its_content_type(self):
        listed = set(re.findall(r'Extension="([^"]+)"', self.entries["[Content_Types].xml"]))
        kinds = {Path(e).suffix.lower() for e in self.entries if e != "[Content_Types].xml"} - {""}
        self.assertEqual(listed, kinds)
        self.assertNotIn(package.OTHER, self.entries["[Content_Types].xml"])


    def test_the_icon_is_a_png_of_at_least_128_pixels_and_the_manifest_names_it(self):
        icon = self.entries["extension/images/icon.png"]
        self.assertEqual(icon[:8], b"\x89PNG\r\n\x1a\n", "the gallery takes no SVG icon")
        width, height = int.from_bytes(icon[16:20], "big"), int.from_bytes(icon[20:24], "big")
        self.assertEqual(width, height)
        self.assertGreaterEqual(width, 128)
        document = xml.dom.minidom.parseString(self.entries["extension.vsixmanifest"])
        self.assertEqual(document.getElementsByTagName("Icon")[0].firstChild.data, "extension/images/icon.png")
        assets = {a.getAttribute("Type"): a.getAttribute("Path") for a in document.getElementsByTagName("Asset")}
        self.assertEqual(assets["Microsoft.VisualStudio.Services.Icons.Default"], "extension/images/icon.png")

    def test_the_manifest_names_the_extension_as_package_json_does(self):
        document = xml.dom.minidom.parseString(self.entries["extension.vsixmanifest"])
        identity = document.getElementsByTagName("Identity")[0]
        self.assertEqual(identity.getAttribute("Id"), self.json["name"])
        self.assertEqual(identity.getAttribute("Version"), self.json["version"])
        self.assertEqual(identity.getAttribute("Publisher"), self.json["publisher"])
        text = lambda tag: document.getElementsByTagName(tag)[0].firstChild.data
        self.assertEqual(text("Tags"), ",".join(self.json["keywords"]))
        self.assertEqual(text("GalleryFlags"), "Public Preview" if self.json.get("preview") else "Public")
        properties = {p.getAttribute("Id"): p.getAttribute("Value") for p in document.getElementsByTagName("Property")}
        self.assertEqual(properties["Microsoft.VisualStudio.Services.Links.Support"], self.json["bugs"]["url"])
        self.assertTrue(properties["Microsoft.VisualStudio.Services.Links.Getstarted"].endswith(
            "/blob/main/docs/getting-started.md"))

    def test_every_link_in_the_packed_readme_is_absolute(self):
        links = re.findall(r"\]\(([^)\s]+)\)", self.entries["extension/README.md"])
        self.assertTrue(links)
        self.assertEqual([link for link in links if not link.startswith(("https://", "#"))], [])

    def test_the_same_files_make_the_same_package(self):
        made = []
        for _ in range(2):
            with tempfile.TemporaryDirectory() as folder:
                out = Path(folder) / "qbuddy.vsix"
                with unittest.mock.patch("sys.argv", ["package.py", str(out)]), \
                        unittest.mock.patch("sys.stdout", io.StringIO()):
                    package.main()
                made.append(out.read_bytes())
        self.assertEqual(made[0], made[1])
        with zipfile.ZipFile(io.BytesIO(made[0])) as vsix:
            self.assertIsNone(vsix.testzip())


class TheQBuddyInside(unittest.TestCase):
    """QBuddy as it comes in the package, unpacked as VS Code unpacks it: each file with the mode the package gives
    it."""

    @classmethod
    def setUpClass(cls):
        cls.folder = Path(tempfile.mkdtemp(prefix="qbuddy-unpacked-"))
        out = cls.folder / "qbuddy.vsix"
        with unittest.mock.patch("sys.argv", ["package.py", str(out)]), unittest.mock.patch("sys.stdout", io.StringIO()):
            package.main()
        with zipfile.ZipFile(out) as vsix:
            cls.modes = {i.filename: (i.external_attr >> 16) & 0o7777 for i in vsix.infolist()}
            for info in vsix.infolist():
                vsix.extract(info, cls.folder / "unpacked")
                os.chmod(cls.folder / "unpacked" / info.filename, (info.external_attr >> 16) & 0o777 or 0o644)
        cls.inside = cls.folder / "unpacked" / "extension" / "qbuddy"

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.folder, ignore_errors=True)

    def test_the_launcher_alone_may_be_run(self):
        self.assertEqual({name for name, mode in self.modes.items() if mode & 0o111}, {"extension/qbuddy/bin/qbuddy"})
        self.assertEqual(self.modes["extension/qbuddy/bin/qbuddy"], 0o755)
        self.assertEqual({mode for name, mode in self.modes.items() if name != "extension/qbuddy/bin/qbuddy"}, {0o644})

    def test_it_runs_and_names_the_same_sandbox_image_as_the_checkout(self):
        def named(launcher):
            done = subprocess.run([str(launcher), "image", "name"], capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr)
            return done.stdout.strip()
        self.assertEqual(named(self.inside / "bin" / "qbuddy"), named(EXTENSION.parents[1] / "bin" / "qbuddy"))

    def test_it_looks_for_zunde_at_home_and_where_qbuddy_zunde_names(self):
        def checkout(**environment):
            done = subprocess.run(["python3", "-I", "-c", "import sys; sys.path.insert(0, sys.argv[1]); "
                                   "from qbuddy import zunde; print(zunde.checkout())", str(self.inside / "host")],
                                  capture_output=True, text=True,
                                  env={**os.environ, "HOME": str(self.folder), "QBUDDY_ZUNDE": "", **environment})
            self.assertEqual(done.returncode, 0, done.stderr)
            return done.stdout.strip()
        self.assertEqual(checkout(), str(self.folder / "zunde"))
        self.assertEqual(checkout(QBUDDY_ZUNDE=str(self.folder / "elsewhere")), str(self.folder / "elsewhere"))


if __name__ == "__main__":
    unittest.main()
