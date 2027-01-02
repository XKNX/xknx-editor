"""Protected group addresses: no frame to them leaves the interface, reads included; the setting
is kept, and an MCP client may add to it but not take anything out."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from xknx.cemi.cemi_frame import CEMIFrame
from xknx.dpt import DPTBinary
from xknx.telegram import GroupAddress, IndividualAddress, apci

from editor_gui.plugins.connection.plugin import ConnectionPlugin
from xknxeditor.app import settings as app_settings
from xknxeditor.app.plugins.connection.tests.editor_session import editor_session
from xknxeditor.app.plugins.connection.write_guard import (
    ProtectedRefused,
    parse_protected,
    protected_patterns,
    protected_reason,
    set_protected,
)
from xknxeditor.app.plugins.connection.xknx_server.raw_cemi import LDataFrame

from .write_guard_support import _frame, _interface


@pytest.fixture(autouse=True)
def _none_afterwards() -> Iterator[None]:
    yield
    set_protected([])


def test_patterns_are_exact_addresses_or_groups() -> None:
    assert parse_protected("1/2/3, 7/0/  6/0/\n1/2/3") == ["1/2/3", "6/0/", "7/0/"]
    set_protected(["1/2/3", "7/0/"])
    assert protected_patterns() == ["1/2/3", "7/0/"]
    assert protected_reason("1/2/3") == "1/2/3 is a protected group address"
    assert protected_reason("1/2/30") == ""
    assert protected_reason("7/0/9") == "7/0/9 is in the protected group 7/0/"
    assert protected_reason("4/1/0") == ""


def test_the_interface_refuses_reads_and_writes_to_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    interface, sent = _interface([False], monkeypatch)
    set_protected(["1/2/"])
    for payload in (apci.GroupValueRead(), apci.GroupValueWrite(DPTBinary(1))):
        with pytest.raises(ProtectedRefused, match="protected group 1/2/"):
            asyncio.run(interface.send_cemi(_frame(payload)))
    assert sent == []
    # Frames to devices, and to other group addresses, pass.
    asyncio.run(interface.send_cemi(_frame(apci.DeviceDescriptorRead())))
    set_protected(["1/2/4"])
    asyncio.run(interface.send_cemi(_frame(apci.GroupValueRead())))
    assert len(sent) == 2


def test_the_setting_is_kept_and_mcp_may_only_add(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    plugin = ConnectionPlugin(editor_session(MagicMock()))
    setting = {s.key: s for s in plugin.settings()}["protected_group_addresses"]
    setting.set("7/0/ 1/7/101")
    assert setting.get() == "1/7/101 7/0/"
    stored = app_settings.load_settings("connection")["protected_group_addresses"]
    assert stored == "1/7/101 7/0/"
    assert setting.mcp_may_set("1/7/101 7/0/ 6/0/")
    assert not setting.mcp_may_set("7/0/")
    set_protected([])
    editor_session(MagicMock())
    assert protected_patterns() == ["1/7/101", "7/0/"]


def test_the_cemi_handler_refuses_a_telegram_to_them_before_data_secure() -> None:
    from xknx.telegram import GroupAddress, Telegram

    from xknxeditor.app.plugins.connection.write_guard import check_telegram

    set_protected(["7/0/"])
    telegram = Telegram(
        destination_address=GroupAddress("7/0/1"), payload=apci.GroupValueRead()
    )
    with pytest.raises(ProtectedRefused, match="protected group 7/0/"):
        check_telegram(None, telegram)
    with pytest.raises(ProtectedRefused):
        check_telegram(lambda: False, telegram)
    # Other group addresses pass while Block Bus Writes is off.
    check_telegram(
        lambda: False, Telegram(GroupAddress("1/0/1"), payload=apci.GroupValueRead())
    )


def test_every_spelling_of_an_address_is_caught() -> None:
    set_protected(["07/0/", "1/2/3"])
    assert protected_patterns() == ["1/2/3", "7/0/"]
    for spelling in ("7/1", "14337", "07/0/1", "7/0/1"):
        assert protected_reason(spelling) == "7/0/1 is in the protected group 7/0/"
    assert protected_reason("1/515") == "1/2/3 is a protected group address"
    assert protected_reason("2563") == "1/2/3 is a protected group address"
    assert protected_reason("7/1/0") == ""
    # A main group covers all its middle groups.
    set_protected(["7/"])
    assert protected_reason("7/7/255") == "7/7/255 is in the protected group 7/"
    assert protected_reason("8/0/0") == ""


def test_an_entry_that_is_no_group_address_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(ValueError, match="1/2/3x, 32/, 7/8/"):
        parse_protected("1/2/3 1/2/3x 32/ 7/8/")
    # "7/0" is the two-level spelling of 7/0/0.
    assert parse_protected("7/0") == ["7/0/0"]
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    plugin = ConnectionPlugin(editor_session(MagicMock()))
    setting = {s.key: s for s in plugin.settings()}["protected_group_addresses"]
    setting.set("7/0/")
    with pytest.raises(ValueError, match="1/2/3x"):
        setting.set("7/0/ 1/2/3x")
    assert protected_patterns() == ["7/0/"]
    # MCP may not take entries out, but a wrong entry gets its own message from the setting.
    assert setting.mcp_may_set("7/0/ 1/2/3x")
    assert not setting.mcp_may_set("1/2/3")


def test_a_saved_entry_that_is_no_group_address_is_left_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    app_settings.save_settings(
        "connection", {"protected_group_addresses": "7/0/ 1/2/3x 4/0/1"}
    )
    editor_session(MagicMock())
    assert protected_patterns() == ["4/0/1", "7/0/"]


def test_the_settings_field_names_wrong_entries_and_applies_only_valid_ones(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from imgui_bundle import imgui

    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    plugin = cast(Any, ConnectionPlugin(editor_session(MagicMock())))
    plugin._protected_draft = None
    shown: list[str] = []
    real_button, real_text_colored = imgui.button, imgui.text_colored

    def button(label: str, *args: Any) -> bool:
        # Apply "pressed" every frame; it only counts while it is enabled.
        disabled = bool(
            imgui.get_current_context().current_item_flags & imgui.ItemFlags_.disabled
        )
        if "protected_gas_apply" in label:
            real_button(label, *args)
            return not disabled
        return bool(real_button(label, *args))

    def text_colored(color: Any, text: str) -> None:
        shown.append(text)
        real_text_colored(color, text)

    monkeypatch.setattr(imgui, "button", button)
    monkeypatch.setattr(imgui, "text_colored", text_colored)
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures

    def frame() -> None:
        imgui.new_frame()
        imgui.begin("Settings")
        plugin._render_protected()
        imgui.end()
        imgui.end_frame()

    try:
        plugin._protected_draft = "7/0/ 1/2/3x"
        frame()
        assert protected_patterns() == []
        assert shown == ["Not a group address or group: 1/2/3x"]
        shown.clear()
        plugin._protected_draft = "07/0/ 14337"
        frame()
        assert shown == []
        assert protected_patterns() == ["7/0/", "7/0/1"]
        assert plugin._protected_draft is None
    finally:
        imgui.destroy_context(ctx)


@pytest.mark.parametrize("typed", [False, True], ids=["focused only", "typed"])
def test_apply_keeps_what_was_added_while_the_field_was_edited(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, typed: bool
) -> None:
    """An MCP client adds an address while the user edits the list: the field does not show it."""
    from imgui_bundle import imgui

    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)
    plugin = cast(Any, ConnectionPlugin(editor_session(MagicMock())))
    set_protected(["1/1/1", "2/2/2"])
    press = [False]
    real_button = imgui.button
    monkeypatch.setattr(
        imgui, "button", lambda label, *a: real_button(label, *a) or press[0]
    )
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures

    def frame(text: str = "", focus: bool = False) -> None:
        if text:
            io.add_input_characters_utf8(text)
        imgui.new_frame()
        imgui.begin("Settings")
        if focus:
            imgui.set_keyboard_focus_here()
        plugin._render_protected()
        imgui.end()
        imgui.end_frame()

    try:
        frame()
        frame(focus=True)
        frame()
        frame()
        # The whole text is selected: what is typed replaces it, so 1/1/1 is taken out.
        if typed:
            frame("2/2/2 4/4/4")
        set_protected([*protected_patterns(), "3/3/3"])
        if not typed:
            frame("2/2/2 4/4/4")
        frame()
        assert plugin._protected_draft == "2/2/2 4/4/4"
        press[0] = True
        frame()
        assert protected_patterns() == ["2/2/2", "3/3/3", "4/4/4"]
        assert plugin._protected_draft is None
    finally:
        imgui.destroy_context(ctx)
        set_protected([])


def _forwarded(destination: GroupAddress | IndividualAddress, tpdu: str) -> CEMIFrame:
    """A frame as the KNXnet/IP server passes it on for another program: kept as its octets."""
    data = bytes.fromhex(tpdu)
    group = isinstance(destination, GroupAddress)
    header = bytes((0x11, 0, 0xBC, 0xE0 if group else 0x60, 0, 0))
    return LDataFrame(
        header + destination.to_knx() + bytes((len(data) - 1,)) + data
    ).cemi_frame()


@pytest.mark.parametrize(
    "tpdu",
    [
        pytest.param("0000", id="read"),
        pytest.param("0081", id="write"),
        pytest.param("03f110000000000001aabbccdd11223344", id="secured"),
        pytest.param("03ff", id="unknown service"),
    ],
)
def test_the_interface_refuses_frames_of_the_ip_server_to_them(
    monkeypatch: pytest.MonkeyPatch, tpdu: str
) -> None:
    interface, sent = _interface([False], monkeypatch)
    set_protected(["1/2/"])
    with pytest.raises(ProtectedRefused, match="protected group 1/2/"):
        asyncio.run(interface.send_cemi(_forwarded(GroupAddress("1/2/3"), tpdu)))
    assert sent == []
    asyncio.run(interface.send_cemi(_forwarded(GroupAddress("1/3/3"), tpdu)))
    # A device whose address has the same number as a protected group address.
    same = IndividualAddress(GroupAddress("1/2/3").raw)
    asyncio.run(interface.send_cemi(_forwarded(same, tpdu)))
    assert len(sent) == 2


def test_the_ip_server_still_sends_broadcasts_with_main_group_0_protected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    interface, sent = _interface([False], monkeypatch)
    set_protected(["0/"])
    # A_IndividualAddress_Read, then a group read of 0/0/0.
    asyncio.run(interface.send_cemi(_forwarded(GroupAddress(0), "0100")))
    assert len(sent) == 1
    with pytest.raises(ProtectedRefused):
        asyncio.run(interface.send_cemi(_forwarded(GroupAddress(0), "0000")))
