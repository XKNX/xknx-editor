"""A device certificate that came with a project from ETS (the key itself, in base64) is the key a
first secure commissioning starts with. With a real import, the real queue and connection, and a
simulated device behind the interface."""

from __future__ import annotations

import asyncio
import base64
import zipfile
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import pytest
from xknx import XKNX
from xknx.management import management
from xknx.telegram import IndividualAddress

from packages.download.tests.wire_audit_support import capture_master
from xknxeditor.app.device_info import serial_to_project
from xknxeditor.app.plugins.base import Logger, PluginAPI
from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _project_with_device,
)
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.connection.tests.secured_device import SecuredDevice
from xknxeditor.app.plugins.logger.service import LogService, log_text
from xknxeditor.app.plugins.project.knxproj_manufacturer import catalog_export_sources
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.operations_service import OperationsService
from xknxeditor.app.plugins.project.program_queue import OperationState
from xknxeditor.app.runtime.wiring import use_project_lookups
from xknxeditor.download import management_transport, secure_session
from xknxeditor.download.scope import DownloadScope
from xknxeditor.proj import export_knxproj
from xknxeditor.proj.core.fdsk import Fdsk

# Made up.
_FDSK = Fdsk(bytes.fromhex("00FA12345678"), bytes(range(16)))


@pytest.fixture(autouse=True)
def _quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(management, "MANAGEMENT_ACK_TIMEOUT", 0.05)
    monkeypatch.setattr(management, "MANAGEMENT_CONNECTION_TIMEOUT", 0.05)
    monkeypatch.setattr(management.Management.connect, "__defaults__", (0,))
    monkeypatch.setattr(management_transport, "_RECONNECT_DELAY", 0.0)
    monkeypatch.setattr(management_transport, "_RESTARTED_AT", {})
    monkeypatch.setattr(secure_session, "_SYNC_INTERVAL", 0.0)
    monkeypatch.setattr(secure_session, "_SYNC_RETRY_DELAY", 0.0)


def _with_certificate(source: Path, dest: Path, key: bytes) -> Path:
    """``source`` with the certificate of the device, as ETS writes it."""
    certificate = (
        "<DeviceCertificates><DeviceCertificate "
        f'SerialNumber="{serial_to_project(_FDSK.serial_number)}" '
        f'FDSK="{base64.b64encode(key).decode("ascii")}" /></DeviceCertificates>'
    )
    with zipfile.ZipFile(source) as old, zipfile.ZipFile(dest, "w") as new:
        for name in old.namelist():
            text = old.read(name)
            if name.endswith("/project.xml"):
                head, info, rest = text.decode("utf-8").partition("<ProjectInformation")
                start, end, more = rest.partition(">")
                assert info and end
                closed = start.endswith("/")
                start = start.removesuffix("/")
                if closed:
                    more = f"{certificate}</ProjectInformation>{more}"
                else:
                    more = more.replace(
                        "</ProjectInformation>", f"{certificate}</ProjectInformation>"
                    )
                assert certificate in more
                text = f"{head}{info}{start}>{more}".encode()
            new.writestr(name, text)
    return dest


@pytest.mark.parametrize("valid", [True, False])
async def test_the_first_secure_commissioning_uses_it(
    tmp_path: Path, valid: bool
) -> None:
    catalog, project, _ = _project_with_device(tmp_path)
    try:
        (device,) = project.devices
        project.set_device_commissioning(
            device.node_id, serial_number=serial_to_project(_FDSK.serial_number)
        )
        project.close()
        export_knxproj(
            tmp_path / "p.xknx",
            tmp_path / "plain.knxproj",
            schema="23",
            catalog_sources=partial(catalog_export_sources, catalog=catalog),
        )
        source = _with_certificate(
            tmp_path / "plain.knxproj",
            tmp_path / "ets.knxproj",
            _FDSK.key if valid else _FDSK.key[:-1],
        )
        project.import_knxproj(
            source, tmp_path / "imported.xknx", project_password="test"
        )
        (device,) = project.devices
        shown = (_FDSK.serial_number, f"{device.individual_address} {device.name}")
        assert project.device_certificate_list() == ([shown] if valid else [])

        xknx = XKNX()
        xknx.current_address = IndividualAddress("1.1.250")
        bus = SecuredDevice(xknx, device.individual_address, _FDSK.key)
        log = LogService()
        connection = ConnectionService()
        connection.set_logger(Logger(log, "connection"))
        connection.set_connection(xknx, asyncio.get_running_loop())
        connection.master = SimpleNamespace(raw=capture_master())  # type: ignore[assignment]
        use_project_lookups(connection, project)
        operations = OperationsService(PluginAPI(1, project, catalog, connection, log))
        project.set_secure_commissioning(device, True)
        (device,) = project.devices
        keys = project.device_keys(device)
        assert keys is not None and keys.tool_key is not None
        security = (
            connection._download_security(device, keys.tool_key)  # pyright: ignore[reportPrivateUsage]
            if valid
            else None
        )
        assert security is None or security.keys == (_FDSK.key, keys.tool_key)
        item = operations.enqueue_program(
            device.node_id, DownloadScope.FULL, origin="MCP"
        )
        assert item is not None and item.ended is not None
        await asyncio.wrap_future(item.ended)
        if valid:
            assert item.state is OperationState.FINISHED, item.message
            assert (bus.tool_key, bus.security_mode) == (keys.tool_key, True)
        else:
            assert item.message == S.DEVICE_CERTIFICATE_REQUIRED
            assert (bus.tool_key, bus.taken) == (_FDSK.key, [])
        texts = [_FDSK.label, base64.b64encode(_FDSK.key).decode(), _FDSK.key.hex()]
        shown_texts = f"{log_text(log.get_records())} {item.message}"
        assert not any(text in shown_texts for text in texts)
    finally:
        project.close()
