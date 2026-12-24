"""Another project opened while a dialog of the main window is open, as an MCP client does it: the
dialog asked about the project before and must not act on the one open now. Save As goes on with
the same project, so a dialog stays."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from imgui_bundle import imgui

from editor_gui import file_dialogs, main
from editor_gui.main import KnxGuiApp
from editor_gui.plugins.base import Logger
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.project.local_copy import LocalCopy
from editor_gui.plugins.project.service import ProjectService
from editor_gui.plugins.project.tests._clicks import Clicks
from editor_gui.plugins.project.tests._damage import (
    damaged_page,
    damaged_text,
    garbage,
)
from editor_gui.strings import S
from editor_gui.tests.app_patch import patch_app_global
from editor_gui.widgets.password_form import NewPasswordForm
from editor_gui.widgets.toasts import Toasts, log_toast
from xknxeditor.proj.core.knxproj_export import ExportResult

# pyright: reportPrivateUsage=false

_PASSWORD = "geheim"


class _FileDialog:
    """A save dialog that stays open until it is answered."""

    def __init__(self) -> None:
        self.answer: str | None = None

    def ready(self, _timeout: int = 0) -> bool:
        return self.answer is not None

    def kill(self) -> bool:
        return True

    def result(self) -> str:
        return self.answer or ""


class _App(KnxGuiApp):
    """The app with project A open and only the parts these dialogs use. Background tasks run at
    once, or when the test says so (``tasks``)."""

    def __init__(self, folder: Path, clicks: Clicks) -> None:
        log = LogService()
        self.folder = folder
        self.clicks = clicks
        self.log = log
        self._log = Logger(log, "app")
        self._catalog_service = CatalogService(folder / "c.xknxcatalog")
        self._project_service = ProjectService(self._catalog_service)
        self._project_service.set_logger(Logger(log, "project"))
        self._toasts = Toasts()
        self._bg_thread = self._import_thread = self._myknx_thread = None
        self._bg_followups = deque()
        self._short_tasks = deque()
        for name in (
            "open_file",
            "url_folder",
            "url_files",
            "save_project",
            "save_as",
            "open_project",
            "export_knxproj",
            "export_ga_export",
            "projectstore",
            "installer_guid",
            "import_knxproj_save",
            "import_ga_export_save",
        ):
            setattr(self, f"_{name}_dialog", None)
        self._overwrite_queue = []
        self._overwrite_popup_open = False
        self._new_password_requested = False
        self._new_password_action = self._new_password_cancel = None
        self._new_password_prompt = None
        self._new_password_form = NewPasswordForm()
        self._compact_analysis = None
        self._compact_confirm_requested = False
        self._export_summary = None
        self._export_summary_requested = False
        self._export_remove_unused = False
        self._export_schema = "20"
        self._ui_executor = MagicMock(submit=lambda work: work())
        # These write the settings of the user.
        self._add_recent = MagicMock()
        self._remove_recent = MagicMock()
        # What the dialogs of a plugin called.
        self.ran: list[str] = []
        self.later = False
        self.tasks: list[Callable[[], None]] = []
        for letter in "BA":
            self._project_service.new(self.file(letter), name=letter)

    def __getattr__(self, name: str) -> Any:
        part = MagicMock()
        setattr(self, name, part)
        return part

    def _can_launch_file_dialog(self, *, show_error: bool = True) -> bool:
        return True

    def _run_bg(self, text: str, fn: Callable[[], None], **_options: Any) -> None:
        if self.later:
            self.tasks.append(fn)
        else:
            fn()

    def _run_short(self, text: str, fn: Callable[[], None]) -> None:
        self._run_bg(text, fn)

    def file(self, letter: str) -> Path:
        return self.folder / f"{letter}.xknx"

    def switch(self, letter: str = "B") -> None:
        self._project_service.open(self.file(letter))

    @property
    def open_project(self) -> str | None:
        info = self._project_service.get_project_metadata()
        return info.name if info is not None else None

    def devices(self) -> list[str]:
        project = self._project_service
        return [d.name for d in (*project.devices, *project.unloaded_devices)]

    def wait_for_export(self) -> None:
        if self._myknx_thread is not None:
            self._myknx_thread.join(20)

    @property
    def told(self) -> list[str]:
        """The messages shown, with those the app makes from the log."""
        logged = (
            log_toast(r.level, r.plugin, r.event, r.payload)
            for r in self.log.get_records()
        )
        return [t.text for t in self._toasts.items] + [t for t in logged if t]

    def frames(self, count: int = 3) -> None:
        for _ in range(count):
            imgui.new_frame()
            imgui.begin("Window")
            self._poll_dialogs()
            self._render_new_password_modal()
            self._render_overwrite_modal()
            self._render_compact_modal()
            self._render_export_summary_modal()
            imgui.end()
            imgui.end_frame()

    def press(self, button: str) -> bool:
        """Press ``button`` of the open dialog; whether there was one."""
        self.clicks.button = button
        self.frames()
        pressed = self.clicks.button is None
        self.clicks.button = None
        return pressed


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_App]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    made = _App(tmp_path, Clicks(monkeypatch, main))
    patch_app_global(monkeypatch, "dialog_buttons", main.dialog_buttons)
    yield made
    made._project_service.close()
    imgui.destroy_context(context)


def _popup_open() -> bool:
    return bool(imgui.get_current_context().open_popup_stack)


def _name_in(file: Path, folder: Path) -> str | None:
    """The name of the project stored in ``file``."""
    service = ProjectService(CatalogService(folder / "other.xknxcatalog"))
    service.set_logger(Logger(LogService(), "project"))
    service.open(file)
    info = service.get_project_metadata()
    service.close()
    return info.name if info is not None else None


# --- a project that cannot be opened -----------------------------------------------------------


@pytest.mark.parametrize("damage", [garbage, damaged_page])
def test_a_damaged_project_is_told_in_a_dialog_and_does_not_stay_open(
    app: _App, damage: Callable[[Path], None]
) -> None:
    damage(app.file("B"))
    app._open_xknx(str(app.file("B")), lambda *_: None, consented=True)
    app._backups_plugin.offer_restore.assert_called_once_with(
        str(app.file("B")), app.file("A")
    )
    assert not app._project_service.is_open
    assert app.told == []
    app._add_recent.assert_not_called()


def _on_a_drive(
    app: _App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Path, Path]:
    """A closed project on a network drive, and its local copy."""
    project = app._project_service
    home, copies = tmp_path / "net" / "p.xknx", tmp_path / "copies"
    home.parent.mkdir()
    copies.mkdir()
    monkeypatch.setattr(project, "_mirror_dir", lambda: copies)
    monkeypatch.setattr(project, "_needs_mirror", lambda path: path == home)
    project.new(home)
    copy = project.working_path
    assert copy is not None
    project.close()
    return home, copy


def test_the_file_on_the_drive_is_opened_when_the_local_copy_is_damaged(
    app: _App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home, copy = _on_a_drive(app, tmp_path, monkeypatch)
    damaged_page(copy)
    app._open_xknx(str(home), lambda *_: None, consented=True)
    app._backups_plugin.offer_restore.assert_not_called()
    project = app._project_service
    assert project.path == home
    (kept,) = [p for p in home.parent.iterdir() if p != home]
    ((level, text),) = project.take_notices()
    assert level == "warning"
    assert str(kept) in text


@pytest.mark.parametrize("on_drive", [True, False])
def test_a_damaged_local_copy_is_not_written_to_the_drive(
    app: _App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, on_drive: bool
) -> None:
    project = app._project_service
    home, copy = _on_a_drive(app, tmp_path, monkeypatch)
    intact = home.read_bytes()
    damaged_text(copy)
    damaged = copy.read_bytes()
    if not on_drive:
        home.unlink()
    app._open_xknx(str(home), lambda *_: None, consented=True)
    app._backups_plugin.offer_restore.assert_called_once()
    assert not project.is_open
    assert (home.read_bytes() if home.exists() else None) == (
        intact if on_drive else None
    )
    assert copy.read_bytes() == damaged
    # Nor is it said that the copy was opened.
    assert project.take_notices() == []


def test_a_project_the_disk_has_no_room_for_is_told_in_a_dialog(
    app: _App, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home, copy = _on_a_drive(app, tmp_path, monkeypatch)
    app._project_service.open(app.file("A"))
    damaged_page(copy)
    monkeypatch.setattr(
        LocalCopy, "_keep", MagicMock(side_effect=OSError(28, "No space left"))
    )
    app._open_xknx(str(home), lambda *_: None, consented=True)
    app._backups_plugin.offer_restore.assert_called_once_with(str(home), app.file("A"))
    assert not app._project_service.is_open
    assert app.told == []


def test_a_project_stays_open_when_the_next_one_fails_before_it_is_closed(
    app: _App, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        app._project_service, "_working_for", MagicMock(side_effect=ValueError("no"))
    )
    app._open_xknx(str(app.file("B")), lambda *_: None, consented=True)
    app._backups_plugin.offer_restore.assert_called_once_with(str(app.file("B")), None)
    assert app.open_project == "A"
    assert app.told == []


def test_a_missing_project_is_told_in_a_dialog_and_the_open_one_stays(
    app: _App,
) -> None:
    missing = str(app.file("C"))
    app._do_open_project(missing)
    app._backups_plugin.offer_restore.assert_called_once_with(missing)
    app._remove_recent.assert_called_once_with(missing)
    assert app.open_project == "A"
    assert app.told == []


# --- Save As -----------------------------------------------------------------------------------


@pytest.fixture
def dialog(app: _App, monkeypatch: pytest.MonkeyPatch) -> _FileDialog:
    """The file dialog of Save As, asked for in project A."""
    made = _FileDialog()
    monkeypatch.setattr(file_dialogs, "save_file", lambda *_a, **_k: made)
    app._save_as()
    app.frames()
    return made


def test_save_as_does_not_save_the_project_opened_meanwhile(
    app: _App, dialog: _FileDialog, tmp_path: Path
) -> None:
    app.switch()
    target = tmp_path / "chosen.xknx"
    dialog.answer = str(target)
    app.frames()
    assert not target.exists()
    assert app._project_service.path == app.file("B")
    assert app.told == [S.SAVE_AS_OTHER_PROJECT.format(path=target)]
    app._add_recent.assert_not_called()


def test_save_as_does_not_ask_to_replace_a_file_for_another_project(
    app: _App, dialog: _FileDialog, tmp_path: Path
) -> None:
    target = tmp_path / "chosen.xknx"
    target.write_bytes(b"kept")
    app.switch()
    dialog.answer = str(target)
    app.frames()
    assert not _popup_open()
    assert target.read_bytes() == b"kept"
    assert app.told == [S.SAVE_AS_OTHER_PROJECT.format(path=target)]


def test_a_project_opened_while_save_as_asks_to_replace_a_file_is_not_saved_there(
    app: _App, dialog: _FileDialog, tmp_path: Path
) -> None:
    target = tmp_path / "chosen.xknx"
    target.write_bytes(b"kept")
    dialog.answer = str(target)
    app.frames()
    assert _popup_open()
    app.switch()
    assert app.press(S.BTN_OVERWRITE)
    assert target.read_bytes() == b"kept"
    assert app._project_service.path == app.file("B")
    assert app.told == [S.SAVE_AS_OTHER_PROJECT.format(path=target)]


def test_save_as_goes_on_after_another_save_as(
    app: _App, dialog: _FileDialog, tmp_path: Path
) -> None:
    app._project_service.save_as(tmp_path / "between.xknx")
    target = tmp_path / "chosen.xknx"
    dialog.answer = str(target)
    app.frames()
    assert app._project_service.path == target
    assert app.told == [S.SAVE_AS_OK.format(name=target.name)]
    app._project_service.close()
    assert _name_in(target, tmp_path) == "A"


# --- project password --------------------------------------------------------------------------


def _type_password(app: _App) -> None:
    # The field with the keyboard would keep its own text.
    imgui.internal.clear_active_id()
    app._new_password_form.password = app._new_password_form.repeat = _PASSWORD


def _ask_for_secure(app: _App) -> None:
    """Project A was opened with KNX Secure data, but has no password yet."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(app._project_service, "needs_password_setup", lambda: True)
        app._require_password_if_secure()


