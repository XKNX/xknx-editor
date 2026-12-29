"""Shortcuts while a dialog is open: none of them reaches the project behind it, opens something
over it or takes the progress window away. Undo stays in the dialogs that change the project
directly, and behind the progress window it runs after the task."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest
from imgui_bundle import imgui

from editor_gui import classic as main
from editor_gui.app import background
from editor_gui.app.palette_search import PaletteItem, PaletteSearch
from editor_gui.classic import KnxGuiApp
from editor_gui.plugins.project.strings import S as PROJECT
from editor_gui.plugins.project.tests._clicks import Clicks
from editor_gui.plugins.project.tests.buildings_view_support import _panel
from editor_gui.plugins.project.ui import device_certificate
from editor_gui.plugins.project.ui.device_certificate import (
    CertificateState,
    DeviceCertificateDialog,
)
from editor_gui.plugins.project.ui.paste_special import PasteSpecialDialog
from editor_gui.plugins.project.ui.project_info import ProjectInfoPanel
from editor_gui.plugins.project.ui.spaces import _trade_devices_dialog
from editor_gui.settings_window import SettingsWindow
from editor_gui.strings import S
from editor_gui.tests.short_tasks_support import _Tasks
from editor_gui.widgets import dialog
from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _project_with_device,
)
from xknxeditor.app.plugins.project.paste import PasteTarget
from xknxeditor.app.settings_model import SettingsModel
from xknxeditor.proj.core.fdsk import Fdsk

# pyright: reportPrivateUsage=false

_CTRL, _SHIFT = imgui.Key.mod_ctrl, imgui.Key.mod_shift
_UNDO = (_CTRL, imgui.Key.z)
_REDO = [(_CTRL, imgui.Key.y), (_CTRL, _SHIFT, imgui.Key.z)]
# The shortcuts that open something.
_OPENING = [imgui.Key.n, imgui.Key.o, imgui.Key.e, imgui.Key.comma]
_SERIAL = bytes.fromhex("00FA12345678")


class _App(_Tasks):
    """The app with its shortcuts and the windows they open; ``asked`` gets the file dialogs."""

    def __init__(self, folder: Path, clicks: Clicks) -> None:
        super().__init__(folder, clicks)
        self.asked: list[str] = []
        self._settings_window = SettingsWindow(SettingsModel(lambda: []))
        self._new_project_requested = False
        self._palette_open = self._palette_focus = False
        self._palette_query = ""
        self._palette_index = 0
        self._palette_search = PaletteSearch()
        self._palette_project_items = ((-1, -1, ""), [])

    _handle_shortcuts = KnxGuiApp._handle_shortcuts

    def _palette_app(self) -> list[PaletteItem]:
        return []

    def _open_project(self) -> None:
        self.asked.append("open")

    def _export_knxproj(self) -> None:
        self.asked.append("export")

    def frames(self, count: int = 3) -> None:
        for _ in range(count):
            imgui.new_frame()
            imgui.begin("Window")
            self.gui_menu()
            self.panel()
            self._render_progress_modal()
            self._settings_window.render()
            self._render_new_project_modal()
            self._render_command_palette()
            imgui.end()
            imgui.end_frame()

    def key(self, *keys: imgui.Key) -> None:
        io = imgui.get_io()
        for down in (True, False):
            for key in keys:
                io.add_key_event(key, down)
            self.frames(2)

    def press_button(self, button: str) -> bool:
        """Press ``button`` in the row at the end of the open dialog; whether there was one."""
        self.clicks.button = button
        self.frames()
        pressed, self.clicks.button = self.clicks.button is None, None
        return pressed

    @property
    def open_windows(self) -> list[str]:
        """The names of the open dialogs and menus, the topmost last."""
        return [
            popup.window.name for popup in imgui.get_current_context().open_popup_stack
        ]


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_App]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.config_input_trickle_event_queue = False
    # On a Mac imgui swaps Ctrl and Cmd.
    io.config_mac_osx_behaviors = False
    params = SimpleNamespace(fps_idling=SimpleNamespace(fps_idle=0.0, fps_max=0.0))
    monkeypatch.setattr(background.hello_imgui, "get_runner_params", lambda: params)
    made = _App(tmp_path, Clicks(monkeypatch, main, device_certificate))
    made._project_service.set_project_name("Changed")
    yield made
    made.finish_tasks()
    made._project_service.close()
    imgui.destroy_context(context)


def _open_paste_special(app: _App) -> str:
    """Paste Special of a copied group address, as it opens; its title."""
    project = app._project_service
    address = project.create_group_address("1/2/3", "Lamp")
    assert address is not None
    pasted = PasteSpecialDialog(
        "test",
        group_style=lambda: project.group_address_style,
        group_ranges=project.get_group_range_tree,
        names=project.paste_names,
        on_paste=lambda *_: None,
    )
    app.panel = pasted.render
    pasted.open("group_address", [address], PasteTarget("group_range", None))
    app.frames()
    (title,) = app.open_windows
    assert not imgui.get_io().want_text_input
    return title


def _open_certificates(app: _App) -> None:
    project = app._project_service
    project.set_project_password("test")
    project.add_device_certificate(Fdsk(_SERIAL, bytes(range(16))).label)
    panel = ProjectInfoPanel(
        project.get_project_metadata,
        get_certificates=project.device_certificate_list,
        on_remove_certificate=project.remove_device_certificate,
    )
    app.panel = panel.render
    panel._certificates_open = True
    app.frames()


def test_undo_in_a_dialog_leaves_the_project_behind_it(app: _App) -> None:
    title = _open_paste_special(app)
    project = app._project_service
    before = project.revision
    app.key(*_UNDO)
    assert project.revision == before and project.group_addresses
    # Nor redo, of what was undone before the dialog opened.
    project.undo()
    before = project.revision
    for redo in _REDO:
        app.key(*redo)
    assert project.revision == before and project.can_redo()
    assert app.open_windows == [title]


def test_undo_after_the_dialog_closed(app: _App) -> None:
    _open_paste_special(app)
    app.key(imgui.Key.escape)
    assert app.open_windows == []
    app.key(*_UNDO)
    assert not app._project_service.group_addresses


def test_undo_behind_a_drop_down_of_a_dialog(app: _App) -> None:
    """The list is no dialog itself: the one below it counts."""

    def panel() -> None:
        if dialog.begin_dialog("Question"):
            if imgui.is_window_appearing():
                imgui.open_popup("list")
            if imgui.begin_popup("list"):
                imgui.text("Entry")
                imgui.end_popup()
            dialog.end_dialog()

    app.frames(1)
    app.panel = lambda: (imgui.open_popup("Question"), setattr(app, "panel", panel))
    app.frames(4)
    assert len(app.open_windows) == 2
    app.key(*_UNDO)
    assert app.open_project == "Changed"


@pytest.mark.parametrize("key", _OPENING)
def test_nothing_opens_over_a_dialog(app: _App, key: imgui.Key) -> None:
    title = _open_paste_special(app)
    app.key(_CTRL, key)
    assert app.open_windows == [title] and app.asked == []


@pytest.mark.parametrize("key", _OPENING)
def test_without_a_dialog_each_opens_its_own(app: _App, key: imgui.Key) -> None:
    app.frames()
    app.key(_CTRL, key)
    assert len(app.open_windows) + len(app.asked) == 1


def test_undo_and_redo_with_an_open_menu(app: _App) -> None:
    def panel() -> None:
        if imgui.begin_popup("menu"):
            imgui.text("Entry")
            imgui.end_popup()

    app.frames(1)
    app.panel = lambda: (imgui.open_popup("menu"), setattr(app, "panel", panel))
    app.frames()
    assert len(app.open_windows) == 1
    app.key(*_UNDO)
    assert app.open_project == "A"
    for redo in _REDO:
        app.key(*redo)
        assert app.open_project == "Changed"
        app.key(*_UNDO)


def test_undo_in_a_text_field_of_a_dialog_is_for_its_text(app: _App) -> None:
    app.key(_CTRL, imgui.Key.n)
    app.frames()
    assert imgui.get_io().want_text_input
    imgui.get_io().add_input_characters_utf8("House")
    app.frames()
    assert app._new_project_name == "House"
    app.key(*_UNDO)
    assert app._new_project_name != "House"
    assert app.open_project == "Changed"


def test_a_removed_device_certificate_comes_back(app: _App) -> None:
    """Remove does not ask, and nothing but undo brings it back."""
    _open_certificates(app)
    project = app._project_service
    before = app.open_windows
    app.clicks.items = {f"{PROJECT.PROJECT_CERTIFICATES_REMOVE}##{_SERIAL.hex()}"}
    app.frames()
    assert project.device_certificate_list() == []
    app.key(*_UNDO)
    assert project.device_certificate_list() == [(_SERIAL, "")]
    for redo in _REDO:
        app.key(*redo)
        assert project.device_certificate_list() == []
        app.key(*_UNDO)
    # Only undo and redo: nothing opens over it.
    for key in _OPENING:
        app.key(_CTRL, key)
    assert app.open_windows == before and app.asked == []


def test_undo_in_the_certificate_of_a_device_only_after_remove(app: _App) -> None:
    """The dialog also opens after a device was added: undo would take the device away."""
    project = app._project_service
    project.set_project_password("test")
    project.add_device_certificate(Fdsk(_SERIAL, bytes(range(16))).label)
    certificate = DeviceCertificateDialog(
        lambda _: None, project.remove_device_certificate
    )
    app.panel = certificate.render
    for _ in range(2):
        certificate.open("Switch", state=CertificateState(_SERIAL, True))
        app.frames()
        # Beside the text field.
        imgui.internal.clear_active_id()
        app.key(*_UNDO)
        assert project.device_certificate_list() == [(_SERIAL, "")]
        app.clicks.items = {PROJECT.PROJECT_CERTIFICATES_REMOVE}
        app.frames(1)
        assert app.press_button(PROJECT.PROJECT_CERTIFICATES_REMOVE)
        assert project.device_certificate_list() == []
        app.key(*_UNDO)
        assert project.device_certificate_list() == [(_SERIAL, "")]


def test_a_device_put_into_a_trade_is_taken_out_again(
    app: _App, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A click in "Add Devices" of a trade adds the device, and the dialog stays open."""
    project = _project_with_device(app.folder)[1]
    monkeypatch.setattr(app, "_project_service", project)
    trade = project.create_trade(None, "Lighting")
    assert trade is not None
    panel = _panel(project, [])
    app.panel = panel.render
    panel._pending_popup_id = _trade_devices_dialog(trade)
    app.frames()
    before = app.open_windows
    assert len(before) == 1

    def devices() -> int:
        return len(project.get_trade_tree()[0].devices)

    selectable = imgui.selectable
    with monkeypatch.context() as patch:
        patch.setattr(
            imgui,
            "selectable",
            lambda label, *args: (
                "##tradepick" in label or selectable(label, *args)[0],
                False,
            ),
        )
        app.frames(1)
    assert devices() == 1
    app.key(*_UNDO)
    assert devices() == 0 and app.open_windows == before


