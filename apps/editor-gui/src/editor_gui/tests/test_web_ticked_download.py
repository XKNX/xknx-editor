"""In the browser UI, a ticked "Download to this computer" brings the file that was really saved:
once, and not at a later change. The save dialogs, the app and the page's messages are the real
ones."""

from __future__ import annotations

import io
import re
import sqlite3
import zipfile
from collections.abc import Callable, Iterator
from contextlib import closing
from functools import partial
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
from imgui_bundle import portable_file_dialogs as pfd
from starlette.testclient import TestClient

import editor_gui
from editor_gui import file_dialogs, web
from editor_gui.plugins.keyring.ui import KeyringPanel
from editor_gui.plugins.monitor.table import TelegramView
from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.ui.group_address_import import (
    GroupAddressImportDialog,
)
from editor_gui.plugins.project.ui.memory_preview import MemoryPreviewWindow
from editor_gui.plugins.project.ui.preflight_result import PreflightResultWindow
from editor_gui.plugins.recover.ui import RecoverPanel
from editor_gui.strings import S
from editor_gui.tests.project_file_names_support import _GA_EXPORT, _App, app, folder
from editor_gui.tests.web_support import _event, _is_event, _receive_until, _ws
from editor_gui.web import dialogs
from editor_gui.web.dialogs import DownloadNotice, WebDialog
from editor_gui.web.files import held_open
from editor_gui.web.server import WebHub
from xknxeditor.app.i18n import in_locale
from xknxeditor.app.plugins.project import code_page
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.service_mixins import project_file
from xknxeditor.app.plugins.recover.service import RecoverService

# pyright: reportPrivateUsage=false, reportUnusedImport=false

__all__ = ["app", "folder"]

_PROJECT, _ALL_FILES = 0, 1


class _Browser:
    """A browser that is connected to the app and has control."""

    def __init__(self, hub: WebHub, client: TestClient, socket: Any) -> None:
        self.hub = hub
        self.root = hub.files.root
        self.notes: list[str] = []
        self.warnings: list[str] = []
        hub.notify = self.notes.append
        hub.warn = self.warnings.append
        self._client = client
        self._socket = socket

    def answer(
        self, dialog: object, name: str, file_type: int = 0, *, tick: bool = True
    ) -> None:
        assert isinstance(dialog, WebDialog)
        dialog.answer({"ok": True, "name": name, "filter": file_type, "download": tick})

    def downloads(self) -> dict[str, bytes]:
        """The files the page was told to download since the last call, by name."""
        self.hub.go_to("no more")
        found: dict[str, bytes] = {}
        for message in _receive_until(self._socket, _is_event("go")):
            if _is_event("download")(message):
                event = _event(message)
                answer = self._client.get(f"/{event['url']}")
                assert answer.status_code == 200
                assert event["name"] not in found
                found[event["name"]] = answer.content
        return found