def _ask_for_plugin(app: _App) -> None:
    app._ask_project_password(
        "Why", lambda: app.ran.append("then"), lambda: app.ran.append("cancel")
    )


_ASKED = pytest.mark.parametrize("ask", [_ask_for_secure, _ask_for_plugin])


@_ASKED
@pytest.mark.parametrize("button", ["BTN_OK", "BTN_CANCEL"])
@pytest.mark.parametrize("shown", [True, False], ids=["open", "about to open"])
def test_the_password_dialog_does_not_touch_the_project_opened_meanwhile(
    app: _App, ask: Callable[[_App], None], button: str, shown: bool
) -> None:
    ask(app)
    if shown:
        app.frames()
        assert _popup_open()
    _type_password(app)
    app.switch()
    app.press(getattr(S, button))
    assert app.open_project == "B"
    assert app._project_service.project_password is None
    assert app.ran == []
    assert not _popup_open()
    # What was typed is not kept.
    assert app._new_password_form.password == ""


@_ASKED
def test_a_password_is_not_set_in_the_project_opened_before_the_task_runs(
    app: _App, ask: Callable[[_App], None]
) -> None:
    ask(app)
    app.frames()
    _type_password(app)
    app.later = True
    assert app.press(S.BTN_OK)
    app.switch()
    for task in app.tasks:
        task()
    assert app.open_project == "B"
    assert app._project_service.project_password is None
    assert app.ran == []


