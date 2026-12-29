"""The save/export dialogs guard against silently replacing an existing file.

The portable file dialog does not confirm overwriting on macOS (it wraps AppleScript's
"choose file name"), so ``KnxGuiApp._maybe_overwrite_then`` adds the confirmation. These
tests drive that decision logic against a stub so no imgui app has to be constructed: an
existing target queues behind a prompt; a fresh path runs immediately; only a plain "Save
as" over the currently-open project (``save_in_place_ok``) skips the prompt, while New /
Import / Export targeting that same file still confirm (they replace it with new content).
"""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from editor_gui.classic import KnxGuiApp


def _stub(project_path: Path | None, *, in_place: bool = True) -> SimpleNamespace:
    return SimpleNamespace(
        _project_service=SimpleNamespace(path=project_path, file_in_place=in_place),
        _overwrite_queue=[],
    )


def _maybe_overwrite_then(
    stub: SimpleNamespace,
    path: str,
    action: Callable[[], None],
    *,
    save_in_place_ok: bool = False,
) -> None:
    KnxGuiApp._maybe_overwrite_then(  # type: ignore[arg-type]
        stub, path, action, save_in_place_ok=save_in_place_ok
    )


def test_new_path_runs_action_without_prompt(tmp_path: Path) -> None:
    stub = _stub(project_path=None)
    ran: list[str] = []
    dest = tmp_path / "new.xknx"
    _maybe_overwrite_then(stub, str(dest), lambda: ran.append("go"))
    assert ran == ["go"]
    assert stub._overwrite_queue == []


def test_existing_path_queues_behind_prompt(tmp_path: Path) -> None:
    stub = _stub(project_path=None)
    ran: list[str] = []
    dest = tmp_path / "existing.xknx"
    dest.write_text("data")
    _maybe_overwrite_then(stub, str(dest), lambda: ran.append("go"))
    assert ran == []  # action held until the user confirms
    assert [q[0] for q in stub._overwrite_queue] == [str(dest)]


def test_save_in_place_over_open_project_never_prompts(tmp_path: Path) -> None:
    dest = tmp_path / "open.xknx"
    dest.write_text("data")
    stub = _stub(project_path=dest)
    ran: list[str] = []
    _maybe_overwrite_then(
        stub, str(dest), lambda: ran.append("go"), save_in_place_ok=True
    )
    assert ran == ["go"]  # a plain save over the project's own file is not a loss
    assert stub._overwrite_queue == []


def test_save_over_a_file_that_took_the_open_ones_place_prompts(tmp_path: Path) -> None:
    dest = tmp_path / "open.xknx"
    dest.write_text("another file")
    stub = _stub(project_path=dest, in_place=False)
    ran: list[str] = []
    _maybe_overwrite_then(
        stub, str(dest), lambda: ran.append("go"), save_in_place_ok=True
    )
    assert ran == []
    assert [q[0] for q in stub._overwrite_queue] == [str(dest)]


def test_new_or_import_over_open_project_still_prompts(tmp_path: Path) -> None:
    # New / Import replace the open project with different content, so even targeting its own
    # path must confirm: save_in_place_ok is left False for those flows.
    dest = tmp_path / "open.xknx"
    dest.write_text("data")
    stub = _stub(project_path=dest)
    ran: list[str] = []
    _maybe_overwrite_then(stub, str(dest), lambda: ran.append("go"))
    assert ran == []
    assert [q[0] for q in stub._overwrite_queue] == [str(dest)]


def test_two_requests_queue_without_dropping_the_first(tmp_path: Path) -> None:
    # A second dialog resolving while the first confirmation is pending must not clobber it.
    stub = _stub(project_path=None)
    first = tmp_path / "a.xknx"
    second = tmp_path / "b.xknx"
    first.write_text("data")
    second.write_text("data")
    ran: list[str] = []
    _maybe_overwrite_then(stub, str(first), lambda: ran.append("first"))
    _maybe_overwrite_then(stub, str(second), lambda: ran.append("second"))
    assert ran == []
    assert [q[0] for q in stub._overwrite_queue] == [str(first), str(second)]


def _maybe_replace_project(
    stub: SimpleNamespace, path: Path, action: Callable[[], None], **options: bool
) -> None:
    stub._maybe_overwrite_then = partial(KnxGuiApp._maybe_overwrite_then, stub)
    KnxGuiApp._maybe_replace_project(stub, str(path), action, **options)  # type: ignore[arg-type]


def test_only_a_project_that_is_replaced_is_kept_as_a_backup(tmp_path: Path) -> None:
    stub = _stub(project_path=None)
    dest = tmp_path / "{menu} existing.xknx"
    dest.write_text("data")
    ran: list[str] = []
    _maybe_replace_project(stub, dest, lambda: ran.append("project"))
    _maybe_overwrite_then(stub, str(dest), lambda: ran.append("export"))
    of_project, of_export = (text for _path, _action, text in stub._overwrite_queue)
    assert ran == []
    assert "backup" in of_project and "File > Backups" in of_project
    assert str(tmp_path) in of_project
    assert "cannot be undone" in of_export

    # A new name needs no question.
    _maybe_replace_project(stub, tmp_path / "new.xknx", lambda: ran.append("project"))
    assert ran == ["project"]


def test_save_as_to_the_projects_own_file_asks_nothing(tmp_path: Path) -> None:
    dest = tmp_path / "open.xknx"
    dest.write_text("data")
    stub = _stub(project_path=dest)
    ran: list[str] = []
    _maybe_replace_project(
        stub, dest, lambda: ran.append("save"), save_in_place_ok=True
    )
    assert ran == ["save"] and stub._overwrite_queue == []


class _Chosen:
    """A save dialog the user has closed with ``path``."""

    def __init__(self, path: Path) -> None:
        self._path = str(path)

    def ready(self) -> bool:
        return True

    def result(self) -> str:
        return self._path


@pytest.mark.parametrize("dialog", ["_save_project_dialog", "_save_as_dialog"])
def test_new_project_and_save_as_say_that_the_project_is_kept(
    tmp_path: Path, dialog: str
) -> None:
    dest = tmp_path / "House.xknx"
    dest.write_text("data")
    app = MagicMock()
    for name in (
        "_open_file_dialog",
        "_url_folder_dialog",
        "_url_files_dialog",
        "_save_project_dialog",
        "_save_as_dialog",
        "_open_project_dialog",
        "_export_knxproj_dialog",
        "_export_ga_export_dialog",
        "_projectstore_dialog",
        "_installer_guid_dialog",
        "_import_knxproj_save_dialog",
        "_import_ga_export_save_dialog",
    ):
        setattr(app, name, None)
    app._project_service = SimpleNamespace(
        path=tmp_path / "other.xknx", file_in_place=True, download_generation=1
    )
    app._save_as_session = 1
    app._overwrite_queue = []
    for name in ("_maybe_replace_project", "_maybe_overwrite_then"):
        setattr(app, name, partial(getattr(KnxGuiApp, name), app))
    setattr(app, dialog, _Chosen(dest.with_suffix("")))
    KnxGuiApp._poll_dialogs(app)
    [(path, _action, text)] = app._overwrite_queue
    assert path == str(dest)
    assert "File > Backups" in text
