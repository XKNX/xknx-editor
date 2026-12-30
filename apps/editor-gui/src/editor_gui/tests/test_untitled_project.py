"""The project the app makes when the Welcome screen is closed: it has no name yet, but is kept in
the app's data folder and in Open Recent until Save As moves it, and removed when it was never
changed."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock

import pytest

from editor_gui import classic as main
from editor_gui.classic import KnxGuiApp
from editor_gui.tests.app_patch import patch_app_global
from xknxeditor.app import settings
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.monitor import persistence
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.service_mixins import project_file

# pyright: reportPrivateUsage=false


@pytest.fixture
def data_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "data"
    folder.mkdir()
    monkeypatch.setattr(settings, "config_dir", lambda: folder)
    monkeypatch.setattr(project_file, "config_dir", lambda: folder)
    monkeypatch.setattr(persistence, "config_dir", lambda: folder)
    return folder


@pytest.fixture
def running(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """The other editors running."""
    found: list[Any] = []
    patch_app_global(monkeypatch, "others", lambda: found)
    return found


class _App(KnxGuiApp):
    """The app with only the parts these tests look at; the others do nothing."""

    def __init__(self) -> None:
        pass

    def __getattr__(self, name: str) -> Any:
        part = MagicMock()
        setattr(self, name, part)
        return part


@pytest.fixture
def app(tmp_path: Path, data_folder: Path, running: list[Any]) -> Iterator[KnxGuiApp]:
    log = LogService()
    catalog = CatalogService(tmp_path / "c.xknxcatalog")
    project = ProjectService(catalog)
    project.set_logger(Logger(log, "project"))
    app = _App()
    app._project_service = project
    app._catalog_service = catalog
    app._bg_thread = app._import_thread = None
    app._log = Logger(log, "app")
    app._toasts = MagicMock()
    app._fresh_untitled = None
    app._form = "wide"
    app.bottom_expanded = False
    yield app
    project.close()


def _untitled(app: KnxGuiApp) -> Path:
    app._new_untitled_project()
    path = app._project_service.path
    assert path is not None
    return path


def _edit(app: KnxGuiApp) -> None:
    app._project_service.create_group_address(address="1/2/3", name="keep")


def _addresses(app: KnxGuiApp) -> list[str]:
    return [g.address for g in app._project_service.group_addresses]


def test_it_lies_in_the_data_folder_and_in_open_recent(
    app: KnxGuiApp, data_folder: Path
) -> None:
    path = _untitled(app)
    assert path.parent == data_folder / "untitled"
    assert app._project_service.is_untitled
    assert app._recent_files() == [str(path)]
    # The user is told, as nobody asked for a file.
    cast(MagicMock, app._toasts.add).assert_called_once()
    # The building is not called after the file.
    assert [s.name for s in app._project_service.get_space_tree()] == [
        project_file.S.PROJECT_DEFAULT_NAME
    ]


def test_two_in_the_same_second_get_their_own_files(app: KnxGuiApp) -> None:
    paths = {app._project_service.new_untitled() for _ in range(3)}
    assert len(paths) == 3
    assert all(path.is_file() for path in paths)


_WAYS: dict[str, Callable[[KnxGuiApp, Path], None]] = {
    "exit": lambda app, _folder: app.shutdown(),
    # As an MCP client or the Finder does it, without the app's own dialogs.
    "new project": lambda app, folder: app._project_service.new(folder / "n.xknx"),
    "close": lambda app, _folder: app._project_service.close(),
}


@pytest.mark.parametrize("leave", _WAYS.values(), ids=_WAYS.keys())
def test_its_changes_survive_every_way_to_leave_it(
    app: KnxGuiApp, tmp_path: Path, leave: Callable[[KnxGuiApp, Path], None]
) -> None:
    path = _untitled(app)
    _edit(app)
    app._drop_unchanged_untitled()
    leave(app, tmp_path)
    app._drop_unchanged_untitled()
    assert app._recent_files() == [str(path)]
    app._project_service.open(path)
    assert _addresses(app) == ["1/2/3"]
    assert app._project_service.is_untitled


def test_an_undone_change_keeps_it(app: KnxGuiApp) -> None:
    # It can still be redone.
    path = _untitled(app)
    _edit(app)
    app._project_service.undo()
    app.shutdown()
    assert path.is_file()


@pytest.mark.parametrize("leave", _WAYS.values(), ids=_WAYS.keys())
def test_it_is_removed_when_nothing_was_changed(
    app: KnxGuiApp, tmp_path: Path, leave: Callable[[KnxGuiApp, Path], None]
) -> None:
    path = _untitled(app)
    app._drop_unchanged_untitled()
    assert path.is_file()  # still open
    leave(app, tmp_path)
    app._drop_unchanged_untitled()
    assert not path.exists()
    assert app._recent_files() == []


def test_it_stays_while_another_editor_has_it_open(
    app: KnxGuiApp, running: list[Any]
) -> None:
    path = _untitled(app)
    running.append(SimpleNamespace(project=str(path)))
    app.shutdown()
    assert path.is_file()
    assert app._recent_files() == [str(path)]


def test_it_stays_for_the_updated_app(
    app: KnxGuiApp, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(main.self_update, "start_installer", MagicMock())
    monkeypatch.setattr(main.hello_imgui, "get_runner_params", MagicMock())
    path = _untitled(app)
    setup = tmp_path / "setup.exe"
    prepared = main.self_update.PreparedUpdate(
        main.self_update.Installation("windows", scope="user"),
        staged=setup,
        cleanup_path=tmp_path,
    )
    app._start_update(prepared, str(path))
    app.shutdown()
    assert path.is_file()


@pytest.mark.parametrize("changed", [True, False])
def test_save_as_moves_it(app: KnxGuiApp, tmp_path: Path, changed: bool) -> None:
    path = _untitled(app)
    if changed:
        _edit(app)
    app._do_save_as(
        str(tmp_path / "Home.xknx"), app._project_service.download_generation
    )
    app._drop_unchanged_untitled()
    assert app._project_service.path == tmp_path / "Home.xknx"
    assert not app._project_service.is_untitled
    assert _addresses(app) == (["1/2/3"] if changed else [])
    assert not path.exists()
    assert app._recent_files() == [str(tmp_path / "Home.xknx")]


def test_a_failed_save_as_keeps_it(
    app: KnxGuiApp, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = _untitled(app)
    _edit(app)

    def full(_project_id: str, _dest: Path) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(app._project_service._svc, "copy_to", full)
    app._do_save_as(
        str(tmp_path / "Home.xknx"), app._project_service.download_generation
    )
    text, level = app._toasts.add.call_args.args[:2]
    assert "disk full" in text and level == "error"
    assert app._project_service.path == path
    assert _addresses(app) == ["1/2/3"]
    assert app._recent_files() == [str(path)]


def test_save_as_of_a_named_project_keeps_the_first_file(
    app: KnxGuiApp, tmp_path: Path
) -> None:
    first = tmp_path / "First.xknx"
    app._project_service.new(first)
    assert not app._project_service.is_untitled
    app._do_save_as(
        str(tmp_path / "Second.xknx"), app._project_service.download_generation
    )
    assert first.is_file()


def test_opening_it_again_keeps_it(
    app: KnxGuiApp, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The open project is the first entry of Open Recent. Opening it closes it first, on another
    thread, while frames go on."""
    path = _untitled(app)
    project = app._project_service
    closed, frame_done = threading.Event(), threading.Event()
    real = project_file.release_long_lived

    def pause() -> None:
        real()
        closed.set()
        assert frame_done.wait(60)

    monkeypatch.setattr(project_file, "release_long_lived", pause)
    worker = threading.Thread(target=lambda: project.open(path))
    worker.start()
    assert closed.wait(60)
    assert project.path is None
    app._drop_unchanged_untitled()  # the lock alone tells
    app._bg_thread = worker
    app._drop_unchanged_untitled()
    frame_done.set()
    worker.join(60)
    app._bg_thread = None
    app._drop_unchanged_untitled()
    assert project.path == path
    _edit(app)
    assert _addresses(app) == ["1/2/3"]
    assert app._recent_files() == [str(path)]


