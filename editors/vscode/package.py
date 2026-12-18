#!/usr/bin/env python3
"""Packs the extension into a .vsix with nothing but the standard library: no npm, no network.

    python3 -I editors/vscode/package.py [OUT] [--without-zunde]
                                                   writes OUT, by default editors/vscode/qbuddy-VERSION.vsix

Then: code --install-extension qbuddy-VERSION.vsix

The package is what Microsoft's gallery of VS Code extensions takes, as `vsce package` would make it: the manifest
names the repository, its issues and the getting-started guide beside the extension's own fields, and the README's
links to other files of the repository are made links to them on GitHub, since the gallery shows the README on a page
of its own. A link to a file this checkout does not hold stops the packing: a package is made from a checkout of the
public repository, so that every link it holds leads somewhere. The icon is QBuddy's logo (assets/logo.svg), at 256 pixels.
The same files make the same package.

QBuddy itself comes inside the package, in its folder `qbuddy/`: the launcher, the host service, the worker and the
recipe of its image, what zunde's gateway is given, the companion's instructions and the tour, as the checkout holds
them (its files that git does not ignore), so that the extension runs the QBuddy it was made with. The launcher keeps
its mode, which VS Code keeps when it installs the package. The mark `qbuddy/.bundled` says that it came this way.

zunde comes inside it too, in `qbuddy/zunde-dist/` (decision 0029): its gateway and session runner, built from the
commit QBuddy is pinned to for Linux on x86-64, and the files its session image is built from, each named in
MANIFEST.json with its SHA-256. `bin/qbuddy zunde dist` makes that folder, from a checkout of zunde's, in QBuddy's
cache; QBUDDY_ZUNDE_DIST names another. It is not one of the checkout's files, so the same files and the same
zunde-dist make the same package. A file of it that is not as its manifest says stops the packing; so does having
none, unless --without-zunde asks for a package whose QBuddy looks for a checkout of zunde's at ~/zunde.
"""
import hashlib
import json
import os
import posixpath
import re
import subprocess
import sys
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

HERE = Path(__file__).resolve().parent
REPOSITORY = HERE.parents[1]
FILES = ["package.json", "extension.js", "lib/model.js", "lib/present.js", "lib/goalform.js", "lib/install.js",
         "lib/review.js", "walkthrough/machine.md", "walkthrough/image.md", "walkthrough/more.md"]
PICTURES = {"images/tour.png": "assets/vscode-tour.png"}   # in the package: from the repository
TYPES = {".json": "application/json", ".js": "application/javascript", ".md": "text/markdown", ".png": "image/png",
         ".txt": "text/plain", ".vsixmanifest": "text/xml", ".py": "text/x-python", ".mjs": "application/javascript",
         ".toml": "application/toml", ".yaml": "text/yaml", ".ipynb": "application/x-ipynb+json", ".sh": "text/x-sh",
         ".svg": "image/svg+xml", ".csv": "text/csv", ".gz": "application/gzip", ".zip": "application/zip",
         ".ts": "text/plain"}
OTHER = "application/octet-stream"   # the type of any other kind of file
BUNDLE = ["bin/qbuddy", "LICENSE", "host/qbuddy", "worker/qbuddy_worker", "sandbox", "zunde", "companion", "tour"]
BUNDLED = "extension/qbuddy"     # where QBuddy is in the package
MARK = (".bundled", "QBuddy, as it came inside an editor's extension. zunde came with it, in zunde-dist/, if that "
                    "folder is here; QBUDDY_ZUNDE names a checkout of zunde's to use instead, and with neither, "
                    "one is looked for at ~/zunde.\n")
