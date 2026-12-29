"""A product and the next version of its application, for tests that compare devices."""

from __future__ import annotations

import zipfile
from pathlib import Path

from editor_mcp.tests.server_support import _FIXTURE

_NAME = "7072-21-5CC3"
# Another version of the same application, in a program and hardware of its own.
_NEWER = "7072-22-5CC3"
_HARDWARE = "H-8.20.2F.2F.205192.2000-0-O000A"
_NEWER_HARDWARE = "H-8.20.2F.2F.205192.2000-1-O000A"


def _newer_product(path: Path) -> Path:
    """The product with its application as the next version (22h instead of 21h)."""
    with zipfile.ZipFile(_FIXTURE) as source, zipfile.ZipFile(path, "w") as target:
        for name in source.namelist():
            data = source.read(name)
            for old, new in (
                (_NAME, _NEWER),
                (_HARDWARE, _NEWER_HARDWARE),
                ('ApplicationVersion="33"', 'ApplicationVersion="34"'),
            ):
                data = data.replace(old.encode(), new.encode())
            target.writestr(name.replace(_NAME, _NEWER), data)
    return path