def test_opening_it_by_another_path_keeps_it(
    app: KnxGuiApp, data_folder: Path, tmp_path: Path
) -> None:
    path = _untitled(app)
    link = tmp_path / "link"
    try:
        link.symlink_to(data_folder, target_is_directory=True)
    except OSError:
        pytest.skip("no symbolic links here")
    app._project_service.open(link / "untitled" / path.name)
    app._drop_unchanged_untitled()
    assert app._project_service.is_untitled
    _edit(app)
    assert _addresses(app) == ["1/2/3"]


def test_it_is_removed_only_after_the_open_that_closed_it(
    app: KnxGuiApp, tmp_path: Path
) -> None:
    # The worker adds the opened project to Open Recent: not both at a time.
    path = _untitled(app)
    app._project_service.new(tmp_path / "n.xknx")
    app._bg_thread = cast(Any, object())
    app._drop_unchanged_untitled()
    assert path.is_file()
    app._bg_thread = None
    app._drop_unchanged_untitled()
    assert not path.exists()


def test_save_as_during_an_import_keeps_it(app: KnxGuiApp, tmp_path: Path) -> None:
    """The import ends first, so Save As saves the imported project: the untitled one was saved
    nowhere else."""
    path = _untitled(app)
    _edit(app)
    held, waiting = threading.Event(), threading.Event()
    lock = app._catalog_service.io_lock

    def import_project() -> None:
        with lock:
            held.set()
            assert waiting.wait(60)
            time.sleep(0.2)  # Save As waits for the lock by now
            app._project_service.new(tmp_path / "imported.xknx")

    worker = threading.Thread(target=import_project)
    worker.start()
    assert held.wait(60)
    waiting.set()
    app._do_save_as(
        str(tmp_path / "Home.xknx"), app._project_service.download_generation
    )
    worker.join(60)
    assert path.is_file()
    app._project_service.open(path)
    assert _addresses(app) == ["1/2/3"]