@_ASKED
def test_the_password_dialog_stays_after_save_as(
    app: _App, ask: Callable[[_App], None], tmp_path: Path
) -> None:
    ask(app)
    app.frames()
    _type_password(app)
    app._project_service.save_as(tmp_path / "copy.xknx")
    app.frames()
    assert app.press(S.BTN_OK)
    assert app._project_service.project_password == _PASSWORD


def test_declining_the_password_closes_its_own_project(app: _App) -> None:
    _ask_for_secure(app)
    app.frames()
    assert app.press(S.BTN_CANCEL)
    assert not app._project_service.is_open


@pytest.mark.parametrize("switch", [True, False])
def test_the_password_of_an_import_needs_no_open_project(
    app: _App, switch: bool
) -> None:
    app._project_service.close()
    chosen: list[str] = []
    app._request_new_password(chosen.append, lambda: None)
    app.frames()
    _type_password(app)
    if switch:
        app.switch()
    assert app.press(S.BTN_OK)
    assert chosen == [_PASSWORD]


def test_the_password_dialog_of_an_import_replaces_that_of_a_closed_project(
    app: _App,
) -> None:
    _ask_for_secure(app)
    app.frames()
    app._project_service.close()
    chosen: list[str] = []
    app._request_new_password(chosen.append, lambda: None)
    app.frames()
    _type_password(app)
    assert app.press(S.BTN_OK)
    assert chosen == [_PASSWORD]


