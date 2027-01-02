"""Importing a .knxproj in the main window: it gives a complete project or changes nothing, and the
user is told which. The archives are the test project of the proj package, changed as needed."""

from __future__ import annotations

import errno
import os
import shutil
import sqlite3
import threading
import zipfile
import zlib
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from imgui_bundle import imgui

from editor_gui import classic as main
from editor_gui import file_dialogs
from editor_gui.plugins.project.tests._clicks import Clicks
from editor_gui.plugins.project.ui.project_info import ProjectInfoPanel
from editor_gui.strings import S, in_locale
from editor_gui.tests.app_patch import patch_app_global
from editor_gui.tests.project_switch_dialogs_support import _App, _FileDialog
from packages.proj.tests.project_model_fixture import knxproj_fixture, knxproj_variant
from xknxeditor.app.import_note_texts import note_text, notes_title
from xknxeditor.app.plugins.project.import_failure import ImportProblem
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.prod import parse_cache
from xknxeditor.proj.core import knxproj_import
from xknxeditor.proj.core.import_notes import (
    INCOMPLETE_DEVICES,
    NEWER_PROJECT_SCHEMA,
    SKIPPED_DEVICES,
    ImportLoss,
)

# pyright: reportPrivateUsage=false

_PASSWORD = "gehEim-7x"
_WRONG = "daNeben-3q"
_IMPORTED = "Test2"
_FULL = "database or disk is full"


class _ImportApp(_App):
    """The app with project A open, which has a group address, and real imports."""

    def __init__(self, folder: Path, clicks: Clicks) -> None:
        super().__init__(folder, clicks)
        self._project_service.create_group_address(address="1/1/1", name="mine")
        self._import_knxproj_source = self._import_knxproj_dest = None
        self._import_password = ""
        self._import_password_error = None
        self._import_pw = self._import_project_password = None
        self._import_needs_password = self._import_needs_project_password = False
        self._password_prompt_requested = False
        self._import_notes = []
        self._import_notes_intro = ""
        self._import_notes_requested = False
        self._network_consent_requested = False
        self._knxprod_result = None
        self._mirror_notice = None
        # The texts in the windows of the last frames.
        self.texts: list[str] = []
        self.untouched = self.state()

    # The progress window needs the settings of a running app.
    def _begin_progress(self, text: str) -> None:
        self._progress_running = True
        self._progress_cancel = None

    def state(self) -> tuple[Any, ...]:
        """What is open: another project, or a change to it, makes a difference."""
        project = self._project_service
        return (
            project.path,
            self.open_project,
            [(ga.id, ga.name) for ga in project.group_addresses],
            self.file("A").read_bytes(),
        )

    def frames(self, count: int = 3) -> None:
        for _ in range(count):
            imgui.new_frame()
            imgui.begin("Window")
            self._poll_dialogs()
            self._render_import_password_modal()
            self._render_new_password_modal()
            self._render_overwrite_modal()
            self._render_import_failure_modal()
            self._render_import_notes_modal()
            imgui.end()
            imgui.end_frame()

    def wait(self) -> None:
        """Until the import has ended and what it asks or tells is shown."""
        thread = self._import_thread
        if thread is not None:
            thread.join(60)
            assert not thread.is_alive()
        self.frames()

    def start(self, source: Path, dest: Path) -> None:
        """Import ``source``, with ``dest`` chosen in the file dialog."""
        dialog = _FileDialog()
        dialog.answer = str(dest)
        with patch.object(file_dialogs, "save_file", lambda *_, **__: dialog):
            self._prompt_import_dest(str(source))
        self.frames()

    def import_file(self, source: Path, dest: Path) -> None:
        self.start(source, dest)
        self.wait()

    def enter(self, password: str) -> None:
        """Type ``password`` in the question for it and press OK."""
        assert imgui.is_popup_open("", imgui.PopupFlags_.any_popup)
        self.type(password)
        assert self._import_password == password
        # A real click on OK takes the focus from the field first. Without that, the field keeps its
        # text when the question is asked again in the very next frame.
        imgui.internal.clear_active_id()
        self.frames(1)
        assert self.press(S.BTN_OK)
        self.wait()

    def type(self, text: str) -> None:
        """Type ``text`` in the field that has the focus."""
        imgui.get_io().add_input_characters_utf8(text)
        self.frames(1 + len(text))

    @property
    def asks(self) -> bool:
        return bool(imgui.get_current_context().open_popup_stack)

    def assert_failure_told(
        self, problem: ImportProblem, advice: str, file: str = "source.knxproj"
    ) -> None:
        """The window about the failure says all of it, stays, and nothing else tells it."""
        assert self.told == []
        assert self._knxprod_result is None
        failure = self._import_failure
        assert failure is not None
        assert failure.problem is problem
        self.texts.clear()
        self.frames(1)
        path = self._project_service.path
        shown = [
            S.IMPORT_FAILED.format(file=file),
            advice,
            S.IMPORT_FAILED_NONE_OPEN
            if path is None
            else S.IMPORT_FAILED_OPEN_NOW.format(path=path),
            S.IMPORT_FAILED_DETAILS.format(error=failure.error),
        ]
        assert self.texts == shown
        # The details are in the log as well.
        (logged,) = [
            r for r in self.log.get_records() if r.event == "knxproj import failed"
        ]
        assert logged.payload["error"] == failure.error
        self.close_failure()

    def close_failure(self) -> None:
        self.frames(200)
        assert self.asks
        assert self.press(S.IMPORT_NOTES_CLOSE)
        self.frames()
        assert not self.asks
        assert self._import_failure is None

    def leftovers(self) -> list[str]:
        return [p.name for p in self.folder.iterdir() if ".import-" in p.name]

    def assert_nothing_changed(self) -> None:
        assert self.state() == self.untouched
        assert self.leftovers() == []
        # It can still be edited, and the change is stored.
        self._project_service.create_group_address(address="1/1/2", name="after")


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_ImportApp]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    made = _ImportApp(tmp_path, Clicks(monkeypatch, main))
    patch_app_global(monkeypatch, "dialog_buttons", main.dialog_buttons)
    wrapped = imgui.text_wrapped

    def text_wrapped(text: str) -> None:
        made.texts.append(text)
        wrapped(text)

    monkeypatch.setattr(imgui, "text_wrapped", text_wrapped)
    yield made
    made.wait()
    made._project_service.close()
    imgui.destroy_context(context)


