"""When no gateway is found, the editor names what may keep the answers from it: the network of a
container, a firewall, or the permission "Local Network" of macOS."""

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
from xknxeditor.app import feedback
from xknxeditor.app.plugins.connection.local_network import local_network_hint
from xknxeditor.app.plugins.connection.messages import S as M

from .operation_connection_support import _plugin

_HINTS = (
    M.LOCAL_NETWORK_HINT,
    M.SEARCH_CONTAINER_HINT,
    M.SEARCH_FIREWALL_HINT,
    M.SEARCH_HOME_ASSISTANT_HINT,
)


def _system(
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    version: str = "",
    *,
    container: bool = False,
    home_assistant: bool = False,
) -> None:
    monkeypatch.setattr(sys, "platform", name)
    monkeypatch.setattr(platform, "mac_ver", lambda: (version, ("", "", ""), ""))
    monkeypatch.setattr(feedback, "_in_container", lambda: container)
    monkeypatch.setattr(
        feedback, "context", feedback.ReportContext(home_assistant=home_assistant)
    )


@pytest.mark.parametrize(
    ("name", "version", "hint"),
    [
        ("darwin", "15.0", M.LOCAL_NETWORK_HINT),
        ("darwin", "27.2", M.LOCAL_NETWORK_HINT),
        # Without the permission, which came with macOS 15.
        ("darwin", "14.7.1", None),
        ("linux", "", M.SEARCH_FIREWALL_HINT),
        ("win32", "", M.SEARCH_FIREWALL_HINT),
        ("freebsd14", "", None),
    ],
)
def test_the_hint_names_what_the_system_may_block(
    monkeypatch: pytest.MonkeyPatch, name: str, version: str, hint: str | None
) -> None:
    _system(monkeypatch, name, version)
    assert local_network_hint() == hint


def test_in_a_container_its_network_is_named(monkeypatch: pytest.MonkeyPatch) -> None:
    _system(monkeypatch, "linux", container=True)
    hint = local_network_hint()
    assert hint == M.SEARCH_CONTAINER_HINT
    assert "by hand" in hint and "host network" in hint


@pytest.mark.parametrize("container", [True, False])
def test_inside_home_assistant_nothing_is_said_about_the_container(
    monkeypatch: pytest.MonkeyPatch, container: bool
) -> None:
    _system(monkeypatch, "linux", container=container, home_assistant=True)
    hint = local_network_hint()
    assert hint == M.SEARCH_HOME_ASSISTANT_HINT
    assert "by hand" in hint
    assert not any(word in hint.lower() for word in ("container", "docker", "host"))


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
    ("name", "container", "hint"),
    [
        ("darwin", False, M.LOCAL_NETWORK_HINT),
        ("linux", False, M.SEARCH_FIREWALL_HINT),
        ("linux", True, M.SEARCH_CONTAINER_HINT),
        ("freebsd14", False, None),
    ],
)
@pytest.mark.parametrize(
    ("found", "scanning"), [(False, False), (True, False), (False, True)]
)
def test_the_hint_follows_no_gateways_found(
    monkeypatch: pytest.MonkeyPatch,
    shown: list[str],
    render: Any,
    name: str,
    container: bool,
    hint: str | None,
    found: bool,
    scanning: bool,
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
    _system(monkeypatch, name, "27.2", container=container)
    for _ in range(3):
        shown.clear()
        imgui.new_frame()
        render(plugin)
        imgui.end_frame()
    empty = not found and not scanning
    assert (S.NO_GATEWAYS_FOUND in shown) is empty
    hints = [text for text in shown if text in _HINTS]
    assert hints == ([hint] if empty and hint is not None else [])
    if hints:
        assert shown.index(hints[0]) == shown.index(S.NO_GATEWAYS_FOUND) + 1
