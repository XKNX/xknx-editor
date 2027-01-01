"""A dialog whose content fails in every frame closes: its buttons are never reached, so nothing
else would close it, and it takes every click."""

from __future__ import annotations

import sys
import threading
from collections.abc import Callable, Iterator
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from imgui_bundle import imgui

from editor_gui import classic as main
from editor_gui import draw_guard
from editor_gui.app import instances
from editor_gui.classic import KnxGuiApp
from editor_gui.plugins.connection.plugin import ConnectionPlugin
from editor_gui.plugins.keyring.ui import KeyringPanel
from editor_gui.plugins.project.ui.abb_ibus import AbbIbusPanel
from editor_gui.plugins.project.ui.button_progress import render_button_progress
from editor_gui.plugins.project.ui.dali_commissioning import DaliCommissioningPanel
from editor_gui.plugins.project.ui.function_suggestions import FunctionSuggestions
from editor_gui.plugins.project.ui.group_address_import import (
    GroupAddressImportDialog,
)
from editor_gui.plugins.project.ui.light_from_objects import LightFromObjects
from editor_gui.plugins.project.ui.mdt_dca import MdtDcaPanel
from editor_gui.plugins.project.ui.siemens_dali2 import SiemensDali2Panel
from editor_gui.plugins.project.ui.tunnel_group_addresses import TunnelGroupAddresses
from editor_gui.strings import S
from editor_gui.web.dialogs import DownloadNotice, WebOpenFile
from editor_gui.web.server import WebHub
from editor_gui.widgets import dialog
from xknxeditor.app.plugins.connection.session import ConnectionSession
from xknxeditor.app.plugins.logger.service import LogRecord, LogService
from xknxeditor.app.plugins.project.button_runner import ButtonRunner
from xknxeditor.proj import ProjectWriteError, WriteProblem
from xknxeditor.proj.core.ga_export import NewGaProject
from xknxeditor.proj.core.project_store_left_out import LeftOut, LeftOutKind

# pyright: reportPrivateUsage=false