def _archive(
    folder: Path,
    change: Callable[[str, bytes], bytes | None] = lambda _name, data: data,
) -> Path:
    """The test project with each file as ``change`` returns it (None: left out)."""
    path = folder / "source.knxproj"
    with (
        zipfile.ZipFile(knxproj_fixture()) as original,
        zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as copy,
    ):
        for name in original.namelist():
            data = change(name, original.read(name))
            if data is not None:
                copy.writestr(name, data)
    return path


def _logged(app: _ImportApp) -> str:
    return "\n".join(f"{r.event} {dict(r.payload)}" for r in app.log.get_records())


def test_a_project_without_a_password_is_imported_without_a_question(
    app: _ImportApp, tmp_path: Path
) -> None:
    dest = tmp_path / "new.xknx"
    app.import_file(_archive(tmp_path), dest)
    assert not app.asks
    assert app.open_project == _IMPORTED
    assert app._project_service.path == dest
    assert app._project_service.project_password is None
    assert len(app._project_service.group_addresses) == 7
    assert len(app.devices()) == 1
    assert app.leftovers() == []
    assert app.told == []
    app._add_recent.assert_called_once_with(str(dest))


# --- password ----------------------------------------------------------------------------------


@pytest.mark.parametrize("schema", [20, 23])
def test_the_password_is_asked_for_until_it_is_right(
    app: _ImportApp, tmp_path: Path, schema: int, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("DEBUG")
    source = knxproj_variant(tmp_path / "p.knxproj", schema=schema, password=_PASSWORD)
    dest = tmp_path / "new.xknx"
    app.import_file(source, dest)
    assert app.asks
    assert app._import_password_error is None
    for wrong in ("", _WRONG):
        app.enter(wrong)
        assert app.asks
        assert app._import_password_error == S.IMPORT_PASSWORD_WRONG
        # The field is empty again.
        assert app._import_password == ""
        assert app.state() == app.untouched
        assert not dest.exists()
    app.enter(_PASSWORD)
    assert not app.asks
    assert app.open_project == _IMPORTED
    # It protects the new project, too, and is kept nowhere else.
    assert app._project_service.project_password == _PASSWORD
    assert app._import_pw is None
    assert app._import_password == ""
    app._project_service.close()
    logged = _logged(app) + caplog.text
    for password in (_PASSWORD, _WRONG):
        assert password not in logged
        for file in tmp_path.rglob("*"):
            assert not file.is_file() or password.encode() not in file.read_bytes()


def test_canceling_the_question_for_the_password_imports_nothing(
    app: _ImportApp, tmp_path: Path
) -> None:
    source = knxproj_variant(tmp_path / "p.knxproj", password=_PASSWORD)
    app.import_file(source, tmp_path / "new.xknx")
    app.enter(_WRONG)
    app.type("half typ")
    assert app._import_password == "half typ"
    assert app.press(S.BTN_CANCEL)
    assert not app.asks
    assert app._import_password == ""
    assert app._import_pw is None
    assert app._import_knxproj_source is None
    assert not (tmp_path / "new.xknx").exists()
    app.assert_nothing_changed()


@pytest.mark.parametrize("canceled", [True, False])
def test_secured_data_without_a_password_needs_a_new_one(
    app: _ImportApp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, canceled: bool
) -> None:
    monkeypatch.setattr(knxproj_import, "has_secure_data", lambda _session: True)
    dest = tmp_path / "new.xknx"
    app.import_file(_archive(tmp_path), dest)
    assert app.asks
    assert not dest.exists()
    assert app.state() == app.untouched
    if canceled:
        assert app.press(S.BTN_CANCEL)
        app.wait()
        assert not dest.exists()
        app.assert_nothing_changed()
        return
    app.type(_PASSWORD)
    app._new_password_form.repeat = _PASSWORD
    assert app.press(S.BTN_OK)
    app.wait()
    assert app.open_project == _IMPORTED
    assert app._project_service.project_password == _PASSWORD
    assert app._import_project_password is None


# --- files that cannot be imported ----------------------------------------------------------------


def _bytes(data: bytes) -> Callable[[Path], Path]:
    def make(folder: Path) -> Path:
        path = folder / "source.knxproj"
        path.write_bytes(data)
        return path

    return make


def _cut(folder: Path) -> Path:
    path = _archive(folder)
    path.write_bytes(path.read_bytes()[:20_000])
    return path


def _foreign_zip(folder: Path) -> Path:
    path = folder / "source.knxproj"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("readme.txt", "no project")
    return path


def _without(ending: str) -> Callable[[Path], Path]:
    return lambda folder: _archive(
        folder, lambda name, data: None if name.endswith(ending) else data
    )


def _half(part: str) -> Callable[[Path], Path]:
    return lambda folder: _archive(
        folder, lambda name, data: data[: len(data) // 2] if part in name else data
    )


def _gone(folder: Path) -> Path:
    return folder / "source.knxproj"


def _forbidden(folder: Path) -> Path:
    # A folder of that name: the system refuses to open it on every platform.
    path = folder / "source.knxproj"
    path.mkdir()
    return path


_DAMAGED = (ImportProblem.DAMAGED, S.IMPORT_FAILED_DAMAGED)

_every_file = pytest.mark.parametrize(
    ("make", "problem", "advice"),
    [
        (_bytes(b""), *_DAMAGED),
        (_bytes(b"<html>Please sign in.</html>" * 50), *_DAMAGED),
        (_cut, *_DAMAGED),
        (_foreign_zip, ImportProblem.NO_PROJECT, S.IMPORT_FAILED_NO_PROJECT),
        (_without("knx_master.xml"), *_DAMAGED),
        (_without("/0.xml"), *_DAMAGED),
        (_without("/project.xml"), *_DAMAGED),
        (_half("/0.xml"), *_DAMAGED),
        (_half("Hardware.xml"), *_DAMAGED),
        (_half("_A-"), *_DAMAGED),
        (_gone, ImportProblem.UNREADABLE, S.IMPORT_FAILED_UNREADABLE),
        (_forbidden, ImportProblem.UNREADABLE, S.IMPORT_FAILED_UNREADABLE),
    ],
    ids=[
        "empty",
        "web page",
        "cut off",
        "foreign zip",
        "no master data",
        "no installation",
        "no project",
        "half installation",
        "half hardware",
        "half program",
        "disappeared",
        "not allowed to read",
    ],
)


@_every_file
@pytest.mark.parametrize("over", ["new", "other", "open"])
def test_a_file_that_cannot_be_imported_changes_nothing(
    app: _ImportApp,
    tmp_path: Path,
    make: Callable[[Path], Path],
    problem: ImportProblem,
    advice: str,
    over: str,
) -> None:
    dest = {
        "new": tmp_path / "new.xknx",
        "other": app.file("B"),
        "open": app.file("A"),
    }[over]
    before = dest.read_bytes() if dest.exists() else None
    app.start(make(tmp_path), dest)
    if over != "new":
        assert app.press(S.BTN_OVERWRITE)
    app.wait()
    app.assert_failure_told(problem, advice)
    assert (dest.read_bytes() if dest.exists() else None) == before
    app.assert_nothing_changed()


@_every_file
def test_a_file_that_cannot_be_imported_is_told_with_no_project_open(
    app: _ImportApp,
    tmp_path: Path,
    make: Callable[[Path], Path],
    problem: ImportProblem,
    advice: str,
) -> None:
    app._project_service.close()
    app.import_file(make(tmp_path), tmp_path / "new.xknx")
    assert app._project_service.path is None
    app.assert_failure_told(problem, advice)
    assert not (tmp_path / "new.xknx").exists()
    assert app.leftovers() == []


def test_a_protected_file_that_is_cut_off_is_told_as_damaged(
    app: _ImportApp, tmp_path: Path
) -> None:
    source = knxproj_variant(tmp_path / "source.knxproj", password=_PASSWORD)
    source.write_bytes(source.read_bytes()[:20_000])
    app.import_file(source, tmp_path / "new.xknx")
    app.assert_failure_told(*_DAMAGED)
    app.assert_nothing_changed()


def test_damage_in_a_protected_file_is_told_as_a_wrong_password(
    app: _ImportApp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def damaged(*_args: Any, **_kwargs: Any) -> Any:
        raise zlib.error("invalid stored block lengths")

    source = knxproj_variant(tmp_path / "source.knxproj", password=_PASSWORD)
    app.import_file(source, tmp_path / "new.xknx")
    with monkeypatch.context() as patch:
        patch.setattr(knxproj_import, "_parse", damaged)
        app.enter(_PASSWORD)
    assert app._import_password_error == S.IMPORT_PASSWORD_WRONG
    assert app._import_failure is None
    assert app.told == []
    assert app.press(S.BTN_CANCEL)
    app.assert_nothing_changed()


def test_an_unexpected_error_is_told_with_where_to_report_it(
    app: _ImportApp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("a mistake in the editor")

    monkeypatch.setattr(knxproj_import, "_build", fail)
    app.import_file(_archive(tmp_path), tmp_path / "new.xknx")
    assert app._import_failure is not None
    assert app._import_failure.error == "RuntimeError: a mistake in the editor"
    app.assert_failure_told(
        ImportProblem.UNEXPECTED,
        S.IMPORT_FAILED_UNEXPECTED.format(menu=f"{S.MENU_HELP} > {S.MENU_REPORT_BUG}"),
    )
    app.assert_nothing_changed()


def test_the_window_about_a_failure_waits_for_another_one(
    app: _ImportApp, tmp_path: Path
) -> None:
    app.start(_cut(tmp_path), tmp_path / "new.xknx")
    app._overwrite_queue.append((str(app.file("B")), lambda: None, "Replace?"))
    app.wait()
    app.frames(20)
    assert imgui.is_popup_open("", imgui.PopupFlags_.any_popup)
    assert S.IMPORT_FAILED_DAMAGED not in app.texts
    assert app.press(S.BTN_CANCEL)
    app.frames()
    app.assert_failure_told(*_DAMAGED)


def test_the_project_named_as_open_is_the_one_open_now(
    app: _ImportApp, tmp_path: Path
) -> None:
    app.import_file(_cut(tmp_path), tmp_path / "new.xknx")
    # As another program can do over MCP while the window is open.
    app.switch("B")
    app.assert_failure_told(*_DAMAGED)
    assert S.IMPORT_FAILED_OPEN_NOW.format(path=app.file("B")) in app.texts


def test_a_failure_is_told_in_the_language_of_the_editor(
    app: _ImportApp, tmp_path: Path
) -> None:
    app.import_file(_cut(tmp_path), tmp_path / "new.xknx")
    english = S.IMPORT_FAILED_DAMAGED
    with in_locale("de"):
        app.texts.clear()
        app.frames(3)
        assert english != S.IMPORT_FAILED_DAMAGED
        assert S.IMPORT_FAILED_DAMAGED in app.texts
        assert english not in app.texts
        app.close_failure()


@pytest.mark.parametrize("part", ["Hardware.xml", "_A-"], ids=["hardware", "program"])
def test_damage_found_ahead_is_told_once(
    app: _ImportApp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, part: str
) -> None:
    """The helper processes that parse the programs meanwhile come across it before the import."""
    monkeypatch.setattr(parse_cache, "worker_processes", lambda sizes: int(bool(sizes)))
    read = knxproj_import._parse_checked

    def read_later(*args: Any, **kwargs: Any) -> Any:
        for thread in threading.enumerate():
            if thread.name == "parse-ahead":
                thread.join(60)
                assert not thread.is_alive()
        return read(*args, **kwargs)

    monkeypatch.setattr(knxproj_import, "_parse_checked", read_later)
    app.import_file(_half(part)(tmp_path), tmp_path / "new.xknx")
    app.assert_failure_told(*_DAMAGED)
    app.assert_nothing_changed()


def test_a_newer_version_is_imported_and_said_to_be_incomplete(
    app: _ImportApp, tmp_path: Path
) -> None:
    app.import_file(
        knxproj_variant(tmp_path / "p.knxproj", schema=99), tmp_path / "new.xknx"
    )
    assert app.open_project == _IMPORTED
    assert app.asks
    assert app._import_notes[0].code == NEWER_PROJECT_SCHEMA
    assert notes_title(app._import_notes) == S.IMPORT_NOTES_TITLE_MISSING
    assert app.press(S.IMPORT_NOTES_CLOSE)
    assert not app.asks


# --- a full disk and other failures while the project is written ----------------------------------


def _full(*_args: Any, **_kwargs: Any) -> Any:
    error = sqlite3.OperationalError(_FULL)
    # As SQLite raises it.
    error.sqlite_errorcode = sqlite3.SQLITE_FULL
    raise error


def _full_while_building(app: _ImportApp, monkeypatch: pytest.MonkeyPatch) -> None:
    build = knxproj_import._build

    def then_full(*args: Any, **kwargs: Any) -> None:
        build(*args, **kwargs)
        _full()

    monkeypatch.setattr(knxproj_import, "_build", then_full)


def _full_while_keeping(app: _ImportApp, monkeypatch: pytest.MonkeyPatch) -> None:
    def no_room(*_args: Any, **_kwargs: Any) -> None:
        raise OSError(errno.ENOSPC, _FULL)

    # As on a drive without hard links.
    monkeypatch.setattr(os, "link", no_room)
    monkeypatch.setattr(shutil, "copy2", no_room)


def _cannot_replace(app: _ImportApp, monkeypatch: pytest.MonkeyPatch) -> None:
    replace = os.replace

    def fail(source: Any, dest: Any) -> None:
        if str(source).endswith(".tmp") and ".import-" in str(source):
            raise PermissionError(errno.EACCES, _FULL)
        replace(source, dest)

    monkeypatch.setattr(os, "replace", fail)


def _once(
    app: _ImportApp, monkeypatch: pytest.MonkeyPatch, owner: Any, name: str
) -> None:
    """The first call of ``name`` fails; the next one, for the project before, works."""
    real = getattr(owner, name)

    def fail(*args: Any, **kwargs: Any) -> Any:
        monkeypatch.setattr(owner, name, real)
        _full()

    monkeypatch.setattr(owner, name, fail)


def _full_while_opening(app: _ImportApp, monkeypatch: pytest.MonkeyPatch) -> None:
    _once(app, monkeypatch, app._project_service._svc, "open")


def _full_after_opening(app: _ImportApp, monkeypatch: pytest.MonkeyPatch) -> None:
    _once(app, monkeypatch, app._project_service, "_import_product_data")


@pytest.mark.parametrize("links", [True, False], ids=["", "no hard links"])
@pytest.mark.parametrize("over", ["new", "other", "open"])
@pytest.mark.parametrize(
    "fail",
    [
        _full_while_building,
        _full_while_keeping,
        _cannot_replace,
        _full_while_opening,
        _full_after_opening,
    ],
)
def test_a_failure_while_writing_changes_nothing(
    app: _ImportApp,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fail: Callable[[_ImportApp, pytest.MonkeyPatch], None],
    over: str,
    links: bool,
) -> None:
    if fail is _full_while_keeping and over == "new":
        pytest.skip("nothing is kept")
    dest = {
        "new": tmp_path / "new.xknx",
        "other": app.file("B"),
        "open": app.file("A"),
    }[over]
    before = dest.read_bytes() if dest.exists() else None
    source = _archive(tmp_path)
    if not links:

        def no_links(*_args: Any, **_kwargs: Any) -> None:
            raise OSError(errno.ENOTSUP, "no links here")

        monkeypatch.setattr(os, "link", no_links)
    with monkeypatch.context() as patch:
        fail(app, patch)
        app.start(source, dest)
        if over != "new":
            assert app.press(S.BTN_OVERWRITE)
        app.wait()
    assert app._import_failure is not None
    assert _FULL in app._import_failure.error
    app.assert_failure_told(
        ImportProblem.NOT_SAVED, S.IMPORT_FAILED_NOT_SAVED.format(path=dest)
    )
    assert (dest.read_bytes() if dest.exists() else None) == before
    app._add_recent.assert_not_called()
    app.assert_nothing_changed()


def test_the_protected_project_open_before_is_opened_again(
    app: _ImportApp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app._project_service.set_project_password(_PASSWORD)
    app.untouched = app.state()
    source = _archive(tmp_path)
    with monkeypatch.context() as patch:
        _full_while_opening(app, patch)
        app.import_file(source, tmp_path / "new.xknx")
    app.close_failure()
    assert app._project_service.project_password == _PASSWORD
    app.assert_nothing_changed()


def test_a_file_that_cannot_be_put_back_is_kept_and_named(
    app: _ImportApp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = app.file("B").read_bytes()
    source = _archive(tmp_path)
    replace = os.replace

    def fail(old: Any, new: Any) -> None:
        if str(old).endswith(".old"):
            raise PermissionError(errno.EACCES, "in use")
        replace(old, new)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", fail)
        _full_while_opening(app, patch)
        app.start(source, app.file("B"))
        assert app.press(S.BTN_OVERWRITE)
        app.wait()
    (kept,) = [p for p in tmp_path.iterdir() if p.name.endswith(".old")]
    assert kept.read_bytes() == before
    # The log shows the payload as a dict, which doubles the backslashes of a Windows path.
    assert str(kept) in _logged(app).replace("\\\\", "\\")
    assert app.state() == app.untouched
    assert app.told == []
    app.frames(1)
    told = S.IMPORT_FAILED_KEPT.format(path=app.file("B"), kept=kept)
    assert told in app.texts
    app.close_failure()

    # The next import to the same place leaves it alone, whether it works or not.
    with monkeypatch.context() as patch:
        _full_while_opening(app, patch)
        app.start(source, app.file("B"))
        assert app.press(S.BTN_OVERWRITE)
        app.wait()
    app.close_failure()
    app.start(source, app.file("B"))
    assert app.press(S.BTN_OVERWRITE)
    app.wait()
    assert app._project_service.path == app.file("B")
    assert kept.read_bytes() == before
    assert app.leftovers() == [kept.name]


def test_a_failure_that_loses_the_open_project_says_so(
    app: _ImportApp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _archive(tmp_path)
    with monkeypatch.context() as patch:
        patch.setattr(app._project_service._svc, "open", _full)
        app.start(source, app.file("A"))
        assert app.press(S.BTN_OVERWRITE)
        app.wait()
    assert app._project_service.path is None
    assert app.told == []
    app.texts.clear()
    app.frames(1)
    assert S.IMPORT_FAILED_NOT_REOPENED.format(path=app.file("A")) in app.texts
    assert S.IMPORT_FAILED_NONE_OPEN in app.texts
    app.close_failure()
    app.switch("A")
    app.assert_nothing_changed()


def test_an_unfinished_file_that_cannot_be_deleted_is_named(
    app: _ImportApp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, dest = _archive(tmp_path), tmp_path / "new.xknx"
    unlink = Path.unlink

    def fail(path: Path, *args: Any, **kwargs: Any) -> None:
        if path == dest:
            raise PermissionError(errno.EACCES, "in use")
        unlink(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "unlink", fail)
        _full_while_opening(app, patch)
        app.import_file(source, dest)
    assert dest.exists()
    assert app.told == []
    assert S.IMPORT_FAILED_UNFINISHED.format(path=dest) in app.texts
    app.close_failure()
    assert app.state() == app.untouched


@pytest.mark.parametrize("step", ["prepare_views", "get_import_notes"])
def test_an_error_after_the_import_does_not_say_the_project_was_not_opened(
    app: _ImportApp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    dest = tmp_path / "new.xknx"
    with monkeypatch.context() as patch:
        patch.setattr(ProjectService, step, _full)
        app.import_file(_archive(tmp_path), dest)
    assert app._project_service.path == dest
    assert app.told == []
    app.texts.clear()
    app.frames(1)
    file = "source.knxproj"
    assert S.IMPORT_FAILED_IMPORTED.format(file=file) in app.texts
    assert S.IMPORT_FAILED.format(file=file) not in app.texts
    assert S.IMPORT_FAILED_AFTERWARDS in app.texts
    assert S.IMPORT_FAILED_OPEN_NOW.format(path=dest) in app.texts
    app.close_failure()


def test_the_journal_of_a_crash_comes_back_with_its_project(
    app: _ImportApp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    journal = Path(f"{app.file('B')}-journal")
    journal.write_bytes(b"what a crash left")
    source = _archive(tmp_path)
    with monkeypatch.context() as patch:
        _full_while_opening(app, patch)
        app.start(source, app.file("B"))
        assert app.press(S.BTN_OVERWRITE)
        app.wait()
    app.close_failure()
    assert journal.read_bytes() == b"what a crash left"
    app.assert_nothing_changed()


# --- the target file ------------------------------------------------------------------------------


@pytest.mark.parametrize("letter", ["A", "B"], ids=["open", "other"])
@pytest.mark.parametrize("typed", ["{}.xknx", "{}"], ids=["", "no ending"])
def test_an_existing_target_is_replaced_only_when_the_user_says_so(
    app: _ImportApp, tmp_path: Path, letter: str, typed: str
) -> None:
    source, dest = _archive(tmp_path), app.file(letter)
    before = dest.read_bytes()
    app.start(source, tmp_path / typed.format(letter))
    assert app.asks
    assert app.press(S.BTN_CANCEL)
    assert app._import_thread is None
    assert dest.read_bytes() == before
    assert app.state() == app.untouched

    app.start(source, tmp_path / typed.format(letter))
    assert app.press(S.BTN_OVERWRITE)
    app.wait()
    assert app._project_service.path == dest
    assert app.open_project == _IMPORTED
    assert app.leftovers() == []


def test_the_original_file_is_not_replaced(app: _ImportApp, tmp_path: Path) -> None:
    # An archive with the extension of a project, else the project gets a name of its own.
    source = _archive(tmp_path).rename(tmp_path / "archive.xknx")
    before = source.read_bytes()
    app.start(source, source)
    assert app.press(S.BTN_OVERWRITE)
    app.wait()
    app.assert_failure_told(
        ImportProblem.REPLACES_SOURCE,
        S.IMPORT_FAILED_REPLACES_SOURCE,
        file="archive.xknx",
    )
    assert source.read_bytes() == before
    app.assert_nothing_changed()


def test_the_name_of_the_original_file_gets_the_extension_of_a_project(
    app: _ImportApp, tmp_path: Path
) -> None:
    source = _archive(tmp_path)
    before = source.read_bytes()
    app.start(source, source)
    app.wait()
    assert app._project_service.path == tmp_path / f"{source.name}.xknx"
    assert source.read_bytes() == before


def test_a_folder_in_the_place_of_the_target(app: _ImportApp, tmp_path: Path) -> None:
    dest = tmp_path / "folder.xknx"
    dest.mkdir()
    (dest / "inside.txt").write_text("stays")
    app.start(_archive(tmp_path), dest)
    assert app.press(S.BTN_OVERWRITE)
    app.wait()
    app.assert_failure_told(
        ImportProblem.NOT_SAVED, S.IMPORT_FAILED_NOT_SAVED.format(path=dest)
    )
    assert (dest / "inside.txt").read_text() == "stays"
    app.assert_nothing_changed()


def test_a_target_folder_that_cannot_be_written(
    app: _ImportApp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The project is then made in a local copy, for which the user is asked first."""
    monkeypatch.setattr(
        app._project_service, "location_needs_local_copy", lambda _path: True
    )
    app.start(_archive(tmp_path), tmp_path / "new.xknx")
    assert app._network_consent_requested
    assert app._import_thread is None
    app.assert_nothing_changed()


# --- cancel, and closing the editor ---------------------------------------------------------------


class _Gate:
    """Holds the import where the parsed project is written."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.reached = threading.Event()
        self.go_on = threading.Event()
        build = knxproj_import._build

        def held(*args: Any, **kwargs: Any) -> None:
            self.reached.set()
            assert self.go_on.wait(60)
            build(*args, **kwargs)

        monkeypatch.setattr(knxproj_import, "_build", held)


@pytest.fixture
def gate(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Gate]:
    made = _Gate(monkeypatch)
    yield made
    made.go_on.set()


@pytest.mark.parametrize("letter", ["A", "B", "new"])
def test_cancel_during_the_import_changes_nothing(
    app: _ImportApp, tmp_path: Path, gate: _Gate, letter: str
) -> None:
    dest = app.file(letter)
    before = dest.read_bytes() if dest.exists() else None
    app.start(_archive(tmp_path), dest)
    if before is not None:
        assert app.press(S.BTN_OVERWRITE)
    assert gate.reached.wait(60)
    cancel = app._progress_cancel
    assert cancel is not None
    cancel()
    gate.go_on.set()
    app.wait()
    assert app._knxprod_result == S.IMPORT_CANCELLED
    assert app.told == []
    assert (dest.read_bytes() if dest.exists() else None) == before
    app.assert_nothing_changed()


def test_cancel_is_not_offered_once_the_new_project_takes_its_place(
    app: _ImportApp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    offered: list[bool] = []
    place = ProjectService._place_project

    def watched(*args: Any, **kwargs: Any) -> None:
        offered.append(app._progress_cancel is not None)
        place(*args, **kwargs)

    monkeypatch.setattr(ProjectService, "_place_project", watched)
    app.import_file(_archive(tmp_path), tmp_path / "new.xknx")
    assert offered == [False]
    assert app.open_project == _IMPORTED


def test_closing_the_editor_with_no_project_open_ends_the_import(
    app: _ImportApp,
    tmp_path: Path,
    gate: _Gate,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    at_exit: list[Callable[[], None]] = []
    monkeypatch.setattr("atexit.register", at_exit.append)
    monkeypatch.setattr("atexit.unregister", at_exit.remove)
    app._project_service.close()
    app.start(_archive(tmp_path), tmp_path / "new.xknx")
    assert gate.reached.wait(60)
    (ends,) = at_exit
    thread = app._import_thread
    assert thread is not None
    ending = threading.Thread(target=ends)
    ending.start()
    gate.go_on.set()
    ending.join(60)
    assert not thread.is_alive()
    assert not (tmp_path / "new.xknx").exists()
    assert app.leftovers() == []
    # Nothing is left to do at the exit once the import has ended.
    app.wait()
    assert at_exit == []


def test_closing_the_editor_waits_for_the_import_that_holds_the_project(
    app: _ImportApp, tmp_path: Path, gate: _Gate
) -> None:
    dest = tmp_path / "new.xknx"
    app.start(_archive(tmp_path), dest)
    assert gate.reached.wait(60)
    # What the exit does with an open project (see KnxGuiApp.shutdown).
    closing = threading.Thread(target=app._project_service.close)
    closing.start()
    gate.go_on.set()
    closing.join(60)
    app.wait()
    assert app.leftovers() == []
    app._project_service.open(dest)
    assert app.open_project == _IMPORTED
    app._project_service.open(app.file("A"))
    app.assert_nothing_changed()


@pytest.mark.parametrize("step", ["prepare_views", "get_import_notes"])
def test_closing_the_editor_waits_for_what_the_import_reads_at_its_end(
    app: _ImportApp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, step: str
) -> None:
    service = app._project_service
    closed_or_waits = threading.Event()

    def close() -> None:
        # What the exit does, from the UI thread (see KnxGuiApp.shutdown).
        if service.io_lock.acquire(blocking=False):
            try:
                service.close()
            finally:
                service.io_lock.release()
        closed_or_waits.set()
        service.close()

    closing = threading.Thread(target=close)
    read = getattr(ProjectService, step)

    def close_meanwhile(self: ProjectService) -> Any:
        if closing.ident is None:
            closing.start()
            assert closed_or_waits.wait(60)
        return read(self)

    if step == "get_import_notes":
        # Preparing the views reads the notes too, while it holds the project.
        prepare = ProjectService.prepare_views

        def then_close(self: ProjectService) -> None:
            prepare(self)
            monkeypatch.setattr(ProjectService, step, close_meanwhile)

        monkeypatch.setattr(ProjectService, "prepare_views", then_close)
    else:
        monkeypatch.setattr(ProjectService, step, close_meanwhile)
    with monkeypatch.context() as patch:
        patch.setattr(knxproj_import, "_build_device", _full)
        app.import_file(_archive(tmp_path), tmp_path / "new.xknx")
    closing.join(60)
    assert not closing.is_alive()
    assert not service.is_open
    # Read from the imported project, which was still open.
    assert [note.code for note in app._import_notes] == [SKIPPED_DEVICES]


# --- what could not be taken over -----------------------------------------------------------------

_MANY = ", ".join(f"1.{n // 250}.{n % 250 + 1} Push button {n}" for n in range(500))


def _shown(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    texts: list[str] = []
    wrapped = imgui.text_wrapped

    def text_wrapped(text: str) -> None:
        texts.append(text)
        wrapped(text)

    monkeypatch.setattr(imgui, "text_wrapped", text_wrapped)
    return texts


def test_a_device_that_could_not_be_read_is_named_after_the_import_and_later(
    app: _ImportApp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as patch:
        patch.setattr(knxproj_import, "_build_device", _full)
        app.import_file(_archive(tmp_path), tmp_path / "new.xknx")
    texts = _shown(monkeypatch)
    app.frames()
    (note,) = app._import_notes
    assert (note.code, note.count) == (SKIPPED_DEVICES, 1)
    assert "1.1.1" in note_text(note)
    assert note_text(note) in texts
    assert app.press(S.IMPORT_NOTES_CLOSE)

    # Also after the project was closed and opened again.
    app.switch("A")
    app._project_service.open(tmp_path / "new.xknx")
    texts.clear()
    imgui.new_frame()
    imgui.begin("Project Information")
    ProjectInfoPanel(app._project_service.get_project_metadata).render()
    imgui.end()
    imgui.end_frame()
    assert note_text(note) in texts


def test_a_long_list_is_shown_completely_with_the_close_button_on_the_screen(
    app: _ImportApp, monkeypatch: pytest.MonkeyPatch
) -> None:
    notes = [ImportLoss(SKIPPED_DEVICES, 500, _MANY)]
    notes.append(ImportLoss(INCOMPLETE_DEVICES, 500, _MANY))
    texts = _shown(monkeypatch)
    rects: list[Any] = []
    buttons = main.dialog_buttons
    patch_app_global(
        monkeypatch,
        "dialog_buttons",
        lambda *labels, **kwargs: buttons(*labels, rects=rects, **kwargs),
    )
    app._import_notes = notes
    app._import_notes_requested = True
    app.frames(8)
    for note in notes:
        assert note_text(note) in texts
        assert _MANY in note_text(note)
    window = imgui.internal.find_window_by_name(notes_title(notes))
    assert window.pos.y >= 0
    assert window.pos.y + window.size.y <= 800
    # The rest is reached by scrolling, Close and Escape included.
    assert window.scroll_max.y > 0
    assert app.press(S.IMPORT_NOTES_CLOSE)
    assert not app.asks
