"""A project file keeps the name the user chose, dots included, and always gets its extension; one
saved without it before can still be opened."""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, cast
from unittest.mock import MagicMock

import pytest

from editor_gui import file_dialogs, settings
from editor_gui.app import lifecycle
from editor_gui.file_names import file_name, with_ending
from editor_gui.main import KnxGuiApp
from editor_gui.plugins.base import Logger
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.project import service as service_module
from editor_gui.plugins.project.service import ProjectService
from editor_gui.strings import S
from editor_gui.tests.app_patch import patch_app_global
from editor_gui.widgets.toasts import Toasts
from xknxeditor.proj.core.addressing import GroupAddressStyle

# pyright: reportPrivateUsage=false

_NAMES = ["Haus 2.0", "Müller 25.12.2026", "Haus Nr. 5", "house"]


_GA_EXPORT = """<?xml version="1.0" encoding="utf-8" standalone="yes"?>
<GroupAddress-Export xmlns="http://knx.org/xml/ga-export/01">
  <GroupRange Name="Licht" RangeStart="2048" RangeEnd="4095">
    <GroupRange Name="EG" RangeStart="2048" RangeEnd="2303">
      <GroupAddress Name="Wohnen" Address="1/0/1" DPTs="DPST-1-1" />
    </GroupRange>
  </GroupRange>
</GroupAddress-Export>"""


class _Answer:
    """A save dialog that was answered with ``path``."""

    def __init__(self, path: Path) -> None:
        self._path = str(path)

    def ready(self, _timeout: int = 0) -> bool:
        return True

    def kill(self) -> bool:
        return True

    def result(self) -> str:
        return self._path


class _PortalAnswer(_Answer):
    """The portal's save dialog, which asked about replacing ``path`` itself."""

    error = ""
    selected_filter = ""


class _App(KnxGuiApp):
    """The app with only the parts these tests look at; the others do nothing."""

    def __init__(self) -> None:
        pass

    def __getattr__(self, name: str) -> Any:
        part = MagicMock()
        setattr(self, name, part)
        return part

    def _run_bg(self, text: str, fn: Callable[[], None], **_options: Any) -> None:
        fn()

    def _run_short(self, text: str, fn: Callable[[], None]) -> None:
        fn()

    def _can_launch_file_dialog(self, *, show_error: bool = True) -> bool:
        return True


_DIALOGS = (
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
)


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_App]:
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setattr(settings, "config_dir", lambda: data)
    monkeypatch.setattr(service_module, "config_dir", lambda: data)
    patch_app_global(monkeypatch, "others", list)
    monkeypatch.setattr(lifecycle, "PortalSaveDialog", _PortalAnswer)
    log = LogService()
    app = _App()
    app._log = Logger(log, "app")
    app._catalog_service = CatalogService(data / "c.xknxcatalog")
    app._project_service = ProjectService(app._catalog_service)
    app._project_service.set_logger(Logger(log, "project"))
    app._toasts = Toasts()
    app._bg_thread = app._import_thread = None
    app._bg_followups = deque()
    app._short_tasks = deque()
    app._overwrite_queue = []
    app._new_project_name = "Haus"
    app._new_project_style = GroupAddressStyle.THREE_LEVEL
    for name in _DIALOGS:
        setattr(app, f"_{name}_dialog", None)
    yield app
    app._project_service.close()


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    folder = tmp_path / "projects"
    folder.mkdir()
    return folder


def _new(app: _App, path: Path) -> None:
    app._save_project_dialog = _Answer(path)


def _save_as(app: _App, path: Path) -> None:
    app._project_service.new_untitled()
    app._save_as_session = app._project_service.download_generation
    app._save_as_dialog = _Answer(path)


def _import_ga(app: _App, path: Path) -> None:
    source = path.parent.parent / "addresses.xml"
    source.write_text(_GA_EXPORT, encoding="utf-8")
    app._import_ga_export_source = str(source)
    app._import_ga_export_save_dialog = _Answer(path)


