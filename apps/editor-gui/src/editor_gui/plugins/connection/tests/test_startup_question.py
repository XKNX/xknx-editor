"""The first start's question whether to connect to the KNX bus at startup: until it is answered,
nothing is searched or connected; the answer is kept in Connect at Startup and Block Bus Writes."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, cast
from unittest.mock import MagicMock

import pytest
from imgui_bundle import imgui
from imgui_bundle.imgui import internal

from editor_gui.plugins.connection import plugin as plugin_module
from editor_gui.plugins.connection.plugin import ConnectionPlugin, ConnectionState
from editor_gui.plugins.connection.strings import S
from editor_gui.plugins.project.tests._clicks import Clicks
from xknxeditor.app import settings as app_settings
from xknxeditor.app.plugins.connection import controller
from xknxeditor.app.plugins.connection.tests.editor_session import editor_session

Start = Callable[..., Any]
_POPUP = f"{S.STARTUP_QUESTION_TITLE}###startup_question"


@pytest.fixture
def clicks(monkeypatch: pytest.MonkeyPatch) -> Iterator[Clicks]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield Clicks(monkeypatch, plugin_module)
    imgui.destroy_context(ctx)


@pytest.fixture
def start(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Start:
    """Starts the editor's connection as the app does; every search for interfaces is noted in
    ``scans``, with whether bus writes were blocked when it began."""
    monkeypatch.setattr(app_settings, "config_dir", lambda: tmp_path)

    def _start(
        *,
        connect_unasked: bool = False,
        no_connect: bool = False,
        no_bus_writes: bool = False,
    ) -> Any:
        api = MagicMock()
        api.connection.busmonitor_active = False
        plugin = cast(
            Any, ConnectionPlugin(editor_session(api, connect_unasked=connect_unasked))
        )
        plugin.session._state = ConnectionState.DISCONNECTED
        plugin.scans = []
        plugin.session.scan = lambda auto_connect=False: plugin.scans.append(
            (auto_connect, api.connection.block_bus_writes)
        )
        if no_bus_writes:
            plugin.session.block_bus_writes_this_start()
        plugin.session.skip_startup_connect = no_connect
        plugin.session.autostart()
        return plugin

    return _start


def _stored() -> dict[str, Any]:
    return app_settings.load_settings("connection")


def _frames(
    plugin: Any, count: int = 4, other: Callable[[], None] | None = None
) -> bool:
    """Render the connection's windows; whether the question is shown in the last frame."""
    shown = False
    for _ in range(count):
        imgui.new_frame()
        plugin.render_window()
        if other is not None:
            other()
        shown = imgui.is_popup_open(_POPUP)
        imgui.end_frame()
    return shown


def _press(plugin: Any, clicks: Clicks, button: str) -> None:
    clicks.button = button
    _frames(plugin)
    assert clicks.button is None


