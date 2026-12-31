"""Hand-made application programs for the tests of loading product archives."""

from __future__ import annotations

import re
from pathlib import Path

FIXTURES = Path(__file__).parent / "fixtures"
# Hand-made application programs of manufacturer M-00FA, each with its own id.
_APPLICATIONS = ("allocator", "calculations", "activation", "download_invisible")
MASTER = b"""<?xml version="1.0" encoding="utf-8"?>
<KNX xmlns="http://knx.org/xml/project/23">
  <MasterData Id="MD-1" Version="1" Signature="QUJD">
    <Manufacturers>
      <Manufacturer Id="M-00FA" KnxManufacturerId="250" Name="Test" DefaultLanguage="en-US" />
    </Manufacturers>
  </MasterData>
</KNX>"""


def application_id(xml: bytes) -> str:
    match = re.search(rb'<ApplicationProgram Id="([^"]+)"', xml)
    assert match is not None
    return match.group(1).decode()


def application_xmls() -> dict[str, bytes]:
    """The application XMLs of the product, by application id."""
    xmls = [
        (FIXTURES / f"{name}_application.xml").read_bytes() for name in _APPLICATIONS
    ]
    return {application_id(xml): xml for xml in xmls}