ZUNDE = "zunde-dist"             # where zunde is in the QBuddy of the package: where its host looks for it
ZUNDE_MANIFEST = "MANIFEST.json"
WITHOUT_ZUNDE = "--without-zunde"
WHEN = (2026, 12, 14, 0, 0, 0)   # every file's time, so that the same files make the same package
BRANCH = "main"                  # the links lead to the files as they are on the repository's main branch
# A link or a picture; a link's text may be a picture, as a badge's is.
LINK = re.compile(r"(!?\[(?:[^\][]|!\[[^\]]*\]\([^)\s]+\))*\]\()([^)\s]+)(\))")


def web(package):
    """The repository's address on the web, from package.json: https://github.com/OWNER/NAME."""
    url = package["repository"]["url"]
    if not url.startswith("https://github.com/"):
        sys.exit(f"repository.url in package.json is {url!r}: the links are made for a repository on GitHub")
    return url.removesuffix(".git").rstrip("/")


def absolute_links(text, root, directory, address):
    """TEXT, a document of DIRECTORY in the checkout ROOT, with each link to a file of the repository made a link
    to that file at ADDRESS on GitHub: a picture to the file itself (raw), so that a page showing the README, such as
    the extension's page or PyPI's, shows it. Links that already name a scheme, and links within the page, are kept."""
    def made(match):
        head, target = LINK.sub(made, match.group(1)), match.group(2)   # the head: a badge's picture made absolute
        if re.match(r"[A-Za-z][A-Za-z0-9+.-]*:", target) or target.startswith("#"):
            return head + target + match.group(3)
        path, _, fragment = target.partition("#")
        resolved = posixpath.normpath(posixpath.join(directory, path))
        if resolved == ".." or resolved.startswith("../") or posixpath.isabs(resolved):
            sys.exit(f"the link {target!r} in {directory}/README.md leads outside the repository")
        if not (root / resolved).exists():
            sys.exit(f"the link {target!r} in {directory}/README.md leads to {resolved}, which this checkout "
                     "does not hold: pack from a checkout of the public repository")
        kind = "raw" if match.group(1).startswith("!") else "tree" if (root / resolved).is_dir() else "blob"
        return f"{head}{address}/{kind}/{BRANCH}/{resolved}{'#' + fragment if fragment else ''}{match.group(3)}"
    return LINK.sub(made, text)


def manifest(package):
    def attr(value):
        return quoteattr(str(value))
    address = web(package)
    links = {
        "Source": f"{address}.git",
        "Getstarted": f"{address}/blob/{BRANCH}/docs/getting-started.md",
        "GitHub": f"{address}.git",
        "Support": package["bugs"]["url"],
        "Learn": package["homepage"],
    }
    properties = "".join(f'\n      <Property Id="Microsoft.VisualStudio.Services.Links.{name}" Value={attr(value)} />'
                         for name, value in links.items())
    flags = "Public Preview" if package.get("preview") else "Public"
    icon = f"extension/{package['icon']}" if package.get("icon") else None
    icons = (f'{chr(10)}    <Asset Type="Microsoft.VisualStudio.Services.Icons.Default" Path={attr(icon)} Addressable="true" />'
             if icon else "")
    return f"""<?xml version="1.0" encoding="utf-8"?>
<PackageManifest Version="2.0.0" xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011" xmlns:d="http://schemas.microsoft.com/developer/vsx-schema-design/2011">
  <Metadata>
    <Identity Language="en-US" Id={attr(package["name"])} Version={attr(package["version"])} Publisher={attr(package["publisher"])} />
    <DisplayName>{escape(package["displayName"])}</DisplayName>
    <Description xml:space="preserve">{escape(package["description"])}</Description>
    <Tags>{escape(",".join(package.get("keywords", [])))}</Tags>
    <Categories>{escape(",".join(package.get("categories", [])))}</Categories>
    <GalleryFlags>{flags}</GalleryFlags>
    <Properties>
      <Property Id="Microsoft.VisualStudio.Code.Engine" Value={attr(package["engines"]["vscode"])} />
      <Property Id="Microsoft.VisualStudio.Code.ExtensionDependencies" Value="" />
      <Property Id="Microsoft.VisualStudio.Code.ExtensionPack" Value="" />
      <Property Id="Microsoft.VisualStudio.Code.ExtensionKind" Value="workspace" />
      <Property Id="Microsoft.VisualStudio.Code.LocalizedLanguages" Value="" />
      <Property Id="Microsoft.VisualStudio.Code.EnabledApiProposals" Value="" />
      <Property Id="Microsoft.VisualStudio.Code.ExecutesCode" Value="true" />{properties}
      <Property Id="Microsoft.VisualStudio.Services.GitHubFlavoredMarkdown" Value="true" />
      <Property Id="Microsoft.VisualStudio.Services.Content.Pricing" Value="Free" />
    </Properties>
    <License>extension/LICENSE.txt</License>{f"{chr(10)}    <Icon>{icon}</Icon>" if icon else ""}
  </Metadata>
  <Installation>
    <InstallationTarget Id="Microsoft.VisualStudio.Code" />
  </Installation>
  <Dependencies />
  <Assets>
    <Asset Type="Microsoft.VisualStudio.Code.Manifest" Path="extension/package.json" Addressable="true" />
    <Asset Type="Microsoft.VisualStudio.Services.Content.Details" Path="extension/README.md" Addressable="true" />
    <Asset Type="Microsoft.VisualStudio.Services.Content.License" Path="extension/LICENSE.txt" Addressable="true" />{icons}
  </Assets>
</PackageManifest>
"""