def _click_block_bus_writes(plugin: Any, monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    """Click the checkbox with the mouse; returns what it showed, frame by frame."""
    real = plugin_module.wrapped_checkbox
    shown: list[bool] = []
    at: list[imgui.ImVec2] = []

    def wrapped_checkbox(label: str, value: bool) -> tuple[bool, bool]:
        shown.append(value)
        result = real(label, value)
        low = imgui.get_item_rect_min()
        at[:] = [imgui.ImVec2(low.x + 3, low.y + 3)]
        return result

    monkeypatch.setattr(plugin_module, "wrapped_checkbox", wrapped_checkbox)
    _frames(plugin)
    io = imgui.get_io()
    io.add_mouse_pos_event(at[0].x, at[0].y)
    _frames(plugin, 2)
    io.add_mouse_button_event(0, True)
    _frames(plugin, 2)
    io.add_mouse_button_event(0, False)
    _frames(plugin, 2)
    return shown


def _click_close_button(plugin: Any) -> None:
    """Click the X in the dialog's title bar with the mouse."""
    window = internal.find_window_by_name(_POPUP)
    bar = window.title_bar_rect()
    middle = (bar.max.y - bar.min.y) / 2
    io = imgui.get_io()
    io.add_mouse_pos_event(bar.max.x - middle, bar.min.y + middle)
    _frames(plugin, 2)
    io.add_mouse_button_event(0, True)
    _frames(plugin, 2)
    io.add_mouse_button_event(0, False)
    _frames(plugin, 2)


def test_it_has_only_the_two_answers_as_buttons(
    start: Start, clicks: Clicks, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = plugin_module.dialog_buttons
    rows: list[tuple[str, ...]] = []

    def dialog_buttons(*labels: str, **kwargs: Any) -> int | None:
        rows.append(labels)
        return real(*labels, **kwargs)

    monkeypatch.setattr(plugin_module, "dialog_buttons", dialog_buttons)
    _frames(start())
    assert set(rows) == {(S.MENU_CONNECT, S.BTN_DONT_CONNECT)}


@pytest.mark.parametrize("size", [(800, 600), (375, 667)])
def test_the_first_start_asks_and_searches_nothing(
    start: Start, clicks: Clicks, size: tuple[int, int]
) -> None:
    imgui.get_io().display_size = imgui.ImVec2(*size)
    plugin = start()
    assert plugin.session.startup_question_open
    assert _frames(plugin, 20)
    assert plugin.scans == []
    assert _stored() == {}
    # Off while it is open: nothing connects by itself.
    setting = {s.key: s for s in plugin.settings()}["connect_at_startup"]
    assert setting.get() is False


def test_yes_connects_right_away_and_is_not_asked_again(
    start: Start, clicks: Clicks
) -> None:
    plugin = start()
    _press(plugin, clicks, S.MENU_CONNECT)
    assert plugin.scans == [(True, False)]
    assert not plugin.session.startup_question_open
    assert not _frames(plugin)
    assert _stored()["connect_at_startup"] is True
    assert _stored()["block_bus_writes"] is False
    later = start()
    assert later.scans == [(True, False)]
    assert not _frames(later)


def test_no_connects_nothing_and_is_not_asked_again(
    start: Start, clicks: Clicks
) -> None:
    plugin = start()
    _press(plugin, clicks, S.BTN_DONT_CONNECT)
    assert _stored()["connect_at_startup"] is False
    later = start()
    assert not _frames(later)
    assert plugin.scans == later.scans == []


def test_bus_writes_are_blocked_before_it_connects(
    start: Start, clicks: Clicks, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugin = start()
    shown = _click_block_bus_writes(plugin, monkeypatch)
    assert shown[0] is False
    assert shown[-1] is True
    # Only the answer applies it.
    assert plugin.session._api.connection.block_bus_writes is False
    _press(plugin, clicks, S.MENU_CONNECT)
    assert plugin.scans == [(True, True)]
    assert _stored()["block_bus_writes"] is True


def test_no_bus_writes_shows_it_on_and_fixed(
    start: Start, clicks: Clicks, monkeypatch: pytest.MonkeyPatch
) -> None:
    plugin = start(no_bus_writes=True)
    assert set(_click_block_bus_writes(plugin, monkeypatch)) == {True}
    _press(plugin, clicks, S.MENU_CONNECT)
    assert plugin.scans == [(True, True)]
    # The command line's override is not stored.
    assert _stored()["block_bus_writes"] is False


@pytest.mark.parametrize("with_escape", [False, True])
def test_closed_without_an_answer_the_next_start_asks_again(
    start: Start, clicks: Clicks, monkeypatch: pytest.MonkeyPatch, with_escape: bool
) -> None:
    plugin = start()
    assert _click_block_bus_writes(plugin, monkeypatch)[-1] is True
    if with_escape:
        _frames(plugin)
        imgui.get_io().add_key_event(imgui.Key.escape, True)
        _frames(plugin, 2)
        imgui.get_io().add_key_event(imgui.Key.escape, False)
    else:
        _click_close_button(plugin)
    assert not _frames(plugin)
    assert plugin.scans == []
    # Neither a no nor the tick is kept.
    assert _stored() == {}
    assert plugin.session._api.connection.block_bus_writes is False
    later = start()
    assert _frames(later)
    assert later.scans == []


def test_other_settings_saved_before_the_answer_do_not_answer_it(
    start: Start, clicks: Clicks
) -> None:
    plugin = start()
    _frames(plugin)
    _click_close_button(plugin)
    settings = {s.key: s for s in plugin.settings()}
    settings["block_bus_writes"].set(True)
    assert _stored()["connect_at_startup"] is None
    later = start()
    assert _frames(later)
    assert later.scans == []
    # Turned on in the meantime, it stays on unless the user turns it off here.
    _press(later, clicks, S.MENU_CONNECT)
    assert later.scans == [(True, True)]
    assert _stored()["block_bus_writes"] is True


@pytest.mark.parametrize("value", [True, False])
def test_the_setting_answers_the_question(
    start: Start, clicks: Clicks, value: bool
) -> None:
    plugin = start()
    assert _frames(plugin)
    {s.key: s for s in plugin.settings()}["connect_at_startup"].set(value)
    assert not _frames(plugin)
    assert not plugin.session.startup_question_open
    assert plugin.scans == []
    assert _stored()["connect_at_startup"] is value


def test_an_existing_installation_is_not_asked(
    start: Start, clicks: Clicks, tmp_path: Path
) -> None:
    (tmp_path / "connection.json").write_text(
        '{"controller_ip": "192.0.2.1"}', encoding="utf-8"
    )
    plugin = start()
    assert plugin.scans == [(True, False)]
    assert not _frames(plugin)


def test_damaged_settings_ask_again_and_keep_bus_writes_blocked(
    start: Start, clicks: Clicks, tmp_path: Path
) -> None:
    """Connect at Startup may have been off, and Block Bus Writes on."""
    (tmp_path / "connection.json").write_text("{", encoding="utf-8")
    plugin = start()
    assert plugin.scans == []
    assert _frames(plugin)
    plugin.session.answer_startup_question(True)
    assert plugin.scans == [(True, True)]
    assert _stored()["block_bus_writes"] is True


def test_no_connect_asks_nothing_and_leaves_the_question_to_the_next_start(
    start: Start, clicks: Clicks
) -> None:
    plugin = start(no_connect=True)
    assert not plugin.session.startup_question_open
    assert not _frames(plugin)
    assert plugin.scans == []
    assert _frames(start())


def test_connect_unasked_skips_the_startup_question(
    start: Start, clicks: Clicks
) -> None:
    plugin = start(connect_unasked=True)
    assert plugin.scans == [(True, False)]
    assert not plugin.session.startup_question_open
    assert not _frames(plugin)
    plugin.session._save_current_settings()
    assert _stored()["connect_at_startup"] is True


def test_saved_false_overrides_connect_unasked(start: Start, clicks: Clicks) -> None:
    app_settings.save_settings("connection", {"connect_at_startup": False})
    plugin = start(connect_unasked=True)
    assert plugin.scans == []
    assert not plugin.session.startup_question_open
    assert not _frames(plugin)


def test_it_waits_for_another_dialog_and_comes_back_after_one(
    start: Start, clicks: Clicks
) -> None:
    plugin = start()
    assert _frames(plugin)
    state = {"open": True, "asked": False}

    def other() -> None:
        # Opened from the app's root like the progress of opening a project: it takes the
        # question's place.
        if not state["asked"]:
            imgui.open_popup("Other")
            state["asked"] = True
        if imgui.begin_popup_modal("Other")[0]:
            if not state["open"]:
                imgui.close_current_popup()
            imgui.end_popup()

    assert not _frames(plugin, other=other)
    state["open"] = False
    assert _frames(plugin, other=other)
    assert plugin.scans == []


def test_yes_connects_after_a_connect_that_failed_before(start: Start) -> None:
    plugin = start()
    plugin.session._state = ConnectionState.ERROR
    plugin.session.answer_startup_question(True)
    assert plugin.scans == [(True, False)]


@pytest.mark.parametrize("chosen_meanwhile", [False, True])
async def test_yes_waits_for_a_search_that_runs_already(
    start: Start, monkeypatch: pytest.MonkeyPatch, chosen_meanwhile: bool
) -> None:
    plugin = start()
    started: list[Any] = []
    plugin.session._run_async = started.append
    plugin.session._scanning = True
    plugin.session.answer_startup_question(True)
    assert plugin.scans == []

    async def scan_ends(_delay: float) -> None:
        plugin.session._scanning = False
        if chosen_meanwhile:
            plugin.session._session += 1

    monkeypatch.setattr(asyncio, "sleep", scan_ends)
    (waiting,) = started
    await waiting
    assert plugin.scans == ([] if chosen_meanwhile else [(True, False)])


async def test_yes_searches_and_connects_the_gateway_found(
    start: Start, clicks: Clicks, monkeypatch: pytest.MonkeyPatch
) -> None:
    searches: list[str] = []
    gateway = MagicMock(ip_addr="192.0.2.1", individual_address=None)

    async def search_usb(_failed: object) -> list[Any]:
        searches.append("usb")
        return []

    async def search_ip(*_args: object) -> list[Any]:
        searches.append("ip")
        return [gateway]

    monkeypatch.setattr(controller, "search_usb_interfaces", search_usb)
    monkeypatch.setattr(controller, "search_gateways", search_ip)
    monkeypatch.setattr(controller, "scan_addresses", list)
    plugin = start()
    del plugin.session.scan  # the real search from here on, with the network replaced
    started: list[Any] = []
    plugin.session._run_async = started.append
    connected: list[tuple[Any, bool]] = []
    plugin.session.connect_to_gateway = lambda target, startup: connected.append(
        (target, startup)
    )
    _frames(plugin)
    assert started == [] and searches == []
    _press(plugin, clicks, S.MENU_CONNECT)
    (search,) = started
    await search
    assert searches == ["usb", "ip"]
    assert connected == [(gateway, True)]
