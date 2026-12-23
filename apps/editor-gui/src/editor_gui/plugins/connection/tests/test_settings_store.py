"""Connection settings on disk, without a running editor."""

from pathlib import Path

import pytest
from xknx.io.connection import ConnectionType

from editor_gui import settings as app_settings
from editor_gui.plugins.connection import settings_store
from editor_gui.plugins.connection.configured import ConfiguredConnection
from editor_gui.plugins.connection.ip_server import IpServerSettings
from editor_gui.plugins.connection.settings_store import ConnectionSettings
from editor_gui.plugins.connection.usb import UsbTarget
from xknxeditor.download.timeouts import BusTimeouts


def test_all_connection_settings_round_trip(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    settings = ConnectionSettings(
        controller_ip="192.0.2.1",
        multicast_group="239.1.2.3",
        connection_type=ConnectionType.ROUTING,
        preferred_gateway_ip="192.0.2.2",
        usb_target=UsbTarget(1, 2, "1234", "Interface"),
        usb_addresses={"0681:0014:": "1.1.250"},
        usb_local_device=True,
        ip_settings=IpServerSettings(enabled=True, port=3672, listen="localhost"),
        use_serial_number=False,
        connect_at_startup=False,
        use_project_bus=True,
        configured=(
            ConfiguredConnection("Home; Office", "gateway", 3700, "Udp", True),
        ),
        block_bus_writes=True,
        protected_group_addresses="1/2/3 7/",
        timeouts=BusTimeouts(4, 5, 10),
    )
    settings_store.save(settings)
    assert settings_store.load() == settings


@pytest.mark.parametrize(
    "text", ["{", "[]", '{"connection_type":"unknown","old_key":42}']
)
def test_unreadable_or_unknown_settings_use_defaults(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, text: str
) -> None:
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    (tmp_path / "connection.json").write_text(text, encoding="utf-8")
    assert settings_store.load() == ConnectionSettings()
