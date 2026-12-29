"""The XML of an exported project, for the tests of what is written into it."""

from __future__ import annotations

import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path


def zero_xml(path: Path) -> ET.Element:
    """The root of the project's ``0.xml`` in the exported file ``path``."""
    with zipfile.ZipFile(path) as zf:
        return ET.fromstring(
            zf.read(next(n for n in zf.namelist() if n.endswith("/0.xml")))
        )


def local_name(element: ET.Element) -> str:
    """The tag without its namespace."""
    return element.tag.rsplit("}", 1)[-1]
