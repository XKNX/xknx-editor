"""The save dialog of a project import has a title of its own and tells the user when cancelled."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any, cast

import pytest

from editor_gui import file_dialogs
from editor_gui.strings import S
from editor_gui.tests.project_file_names_support import (
    _GA_EXPORT,
    _Answer,
    _App,
)
from editor_gui.tests.project_file_names_support import app as app
from editor_gui.tests.project_file_names_support import folder as folder

# pyright: reportPrivateUsage=false


def _fixture() -> Path:
    name = "packages/proj/tests/fixtures/xknx_test_project_no_password.knxproj"
    return next(
        parent / name
        for parent in Path(__file__).resolve().parents
        if (parent / name).exists()
    )


class _Cancelled:
    def ready(self, _timeout: int = 0) -> bool:
        return True

    def kill(self) -> bool:
        return True

    def result(self) -> str:
        return ""


def _prompt_knxproj(app: _App, folder: Path) -> None:
    app._prompt_import_dest(str(_fixture()))


def _prompt_ga(app: _App, folder: Path) -> None:
    source = folder.parent / "addresses.xml"
    source.write_text(_GA_EXPORT, encoding="utf-8")
    app._prompt_ga_export_dest(str(source))


@pytest.mark.parametrize(
    "prompt", [_prompt_knxproj, _prompt_ga], ids=["knxproj", "ga_export"]
)
def test_import_save_dialog_has_its_own_title(
    app: _App,
    folder: Path,
    monkeypatch: pytest.MonkeyPatch,
    prompt: Callable[[_App, Path], None],
) -> None:
    titles: list[str] = []

    def save_file(title: str, *_: Any, **__: Any) -> _Cancelled:
        titles.append(title)
        return _Cancelled()

    monkeypatch.setattr(file_dialogs, "save_file", save_file)
    prompt(app, folder)
    assert titles == [S.FILE_DIALOG_IMPORT_PROJECT_SAVE_TITLE]
    assert titles[0] != S.FILE_DIALOG_PROJECT_SAVE_TITLE


def test_new_project_save_dialog_keeps_its_title(
    app: _App, monkeypatch: pytest.MonkeyPatch
) -> None:
    titles: list[str] = []

    def save_file(title: str, *_: Any, **__: Any) -> _Cancelled:
        titles.append(title)
        return _Cancelled()

    monkeypatch.setattr(file_dialogs, "save_file", save_file)
    app._open_new_project_save_dialog()
    assert titles == [S.FILE_DIALOG_PROJECT_SAVE_TITLE]


@pytest.mark.parametrize(
    "prompt", [_prompt_knxproj, _prompt_ga], ids=["knxproj", "ga_export"]
)
@pytest.mark.parametrize(
    "already_open", [False, True], ids=["none_open", "project_open"]
)
def test_cancelling_import_save_dialog_shows_toast_and_opens_nothing(
    app: _App,
    folder: Path,
    monkeypatch: pytest.MonkeyPatch,
    prompt: Callable[[_App, Path], None],
    already_open: bool,
) -> None:
    existing = folder / "existing.xknx"
    guid: str | None = None
    if already_open:
        app._project_service.new(existing)
        guid = app._project_service.ensure_guid()

    monkeypatch.setattr(file_dialogs, "save_file", lambda *_, **__: _Cancelled())
    prompt(app, folder)
    app._poll_dialogs()

    if already_open:
        assert app._project_service.path == existing
        assert app._project_service.ensure_guid() == guid
    else:
        assert not app._project_service.is_open
    assert [(t.text, t.level) for t in app._toasts.items] == [
        (S.IMPORT_DEST_CANCELLED, "warning")
    ]


@pytest.mark.parametrize("kind", ["knxproj", "ga_export"])
def test_choosing_import_destination_shows_no_cancel_toast(
    app: _App,
    folder: Path,
    monkeypatch: pytest.MonkeyPatch,
    kind: str,
) -> None:
    dest = folder / "imported.xknx"
    monkeypatch.setattr(file_dialogs, "save_file", lambda *_, **__: _Answer(dest))
    if kind == "knxproj":
        source = _fixture()
        app._start_import = lambda *_: app._try_import_knxproj(  # type: ignore[method-assign]
            str(source), cast(str, app._import_knxproj_dest), None
        )
        app._prompt_import_dest(str(source))
    else:
        source = folder.parent / "addresses.xml"
        source.write_text(_GA_EXPORT, encoding="utf-8")
        app._prompt_ga_export_dest(str(source))

    app._poll_dialogs()

    assert app._project_service.path == dest
    assert app._toasts.items == []