# --- Compact Project ---------------------------------------------------------------------------


@pytest.fixture
def compacted(app: _App, monkeypatch: pytest.MonkeyPatch) -> list[str | None]:
    """The projects compacted."""
    names: list[str | None] = []
    compact = app._project_service.compact

    def record(*args: Any, **kwargs: Any) -> Any:
        names.append(app.open_project)
        return compact(*args, **kwargs)

    monkeypatch.setattr(app._project_service, "compact", record)
    return names


@pytest.mark.parametrize("shown", [True, False], ids=["open", "about to open"])
def test_compact_does_not_change_the_project_opened_meanwhile(
    app: _App, compacted: list[str | None], shown: bool
) -> None:
    app._start_compact_analysis()
    if shown:
        app.frames()
        assert _popup_open()
    app.switch()
    app.press(S.COMPACT_CONFIRM)
    assert compacted == []
    assert not _popup_open()


def test_compact_does_not_ask_about_another_project_than_analysed(app: _App) -> None:
    app.later = True
    app._start_compact_analysis()
    app.switch()
    for task in app.tasks:
        task()
    app.frames()
    assert not _popup_open()


def test_compact_does_not_change_the_project_opened_before_the_task_runs(
    app: _App, compacted: list[str | None]
) -> None:
    app._start_compact_analysis()
    app.frames()
    app.later = True
    assert app.press(S.COMPACT_CONFIRM)
    app.switch()
    for task in app.tasks:
        task()
    assert compacted == []


