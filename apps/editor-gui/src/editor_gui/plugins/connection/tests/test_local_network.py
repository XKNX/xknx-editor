"""When no gateway is found on macOS, the editor names the permission "Local Network", without
which macOS keeps every answer from it."""

from __future__ import annotations

import platform
import sys
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.connection import plugin as plugin_module
from editor_gui.plugins.connection.strings import S
from xknxeditor.app.plugins.connection.local_network import local_network_hint
from xknxeditor.app.plugins.connection.messages import S as M

from .operation_connection_support import _plugin


def _system(monkeypatch: pytest.MonkeyPatch, name: str, version: str = "") -> None:
    monkeypatch.setattr(sys, "platform", name)
    monkeypatch.setattr(platform, "mac_ver", lambda: (version, ("", "", ""), ""))


@pytest.mark.parametrize(
    ("name", "version", "told"),
    [
        ("darwin", "15.0", True),
        ("darwin", "27.2", True),
        # Without the permission, which came with macOS 15.
        ("darwin", "14.7.1", False),
        ("linux", "", False),
        ("win32", "", False),
    ],
)
def test_only_a_macos_with_the_permission_is_told(
    monkeypatch: pytest.MonkeyPatch, name: str, version: str, told: bool
) -> None:
    _system(monkeypatch, name, version)
    assert local_network_hint() == (M.LOCAL_NETWORK_HINT if told else None)


@pytest.fixture
def shown(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """The greyed texts drawn."""
    texts: list[str] = []
    real = imgui.text_disabled

    def text_disabled(text: str) -> None:
        texts.append(text)
        real(text)

    monkeypatch.setattr(plugin_module.imgui, "text_disabled", text_disabled)
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield texts
    imgui.destroy_context(ctx)


def _picker(plugin: Any) -> None:
    imgui.begin("menu")
    plugin.window._render_gateway_picker()
    imgui.end()


def _dialog(plugin: Any) -> None:
    plugin.select_open = True
    plugin.window._render_select_connection()


@pytest.mark.parametrize("render", [_picker, _dialog])
@pytest.mark.parametrize(
    ("name", "found", "scanning", "told"),
    [
        ("darwin", False, False, True),
        ("darwin", True, False, False),
        ("darwin", False, True, False),
        ("linux", False, False, False),
    ],
)
def test_the_hint_follows_no_gateways_found(
    monkeypatch: pytest.MonkeyPatch,
    shown: list[str],
    render: Any,
    name: str,
    found: bool,
    scanning: bool,
    told: bool,
) -> None:
    plugin = _plugin(None)
    plugin._scanning = scanning
    # The address entered was asked already: nothing is sent.
    plugin._manual_probe_ip, plugin._manual_tcp = plugin._controller_ip, None
    plugin._last_interface = None
    plugin._preferred_gateway_ip = None
    plugin._configured = []
    if found:
        plugin._gateways = [
            SimpleNamespace(
                name="Office",
                ip_addr="192.168.16.90",
                port=3671,
                supports_tunnelling=True,
                supports_tunnelling_tcp=False,
                supports_routing=False,
            )
        ]
    _system(monkeypatch, name, "27.2")
    for _ in range(3):
        shown.clear()
        imgui.new_frame()
        render(plugin)
        imgui.end_frame()
    assert (M.LOCAL_NETWORK_HINT in shown) is told
    assert (S.NO_GATEWAYS_FOUND in shown) is (not found and not scanning)
    if told:
        assert shown.index(M.LOCAL_NETWORK_HINT) == (
            shown.index(S.NO_GATEWAYS_FOUND) + 1
        )
