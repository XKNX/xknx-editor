"""Online products added once they are downloaded: none is lost when several downloads end at once,
or while something else holds the catalog or runs behind the progress dialog."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from editor_gui.plugins.base import Logger
from editor_gui.plugins.base.api import API_VERSION, PluginAPI
from editor_gui.plugins.catalog.plugin import CatalogPlugin
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.catalog.strings import S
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
        self.panel: Any = CatalogPlugin(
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
        )._panel  # pyright: ignore[reportPrivateUsage]
        product = next(
            p for p in self.catalog.get_products() if p.application_id == _APP_ID
        )
        self._item = product.hardware2program_ref_id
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
        self.panel._download_item(item, (item, None, self.project.download_generation))

    def frame(self) -> None:
        self.panel._add_downloaded()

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
