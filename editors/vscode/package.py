#!/usr/bin/env python3
"""Packs the extension into a .vsix with nothing but the standard library: no npm, no network.

    python3 -I editors/vscode/package.py [OUT]     writes OUT, by default editors/vscode/qbuddy-VERSION.vsix

Then: code --install-extension qbuddy-VERSION.vsix

The package is what Microsoft's gallery of VS Code extensions takes, as `vsce package` would make it: the manifest
names the repository, its issues and the getting-started guide beside the extension's own fields, and the README's
links to other files of the repository are made links to them on GitHub, since the gallery shows the README on a page
of its own. A link to a file this checkout does not hold stops the packing: a package is made from a checkout of the
public repository, so that every link it holds leads somewhere. The icon is QBuddy's logo (assets/logo.svg), at 256 pixels.
The same files make the same package.
"""
import json
import posixpath
import re
import sys
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

HERE = Path(__file__).resolve().parent
REPOSITORY = HERE.parents[1]
FILES = ["package.json", "extension.js", "lib/model.js", "lib/present.js", "lib/goalform.js"]
TYPES = {".json": "application/json", ".js": "application/javascript", ".md": "text/markdown", ".png": "image/png",
         ".txt": "text/plain", ".vsixmanifest": "text/xml"}
WHEN = (2026, 12, 14, 0, 0, 0)   # every file's time, so that the same files make the same package
BRANCH = "main"                  # the links lead to the files as they are on the repository's main branch
LINK = re.compile(r"(!?\[[^\]]*\]\()([^)\s]+)(\))")


def web(package):
    """The repository's address on the web, from package.json: https://github.com/OWNER/NAME."""
    url = package["repository"]["url"]
    if not url.startswith("https://github.com/"):
        sys.exit(f"repository.url in package.json is {url!r}: the links are made for a repository on GitHub")
    return url.removesuffix(".git").rstrip("/")


def absolute_links(text, root, directory, address):
    """TEXT, a document of DIRECTORY in the checkout ROOT, with each link to a file of the repository made a link
    to that file at ADDRESS on GitHub. Links that already name a scheme, and links within the page, are kept."""
    def made(match):
        target = match.group(2)
        if re.match(r"[A-Za-z][A-Za-z0-9+.-]*:", target) or target.startswith("#"):
            return match.group(0)
        path, _, fragment = target.partition("#")
        resolved = posixpath.normpath(posixpath.join(directory, path))
        if resolved == ".." or resolved.startswith("../") or posixpath.isabs(resolved):
            sys.exit(f"the link {target!r} in {directory}/README.md leads outside the repository")
        if not (root / resolved).exists():
            sys.exit(f"the link {target!r} in {directory}/README.md leads to {resolved}, which this checkout "
                     "does not hold: pack from a checkout of the public repository")
        kind = "tree" if (root / resolved).is_dir() else "blob"
        return f"{match.group(1)}{address}/{kind}/{BRANCH}/{resolved}{'#' + fragment if fragment else ''}{match.group(3)}"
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


def contents(package):
    """Each entry of the package, by its path in it, in order."""
    types = "".join(f'<Default Extension="{suffix}" ContentType="{kind}"/>' for suffix, kind in TYPES.items())
    readme = absolute_links((HERE / "README.md").read_text(), REPOSITORY,
                            HERE.relative_to(REPOSITORY).as_posix(), web(package))
    files = {
        "[Content_Types].xml": '<?xml version="1.0" encoding="utf-8"?>\n<Types xmlns='
                               f'"http://schemas.openxmlformats.org/package/2006/content-types">{types}</Types>\n',
        "extension.vsixmanifest": manifest(package),
    }
    for name in FILES:
        files[f"extension/{name}"] = (HERE / name).read_bytes()
    if package.get("icon"):
        files[f"extension/{package['icon']}"] = (HERE / package["icon"]).read_bytes()
    files["extension/README.md"] = readme
    files["extension/LICENSE.txt"] = (REPOSITORY / "LICENSE").read_bytes()
    return files


def main():
    package = json.loads((HERE / "package.json").read_text())
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE / f"{package['name']}-{package['version']}.vsix"
    entries = contents(package)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as vsix:
        for path, data in entries.items():
            entry = zipfile.ZipInfo(path, WHEN)
            entry.compress_type = zipfile.ZIP_DEFLATED
            entry.external_attr = 0o644 << 16
            vsix.writestr(entry, data)
    print(out)


if __name__ == "__main__":
    main()
