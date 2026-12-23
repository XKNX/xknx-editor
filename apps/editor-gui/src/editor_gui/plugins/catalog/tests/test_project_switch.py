"""Another project opened while an online product is downloaded to be added: the product was meant
for a line of the project open at the click, so it is only taken into the local catalog."""

from __future__ import annotations

import shutil
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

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


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The empty projects A and B: their lines have the same ids."""
    folder = tmp_path_factory.mktemp("projects")
    project = ProjectService(CatalogService(folder / "empty.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    for letter in "AB":
        project.new(folder / f"{letter}.xknx")
    project.close()
    return folder


class Editor:
    """The catalog plugin with project A open and an empty local catalog. A download ends with
    :meth:`end_download`."""

    def __init__(
        self, files: Path, folder: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        for letter in "AB":
            shutil.copy(files / f"{letter}.xknx", folder / f"{letter}.xknx")
        self.folder = folder
        log = LogService()
        self.catalog = CatalogService(folder / "c.xknxcatalog")
        self.project = ProjectService(self.catalog)
        self.project.set_logger(Logger(log, "project"))
        self.told: list[str] = []
        api = PluginAPI(
            API_VERSION,
            self.project,
            self.catalog,
            ConnectionService(),
            log,
            warn=self.told.append,
        )
        self.panel: Any = CatalogPlugin(api)._panel  # pyright: ignore[reportPrivateUsage]
        monkeypatch.setattr(
            self.catalog,
            "download_online_products",
            lambda _items: self.catalog.import_knxprod(_fixture()),
        )
        self._downloads: list[Callable[[], None]] = []
        downloads = self._downloads

        class Worker:
            """A thread that waits for :meth:`Editor.end_download`."""

            def __init__(
                self, target: Any, args: tuple[Any, ...] = (), daemon: bool = False
            ) -> None:
                self._work = lambda: target(*args)

            def start(self) -> None:
                downloads.append(self._work)

        # Only the panel's threads: the project has some of its own.
        monkeypatch.setattr(panel_module, "threading", SimpleNamespace(Thread=Worker))
        self.open("A")

    def open(self, letter: str) -> None:
        self.project.open(self.folder / f"{letter}.xknx")

    def line(self) -> int:
        """The TP line 1.1."""
        return next(
            segment
            for segment, text in self.project.segment_choices()
            if text.startswith("1.1 ")
        )

    def end_download(self) -> None:
        self._downloads.pop()()
        self.panel._add_downloaded()

    def products(self) -> list[str | None]:
        return [product.application_id for product in self.catalog.get_products()]


# The online item's id starts with the hardware program the product is imported as.
@pytest.fixture(scope="module")
def item_id(tmp_path_factory: pytest.TempPathFactory) -> str:
    catalog = CatalogService(tmp_path_factory.mktemp("catalog") / "c.xknxcatalog")
    catalog.import_knxprod(_fixture())
    product = next(p for p in catalog.get_products() if p.application_id == _APP_ID)
    return f"{product.hardware2program_ref_id}_CI-1"


@pytest.fixture
def editor(
    files: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Editor]:
    made = Editor(files, tmp_path, monkeypatch)
    yield made
    made.project.close()


def _other_project(editor: Editor) -> None:
    editor.open("B")


def _reopened(editor: Editor) -> None:
    editor.open("A")


def _closed(editor: Editor) -> None:
    editor.project.close()


def _same_project(_editor: Editor) -> None:
    pass


def _saved_as(editor: Editor) -> None:
    editor.project.save_as(editor.folder / "copy.xknx")


_ON_LINE = pytest.mark.parametrize(
    "on_line", [True, False], ids=["add to a line", "double click"]
)


@_ON_LINE
@pytest.mark.parametrize(
    "switch",
    [_other_project, _reopened, _closed],
    ids=["other project", "opened again", "closed"],
)
def test_a_product_downloaded_for_another_project_is_not_added(
    editor: Editor, item_id: str, switch: Callable[[Editor], None], on_line: bool
) -> None:
    line = editor.line()
    editor.panel._add_online(item_id, line if on_line else None)
    switch(editor)
    if editor.project.is_open:
        assert editor.line() == line
    editor.end_download()
    assert editor.project.devices == []
    assert _APP_ID in editor.products()
    assert editor.told == [S.CATALOG_ADD_PROJECT_CLOSED]
    # The next add, in the project open now, is not held back.
    if editor.project.is_open:
        editor.panel._add_online(item_id, line)
        assert len(editor.project.devices) == 1


@_ON_LINE
@pytest.mark.parametrize("between", [_same_project, _saved_as], ids=["now", "save as"])
def test_a_product_downloaded_for_the_open_project_is_added(
    editor: Editor, item_id: str, between: Callable[[Editor], None], on_line: bool
) -> None:
    editor.panel._add_online(item_id, editor.line() if on_line else None)
    between(editor)
    assert editor.project.devices == []
    editor.end_download()
    assert len(editor.project.devices) == 1
    assert editor.told == []
