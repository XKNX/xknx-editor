"""Two product files of one hardware: the fixture product (white) and its black variant, made by
changing the ids of the product and the catalog item. Both have the same hardware program."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

FIXTURE = (
    Path(__file__).parents[3]
    / "packages/prod/tests/fixtures/gira_2gang_button_interface.knxprod"
)
HARDWARE = "M-0008_H-8.20.2F.2F.205192.2000-0-O000A"
PROGRAM = f"{HARDWARE}_HP-7072-21-5CC3-O000A"
WHITE, BLACK = f"{HARDWARE}_P-5192.2000", f"{HARDWARE}_P-5192.2001"
APP = "M-0008_A-7072-21-5CC3-O000A"
BLACK_NAME, BLACK_NUMBER = "Button interface, black", "5192 01"

_BLACK = (
    (b"_P-5192.2000", b"_P-5192.2001"),
    (b"_CI-5192.2000", b"_CI-5192.2001"),
    (b"Button interface, 2-gang Komfort", BLACK_NAME.encode()),
    (b'OrderNumber="5192 00"', f'OrderNumber="{BLACK_NUMBER}"'.encode()),
)


def white() -> bytes:
    return FIXTURE.read_bytes()


def black(*replacements: tuple[bytes, bytes]) -> bytes:
    """The product file of the black variant, with ``replacements`` in its XML files too."""
    buffer = io.BytesIO()
    with (
        zipfile.ZipFile(FIXTURE) as source,
        zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as out,
    ):
        for name in source.namelist():
            data = source.read(name)
            if name.endswith(("/Hardware.xml", "/Catalog.xml")):
                for old, new in _BLACK:
                    data = data.replace(old, new)
            if name.endswith(".xml") and name.startswith("M-"):
                for old, new in replacements:
                    data = data.replace(old, new)
            # With the dates of the source: the same bytes every time.
            out.writestr(source.getinfo(name), data)
    return buffer.getvalue()