@pytest.fixture
def import_running(app: _App) -> Iterator[threading.Event]:
    """An import that goes on until the event is set."""
    over = threading.Event()
    cancel = threading.Event()
    app._run_bg("Importing", lambda: over.wait(20) and None, cancel=cancel)
    app.frames()
    assert app.open_windows == [S.PROGRESS_TITLE]
    yield over
    over.set()


@pytest.mark.parametrize("key", [imgui.Key.p, *_OPENING])
def test_the_progress_window_stays(
    app: _App, import_running: threading.Event, key: imgui.Key
) -> None:
    app.key(_CTRL, key)
    app.key(imgui.Key.escape)
    assert app.open_windows == [S.PROGRESS_TITLE] and app.asked == []
    import_running.set()
    app.finish_tasks()
    app.frames()
    # Nothing that was pressed behind it opens later.
    assert app.open_windows == []


@pytest.mark.parametrize("key", [imgui.Key.p, *_OPENING])
def test_the_progress_window_comes_first_in_the_frame_the_task_starts(
    app: _App, key: imgui.Key
) -> None:
    app.frames()
    over = threading.Event()
    app._after_bg(lambda: app._run_bg("Importing", lambda: over.wait(20) and None))
    app.key(_CTRL, key)
    assert app.open_windows == [S.PROGRESS_TITLE] and app.asked == []
    over.set()


