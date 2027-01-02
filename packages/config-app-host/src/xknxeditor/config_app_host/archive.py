"""Read a plain project archive without extracting to disk."""

import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree as ET

from xknxeditor.proj.core.project_secrets import CONFIG_SECRET_ATTRIBUTES


class SecretInProject(ValueError):
    """The app returned a secret or sealed token."""


@dataclass(frozen=True)
class Archive:
    pid: str
    files: dict[str, bytes] = field(repr=False)

    def xml(self, name: str) -> ET.Element:
        return self.read_xml(f"{self.pid}/{name}.xml")

    def read_xml(self, path: str) -> ET.Element:
        root = ET.fromstring(self.files[path])
        if any(
            key.rpartition("}")[2] in CONFIG_SECRET_ATTRIBUTES or "enc1:" in value
            for element in root.iter()
            for key, value in element.items()
        ) or any("enc1:" in text for text in root.itertext()):
            raise SecretInProject("Secret in project XML")
        return root


def _names(archive: zipfile.ZipFile) -> list[str]:
    files = [item.filename for item in archive.infolist() if not item.is_dir()]
    if len(set(n.casefold() for n in files)) != len(files) or any(
        "\\" in n or any(part in {"", ".", ".."} for part in n.split("/"))
        for n in files
    ):
        raise ValueError("Ambiguous archive member")
    return files


def read_archive(path: Path) -> Archive:
    with zipfile.ZipFile(path) as archive:
        files = {name: archive.read(name) for name in _names(archive)}
    if any(b"enc1:" in data or "enc1:" in name for name, data in files.items()):
        raise SecretInProject("Secret in project")
    projects = {
        name.split("/")[0] for name in files if name.startswith("P-") and "/" in name
    }
    if len(projects) != 1 or any(re.fullmatch(r"P-[^/]+\.zip", n, re.I) for n in files):
        raise ValueError("Expected one plain project")
    result = Archive(projects.pop(), files)
    result.xml("0")
    result.xml("project")
    return result