@pytest.fixture(autouse=True)
def context(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(dialog, "_failures", {})
    monkeypatch.setattr(dialog, "_closed_by_error", set[str]())
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


def _open_dialogs() -> list[str]:
    """The names of the open dialogs, the topmost last."""
    return [popup.window.name for popup in imgui.get_current_context().open_popup_stack]


class _Dialogs:
    """The dialog "Below" and "Above", opened from it; the content of those in ``failing``
    fails."""

    def __init__(self) -> None:
        self.failing: set[str] = set()
        self.error: Exception = KeyError("boom")
        self.opening: list[str] = []
        self.drawn: list[str] = []
        self.told: list[ProjectWriteError] = []
        self._draw = draw_guard.guarded(
            "overlays", lambda: self._dialog("Below"), not_saved=self.told.append
        )

    def _dialog(self, name: str) -> None:
        title = f"{name}###{name.lower()}"
        if name in self.opening:
            self.opening.remove(name)
            imgui.open_popup(title)
        if not dialog.begin_dialog(title, width=300):
            return
        if name == "Below":
            self._dialog("Above")
        if name in self.failing:
            # Inside a part of the dialog, as a table or a list.
            imgui.begin_child("part")
            raise self.error
        self.drawn.append(name)
        dialog.dialog_buttons("Close")
        dialog.end_dialog()

    def frames(self, count: int = 1) -> list[str]:
        """The dialogs drawn to their end in the last of ``count`` frames."""
        for _ in range(count):
            self.drawn.clear()
            imgui.new_frame()
            self._draw()
            imgui.end_frame()
            imgui.render()
        return self.drawn


@pytest.fixture
def dialogs() -> _Dialogs:
    shown = _Dialogs()
    shown.opening = ["Below", "Above"]
    assert shown.frames(4) == ["Above", "Below"]
    return shown


def _errors(log: LogService) -> list[LogRecord]:
    return [r for r in log.get_records() if r.level == "error"]


def test_a_dialog_that_keeps_failing_closes_and_can_be_opened_again(
    dialogs: _Dialogs,
) -> None:
    log = LogService()
    dialogs.failing = {"Below"}
    dialogs.frames(2)
    assert "Below###below" in _open_dialogs()
    dialogs.frames(2)
    assert _open_dialogs() == []
    # The dialog, not only where it is drawn.
    (record,) = _errors(log)
    assert record.payload["where"] == "overlays"
    assert record.payload["error"] == "KeyError: 'boom' (in the dialog \"Below\")"
    dialogs.failing.clear()
    dialogs.opening = ["Below"]
    assert dialogs.frames(4) == ["Below"]


def test_only_the_dialog_that_fails_closes(dialogs: _Dialogs) -> None:
    dialogs.failing = {"Above"}
    dialogs.frames(3)
    assert _open_dialogs() == ["Below###below"]
    assert dialogs.frames() == ["Below"]


def test_a_dialog_that_fails_now_and_then_stays_open(dialogs: _Dialogs) -> None:
    for _ in range(4):
        dialogs.failing = {"Above"}
        dialogs.frames(2)
        dialogs.failing.clear()
        assert dialogs.frames() == ["Above", "Below"]


def test_a_dialog_that_cannot_save_in_any_frame_closes(dialogs: _Dialogs) -> None:
    log = LogService()
    dialogs.error = ProjectWriteError(WriteProblem.FULL, "the disk is full")
    dialogs.failing = {"Above"}
    dialogs.frames(3)
    assert _open_dialogs() == ["Below###below"]
    assert dialogs.told and _errors(log) == []


def test_a_dialog_closed_before_the_error_stays_closed() -> None:
    def draw() -> None:
        imgui.open_popup("Done")
        if dialog.begin_dialog("Done"):
            imgui.close_current_popup()
            raise KeyError("boom")

    guard = draw_guard.guarded("overlays", draw)
    for _ in range(5):
        imgui.new_frame()
        guard()
        imgui.end_frame()
        assert _open_dialogs() == []


def test_a_failing_menu_in_a_dialog_closes_the_dialog() -> None:
    """The menu goes with it, else it would keep the dialog's place."""
    first = [True]

    def draw() -> None:
        if first[0]:
            imgui.open_popup("Around")
        if not dialog.begin_dialog("Around", width=300):
            return
        if first[0]:
            imgui.open_popup("menu")
            first[0] = False
        if imgui.begin_popup("menu"):
            raise KeyError("boom")
        dialog.end_dialog()

    guard = draw_guard.guarded("overlays", draw)
    for _ in range(6):
        imgui.new_frame()
        guard()
        imgui.end_frame()
    assert _open_dialogs() == []


# --- dialogs that open again as long as something is asked for -----------------------------


def _app(**state: Any) -> SimpleNamespace:
    service = SimpleNamespace(download_generation=1)
    return SimpleNamespace(_project_service=service, _bg_thread=None, **state)


def _language() -> Callable[[], None]:
    app = _app(_language_question="de")
    return lambda: KnxGuiApp._render_language_question(app)


def _overwrite() -> Callable[[], None]:
    app = _app(_overwrite_queue=[("a.xknx", lambda: None, "Replace?")])
    return lambda: KnxGuiApp._render_overwrite_modal(app)


def _project_import_failure() -> Callable[[], None]:
    app = _app(_import_failure=MagicMock(), _import_thread=None)
    return lambda: KnxGuiApp._render_import_failure_modal(app)


def _copy_conflict() -> Callable[[], None]:
    app = _app(_copy_conflict=(MagicMock(), MagicMock()))
    return lambda: KnxGuiApp._render_copy_conflict_modal(app)


def _newer_project() -> Callable[[], None]:
    app = _app(_newer_project=(MagicMock(), MagicMock()))
    return lambda: KnxGuiApp._render_newer_project_modal(app)


def _import_result() -> Callable[[], None]:
    app = _app(
        _knxprod_msg="Nothing new",
        _import_rows=None,
        _knxprod_result=None,
        _import_rows_result=None,
    )
    return lambda: KnxGuiApp._render_knxprod_result_modal(app)


def _signing_warning() -> Callable[[], None]:
    app = _app(_signing_warning_pending=("a.knxproj", 1))
    return lambda: KnxGuiApp._render_signing_warning_modal(app)


def _sign_export() -> Callable[[], None]:
    app = _app(_export_pending=("a.knxproj", 1), _myknx_prompt_requested=False)
    return lambda: KnxGuiApp._render_myknx_sign_modal(app)


def _project_store() -> Callable[[], None]:
    app = _app(_projectstore_confirm=(Path("store"), "guid", 1))
    return lambda: KnxGuiApp._render_projectstore_confirm_modal(app)


def _project_store_keys() -> Callable[[], None]:
    app = _app(_projectstore_keys_confirm=(Path("store"), "guid", 1))
    return lambda: KnxGuiApp._render_projectstore_keys_modal(app)


def _project_store_left_out() -> Callable[[], None]:
    left_out = [LeftOut(LeftOutKind.FUNCTIONS, 1)]
    app = _app(_projectstore_left_out_confirm=(Path("store"), "guid", 1, left_out))
    return lambda: KnxGuiApp._render_projectstore_left_out_modal(app)


def _disconnect() -> Callable[[], None]:
    plugin = SimpleNamespace(disconnect_asked=True, operation_on_connection="1.1.1")
    return lambda: ConnectionPlugin._render_disconnect_question(
        SimpleNamespace(session=plugin)
    )


def _select_connection() -> Callable[[], None]:
    waiting: Future[bool] = Future()
    plugin = SimpleNamespace(
        _operation_pending=waiting,
        _operation_users=1,
        _state=None,
        select_open=True,
        selection_cancelled=False,
    )
    plugin.cancel_select_connection = lambda: (
        ConnectionSession.cancel_select_connection(plugin)
    )
    window = SimpleNamespace(session=plugin, _select_shown=False)
    return lambda: ConnectionPlugin._render_select_connection(window)


def _startup_question() -> Callable[[], None]:
    plugin = SimpleNamespace(startup_question_due=True)
    return lambda: ConnectionPlugin._render_startup_question(
        SimpleNamespace(session=plugin)
    )


def _suggestions() -> Callable[[], None]:
    suggestions = FunctionSuggestions(MagicMock(), MagicMock(), str)
    suggestions._open = True
    return lambda: suggestions.render([], False)


def _tunnel() -> Callable[[], None]:
    tunnel = TunnelGroupAddresses(lambda _n: [], lambda: [], MagicMock())
    tunnel._follow(1)
    tunnel._interface = MagicMock()
    return lambda: tunnel.render_dialog(1)


def _mdt_read() -> Callable[[], None]:
    state = MagicMock(confirm_read=True)
    editor = MagicMock()
    device = MagicMock(node_id=1)
    return lambda: MdtDcaPanel._confirm_symbol_read(editor, device, state)


def _mdt_program() -> Callable[[], None]:
    state = MagicMock(operation=None, include_defaults=True, comparison={})
    state.pending_revision = 1
    panel = MagicMock(_queue=None)
    view: dict[str, Any] = {"defaults": [], "symbols": [], "slots": 0}

    def render() -> None:
        imgui.begin("Device")
        MdtDcaPanel._symbol_operations(
            panel, MagicMock(), MagicMock(revision=1), state, view
        )
        imgui.end()

    return render


def _dali() -> Callable[[], None]:
    panel = MagicMock(_project_generation=1)
    panel._current_channel.return_value = 0
    panel._state.return_value = SimpleNamespace(pending="new")
    return lambda: DaliCommissioningPanel._render_confirm(panel, MagicMock(), (1, "x"))


def _abb() -> Callable[[], None]:
    session = MagicMock()

    def answer(_question: object, _yes: bool) -> None:
        session.question = None

    session.answer = answer
    return lambda: AbbIbusPanel._confirm(MagicMock(), session)


def _siemens() -> Callable[[], None]:
    state: Any = SimpleNamespace(question=MagicMock())
    panel = MagicMock(_lock=threading.Lock())
    return lambda: SiemensDali2Panel._confirm(panel, MagicMock(), state, True)


def _group_address_import() -> Callable[[], None]:
    dialog = GroupAddressImportDialog()
    dialog.show_new_project(NewGaProject("P-1", 2))
    return dialog.render


def _button_script() -> Callable[[], None]:
    runner = ButtonRunner(MagicMock(), MagicMock())
    runner._run = MagicMock(hidden=False, future=Future())
    return lambda: render_button_progress(runner)


def _light() -> Callable[[], None]:
    light = LightFromObjects(MagicMock(), MagicMock())
    light.open(1)
    return lambda: light.render([], False)


_ASKED = [
    _language,
    _overwrite,
    _project_import_failure,
    _copy_conflict,
    _newer_project,
    _import_result,
    _signing_warning,
    _sign_export,
    _project_store,
    _project_store_keys,
    _project_store_left_out,
    _disconnect,
    _select_connection,
    _startup_question,
    _suggestions,
    _tunnel,
    _mdt_read,
    _mdt_program,
    _dali,
    _abb,
    _siemens,
    _group_address_import,
    _button_script,
    _light,
]


@pytest.fixture
def content_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    """The content of every dialog fails at its start."""
    real = dialog.begin_dialog

    def begin(*args: Any, **kwargs: Any) -> bool:
        if real(*args, **kwargs):
            raise KeyError("boom")
        return False

    for name, module in tuple(sys.modules.items()):
        if name.startswith("editor_gui.") and hasattr(module, "begin_dialog"):
            monkeypatch.setattr(module, "begin_dialog", begin)


def _open_after_each_frame(render: Callable[[], None], count: int = 12) -> list[bool]:
    guard = draw_guard.guarded("panel", render)
    shown: list[bool] = []
    for _ in range(count):
        imgui.new_frame()
        guard()
        imgui.end_frame()
        shown.append(bool(_open_dialogs()))
    return shown


@pytest.mark.usefixtures("content_fails")
@pytest.mark.parametrize("asked", _ASKED, ids=lambda f: f.__name__.strip("_"))
def test_a_question_that_fails_is_not_asked_on_and_on(
    asked: Callable[[], Callable[[], None]],
) -> None:
    shown = _open_after_each_frame(asked())
    assert shown[0] and not any(shown[4:])


@pytest.mark.usefixtures("content_fails")
def test_a_keyring_can_be_chosen_again_after_its_dialog_failed() -> None:
    window = KeyringPanel(MagicMock(), list)
    for _ in range(2):
        window._pending_path = "home.knxkeys"
        shown = _open_after_each_frame(window.render_import_prompt)
        assert shown[0] and not any(shown[4:])
        window._pending_export_path = "home.knxkeys"
        shown = _open_after_each_frame(window.render_export_prompt)
        assert shown[0] and not any(shown[4:])


@pytest.mark.usefixtures("content_fails")
def test_a_failing_file_dialog_of_the_browser_is_canceled(tmp_path: Path) -> None:
    hub = WebHub(tmp_path / "files")
    asked = WebOpenFile(hub, "Open")
    notice = DownloadNotice(hub, "files/1/a", "a")
    hub.host.add(notice)
    shown = _open_after_each_frame(hub.host.draw, 20)
    assert any(shown) and not any(shown[12:])
    # What waits for the file goes on, without one.
    assert asked.ready() and asked.result() == []
    assert hub.host.items == []


def test_the_exit_question_goes_on_after_the_dialog_below_it_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = _exit_app(monkeypatch)
    failing = [False]

    def draw() -> None:
        if imgui.get_frame_count() == 1:
            imgui.open_popup("Settings")
        if dialog.begin_dialog("Settings"):
            if failing[0]:
                raise KeyError("boom")
            dialog.end_dialog()
        app.render_exit_modal()

    monkeypatch.setattr(dialog, "nested_content", app.render_exit_modal)
    _open_after_each_frame(draw, 3)
    app._exit_requested = True
    _open_after_each_frame(draw, 3)
    below, question = _open_dialogs()
    assert below == "Settings" and question.startswith(S.EXIT_PENDING_TITLE)
    failing[0] = True
    _open_after_each_frame(draw, 6)
    assert _open_dialogs() == [question]


@pytest.mark.usefixtures("content_fails")
def test_a_failing_exit_question_keeps_the_app_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    app = _exit_app(monkeypatch)
    app._exit_requested = True
    update = MagicMock()
    app._finish_update = update
    shown = _open_after_each_frame(app.render_exit_modal)
    assert shown[0] and not any(shown[4:])
    assert not app._exit_requested
    update.assert_called_once_with(False)


def _exit_app(monkeypatch: pytest.MonkeyPatch) -> KnxGuiApp:
    """An app with a task the exit question asks about."""
    monkeypatch.setattr(
        instances, "_tasks_to_ask_about", lambda: [MagicMock(label="X")]
    )
    app = main.KnxGuiApp.__new__(main.KnxGuiApp)
    app._exit_requested = False
    app._finish_update = None
    app._take_web_exit_request = lambda: None
    app._go_on_ending = lambda: None
    app._operations_pending = lambda: False
    app._programming_led_left_on = lambda: None
    return app