def test_compact_goes_on_after_save_as(
    app: _App, compacted: list[str | None], tmp_path: Path
) -> None:
    app._start_compact_analysis()
    app.frames()
    app._project_service.save_as(tmp_path / "copy.xknx")
    app.frames()
    assert app.press(S.COMPACT_CONFIRM)
    assert compacted == ["A"]


# --- the window after a .knxproj export --------------------------------------------------------


@pytest.fixture
def exported(app: _App, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[str]:
    """Project A was exported for a version that cannot read the product data of its device,
    which has the same id as one of project B. Gives the names of the projects exported."""
    names: list[str] = []

    def export(source: Path, _dest: Path, **_options: Any) -> ExportResult:
        names.append(_name_in(source, tmp_path) or "")
        return ExportResult(schema="20", schema_incompatible_products=["M-0001"])

    patch_app_global(monkeypatch, "export_knxproj", export)
    patch_app_global(monkeypatch, "signing_key_is_placeholder", lambda: False)
    for letter in "BA":
        app.switch(letter)
        assert app._project_service.add_device(
            "M-0001_H-1_P-1", "M-0001_H-1_HP-1", f"{letter} device", None
        )
    app._do_export_knxproj(
        str(tmp_path / "chosen.knxproj"), app._project_service.download_generation
    )
    app.wait_for_export()
    assert names == ["A"]
    return names


@pytest.mark.parametrize("shown", [True, False], ids=["open", "about to open"])
def test_no_devices_of_the_project_opened_meanwhile_are_removed(
    app: _App, exported: list[str], monkeypatch: pytest.MonkeyPatch, shown: bool
) -> None:
    if shown:
        app.frames()
        assert _popup_open()
    app.switch()
    bullets: list[str] = []
    monkeypatch.setattr(imgui, "bullet_text", bullets.append)
    pressed = app.press(S.EXPORT_INCOMPAT_REMOVE(1))
    app.wait_for_export()
    assert app.devices() == ["B device"]
    assert exported == ["A"]
    assert not pressed
    # The window still tells about the file written, with the devices of its project.
    assert _popup_open()
    assert set(bullets) == {"A device"}


def test_the_devices_are_removed_and_the_project_exported_again_after_save_as(
    app: _App, exported: list[str], tmp_path: Path
) -> None:
    app.frames()
    app._project_service.save_as(tmp_path / "copy.xknx")
    assert app.press(S.EXPORT_INCOMPAT_REMOVE(1))
    app.wait_for_export()
    assert app.devices() == []
    assert exported == ["A", "A"]
