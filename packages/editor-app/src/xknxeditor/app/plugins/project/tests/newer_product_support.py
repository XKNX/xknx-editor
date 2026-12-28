"""A project with a device whose made-up product only exists for a newer schema."""

from __future__ import annotations

import re
import zipfile
from pathlib import Path

from packages.proj.tests.project_model_fixture import knxproj_fixture

OLD, NEW = "M-0002", "M-00F1"
NEW_NAME = "Newer"
_FOLDER = "P-01D2"


def newer_product_project(dest: Path) -> Path:
    """The fixture project with a second device: a copy of its device on line 1.2, named
    ``NEW_NAME``, of the manufacturer ``NEW``, whose product data is a copy of project/23. It has
    the links of the first one, and one of its own to 0/0/1 "Only newer"; it is alone in a room
    and a trade, and in a point-to-point link with the first."""
    with zipfile.ZipFile(knxproj_fixture()) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    for name in list(members):
        if name.startswith(f"{OLD}/"):
            members[name.replace(OLD, NEW)] = (
                members[name]
                .replace(OLD.encode(), NEW.encode())
                .replace(b"knx.org/xml/project/20", b"knx.org/xml/project/23")
            )
    project = f"{_FOLDER}-0"
    text = members[f"{_FOLDER}/0.xml"].decode("utf-8-sig")
    found = re.search(r"<DeviceInstance .*?</DeviceInstance>", text, re.DOTALL)
    assert found is not None
    device = (
        found[0]
        .replace(OLD, NEW)
        .replace(f'{project}_DI-1"', f'{project}_DI-2"')
        .replace('Name=""', f'Name="{NEW_NAME}"')
        .replace('Links="GA-7"', 'Links="GA-7 GA-20"')
        .replace('Puid="7"', 'Puid="107"')
    )
    line = (
        f'<Line Id="{project}_L-9" Address="2" Name="Second" MediumTypeRefId="MT-0"'
        f' Puid="101">{device}</Line>'
    )
    own = (
        f'<GroupRange Id="{project}_GR-8" RangeStart="1" RangeEnd="2047" Name="Main" Puid="102">'
        f'<GroupRange Id="{project}_GR-9" RangeStart="1" RangeEnd="255" Name="Middle" Puid="103">'
        f'<GroupAddress Id="{project}_GA-20" Address="1" Name="Only newer" Puid="104" />'
        "</GroupRange></GroupRange>"
    )
    room = (
        f'<Space Type="Building" Id="{project}_BP-1" Name="Test2" Puid="6">'
        f'<Space Type="Room" Id="{project}_BP-2" Name="Its room" Puid="105">'
        f'<DeviceInstanceRef RefId="{project}_DI-2" /></Space></Space>'
    )
    links = (
        "<P2PLinks>"
        f'<P2PLink Id="{project}_P2P-1">'
        f'<Endpoint DeviceRefId="{project}_DI-1" ComObjectInstanceRefId="O-4_R-1417" />'
        f'<Endpoint DeviceRefId="{project}_DI-2" ComObjectInstanceRefId="O-4_R-1417" />'
        "</P2PLink></P2PLinks>"
    )
    trades = (
        f'<Trades><Trade Id="{project}_T-1" Name="Its trade" Puid="106">'
        f'<DeviceInstanceRef RefId="{project}_DI-2" /></Trade></Trades>'
    )
    building = re.search(r'<Space Type="Building"[^>]*/>', text)
    assert building is not None
    text = text.replace("</Line>", f"</Line>{line}", 1)
    text = text.replace(building[0], room, 1)
    text = text.replace("<GroupRanges>", f"<GroupRanges>{own}", 1)
    text = text.replace("</GroupAddresses>", f"</GroupAddresses>{links}{trades}", 1)
    members[f"{_FOLDER}/0.xml"] = text.encode()
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in members.items():
            archive.writestr(name, data)
    return dest
