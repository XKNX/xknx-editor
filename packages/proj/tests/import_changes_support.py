"""Copies of a ``.knxproj`` with a changed ``0.xml`` or damaged product files, for the tests of the
import."""

from __future__ import annotations

import re
import zipfile
from collections.abc import Callable, Mapping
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


# Where a file in a ZIP is damaged: its packed data, or in its header the length of its name (what
# is read as its data then starts one octet too late) or the mark every header starts with.
DATA, NAME_LENGTH, SIGNATURE = "data", "name length", "signature"


def damaged_copy(
    source: Path,
    dest: Path,
    damaged: Mapping[str, str],
    *,
    added: Mapping[str, bytes] | None = None,
    compression: int = zipfile.ZIP_DEFLATED,
) -> Path:
    """``source`` with the files ``added``, and one octet changed in each file of ``damaged``, at
    the place it names."""
    with (
        zipfile.ZipFile(source) as original,
        zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as copy,
    ):
        for name in original.namelist():
            copy.writestr(name, original.read(name))
        for name, data in (added or {}).items():
            copy.writestr(name, data, compression)
    with zipfile.ZipFile(dest) as archive:
        infos = [archive.getinfo(name) for name in damaged]
    content = bytearray(dest.read_bytes())
    for info in infos:
        start = info.header_offset
        offset = {
            DATA: start + 30 + len(info.filename) + info.compress_size // 2,
            NAME_LENGTH: start + 26,
            SIGNATURE: start,
        }[damaged[info.filename]]
        content[offset] ^= 0x01
    dest.write_bytes(content)
    return dest
