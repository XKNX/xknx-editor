"""Which bus interfaces an application has is read from a loaded program directly: its digest, made
when it is first needed, takes half a second for a large one, and the Device panel asks for every
device shown."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from pathlib import Path

import pytest

from editor_gui.device import Device
from editor_gui.plugins.project.service_mixins.security_rules import _bus_interfaces
from xknxeditor.prod import Application
from xknxeditor.prod.application import ApplicationSource, parse_application_xml
from xknxeditor.proj.core import application_digest


def _application(tmp_path: Path) -> Application:
    name = "packages/prod/tests/fixtures/fan_coil_application.xml"
    root = next(p for p in Path(__file__).resolve().parents if (p / name).exists())
    xml = (root / name).read_text(encoding="utf-8")
    app_id = xml.split('<ApplicationProgram Id="')[1].split('"')[0]
    interfaces = f"""<BusInterfaces>
      <BusInterface Id="{app_id}_BI-1" AddressIndex="0" AccessType="USB" Text="USB" />
      <BusInterface Id="{app_id}_BI-2" AddressIndex="1" AccessType="Tunneling" Text="1" />
    </BusInterfaces>"""
    xml = xml.replace("</Static>", f"{interfaces}</Static>", 1)

    def load() -> Application:
        app = parse_application_xml(xml.encode(), "M-00FA")[0]
        app.source = source
        return app

    source = ApplicationSource("0" * 64, None, tmp_path)
    app = load()
    app.set_reloader(load)
    return app


def test_the_interfaces_of_a_loaded_program_need_no_digest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _application(tmp_path)
    app.resolved()
    device = Device(1, "", app, "1.1.1")
    device.release_dynamic_ui()
    digests: list[object] = []
    digest = application_digest.application_digest

    def counted(*args: object) -> object:
        digests.append(args)
        return digest(*args)  # pyright: ignore[reportArgumentType]

    monkeypatch.setattr(application_digest, "application_digest", counted)
    of_program = _bus_interfaces(device)
    assert [(access, index) for _id, access, index in of_program] == [
        ("USB", 0),
        ("Tunneling", 1),
    ]
    assert digests == []

    # Not loaded: from the digest, the same.
    app.unload()
    assert not app.loaded
    assert _bus_interfaces(device) == of_program
    assert len(digests) == 1
