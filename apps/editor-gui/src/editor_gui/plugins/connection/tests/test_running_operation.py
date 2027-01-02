"""A running download is not cut off unnoticed: the bus monitor, another connection type and the
USB Interface dialog wait for it, and disconnecting asks first. The download runs through the real
services over a real ``XKNX`` and writes to a simulated device."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from imgui_bundle import imgui
from xknx.io.connection import ConnectionType

from editor_gui.plugins.connection import plugin as plugin_module
from editor_gui.plugins.connection.strings import S
from editor_gui.plugins.monitor import table as table_module
from editor_gui.plugins.monitor.strings import S as MONITOR
from editor_gui.plugins.monitor.ui import MonitorPanel
from editor_gui.plugins.project.tests._clicks import Clicks
from editor_gui.strings import S as APP
from xknxeditor.app.plugins.connection.messages import S as M
from xknxeditor.app.plugins.connection.service import BusmonitorState, ConnectionState
from xknxeditor.app.plugins.monitor.formatting import ProjectIndex
from xknxeditor.app.plugins.monitor.service import MonitorKind, MonitorService
from xknxeditor.app.plugins.project.program_queue import QueueItem
from xknxeditor.download.download import DownloadResult
from xknxeditor.download.scope import DownloadScope

from .downloading_editor import DownloadingEditor, downloading_editor


@pytest.fixture
def editor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[DownloadingEditor]:
    yield from downloading_editor(tmp_path, monkeypatch)


@pytest.fixture
def clicks(monkeypatch: pytest.MonkeyPatch) -> Iterator[Clicks]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 700)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield Clicks(monkeypatch, plugin_module)
    imgui.destroy_context(ctx)


@pytest.fixture
def shown(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The texts drawn."""
    texts: list[str] = []
    for name in ("text_wrapped", "text_disabled"):
        real = getattr(imgui, name)

        def draw(text: str, real: Callable[[str], None] = real) -> None:
            texts.append(text)
            real(text)

        monkeypatch.setattr(imgui, name, draw)
    return texts


def _frames(draw: Callable[[], object], count: int = 3) -> None:
    for _ in range(count):
        imgui.new_frame()
        draw()
        imgui.end_frame()


def _open_dialogs() -> list[str]:
    return [popup.window.name for popup in imgui.get_current_context().open_popup_stack]


def test_the_bus_monitor_does_not_cut_a_download(editor: DownloadingEditor) -> None:
    download = editor.download()
    editor.service.start_busmonitor()
    editor.settle()
    assert editor.service.busmonitor_state is BusmonitorState.OFF
    assert not editor.device.closed
    editor.assert_loaded(download)
    # Afterwards it starts.
    editor.service.start_busmonitor()
    editor.wait_until(
        lambda: editor.service.busmonitor_state is BusmonitorState.RUNNING
    )
    assert editor.device.closed


def test_another_connection_type_does_not_cut_a_download(
    editor: DownloadingEditor,
) -> None:
    download = editor.download()
    editor.plugin.switch_connection_type(ConnectionType.TUNNELING_TCP)
    editor.settle()
    assert editor.plugin.connection_type == "tunneling"
    assert not editor.device.closed
    editor.assert_loaded(download)
    editor.plugin.switch_connection_type(ConnectionType.TUNNELING_TCP)
    editor.wait_until(lambda: editor.connects == 1)
    assert editor.plugin.connection_type == "tunneling_tcp"


def test_disconnect_does_not_cut_a_download_at_once(editor: DownloadingEditor) -> None:
    download = editor.download()
    editor.plugin.disconnect()
    editor.settle()
    assert editor.plugin.connected
    assert not editor.device.closed
    editor.assert_loaded(download)


