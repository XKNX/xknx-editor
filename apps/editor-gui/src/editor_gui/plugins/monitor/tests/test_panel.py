"""The Group Monitor's and the Group Objects tab's Write and Read: what they send, to which group
address, and what they refuse. Nothing reaches a bus."""

from __future__ import annotations

import datetime
from typing import Any, cast

import pytest
from imgui_bundle import imgui
from xknx.dpt import DPTBinary
from xknx.telegram import GroupAddress
from xknx.telegram.apci import GroupValueRead, GroupValueWrite

from editor_gui.plugins.monitor.strings import S
from editor_gui.plugins.monitor.tests.panel_support import (
    _RAW,
    _READ,
    _WRITE,
    Panel,
    _focus_telegram,
    _press_enter_in_the_value_field,
    _type_address,
    panel,
)
from xknxeditor.app import local_time
from xknxeditor.app.plugins.connection.write_guard import set_protected
from xknxeditor.app.plugins.monitor.formatting import GroupAddressEntry
from xknxeditor.proj.core.addressing import GroupAddressStyle

__all__ = ["panel"]


def test_write_and_read_use_the_clicked_telegram(panel: Panel) -> None:
    panel.screen.frame()
    assert not panel.screen.buttons[_WRITE] and not panel.screen.buttons[_READ]
    _focus_telegram(panel)
    panel.screen.click(_WRITE)
    panel.screen.click(_READ)
    assert panel.sent == [
        ("3/0/32", GroupValueWrite(DPTBinary(1))),
        ("3/0/32", GroupValueRead()),
    ]


@pytest.mark.parametrize("objects", [False, True])
def test_a_protected_group_address_is_neither_written_nor_read(
    panel: Panel, objects: bool
) -> None:
    set_protected(["3/0/"])
    panel.objects = objects
    if objects:
        panel.panel._selected = "3/0/32"  # pyright: ignore[reportPrivateUsage]
        panel.screen.frame()
        write, read = S.MONITOR_WRITE, S.MONITOR_READ
    else:
        _focus_telegram(panel)
        write, read = _WRITE, _READ
    assert not panel.screen.buttons[write] and not panel.screen.buttons[read]
    assert panel.screen.shows(S.MONITOR_PROTECTED)


def test_without_a_connection_nothing_can_be_sent(panel: Panel) -> None:
    panel.connection.set_connection(None, None)
    _focus_telegram(panel)
    assert not panel.screen.buttons[_WRITE] and not panel.screen.buttons[_READ]
    assert panel.screen.shows(S.MONITOR_DISCONNECTED)


def test_the_group_objects_tab_shows_and_reads_values(panel: Panel) -> None:
    panel.objects = True
    panel.screen.frame()
    assert not panel.screen.buttons[S.MONITOR_READ]  # no group address selected
    panel.service.on_raw_cemi(_RAW)
    panel.panel._selected = "1/2/4"  # pyright: ignore[reportPrivateUsage]
    panel.screen.frame()
    latest = panel.service.latest("3/0/32")
    assert latest is not None and panel.screen.shows(latest.time_str)
    panel.screen.click(S.MONITOR_READ)
    assert panel.sent == [("1/2/4", GroupValueRead())]


@pytest.mark.parametrize("width", [600, 2000], ids=["narrow", "wide"])
def test_a_time_that_is_cut_off_is_whole_in_its_tooltip(
    panel: Panel, monkeypatch: pytest.MonkeyPatch, width: int
) -> None:
    """A value of an earlier day, whose text has the date too."""
    tooltips: list[str] = []
    monkeypatch.setattr(imgui, "set_tooltip", tooltips.append)
    panel.objects = True
    imgui.get_io().display_size = imgui.ImVec2(width + 200, 800)
    panel.screen.size = (width, 700)
    panel.service.on_raw_cemi(_RAW)
    latest = panel.service.latest("3/0/32")
    assert latest is not None
    latest.timestamp = datetime.datetime(2026, 1, 20, 9, 22, 3)
    time = latest.time_str
    assert time == local_time.date_time_text(latest.timestamp, seconds=True)
    starts: list[imgui.ImVec2] = []
    draw = imgui.text_disabled

    def text_disabled(text: str) -> None:
        if text == time:
            starts.append(imgui.get_cursor_screen_pos())
        draw(text)

    monkeypatch.setattr(imgui, "text_disabled", text_disabled)
    panel.screen.frame()
    panel.screen.frame()
    imgui.get_io().add_mouse_pos_event(starts[-1].x + 2, starts[-1].y + 2)
    panel.screen.frame()
    tooltips.clear()
    panel.screen.frame()
    assert tooltips == ([time] if width == 600 else [])


def test_extended_shows_in_every_monitor(panel: Panel) -> None:
    panel.panel.set_layout_toggler(panel.panel.toggle_monitor_extended)
    panel.screen.click(S.MONITOR_SHOW_EXTENDED)
    assert panel.panel.monitor_extended
    views = panel.panel._views  # pyright: ignore[reportPrivateUsage]
    assert all(view.extended for view in views.values())
    panel.screen.click(S.MONITOR_HIDE_EXTENDED)
    assert not panel.panel.monitor_extended


