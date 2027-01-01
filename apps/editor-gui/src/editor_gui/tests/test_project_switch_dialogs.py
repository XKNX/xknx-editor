"""Another project opened while a dialog of the main window is open, as an MCP client does it: the
dialog asked about the project before and must not act on the one open now. Save As goes on with
the same project, so a dialog stays."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from imgui_bundle import imgui

from editor_gui import classic as main
from editor_gui import file_dialogs
from editor_gui.plugins.project.tests._clicks import Clicks
from editor_gui.strings import S
from editor_gui.tests.app_patch import patch_app_global
from editor_gui.tests.project_switch_dialogs_support import (
    _PASSWORD,
    _App,
    _FileDialog,
    _type_password,
)
from xknxeditor.app import export_snapshot
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.local_copy import LocalCopy
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests._damage import (
    damaged_page,
    damaged_text,
    garbage,
)
from xknxeditor.proj.core.knxproj_export import ExportResult

# pyright: reportPrivateUsage=false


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

    monkeypatch.setattr(export_snapshot, "export_knxproj", export)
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
def test_no_devices_of_the_project_opened_meanwhile_are_left_out(
    app: _App, exported: list[str], monkeypatch: pytest.MonkeyPatch, shown: bool
) -> None:
    if shown:
        app.frames()
        assert _popup_open()
    app.switch()
    bullets: list[str] = []
    monkeypatch.setattr(imgui, "bullet_text", bullets.append)
    pressed = app.press(S.EXPORT_INCOMPAT_LEAVE_OUT(1))
    app.wait_for_export()
    assert app.devices() == ["B device"]
    assert exported == ["A"]
    assert not pressed
    # The window still tells about the file written, with the devices of its project.
    assert _popup_open()
    assert set(bullets) == {"A device"}


def test_the_project_is_exported_again_without_the_devices_after_save_as(
    app: _App, exported: list[str], tmp_path: Path
) -> None:
    app.frames()
    app._project_service.save_as(tmp_path / "copy.xknx")
    assert app.press(S.EXPORT_INCOMPAT_LEAVE_OUT(1))
    app.wait_for_export()
    # The project keeps its device.
    assert app.devices() == ["A device"]
    assert exported == ["A", "A"]
    assert app._export_summary is not None
    assert app._export_summary.left_out == ("A device",)