def test_it_stays_when_a_local_copy_was_not_written_back(
    app: KnxGuiApp, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The data folder on a network drive: the changes are in the local copy only, which is found
    by the path of the untitled project."""
    monkeypatch.setattr(ProjectService, "_needs_mirror", lambda _self, _path: True)
    path = _untitled(app)
    _edit(app)

    def full(_src: Path, _dst: Path) -> None:
        raise OSError("disk full")

    with monkeypatch.context() as failing:
        failing.setattr(ProjectService, "_copy_atomic", staticmethod(full))
        app.shutdown()
    assert path.is_file()
    assert app._recent_files() == [str(path)]
    app._project_service.open(path)
    assert _addresses(app) == ["1/2/3"]


@pytest.mark.parametrize("recorded", [True, False])
def test_a_recording_of_the_group_monitor_keeps_it(
    app: KnxGuiApp, monkeypatch: pytest.MonkeyPatch, recorded: bool
) -> None:
    path = _untitled(app)
    guid = app._project_service.ensure_guid()
    file = persistence.group_file(guid, "New project")
    file.parent.mkdir(parents=True)
    file.write_text("telegrams", encoding="utf-8")
    # The monitor also writes a file without telegrams.
    monkeypatch.setattr(
        persistence, "load", lambda p: [object()] if recorded and p == file else []
    )
    app.shutdown()
    assert path.is_file() is recorded


def test_a_file_the_user_named_in_the_same_folder_is_no_untitled_one(
    app: KnxGuiApp, data_folder: Path, tmp_path: Path
) -> None:
    _untitled(app)
    named = data_folder / "untitled" / "House.xknx"
    app._do_save_as(str(named), app._project_service.download_generation)
    assert not app._project_service.is_untitled
    app._do_save_as(
        str(tmp_path / "Copy.xknx"), app._project_service.download_generation
    )
    assert named.is_file()
