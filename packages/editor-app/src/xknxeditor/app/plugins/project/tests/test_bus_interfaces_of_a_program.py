"""The Device panel asks for every device shown which bus interfaces its application has. Most have
none, which a loaded program tells directly: its digest, made when it is first needed, takes half
a second for a large one."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from pathlib import Path

import pytest

from xknxeditor.app.device import Device
from xknxeditor.app.plugins.project.service_mixins.security_rules import _bus_interfaces
from xknxeditor.prod import Application
from xknxeditor.prod.application import ApplicationSource, parse_application_xml
from xknxeditor.proj.core import application_digest


def _application(tmp_path: Path, *, interfaces: bool) -> Application:
    name = "packages/prod/tests/fixtures/fan_coil_application.xml"
    root = next(p for p in Path(__file__).resolve().parents if (p / name).exists())
    xml = (root / name).read_text(encoding="utf-8")
    app_id = xml.split('<ApplicationProgram Id="')[1].split('"')[0]
    declared = f"""<BusInterfaces>
      <BusInterface Id="{app_id}_BI-1" AddressIndex="0" AccessType="USB" Text="USB" />
      <BusInterface Id="{app_id}_BI-2" AddressIndex="1" AccessType="Tunneling" Text="1" />
    </BusInterfaces>"""
    if interfaces:
        xml = xml.replace("</Static>", f"{declared}</Static>", 1)

    def load() -> Application:
        app = parse_application_xml(xml.encode(), "M-00FA")[0]
        app.source = source
        return app

    source = ApplicationSource(("1" if interfaces else "0") * 64, None, tmp_path)
    app = load()
    app.set_reloader(load)
    return app


@pytest.fixture
def digests(monkeypatch: pytest.MonkeyPatch) -> list[object]:
    """The digests asked for."""
    asked: list[object] = []
    digest = application_digest.application_digest

    def counted(*args: object) -> object:
        asked.append(args)
        return digest(*args)  # pyright: ignore[reportArgumentType]

    monkeypatch.setattr(application_digest, "application_digest", counted)
    return asked


def _device(app: Application) -> Device:
    device = Device(1, "", app, "1.1.1")
    device.release_dynamic_ui()
    return device


def test_a_loaded_program_without_interfaces_needs_no_digest(
    tmp_path: Path, digests: list[object]
) -> None:
    app = _application(tmp_path, interfaces=False)
    app.resolved()
    device = _device(app)
    assert _bus_interfaces(device) == []
    assert digests == []
    app.unload()
    assert not app.loaded
    assert _bus_interfaces(device) == []
    assert len(digests) == 1


def test_the_interfaces_come_from_the_digest(
    tmp_path: Path, digests: list[object]
) -> None:
    """Which is kept for the next opening of the project."""
    app = _application(tmp_path, interfaces=True)
    app.resolved()
    device = _device(app)
    of_loaded = _bus_interfaces(device)
    assert [(access, index) for _id, access, index in of_loaded] == [
        ("USB", 0),
        ("Tunneling", 1),
    ]
    assert len(digests) == 1
    app.unload()
    assert _bus_interfaces(device) == of_loaded
    assert not app.loaded