@pytest.fixture
def browser(
    app: _App, folder: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[_Browser]:
    hub = WebHub(folder)
    monkeypatch.setattr(web, "active_hub", hub)
    monkeypatch.setattr(dialogs, "_remember_download", lambda *_args: None)
    with (
        TestClient(hub.app(), base_url="http://localhost") as client,
        _ws(client) as socket,
    ):
        _receive_until(socket, _is_event("control"))
        client.get("/")
        yield _Browser(hub, client, socket)


def _addresses(project: bytes, folder: Path) -> list[str]:
    """The names of the group addresses in a project file that was downloaded."""
    file = folder.parent / "downloaded.xknx"
    file.write_bytes(project)
    with closing(sqlite3.connect(file)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        return [n for (n,) in db.execute("SELECT name FROM group_addresses ORDER BY 1")]


def test_the_open_project_downloads_from_the_list_as_it_is_now(
    app: _App, browser: _Browser
) -> None:
    """With its last change, although that may not be in its own file yet."""
    service = app._project_service
    house = browser.root / "Customers" / "House"
    house.mkdir(parents=True)
    project = house / "House.xknx"
    service.new(project)
    browser.hub.file_in_use = lambda path: held_open(path, [service.path])
    browser.hub.project_file = lambda: service.path
    browser.hub.copy_project = service.copy_to
    app._save_as()
    asked = app._save_as_dialog
    assert isinstance(asked, WebDialog) and asked.folder == house
    asked.kill()
    service.create_group_address(address="1/2/3", name="last change")
    browser.hub.download(browser.hub.file_url(project), project.name)
    (downloaded,) = browser.downloads().values()
    assert _addresses(downloaded, browser.root) == ["last change"]


def _save_as(app: _App) -> Any:
    app._save_as()
    return app._save_as_dialog


def _export(app: _App, file_format: str = "csv") -> Any:
    app._ga_export_options = {
        "format": file_format,
        "csv_layout": "1/1",
        "csv_separator": "comma",
        "csv_header": False,
    }
    app._open_ga_export_save_dialog(app._project_service.download_generation)
    return app._export_ga_export_dialog


@pytest.mark.parametrize("on_a_share", [False, True])
def test_save_as_onto_the_own_file_downloads_the_project_as_it_is(
    app: _App,
    folder: Path,
    browser: _Browser,
    monkeypatch: pytest.MonkeyPatch,
    on_a_share: bool,
) -> None:
    project = app._project_service
    if on_a_share:
        monkeypatch.setattr(
            project_file.ProjectFileMixin,
            "_needs_mirror",
            lambda _self, path: Path(path).parent == folder,
        )
    project.new(folder / "house.xknx")
    project.create_group_address(address="1/2/3", name="first")
    project.create_group_address(address="1/2/4", name="last change")
    assert project.mirroring_active is on_a_share

    browser.answer(_save_as(app), "house.xknx")
    app._poll_dialogs()

    found = browser.downloads()
    assert list(found) == ["house.xknx"]
    assert _addresses(found["house.xknx"], folder) == ["first", "last change"]
    assert browser.notes == [S.WEB_DOWNLOAD_STARTED.format(name="house.xknx")]

    project.create_group_address(address="1/2/5", name="later")
    assert browser.downloads() == {}
    assert browser.warnings == []


@pytest.mark.parametrize(
    ("typed", "file_type"), [("mine", _ALL_FILES), ("mine", _PROJECT)]
)
def test_save_as_downloads_the_file_it_wrote(
    app: _App, folder: Path, browser: _Browser, typed: str, file_type: int
) -> None:
    project = app._project_service
    project.new(folder / "house.xknx")
    project.create_group_address(address="1/2/3", name="first")
    browser.answer(_save_as(app), typed, file_type)
    app._poll_dialogs()
    found = browser.downloads()
    assert list(found) == ["mine.xknx"]
    assert _addresses(found["mine.xknx"], folder) == ["first"]


@pytest.mark.parametrize("start", ["new", "import"])
def test_a_project_made_is_downloaded(
    app: _App, folder: Path, browser: _Browser, start: str
) -> None:
    if start == "new":
        app._open_new_project_save_dialog()
        dialog = app._save_project_dialog
    else:
        source = folder.parent / "addresses.xml"
        source.write_text(_GA_EXPORT, encoding="utf-8")
        app._prompt_ga_export_dest(str(source))
        dialog = app._import_ga_export_save_dialog
    browser.answer(dialog, "mine", _ALL_FILES)
    app._poll_dialogs()
    found = browser.downloads()
    assert list(found) == ["mine.xknx"]
    expected = [] if start == "new" else ["Wohnen"]
    assert _addresses(found["mine.xknx"], folder) == expected


def test_a_project_from_a_table_is_downloaded_with_the_encoding_chosen(
    app: _App, folder: Path, browser: _Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Once, when the result is closed: until then another encoding makes it again."""
    monkeypatch.setattr(code_page, "system_code_page", lambda: "cp1252")
    result = GroupAddressImportDialog()
    app._project_plugin.group_address_import = result  # pyright: ignore[reportAttributeAccessIssue]
    source = folder.parent / "addresses.csv"
    source.write_bytes("Свет;1/0/1\n".encode("cp1251"))
    app._prompt_ga_export_dest(str(source))
    browser.answer(app._import_ga_export_save_dialog, "mine", _ALL_FILES)
    app._poll_dialogs()
    result.choose_code_page("cp1251")
    assert browser.downloads() == {}
    result.accept()
    (project,) = browser.downloads().values()
    assert _addresses(project, folder) == ["Свет"]


def test_a_project_from_a_table_is_downloaded_after_a_wrong_encoding_was_chosen(
    app: _App, folder: Path, browser: _Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The headings are not known with the second encoding: the project made first stays, and is
    downloaded once."""
    monkeypatch.setattr(code_page, "system_code_page", lambda: "cp1251")
    result = GroupAddressImportDialog()
    app._project_plugin.group_address_import = result  # pyright: ignore[reportAttributeAccessIssue]
    with in_locale("ru"):
        heading = f"N;{M.GA_ADDRESS};{M.GA_CSV_NAME}\n"
    source = folder.parent / "addresses.csv"
    source.write_bytes(f"{heading}1;1/0/1;Свет\n".encode("cp1251"))
    app._prompt_ga_export_dest(str(source))
    browser.answer(app._import_ga_export_save_dialog, "mine", _ALL_FILES)
    app._poll_dialogs()
    result.choose_code_page("cp1252")
    assert browser.downloads() == {}
    result.accept()
    found = browser.downloads()
    assert list(found) == ["mine.xknx"]
    assert _addresses(found["mine.xknx"], folder) == ["Свет"]


@pytest.mark.parametrize("file_format", ["csv", "xml"])
@pytest.mark.parametrize("file_type", [0, _ALL_FILES])
def test_an_export_is_downloaded_with_its_extension(
    app: _App, folder: Path, browser: _Browser, file_format: str, file_type: int
) -> None:
    app._project_service.new(folder / "house.xknx")
    app._project_service.create_group_address(address="1/2/3", name="first")
    browser.answer(_export(app, file_format), "mine", file_type)
    app._poll_dialogs()
    written = folder / f"mine.{file_format}"
    assert browser.downloads() == {written.name: written.read_bytes()}


@pytest.mark.parametrize("typed", ["mine", "mine.csv"])
def test_nothing_is_downloaded_after_the_replacing_was_cancelled(
    app: _App, folder: Path, browser: _Browser, typed: str
) -> None:
    project = app._project_service
    project.new(folder / "house.xknx")
    project.create_group_address(address="1/2/3", name="first")
    (folder / "mine.csv").write_bytes(b"old")
    browser.answer(_export(app), typed, _ALL_FILES)
    app._poll_dialogs()
    app._overwrite_queue.clear()  # Cancel

    # Written by something else, then by an export without the tick.
    (folder / "mine.csv").write_bytes(b"written by something else")
    assert browser.downloads() == {}
    for name in ("mine.csv", "mine"):
        browser.answer(_export(app), name, _ALL_FILES, tick=False)
        app._poll_dialogs()
        app._overwrite_queue.pop()[1]()
        assert browser.downloads() == {}

    # With it, the question answered with Replace.
    browser.answer(_export(app), typed, _ALL_FILES)
    app._poll_dialogs()
    app._overwrite_queue.pop()[1]()
    assert list(browser.downloads()) == ["mine.csv"]


def test_nothing_is_downloaded_after_a_failed_export(
    app: _App, folder: Path, browser: _Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = app._project_service
    project.new(folder / "house.xknx")
    project.create_group_address(address="1/2/3", name="first")
    with monkeypatch.context() as patch:

        def fail(*_args: Any, **_options: Any) -> None:
            raise OSError("disk full")

        patch.setattr(project, "export_ga_csv", fail)
        browser.answer(_export(app), "mine.csv")
        app._poll_dialogs()
    browser.answer(_export(app), "mine.csv", tick=False)
    app._poll_dialogs()
    assert (folder / "mine.csv").is_file()
    assert browser.downloads() == {}


def test_nothing_is_downloaded_without_the_tick(
    app: _App, folder: Path, browser: _Browser
) -> None:
    app._project_service.new(folder / "house.xknx")
    app._project_service.create_group_address(address="1/2/3", name="first")
    for name in ("house.xknx", "other.xknx"):
        browser.answer(_save_as(app), name, tick=False)
        app._poll_dialogs()
    browser.answer(_export(app), "mine.csv", tick=False)
    app._poll_dialogs()
    assert (folder / "mine.csv").is_file()
    assert browser.downloads() == {} and browser.notes == []


def test_a_copy_that_cannot_be_made_is_told(
    app: _App, folder: Path, browser: _Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = app._project_service
    project.new(folder / "house.xknx")

    def fail(_dest: Path) -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(project, "copy_to", fail)
    browser.answer(_save_as(app), "house.xknx")
    app._poll_dialogs()
    assert browser.downloads() == {} and browser.notes == []
    assert browser.warnings == [
        S.WEB_DOWNLOAD_FAILED.format(name="house.xknx", error="database is locked")
    ]
    assert project.is_open


def _dialog(name: str, *, tick: bool = True) -> str:
    dialog = file_dialogs.save_file(
        "Save", name, ["CSV", "*.csv", "All", "*"], pfd.opt.force_overwrite
    )
    assert isinstance(dialog, WebDialog)
    dialog.answer({"ok": True, "name": name, "filter": 1, "download": tick})
    return dialog.result()


def test_a_file_that_is_gone_is_told(browser: _Browser) -> None:
    path = _dialog("gone.csv")
    file_dialogs.saved(path)
    assert browser.downloads() == {} and browser.notes == []
    (warning,) = browser.warnings
    assert "gone.csv" in warning


@pytest.mark.parametrize("there", [False, True])
def test_the_file_completed_by_the_caller_is_downloaded(
    browser: _Browser, there: bool
) -> None:
    if there:
        # The dialog did not ask about it: the name stays as typed.
        (browser.root / "mine.csv").write_bytes(b"old")
    path = file_dialogs.with_extension(_dialog("mine"), ".csv")
    Path(path).write_bytes(b"new")
    file_dialogs.saved(path)
    name = "mine" if there else "mine.csv"
    assert browser.downloads() == {name: b"new"}
    file_dialogs.saved(path)
    assert browser.downloads() == {}  # only once


def _preflight(dialog: Any) -> Any:
    window = object.__new__(PreflightResultWindow)
    window._save_dialog, window._save_text = dialog, "text"
    window._poll_export()
    return window


def _memory(dialog: Any) -> None:
    window = object.__new__(MemoryPreviewWindow)
    window._save_dialog, window._ref_dialog = dialog, None
    window._save_seg_id, window._save_data = "seg", b"text"
    window._poll_dialogs()


def _monitor(dialog: Any) -> None:
    table = object.__new__(TelegramView)
    table._save_dialog, table._open_dialog = dialog, None
    table._pending_export, table._pending_state = [], None
    table._poll_dialogs()


def _keyring(dialog: Any) -> None:
    window = MagicMock()
    window._save_dialog = dialog
    KeyringPanel._poll_save_dialog(window)
    Path(window._pending_export_path).write_bytes(b"text")
    file_dialogs.saved(window._pending_export_path)


def _snapshot(dialog: Any) -> None:
    window = MagicMock()
    window._save_dialog = window._import_dialog = None
    window._snapshot_dialog = dialog
    window._service.snapshot_text.return_value = "text"
    RecoverPanel._poll_save_dialog(window)


def _triton(dialog: Any) -> None:
    plugin = MagicMock()
    plugin._triton_prj_save, plugin._triton_prj_save_data = dialog, b"text"
    ProjectPlugin._poll_triton_prj_save(plugin)


@pytest.mark.parametrize(
    ("poll", "written"),
    [
        (_preflight, "mine.txt"),
        (_memory, "mine.bin"),
        (_monitor, "mine.xml"),
        (_keyring, "mine.knxkeys"),
        (_snapshot, "mine.json"),
        (_triton, "mine"),
    ],
)
def test_each_dialog_with_all_files_downloads_what_it_wrote(
    browser: _Browser, poll: Callable[[Any], object], written: str
) -> None:
    dialog = file_dialogs.save_file("Save", "", ["Own", "*.own", "All", "*"])
    browser.answer(dialog, "mine", _ALL_FILES)
    poll(dialog)
    assert browser.downloads() == {written: (browser.root / written).read_bytes()}


def test_a_recovered_project_is_downloaded(browser: _Browser) -> None:
    service = MagicMock()
    service.is_open_project.return_value = False
    service._run_shortly = lambda _text, work: work()
    service._api.project.copy_to = lambda dest: dest.write_bytes(b"as it is now")
    service.start_new_project = partial(RecoverService.start_new_project, service)
    panel = object.__new__(RecoverPanel)
    panel._service = service
    panel._snapshot_dialog = panel._import_dialog = None
    service.busy = False
    dialog = file_dialogs.save_file("Save", "", ["All", "*"], pfd.opt.force_overwrite)
    panel._save_dialog = dialog
    browser.answer(dialog, "mine")
    panel._poll_save_dialog()
    assert browser.downloads() == {"mine.xknx": b"as it is now"}


def test_a_folder_the_app_wrote_is_downloaded_as_a_zip(browser: _Browser) -> None:
    dialog = file_dialogs.select_folder("Store", offer_download=True)
    browser.answer(dialog, "ProjectStore")
    store = Path(dialog.result())
    (store / "P-0001").mkdir()
    (store / "P-0001" / "0.xml").write_bytes(b"x")
    file_dialogs.saved(store)
    ((name, content),) = browser.downloads().items()
    assert name == "ProjectStore.zip"
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        assert archive.namelist() == ["ProjectStore/P-0001/0.xml"]


def test_without_a_browser_the_download_waits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The connection was lost during a long export: a notice offers the file afterwards."""
    hub = WebHub(tmp_path / "files")
    monkeypatch.setattr(web, "active_hub", hub)
    notes: list[str] = []
    hub.notify = notes.append
    path = _dialog("mine.csv")
    Path(path).write_bytes(b"new")
    file_dialogs.saved(path)
    hub.host._items.clear()  # the save dialog
    hub.show_later()
    (notice,) = hub.host.items
    assert isinstance(notice, DownloadNotice) and notice.name == "mine.csv"
    assert notes == []
    with TestClient(hub.app(), base_url="http://localhost") as client:
        client.get("/")
        assert client.get(f"/{notice.url}").content == b"new"


def _callers(function: str) -> set[str]:
    source = Path(editor_gui.__file__).parent
    return {
        path.relative_to(source).as_posix()
        for path in source.rglob("*.py")
        if "tests" not in path.parts
        and re.search(rf"\bfile_dialogs\.{function}\(", path.read_text("utf-8"))
    }


def test_every_place_that_asks_where_to_save_tells_what_it_saved() -> None:
    # Where another module writes the file.
    written_by = {
        "app/lifecycle.py": "app/knxproj_export.py",
        "plugins/catalog/ui/panel.py": "plugins/catalog/plugin.py",
    }
    saving = {written_by.get(path, path) for path in _callers("save_file")}
    assert len(saving) > 20
    assert saving <= _callers("saved")
