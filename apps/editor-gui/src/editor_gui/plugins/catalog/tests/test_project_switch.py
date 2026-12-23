"""Another project opened while a device is being added from the catalog: its application program
is still loading, or the project password is asked for. The device belongs to the project it was
chosen in and is not added to the other one."""

from __future__ import annotations

import threading
from collections.abc import Callable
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
from xknxeditor.catalog import ProductSummary

from .test_add_to_space import _plugin, _SyncThread

# pyright: reportPrivateUsage=false


class Adding:
    """A device being added; ``switch`` opens another project. The background tasks and what is
    asked on the user interface's thread wait until the test runs them."""

    def __init__(self, *, secure: bool) -> None:
        self.added: list[dict[str, Any]] = []
        self.refused: list[str] = []
        self.notices: list[str] = []
        self.certificates: list[int] = []
        self.asked: list[tuple[Callable[[], None], Callable[[], None]]] = []
        self.tasks: list[Callable[[], None]] = []
        self.on_main: list[Callable[[], None]] = []
        self.project = SimpleNamespace(
            is_open=True,
            download_generation=1,
            project_password=None,
            add_device=self._add_device,
            device_target_segment=None,
            secure_commissioning_of=lambda _id: secure,
        )
        app = SimpleNamespace(
            name="App", facts=SimpleNamespace(is_secure_enabled=secure)
        )
        self.plugin = _plugin(
            self.project,
            self.notices,
            self.refused,
            catalog=SimpleNamespace(
                get_application=lambda _id: app,
                product_name=lambda p: p.name,
                io_lock=threading.RLock(),
            ),
            run_background=lambda _text, work: self.tasks.append(work),
            main_thread=SimpleNamespace(submit=self.on_main.append),
            request_project_password=lambda _why, then, cancel: self.asked.append(
                (then, cancel)
            ),
            ask_device_certificate=self.certificates.append,
        )
        product = ProductSummary("P", "H", "Dimmer", None, "M-1_A-1", "M-1", None)
        self.plugin._on_select(product, 3, 5)

    def _add_device(self, **kwargs: Any) -> int:
        self.added.append(kwargs)
        return 9

    def switch(self) -> None:
        self.project.download_generation += 1

    def run(self) -> None:
        """Run what waits, as the next frames do."""
        while self.tasks or self.on_main:
            (self.tasks or self.on_main).pop(0)()


def _refused(adding: Adding) -> bool:
    return (
        adding.added == []
        and adding.notices == []
        and adding.refused == [S.CATALOG_ADD_OTHER_PROJECT]
    )


def test_a_device_still_loading_is_not_added_to_another_project() -> None:
    adding = Adding(secure=False)
    adding.switch()
    adding.run()
    assert _refused(adding)


def test_no_password_is_asked_of_another_project() -> None:
    adding = Adding(secure=True)
    adding.tasks.pop(0)()
    adding.switch()
    adding.run()
    assert adding.asked == []
    assert _refused(adding)


@pytest.mark.parametrize("answer", [0, 1], ids=["password", "declined"])
def test_the_answer_to_the_password_dialog_adds_nothing_to_another_project(
    answer: int,
) -> None:
    adding = Adding(secure=True)
    adding.run()
    ((*answers,),) = adding.asked
    adding.switch()
    answers[answer]()
    adding.run()
    assert _refused(adding)


@pytest.mark.parametrize(("answer", "secure"), [(0, True), (1, False)])
def test_the_device_is_added_in_the_same_project(answer: int, secure: bool) -> None:
    adding = Adding(secure=True)
    adding.run()
    ((*answers,),) = adding.asked
    answers[answer]()
    adding.run()
    (added,) = adding.added
    assert added["secure_commissioning"] is secure
    assert (added["space_id"], added["segment_id"]) == (3, 5)
    assert adding.refused == [] and adding.certificates == [9]


def test_no_certificate_is_asked_for_in_another_project() -> None:
    adding = Adding(secure=True)
    adding.run()
    adding.asked[0][0]()
    adding.tasks.pop(0)()
    assert len(adding.added) == 1
    adding.switch()
    adding.run()
    assert adding.certificates == []


@pytest.mark.parametrize("to_line", [False, True], ids=["add", "add to line"])
@pytest.mark.parametrize("between", ["nothing", "save as", "other project"])
def test_an_online_product_is_added_to_the_project_it_was_downloaded_for(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, between: str, to_line: bool
) -> None:
    log = LogService()
    catalog = CatalogService(tmp_path / "c.xknxcatalog")
    project = ProjectService(catalog)
    project.set_logger(Logger(log, "project"))
    for letter in "BA":
        project.new(tmp_path / f"{letter}.xknx")
    refused: list[str] = []
    panel = CatalogPlugin(
        PluginAPI(
            API_VERSION,
            project,
            catalog,
            ConnectionService(),
            log,
            warn=refused.append,
        )
    )._panel
    local: list[ProductSummary] = []
    product = ProductSummary(
        "M-0001_H-1_P-1", "M-0001_H-1_HP-1", "Supply", None, None, "M-0001", None
    )
    monkeypatch.setattr(panel_module.threading, "Thread", _SyncThread)
    panel._download_online_item = lambda _item: local.append(product)
    panel._find_local_product = lambda _item: local[0] if local else None

    segment = project.segment_choices()[0][0] if to_line else None
    panel._add_online("item", segment)
    if between == "save as":
        project.save_as(tmp_path / "copy.xknx")
    elif between == "other project":
        project.open(tmp_path / "B.xknx")
    panel._add_downloaded()

    added = len(project.devices) + len(project.unloaded_devices)
    project.close()
    if between == "other project":
        assert (added, refused) == (0, [S.CATALOG_ADD_OTHER_PROJECT])
    else:
        assert (added, refused) == (1, [])
