"""Online products added once they are downloaded: none is lost when several downloads end at once,
when it was already downloading, while the catalog is not shown, or while something else holds the
catalog or runs behind the progress dialog."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from editor_gui import running_tasks
from editor_gui.plugins.base import Logger
from editor_gui.plugins.base.api import API_VERSION, PluginAPI
from editor_gui.plugins.catalog.plugin import CatalogPlugin
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.catalog.strings import S
from editor_gui.plugins.catalog.ui import panel as panel_module
from editor_gui.plugins.connection.service import ConnectionService
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.project.service import ProjectService
from editor_gui.plugins.project.tests.test_device_config_copy_paste import (
    _APP_ID,
    _fixture,
)

_WAIT = 10.0


class Editor:
    """The catalog plugin with a new project open. Like the app, it runs one background task at a
    time (:meth:`end_task` ends it) and drops another one."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        log = LogService()
        self.catalog = CatalogService(folder / "c.xknxcatalog")
        self.catalog.import_knxprod(_fixture())
        self.project = ProjectService(self.catalog)
        self.project.set_logger(Logger(log, "project"))
        self.project.new(folder / "A.xknx")
        self.told: list[str] = []
        self.task: Callable[[], None] | None = None
        self.plugin = CatalogPlugin(
            PluginAPI(
                API_VERSION,
                self.project,
                self.catalog,
                ConnectionService(),
                log,
                warn=self.told.append,
                run_background=self._run_background,
                can_run_background=lambda: self.task is None,
            )
        )
        self.panel: Any = self.plugin._panel  # pyright: ignore[reportPrivateUsage]
        product = next(
            p for p in self.catalog.get_products() if p.application_id == _APP_ID
        )
        self._item = product.hardware2program_ref_id
        self.item = f"{self._item}_CI-0"
        self._items = 0

    def _run_background(self, _text: str, work: Callable[[], None]) -> None:
        if self.task is None:
            self.task = work

    def end_task(self) -> None:
        assert self.task is not None
        self.task()
        self.task = None

    def end_download(self) -> None:
        """The download of another online item, asked for in the project open now, ends."""
        self._items += 1
        item = f"{self._item}_CI-{self._items}"
        self.panel._download_online_item = lambda _item: None
        self.panel._online_downloading[item] = [
            panel_module._Add(item, None, None, self.project.download_generation)
        ]
        self.panel._download_item(item)

    def frame(self) -> None:
        """A frame of the app, whether the catalog is shown or not."""
        self.plugin.poll()

    @property
    def devices(self) -> int:
        return len(self.project.devices)

    @contextmanager
    def catalog_in_use(self) -> Iterator[None]:
        """Another thread holds the catalog, e.g. to delete a product."""
        held, release = threading.Event(), threading.Event()

        def hold() -> None:
            with self.catalog.io_lock:
                held.set()
                release.wait(_WAIT)

        thread = threading.Thread(target=hold)
        thread.start()
        assert held.wait(_WAIT)
        try:
            yield
        finally:
            release.set()
            thread.join(_WAIT)


@pytest.fixture
def editor(tmp_path: Path) -> Iterator[Editor]:
    made = Editor(tmp_path)
    yield made
    made.project.close()


def test_two_downloads_that_end_at_once_are_both_added(editor: Editor) -> None:
    editor.end_download()
    editor.end_download()
    editor.frame()
    # The second one waits for the first: the app would drop its task.
    editor.frame()
    editor.end_task()
    assert editor.devices == 1
    editor.frame()
    editor.end_task()
    assert editor.devices == 2
    editor.frame()
    assert editor.task is None and editor.told == []


def test_a_download_that_ends_during_another_task_is_added_after_it(
    editor: Editor,
) -> None:
    editor.task = lambda: None
    editor.end_download()
    editor.frame()
    editor.end_task()
    editor.frame()
    editor.end_task()
    assert editor.devices == 1 and editor.told == []


def test_each_download_is_added_only_to_its_own_project(editor: Editor) -> None:
    editor.end_download()
    editor.project.new(editor.folder / "B.xknx")
    editor.end_download()
    editor.frame()
    assert editor.told == [S.CATALOG_ADD_OTHER_PROJECT] and editor.task is None
    editor.frame()
    editor.end_task()
    assert editor.devices == 1 and len(editor.told) == 1


