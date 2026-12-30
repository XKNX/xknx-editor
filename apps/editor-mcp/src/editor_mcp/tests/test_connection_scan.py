"""connection_scan tells an MCP client what the editor tells the user when it finds no gateway."""

from __future__ import annotations

import platform
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.tests.connection_usb_support import _server, _UsbConnection
from editor_mcp.tests.server_support import _data
from xknxeditor.app import feedback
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


def _system(
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    *,
    container: bool = False,
    home_assistant: bool = False,
) -> None:
    monkeypatch.setattr(sys, "platform", name)
    monkeypatch.setattr(platform, "mac_ver", lambda: ("27.2", ("", "", ""), ""))
    monkeypatch.setattr(feedback, "_in_container", lambda: container)
    monkeypatch.setattr(
        feedback, "context", feedback.ReportContext(home_assistant=home_assistant)
    )


async def _scan(
    tmp_path: Path, gateways: tuple[Any, ...] = (), scanning: bool = False
) -> dict[str, Any]:
    conn = _UsbConnection()
    conn.gateways, conn.scanning = gateways, scanning
    async with Client(_server(tmp_path, conn)) as client:
        return await _data(client, "connection_scan", timeout=0.1)


@pytest.mark.parametrize(
    ("name", "container", "home_assistant", "hint"),
    [
        ("darwin", False, False, S.LOCAL_NETWORK_HINT),
        ("win32", False, False, S.SEARCH_FIREWALL_HINT),
        ("linux", False, False, S.SEARCH_FIREWALL_HINT),
        ("linux", True, False, S.SEARCH_CONTAINER_HINT),
        ("linux", True, True, S.SEARCH_HOME_ASSISTANT_HINT),
    ],
)
async def test_an_empty_scan_names_what_may_keep_the_answers_away(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    container: bool,
    home_assistant: bool,
    hint: str,
) -> None:
    _system(monkeypatch, name, container=container, home_assistant=home_assistant)
    result = await _scan(tmp_path)
    assert result["hint"] == hint
    assert result["count"] == 0


@pytest.mark.parametrize(
    ("gateways", "scanning"),
    [
        ((_GATEWAY,), False),
        # Still searching: the answers may only be late.
        ((), True),
    ],
)
async def test_no_hint_when_one_is_found_or_the_scan_still_runs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    gateways: tuple[Any, ...],
    scanning: bool,
) -> None:
    _system(monkeypatch, "linux", container=True)
    result = await _scan(tmp_path, gateways, scanning)
    assert "hint" not in result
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

    _system(monkeypatch, "linux", container=True)
    conn = EndsMeanwhile()
    conn.scanning = True
    async with Client(_server(tmp_path, conn)) as client:
        result = await _data(client, "connection_scan", timeout=0.1)
    assert not result["complete"]
    assert "hint" not in result