def test_the_question_names_the_download_and_keeps_it(
    editor: DownloadingEditor, clicks: Clicks, shown: list[str]
) -> None:
    download = editor.download()
    editor.plugin.disconnect()
    _frames(editor.window.render_window)
    (title,) = _open_dialogs()
    assert title.startswith(APP.EXIT_PENDING_TITLE)
    assert S.DISCONNECT_PENDING_TEXT in shown
    assert APP.STATUS_PROGRAMMING.format(address="1.1.9") in shown
    clicks.button = APP.EXIT_KEEP_WORKING
    _frames(editor.window.render_window)
    assert _open_dialogs() == []
    assert editor.plugin.connected
    editor.assert_loaded(download)


def test_confirmed_it_disconnects_also_from_a_hanging_operation(
    editor: DownloadingEditor, clicks: Clicks
) -> None:
    download = editor.download()
    editor.plugin.disconnect()
    _frames(editor.window.render_window)
    clicks.button = S.DISCONNECT_ANYWAY
    _frames(editor.window.render_window)
    assert _open_dialogs() == []
    editor.wait_until(lambda: editor.service.state is ConnectionState.DISCONNECTED)
    # The operation still holds the bus: it does not keep the bus monitor from starting now.
    assert editor.service.busy_operation == ("program", "1.1.9")
    editor.service.start_busmonitor()
    editor.wait_until(
        lambda: editor.service.busmonitor_state is BusmonitorState.RUNNING
    )
    editor.assert_cut_off(download)


def test_the_question_goes_away_with_the_download(
    editor: DownloadingEditor, clicks: Clicks
) -> None:
    download = editor.download()
    editor.plugin.disconnect()
    _frames(editor.window.render_window)
    assert len(_open_dialogs()) == 1
    editor.assert_loaded(download)
    editor.wait_until(lambda: editor.service.busy_operation is None)
    _frames(editor.window.render_window)
    assert _open_dialogs() == []
    assert editor.plugin.connected
    # Nothing is left of it: the next one disconnects at once.
    editor.plugin.disconnect()
    editor.wait_until(lambda: editor.device.closed)


def test_the_question_waits_for_an_open_popup(
    editor: DownloadingEditor, clicks: Clicks
) -> None:
    download = editor.download()
    editor.plugin.disconnect()

    def frame(close: bool = False) -> None:
        if imgui.begin_popup("palette"):
            if close:
                imgui.close_current_popup()
            imgui.end_popup()
        editor.window.render_window()

    imgui.new_frame()
    imgui.open_popup("palette")
    frame()
    imgui.end_frame()
    _frames(frame)
    assert not any(APP.EXIT_PENDING_TITLE in name for name in _open_dialogs())
    _frames(lambda: frame(close=True), 1)
    _frames(frame)
    (title,) = _open_dialogs()
    assert title.startswith(APP.EXIT_PENDING_TITLE)
    editor.assert_loaded(download)


@pytest.mark.parametrize("background", [False, True])
def test_waiting_operations_count_a_periodic_refresh_does_not(
    editor: DownloadingEditor, background: bool
) -> None:
    editor.queue.enqueue(
        QueueItem(1, "1.1.9", "D1", DownloadScope.FULL, background=background)
    )
    assert (editor.plugin.operation_on_connection is None) is background
    editor.plugin.disconnect()
    editor.settle()
    assert editor.device.closed is background


def test_without_the_operations_queue_the_running_operation_counts(
    editor: DownloadingEditor,
) -> None:
    editor.plugin._api.operations = None
    assert editor.plugin.operation_on_connection is None
    assert editor.service.begin_operation("restart", "1.1.9")
    assert "1.1.9" in editor.plugin.operation_on_connection


def test_a_connection_not_open_yet_is_given_up_at_once(
    editor: DownloadingEditor,
) -> None:
    assert editor.service.begin_operation("restart", "1.1.9")
    editor.plugin._state = ConnectionState.CONNECTING
    editor.plugin.disconnect()
    editor.wait_until(lambda: editor.service.state is ConnectionState.DISCONNECTED)