def test_undo_behind_the_progress_window_runs_after_the_task(
    app: _App, import_running: threading.Event
) -> None:
    app.key(*_UNDO)
    assert app.open_project == "Changed"
    import_running.set()
    app.finish_tasks()
    assert app.open_project == "A"


def test_the_palette_does_not_open_over_a_dialog(app: _App) -> None:
    title = _open_paste_special(app)
    app.key(_CTRL, imgui.Key.p)
    assert app.open_windows == [title]
    # Nor later, once the dialog is closed.
    app.key(imgui.Key.escape)
    assert app.open_windows == []


def test_the_palette_does_not_take_what_was_typed_in_a_dialog(app: _App) -> None:
    app.key(_CTRL, imgui.Key.n)
    app.frames()
    before = app.open_windows
    assert len(before) == 1 and imgui.get_io().want_text_input
    imgui.get_io().add_input_characters_utf8("House")
    app.frames()
    app.key(_CTRL, imgui.Key.p)
    assert app.open_windows == before
    assert app._new_project_name == "House"


def test_the_palette_does_not_open_over_a_dialog_with_undo(app: _App) -> None:
    _open_certificates(app)
    before = app.open_windows
    app.key(_CTRL, imgui.Key.p)
    assert app.open_windows == before


def test_the_palette_opens_from_a_text_field_outside_a_dialog(app: _App) -> None:
    def panel() -> None:
        if imgui.is_window_appearing():
            imgui.set_keyboard_focus_here()
        imgui.input_text("##name", "Lamp")

    app.panel = panel
    app.frames()
    assert imgui.get_io().want_text_input
    app.key(_CTRL, imgui.Key.p)
    assert len(app.open_windows) == 1


def test_the_palette_opens_with_an_open_menu(app: _App) -> None:
    def panel() -> None:
        if imgui.begin_popup("menu"):
            imgui.text("Entry")
            imgui.end_popup()

    app.frames(1)
    app.panel = lambda: (imgui.open_popup("menu"), setattr(app, "panel", panel))
    app.frames()
    menu = app.open_windows
    assert len(menu) == 1
    app.key(_CTRL, imgui.Key.p)
    assert len(app.open_windows) == 1 and app.open_windows != menu