def bundle():
    """QBuddy's files to bundle, by their paths in the checkout, in order: those under BUNDLE that git does not
    ignore, without Python's caches."""
    listed = subprocess.run(["git", "-C", str(REPOSITORY), "ls-files", "--cached", "--others", "--exclude-standard",
                             "-z", "--", *BUNDLE], capture_output=True, check=True).stdout.decode().split("\0")
    return sorted({name for name in listed if name and "__pycache__" not in name.split("/")
                   and not name.endswith(".pyc") and (REPOSITORY / name).is_file()})


def pinned():
    """zunde's commit that QBuddy is pinned to, as its host names it."""
    found = re.search(r'^PINNED = "([0-9a-f]{40})"$', (REPOSITORY / "host" / "qbuddy" / "zunde.py").read_text(), re.M)
    if not found:
        sys.exit("host/qbuddy/zunde.py does not say which commit of zunde's QBuddy is pinned to")
    return found.group(1)


def zunde_dist(folder=None):
    """zunde as it comes inside a package: {its path under ZUNDE: its bytes}, the manifest among them. FOLDER: what
    `bin/qbuddy zunde dist` made; by default where QBUDDY_ZUNDE_DIST names, or QBuddy's cache. The packing stops if
    it is not there, is for another commit than QBuddy is pinned to, or holds a file that is not as its manifest says
    or that its manifest does not name."""
    commit = pinned()
    cache = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    folder = Path(folder or os.environ.get("QBUDDY_ZUNDE_DIST") or cache / "qbuddy" / "zunde-dist" / commit[:7])
    try:
        raw = (folder / ZUNDE_MANIFEST).read_bytes()
        manifest = json.loads(raw)
        named = dict(manifest["files"])
    except (OSError, ValueError, KeyError, TypeError):
        sys.exit(f"zunde is not made for the package in {folder}: run `bin/qbuddy zunde dist`, or pack with "
                 f"{WITHOUT_ZUNDE}")
    if manifest.get("zunde") != commit:
        sys.exit(f"{folder} holds zunde at {str(manifest.get('zunde'))[:7]}, and QBuddy is pinned to {commit[:7]}: "
                 "run `bin/qbuddy zunde dist` again")
    there = {path.relative_to(folder).as_posix() for path in folder.rglob("*") if path.is_file()} - {ZUNDE_MANIFEST}
    if there != set(named):
        sys.exit(f"{folder} does not hold exactly the files its manifest names: "
                 f"{', '.join(sorted(there ^ set(named))[:5])}")
    files = {}
    for name, wanted in sorted(named.items()):
        data = (folder / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != wanted:
            sys.exit(f"{folder / name} is not the file its manifest names: run `bin/qbuddy zunde dist` again")
        files[name] = data
    files[ZUNDE_MANIFEST] = raw
    return files


def executable(path, bundled=BUNDLED):
    """Whether the entry PATH of the package is a file its owner may run: one of the checkout's that is so, or one of
    zunde's two programs. BUNDLED: where QBuddy is in the package."""
    if not path.startswith(bundled + "/"):
        return False
    if path.startswith(f"{bundled}/{ZUNDE}/bin/"):
        return True
    source = REPOSITORY / path[len(bundled) + 1:]
    return source.is_file() and bool(source.stat().st_mode & 0o100)


def content_types(paths):
    """The package's list of content types: one for each kind of file in it."""
    kinds = sorted({posixpath.splitext(p)[1].lower() for p in paths} - {""})
    types = "".join(f'<Default Extension="{suffix}" ContentType="{TYPES.get(suffix, OTHER)}"/>' for suffix in kinds)
    return ('<?xml version="1.0" encoding="utf-8"?>\n<Types xmlns='
            f'"http://schemas.openxmlformats.org/package/2006/content-types">{types}</Types>\n')


def contents(package, zunde=None):
    """Each entry of the package, by its path in it, in order. ZUNDE: what zunde_dist() gave, to come inside it; None
    for a package without."""
    readme = absolute_links((HERE / "README.md").read_text(), REPOSITORY,
                            HERE.relative_to(REPOSITORY).as_posix(), web(package))
    files = {"[Content_Types].xml": None, "extension.vsixmanifest": manifest(package)}
    for name in FILES:
        files[f"extension/{name}"] = (HERE / name).read_bytes()
    if package.get("icon"):
        files[f"extension/{package['icon']}"] = (HERE / package["icon"]).read_bytes()
    for name, source in PICTURES.items():
        files[f"extension/{name}"] = (REPOSITORY / source).read_bytes()
    files["extension/README.md"] = readme
    files["extension/LICENSE.txt"] = (REPOSITORY / "LICENSE").read_bytes()
    for name in bundle():
        files[f"{BUNDLED}/{name}"] = (REPOSITORY / name).read_bytes()
    files[f"{BUNDLED}/{MARK[0]}"] = MARK[1]
    for name, data in (zunde or {}).items():
        files[f"{BUNDLED}/{ZUNDE}/{name}"] = data
    files["[Content_Types].xml"] = content_types([path for path in files if path != "[Content_Types].xml"])
    return files


def arguments(given, usage):
    """(OUT or None, whether zunde is packed). Anything else stops the packing with how it is used: a misspelt
    option would otherwise be taken for OUT, and name a package with zunde in it."""
    named = [argument for argument in given if argument != WITHOUT_ZUNDE]
    if len(named) > 1 or any(argument.startswith("-") for argument in named):
        sys.exit(f"usage: {usage} [OUT] [{WITHOUT_ZUNDE}]")
    return (Path(named[0]) if named else None), WITHOUT_ZUNDE not in given


def main():
    package = json.loads((HERE / "package.json").read_text())
    out, with_zunde = arguments(sys.argv[1:], "python3 -I editors/vscode/package.py")
    out = out or HERE / f"{package['name']}-{package['version']}.vsix"
    entries = contents(package, zunde_dist() if with_zunde else None)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as vsix:
        for path, data in entries.items():
            entry = zipfile.ZipInfo(path, WHEN)
            entry.compress_type = zipfile.ZIP_DEFLATED
            entry.external_attr = (0o100755 if executable(path) else 0o100644) << 16
            vsix.writestr(entry, data)
    print(out)


if __name__ == "__main__":
    main()