def test_the_group_objects_tab_finds_every_word_in_any_order(panel: Panel) -> None:
    panel.objects = True
    listed: list[list[str]] = []
    draw = panel.panel._render_table  # pyright: ignore[reportPrivateUsage]

    def record(shown: list[Any]) -> None:
        listed.append([ga.address for ga in shown])
        draw(shown)

    panel.panel._render_table = record  # pyright: ignore[reportPrivateUsage]
    for text, expected in (
        ("kitchen 3/0", ["3/0/32"]),
        ("3/0 KITCHEN", ["3/0/32"]),
        ("garage", ["1/2/4"]),
        ("garage 3/0", []),
        (" ", ["3/0/32", "1/2/4", "1/1/44"]),
    ):
        panel.panel._filter = text  # pyright: ignore[reportPrivateUsage]
        panel.screen.frame()
        assert listed[-1] == expected, text


_IMPOSSIBLE = [
    "1/1/300",
    "1/9/44",
    "33/1/44",
    "33/0/5",
    "1/8/5",
    "1/2049",
    "1/2348",
    "9/1/300",
    "70000",
    "-1",
    "-1/1/44",
    "0/0/0",
    "abc",
]


@pytest.mark.parametrize("text", _IMPOSSIBLE)
def test_an_impossible_group_address_is_refused(
    panel: Panel, monkeypatch: pytest.MonkeyPatch, text: str
) -> None:
    _type_address(panel, text)
    assert not panel.screen.buttons[_WRITE] and not panel.screen.buttons[_READ]
    assert panel.screen.shows(S.MONITOR_INVALID_ADDRESS)
    _press_enter_in_the_value_field(panel, monkeypatch)
    assert panel.sent == []


@pytest.mark.parametrize("style", [None, *GroupAddressStyle])
@pytest.mark.parametrize("text", ["1/1/44", "1/300", "2348", "1 / 1 / 44"])
def test_write_read_and_enter_reach_the_typed_address(
    panel: Panel,
    monkeypatch: pytest.MonkeyPatch,
    text: str,
    style: GroupAddressStyle | None,
) -> None:
    raw = 0x092C
    panel.index.ga_style = style
    del panel.index.group_addresses[raw]
    panel.index.group_addresses[raw] = GroupAddressEntry(
        panel.index.group_address_text(raw), "Lamp", "DPST-1-1"
    )
    _type_address(panel, text)
    assert not panel.screen.shows(S.MONITOR_INVALID_ADDRESS)
    panel.screen.click(_WRITE)
    panel.screen.click(_READ)
    _press_enter_in_the_value_field(panel, monkeypatch)
    assert [
        (GroupAddress(address).raw, type(sent)) for address, sent in panel.sent
    ] == [
        (raw, GroupValueWrite),
        (raw, GroupValueRead),
        (raw, GroupValueWrite),
    ]


@pytest.mark.parametrize("text", ["9/1/30", "9/286", "18718", "9 / 1 / 30"])
def test_an_address_the_project_does_not_have_can_only_be_read(
    panel: Panel, monkeypatch: pytest.MonkeyPatch, text: str
) -> None:
    _type_address(panel, text)
    assert not panel.screen.buttons[_WRITE]
    assert not panel.screen.shows(S.MONITOR_INVALID_ADDRESS)
    _press_enter_in_the_value_field(panel, monkeypatch)
    panel.screen.click(_READ)
    assert panel.sent == [("9/1/30", GroupValueRead())]


def test_an_empty_address_is_not_called_invalid(panel: Panel) -> None:
    for text in ("", "  "):
        _type_address(panel, text)
        assert not panel.screen.buttons[_WRITE] and not panel.screen.buttons[_READ]
        assert not panel.screen.shows(S.MONITOR_INVALID_ADDRESS)


def test_a_click_right_after_typing_goes_by_the_new_text(
    panel: Panel, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The field takes the last key in the frame that also draws the buttons."""
    _type_address(panel, "1/1/30")
    real = imgui.input_text_with_hint

    def typed(label: str, hint: str, text: str, *args: Any) -> tuple[bool, str]:
        changed, text = real(label, hint, text, *args)
        return (True, "1/1/300") if label == "##mon_cmd_address" else (changed, text)

    monkeypatch.setattr(imgui, "input_text_with_hint", typed)
    panel.screen.frame()
    assert not panel.screen.buttons[_WRITE] and not panel.screen.buttons[_READ]
    assert panel.screen.shows(S.MONITOR_INVALID_ADDRESS)


def test_the_type_of_the_linked_objects_shows_values_but_sends_none(
    panel: Panel,
) -> None:
    raw = GroupAddress("3/0/32").raw
    panel.index.group_addresses[raw] = GroupAddressEntry(
        "3/0/32", "Kitchen", object_dpt="DPST-1-8"
    )
    cast(Any, panel.group_addresses[0]).datapoint_type = None
    panel.service.on_raw_cemi(_RAW)
    panel.objects = True
    panel.panel._selected = "3/0/32"  # pyright: ignore[reportPrivateUsage]
    panel.screen.frame()
    assert panel.screen.shows("1.008 (from group objects)")
    assert panel.screen.shows("Down")
    # The user chooses the type to send as before.
    assert not panel.screen.buttons[S.MONITOR_WRITE]
    panel.objects = False
    _type_address(panel, "3/0/32")
    assert not panel.screen.buttons[_WRITE]
    # A type of the address wins at once, before the index has it.
    cast(Any, panel.group_addresses[0]).datapoint_type = "DPST-1-9"
    panel.objects = True
    panel.screen.frame()
    assert panel.screen.shows("1.009") and panel.screen.shows("Close")