def _import_knxproj(app: _App, path: Path) -> None:
    app._import_knxproj_source = str(_fixture())
    # Without the thread and the progress window.
    app._start_import = lambda *_: app._try_import_knxproj(  # type: ignore[method-assign]
        str(_fixture()), cast(str, app._import_knxproj_dest), None
    )
    app._import_knxproj_save_dialog = _Answer(path)


def _fixture() -> Path:
    name = "packages/proj/tests/fixtures/xknx_test_project_no_password.knxproj"
    return next(
        parent / name
        for parent in Path(__file__).resolve().parents
        if (parent / name).exists()
    )


_WAYS = [_new, _save_as, _import_ga, _import_knxproj]


@pytest.mark.parametrize("start", _WAYS)
def test_a_project_is_written_with_its_extension(
    app: _App, folder: Path, start: Callable[[_App, Path], None]
) -> None:
    start(app, folder / "Haus 2.0")
    app._poll_dialogs()
    assert [p.name for p in folder.iterdir()] == ["Haus 2.0.xknx"]
    written = folder / "Haus 2.0.xknx"
    assert app._project_service.path == written
    # Open Recent names the file that is there.
    assert app._recent_files()[0] == str(written)


@pytest.mark.parametrize("start", _WAYS)
def test_replacing_is_asked_for_the_file_that_is_written(
    app: _App, folder: Path, start: Callable[[_App, Path], None]
) -> None:
    there = folder / "Haus 2.0.xknx"
    there.write_bytes(b"another project")
    start(app, folder / "Haus 2.0")
    app._poll_dialogs()
    assert [path for path, _ in app._overwrite_queue] == [str(there)]
    assert there.read_bytes() == b"another project"

    app._overwrite_queue.pop()[1]()

    assert app._project_service.path == there
    assert [p.name for p in folder.iterdir()] == ["Haus 2.0.xknx"]


@pytest.mark.parametrize("typed", ["Haus 2.0", "Haus 2.0.knxproj", "Haus 2.0.KNXPROJ"])
@pytest.mark.parametrize("dialog", [_Answer, _PortalAnswer])
def test_an_export_ends_with_knxproj(
    app: _App, folder: Path, dialog: type[_Answer], typed: str
) -> None:
    app._project_service.new(folder / "p.xknx")
    app._export_knxproj_session = session = app._project_service.download_generation
    app._begin_export_sign_prompt = asked = MagicMock()  # type: ignore[method-assign]
    written = typed if "." in typed[8:] else f"{typed}.knxproj"
    app._export_knxproj_dialog = dialog(folder / typed)
    app._poll_dialogs()
    asked.assert_called_once_with(str(folder / written), session)

    # With a file there: the portal asked about the name typed, not about one completed here.
    (folder / written).write_bytes(b"x")
    asked.reset_mock()
    app._export_knxproj_dialog = dialog(folder / typed)
    app._poll_dialogs()
    if dialog is _PortalAnswer and written == typed:
        asked.assert_called_once()
        assert app._overwrite_queue == []
    else:
        asked.assert_not_called()
        assert [p for p, _ in app._overwrite_queue] == [str(folder / written)]


@pytest.mark.parametrize("file_format", ["xml", "csv"])
def test_a_group_address_export_ends_with_its_extension(
    app: _App, folder: Path, file_format: str
) -> None:
    app._project_service.new(folder / "p.xknx")
    app._export_ga_export_session = app._project_service.download_generation
    app._ga_export_options = {"format": file_format}
    app._do_export_ga_export = export = MagicMock()  # type: ignore[method-assign]
    app._export_ga_export_dialog = _Answer(folder / "Haus 2.0")
    app._poll_dialogs()
    assert export.call_args.args[0] == str(folder / f"Haus 2.0.{file_format}")