def test_a_downloaded_product_waits_while_the_catalog_is_in_use(
    editor: Editor,
) -> None:
    editor.end_download()
    with editor.catalog_in_use():
        editor.frame()
        editor.frame()
        assert editor.told == [] and editor.task is None
    editor.frame()
    editor.end_task()
    assert editor.devices == 1 and editor.told == []


def test_the_application_is_loaded_once_the_catalog_is_free(editor: Editor) -> None:
    editor.end_download()
    editor.frame()
    worker = threading.Thread(target=editor.end_task)
    with editor.catalog_in_use():
        worker.start()
        worker.join(0.3)
        assert editor.told == []
    worker.join(_WAIT)
    assert not worker.is_alive()
    assert editor.devices == 1 and editor.told == []


def test_a_product_that_is_not_in_the_catalog_is_refused(editor: Editor) -> None:
    editor.end_download()
    for product in editor.catalog.get_products():
        editor.catalog.delete_product(
            product.product_ref_id, product.hardware2program_ref_id
        )
    editor.frame()
    assert editor.told == [S.CATALOG_ADD_NO_APP] and editor.task is None


@pytest.fixture
def downloads(editor: Editor, monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """The downloads started, which run when the test calls them. The product is not local yet."""
    started: list[Any] = []

    def thread(target: Any, **_options: Any) -> Any:
        return SimpleNamespace(start=lambda: started.append(target))

    monkeypatch.setattr(running_tasks, "threading", SimpleNamespace(Thread=thread))
    for product in editor.catalog.get_products():
        editor.catalog.delete_product(
            product.product_ref_id, product.hardware2program_ref_id
        )
    editor.panel._download_online_item = lambda _item: editor.catalog.import_knxprod(
        _fixture()
    )
    return started


def _run_all(editor: Editor) -> None:
    for _ in range(4):
        editor.frame()
        if editor.task is not None:
            editor.end_task()


def test_a_product_already_downloading_is_added_too(
    editor: Editor, downloads: list[Any]
) -> None:
    # "Download to Local Catalog", then "Add Device" while it runs, pressed twice.
    editor.panel._start_download(editor.item)
    editor.panel._add_online(editor.item)
    editor.panel._add_online(editor.item)
    (download,) = downloads
    download()
    _run_all(editor)
    assert editor.devices == 1 and editor.told == []


def test_a_product_downloading_can_be_added_to_several_lines(
    editor: Editor, downloads: list[Any]
) -> None:
    line = next(
        segment
        for segment, text in editor.project.segment_choices()
        if text.startswith("1.1 ")
    )
    # "Add to" a line, and "Add Device" on the line chosen.
    editor.panel._add_online(editor.item, line)
    editor.panel._add_online(editor.item)
    (download,) = downloads
    download()
    _run_all(editor)
    assert editor.devices == 2 and editor.told == []


class Places:
    """The TP lines 1.1 and 1.2 (their segments), a kitchen and a hall in the project."""

    def __init__(self, project: ProjectService) -> None:
        self._project = project
        area = next(a for a in project.get_areas() if a.area_number == 1)
        self.line_2 = project.create_line(area.id, 2, medium_type="MT-0")
        building = project.get_space_tree()[0].id
        self.kitchen = project.create_space(building, "Room", "Kitchen")
        self.hall = project.create_space(building, "Room", "Hall")

    def segment(self, address: str) -> int:
        choices = self._project.segment_choices()
        return next(s for s, text in choices if text.startswith(address))

    def of_devices(self) -> list[tuple[int, int | None]]:
        """The segment and the room of each device."""
        rooms = {
            device.id: room.id
            for building in self._project.get_space_tree()
            for room in building.children
            for device in room.devices
        }
        segments = self._project.device_segments()
        return [(segments[n], rooms.get(n)) for n in sorted(segments)]


@pytest.fixture
def places(editor: Editor) -> Places:
    return Places(editor.project)


def test_a_product_goes_where_it_was_chosen_for(
    editor: Editor, places: Places, downloads: list[Any]
) -> None:
    project = editor.project
    project.device_target_segment = places.segment("1.2")
    project.device_target_space = places.kitchen
    editor.panel._add_online(editor.item)
    # Another line and room are chosen for the next product while this one downloads.
    project.device_target_segment = places.segment("1.1")
    project.device_target_space = places.hall
    editor.panel._add_online(editor.item)
    downloads.pop()()
    _run_all(editor)
    assert places.of_devices() == [
        (places.segment("1.2"), places.kitchen),
        (places.segment("1.1"), places.hall),
    ]


def test_automatic_stays_automatic_while_a_product_downloads(
    editor: Editor, places: Places, downloads: list[Any]
) -> None:
    editor.panel._add_online(editor.item)
    editor.project.device_target_segment = places.segment("1.2")
    editor.project.device_target_space = places.hall
    downloads.pop()()
    _run_all(editor)
    # The first TP line, in no room.
    assert places.of_devices() == [(places.segment("1.1"), None)]


def test_a_line_and_a_room_that_are_gone_are_not_used(
    editor: Editor, places: Places, downloads: list[Any]
) -> None:
    project = editor.project
    editor.panel._add_space_id = places.kitchen
    editor.panel._add_online(editor.item, places.segment("1.2"))
    assert places.kitchen is not None and places.line_2 is not None
    project.remove_space(places.kitchen)
    project.remove_line(places.line_2)
    downloads.pop()()
    _run_all(editor)
    assert places.of_devices() == [(places.segment("1.1"), None)]


def test_a_local_product_goes_where_it_was_chosen_for(
    editor: Editor, places: Places
) -> None:
    # Its task can take long, and an MCP client can choose another line meanwhile.
    project = editor.project
    project.device_target_segment = places.segment("1.2")
    editor.panel._add_online(editor.item)
    project.device_target_segment = places.segment("1.1")
    editor.end_task()
    assert places.of_devices() == [(places.segment("1.2"), None)]


def test_a_line_and_a_room_that_go_before_the_task_runs_are_not_used(
    editor: Editor, places: Places
) -> None:
    project = editor.project
    project.device_target_segment = places.segment("1.2")
    project.device_target_space = places.kitchen
    editor.panel._add_online(editor.item)
    assert places.kitchen is not None and places.line_2 is not None
    project.remove_space(places.kitchen)
    project.remove_line(places.line_2)
    editor.end_task()
    assert places.of_devices() == [(places.segment("1.1"), None)]


@pytest.mark.parametrize("local", [True, False], ids=["local", "online"])
def test_a_click_while_the_catalog_is_in_use_keeps_the_line_and_the_room(
    editor: Editor, places: Places, local: bool, request: pytest.FixtureRequest
) -> None:
    # The lines and rooms look empty then, not only the products.
    project = editor.project
    project.device_target_segment = places.segment("1.2")
    project.device_target_space = places.kitchen
    product = editor.catalog.get_products()[0]
    started = [] if local else request.getfixturevalue("downloads")
    with editor.catalog_in_use():
        # As in a frame: the pickers are drawn before the button.
        editor.panel._render_space_picker()
        if local:
            editor.panel._request_add(product)
        else:
            editor.panel._add_online(editor.item)
    for download in started:
        download()
    _run_all(editor)
    assert places.of_devices() == [(places.segment("1.2"), places.kitchen)]


def test_the_room_chosen_is_dropped_with_the_only_room(editor: Editor) -> None:
    project = editor.project
    building = project.get_space_tree()[0].id
    room = project.create_space(building, "Room", "Kitchen")
    assert room is not None
    project.device_target_space = room
    project.remove_space(room)
    editor.panel._render_space_picker()
    # The next room gets the id of the one removed, but was never chosen.
    assert project.create_space(building, "Room", "Bathroom") == room
    assert project.device_target_space is None


def test_nothing_is_added_after_a_failed_download(
    editor: Editor, downloads: list[Any]
) -> None:
    def fail(_item: str) -> None:
        raise RuntimeError("no connection")

    editor.panel._download_online_item = fail
    editor.panel._start_download(editor.item)
    editor.panel._add_online(editor.item)
    downloads.pop()()
    _run_all(editor)
    assert editor.devices == 0 and editor.told == []
    # The next try starts a new download.
    editor.panel._start_download(editor.item)
    assert len(downloads) == 1


def test_a_product_imported_while_the_list_is_read_is_in_the_next_one(
    editor: Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A download is imported without the lock, so it can end while a frame reads the products.
    catalog: Any = editor.catalog
    catalog.refresh()
    read = catalog._service.list_products
    old: list[Any] = []

    def list_products() -> list[Any]:
        catalog.refresh()
        return old

    monkeypatch.setattr(catalog._service, "list_products", list_products)
    assert catalog.get_products() == []
    monkeypatch.setattr(catalog._service, "list_products", read)
    assert _APP_ID in {p.application_id for p in catalog.get_products()}
