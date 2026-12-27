"""connection_scan tells an MCP client what the editor tells the user when it finds no gateway."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.tests.connection_usb_support import _server, _UsbConnection
from editor_mcp.tests.server_support import _data
from xknxeditor.app.plugins.connection import local_network
from xknxeditor.app.plugins.connection.messages import S

_GATEWAY = SimpleNamespace(
    name="Office",
    ip_addr="192.168.16.90",
    port=3671,
    individual_address=None,
    supports_tunnelling=True,
    supports_tunnelling_tcp=False,
    supports_routing=False,
    supports_secure=False,
)


@pytest.mark.parametrize(
    ("needs_permission", "gateways", "scanning", "told"),
    [
        (True, (), False, True),
        (True, (_GATEWAY,), False, False),
        # Still searching: the answers may only be late.
        (True, (), True, False),
        (False, (), False, False),
    ],
)
async def test_the_scan_names_the_local_network_permission(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    needs_permission: bool,
    gateways: tuple[Any, ...],
    scanning: bool,
    told: bool,
) -> None:
    monkeypatch.setattr(local_network, "_needs_permission", lambda: needs_permission)
    conn = _UsbConnection()
    conn.gateways, conn.scanning = gateways, scanning
    async with Client(_server(tmp_path, conn)) as client:
        result = await _data(client, "connection_scan", timeout=0.1)
    assert result.get("hint") == (S.LOCAL_NETWORK_HINT if told else None)
    assert result["count"] == len(gateways)


async def test_a_scan_ending_after_the_timeout_gives_no_hint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class EndsMeanwhile(_UsbConnection):
        """Its scan ends with a gateway right after the tool read the gateways found so far."""

        @property
        def gateways(self) -> tuple[Any, ...]:
            self.scanning = False
            return ()

        @gateways.setter
        def gateways(self, value: tuple[Any, ...]) -> None: ...

    monkeypatch.setattr(local_network, "_needs_permission", lambda: True)
    conn = EndsMeanwhile()
    conn.scanning = True
    async with Client(_server(tmp_path, conn)) as client:
        result = await _data(client, "connection_scan", timeout=0.1)
    assert not result["complete"]
    assert "hint" not in result
