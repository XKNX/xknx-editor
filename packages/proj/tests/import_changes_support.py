"""Copies of a ``.knxproj`` with a changed ``0.xml``, for the tests of the import."""

from __future__ import annotations

import re
import zipfile
from collections.abc import Callable
from pathlib import Path


def changed_copy(source: Path, dest: Path, change: Callable[[str], str]) -> Path:
    """``source`` with ``change`` made to its ``0.xml``."""
    with zipfile.ZipFile(source) as original, zipfile.ZipFile(dest, "w") as copy:
        for name in original.namelist():
            data = original.read(name)
            if name.endswith("/0.xml"):
                text = data.decode("utf-8")
                changed = change(text)
                assert changed != text
                data = changed.encode("utf-8")
            copy.writestr(name, data)
    return dest


def without_address(text: str, number: int) -> str:
    """``text`` without the group address with the id ``GA-number``."""
    return re.sub(rf'<GroupAddress Id="P-01D2-0_GA-{number}"[^>]*/>', "", text)