def test_the_menu_shows_why_the_connection_type_stays(
    editor: DownloadingEditor,
    clicks: Clicks,
    shown: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    editor.plugin._gateway_info = SimpleNamespace(
        supports_tunnelling=True, supports_tunnelling_tcp=True, supports_routing=False
    )
    disabled: list[bool] = []

    def radio_button(_label: str, _active: bool) -> bool:
        flags = imgui.get_current_context().current_item_flags
        disabled.append(bool(flags & imgui.ItemFlags_.disabled))
        return False

    monkeypatch.setattr(plugin_module, "radio_button", radio_button)
    _frames(editor.window._render_connected_transport, 1)
    assert disabled == [False, False] and shown == []
    download = editor.download()
    disabled.clear()
    _frames(editor.window._render_connected_transport, 1)
    assert disabled == [True, True]
    operation = APP.STATUS_PROGRAMMING.format(address="1.1.9")
    assert shown == [M.OPERATION_ON_CONNECTION.format(operation=operation)]
    editor.assert_loaded(download)


def test_the_bus_monitor_shows_why_it_does_not_start(
    editor: DownloadingEditor,
    clicks: Clicks,
    shown: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service = MonitorService(editor.service)
    panel = MonitorPanel(service, editor.service, lambda: [], ProjectIndex)
    view = panel._views[MonitorKind.BUS]  # pyright: ignore[reportPrivateUsage]
    startable: list[bool] = []

    def icon_button(icon: str, _name: str, _hint: str, enabled: bool) -> bool:
        if icon == table_module.ICON_START:
            startable.append(enabled)
        return False

    monkeypatch.setattr(view, "_icon_button", icon_button)

    def draw() -> None:
        view._render_toolbar()  # pyright: ignore[reportPrivateUsage]
        view._render_status()  # pyright: ignore[reportPrivateUsage]

    operation = APP.STATUS_PROGRAMMING.format(address="1.1.9")
    note = MONITOR.BUSMON_OPERATION.format(operation=operation)
    _frames(draw, 1)
    assert startable == [True] and note not in shown
    download = editor.download()
    _frames(draw, 1)
    assert startable == [True, False] and note in shown
    editor.assert_loaded(download)
    editor.wait_until(lambda: editor.service.busy_operation is None)
    shown.clear()
    _frames(draw, 1)
    assert startable[-1] and note not in shown


@pytest.mark.parametrize("change", ["address", "local device"])
def test_a_usb_interface_is_not_opened_again_during_a_download(
    editor: DownloadingEditor, change: str
) -> None:
    plugin = editor.plugin
    plugin._usb_target = MagicMock()
    opened: list[str] = []

    async def opens(*_: object) -> None:
        opened.append(change)

    plugin._write_usb_address = plugin._switch_usb_local_device = opens

    def start() -> Future[None]:
        if change == "address":
            return plugin.set_usb_interface_address("1.1.20")
        return plugin.set_usb_local_device(True)

    download = editor.download()
    with pytest.raises(ValueError, match=r"1\.1\.9"):
        start()
    assert opened == []
    editor.assert_loaded(download)
    editor.wait_until(lambda: editor.service.busy_operation is None)
    start().result(60)
    assert opened == [change]


def test_the_download_of_the_interfaces_own_address_opens_it_again(
    editor: DownloadingEditor,
) -> None:
    plugin = editor.plugin
    plugin._usb_target = MagicMock()
    opened: list[str] = []

    async def write(_session: int, address: object, result: object) -> object:
        opened.append(str(address))
        return result

    plugin._write_usb_address = write
    # The operation itself, holding the bus while it opens the connection again.
    future = editor.service._write_local_device_address("1.1.20", "Actuator")  # pyright: ignore[reportPrivateUsage]
    assert future is not None
    assert future.result(60) == DownloadResult()
    assert opened == ["1.1.20"]