@pytest.mark.parametrize("name", _NAMES)
def test_a_project_saved_without_the_extension_opens(
    app: _App, folder: Path, name: str
) -> None:
    project = app._project_service
    project.new(folder / "p.xknx")
    project.create_group_address(address="1/2/3", name="keep")
    project.close()
    old = (folder / "p.xknx").rename(folder / name)
    # Another project beside it is not taken for it.
    project.new(folder / f"{name}.xknx")
    project.close()

    app._do_open_project(str(old))

    assert project.path == old
    assert [g.address for g in project.group_addresses] == ["1/2/3"]
    assert app._recent_files()[0] == str(old)


@pytest.mark.parametrize("name", _NAMES)
def test_the_name_without_the_extension_finds_the_file(
    app: _App, folder: Path, name: str
) -> None:
    project = app._project_service
    file = folder / f"{name}.xknx"
    project.new(file)
    project.close()
    assert project.can_open(folder / name)
    app._do_open_project(str(folder / name))
    assert project.path == file
    # As the file is called, not as it was asked for.
    assert app._recent_files() == [str(file)]


def test_a_missing_project_leaves_open_recent_as_it_was_listed(
    app: _App, folder: Path
) -> None:
    app._add_recent(str(folder / "gone"))
    app._do_open_project(str(folder / "gone"))
    assert app._recent_files() == []


@pytest.mark.parametrize(
    ("typed", "suggested"),
    [
        ("EG/OG", "EG_OG.xknx"),
        ("12/14", "12_14.xknx"),
        ("Kunde: Müller", "Kunde_ Müller.xknx"),
        ("Haus 2.0", "Haus 2.0.xknx"),
        (" . ", "New project.xknx"),
    ],
)
def test_new_project_suggests_a_name_every_system_allows(
    app: _App,
    folder: Path,
    monkeypatch: pytest.MonkeyPatch,
    typed: str,
    suggested: str,
) -> None:
    asked: list[str] = []

    def save_file(_title: str, name: str, *_: Any) -> _Answer:
        asked.append(name)
        return _Answer(folder / name)

    monkeypatch.setattr(file_dialogs, "save_file", save_file)
    app._new_project_name = typed
    app._open_new_project_save_dialog()
    assert asked == [suggested]

    app._poll_dialogs()

    info = app._project_service.get_project_metadata()
    assert info is not None
    # The project keeps the name as typed.
    assert info.name == typed.strip()


@pytest.mark.parametrize("name", ["Haus 2.0", "before"], ids=["new file", "its own"])
def test_a_new_project_that_cannot_take_its_place_is_told(
    app: _App, folder: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    project = app._project_service
    before = folder / "before.xknx"
    project.new(before)
    project.create_group_address(address="1/2/3", name="keep")

    def refuse(*_: object) -> None:
        raise PermissionError("in use")

    _new(app, folder / name)
    with monkeypatch.context() as patch:
        patch.setattr(service_module.os, "replace", refuse)
        app._poll_dialogs()
        for _path, replace in app._overwrite_queue:
            replace()

    assert project.path == before
    assert [g.address for g in project.group_addresses] == ["1/2/3"]
    assert [toast.text for toast in app._toasts.items] == [
        S.NEW_PROJECT_FAILED.format(path=folder / f"{name}.xknx", error="in use")
    ]
    assert [p.name for p in folder.iterdir()] == ["before.xknx"]
    assert app._recent_files() == []


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("Haus", "Haus.xknx"),
        ("Haus 2.0", "Haus 2.0.xknx"),
        ("Haus.xknx", "Haus.xknx"),
        ("Haus.XKNX", "Haus.XKNX"),
        ("Haus.knxproj", "Haus.knxproj.xknx"),
        ("a.b/Haus", "a.b/Haus.xknx"),
    ],
)
def test_the_extension_is_added_once(path: str, expected: str) -> None:
    assert with_ending(path, ".xknx") == Path(expected)


def test_a_file_name_has_no_forbidden_characters() -> None:
    assert file_name('a<b>c:d"e/f\\g|h?i*j\n. ') == "a_b_c_d_e_f_g_h_i_j_"
