"""Exiting asks about the catalog's own tasks: they are listed with the name the tab shows."""

from __future__ import annotations

import threading
from types import SimpleNamespace
from typing import Any, cast

import pytest

from editor_gui.plugins.catalog.strings import S
from editor_gui.plugins.catalog.ui.alternative import AlternativeCatalogPanel
from editor_gui.plugins.catalog.ui.panel import CatalogPanel
from editor_gui.strings import S as APP_S
from xknxeditor.app import running_tasks
from xknxeditor.catalog import ProductSummary

# pyright: reportPrivateUsage=false


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """The threads that would run the tasks; none does."""
    made: list[Any] = []

    def thread(target: Any, **_options: Any) -> Any:
        return SimpleNamespace(start=lambda: made.append(target))

    monkeypatch.setattr(running_tasks, "threading", SimpleNamespace(Thread=thread))
    return made


def _end(started: list[Any]) -> None:
    for work in started:
        work()
    assert running_tasks.tasks() == []


def test_an_online_download_and_a_delete_are_named(started: list[Any]) -> None:
    deleted: list[str] = []
    panel = CatalogPanel(
        get_products=list,
        on_select=lambda _product: None,
        download_online_item=lambda _item: None,
        delete_product=lambda product: deleted.append(product.product_ref_id),
    )
    item = SimpleNamespace(id="7", name_in=lambda _locale: "Dimmer")
    panel._online_items = cast(Any, {1: None, 2: [item]})
    panel._start_download("7")
    panel._start_download("8")  # not listed any more
    panel._start_delete(ProductSummary("P", "H", "Button", None, None, "M-1", None))
    names = [task.label for task in running_tasks.tasks()]
    assert names == [
        S.ONLINE_DOWNLOADING.format(name="Dimmer"),
        S.ONLINE_DOWNLOADING.format(name="8"),
        S.DELETING.format(name="Button"),
    ]
    assert all(task.asks for task in running_tasks.tasks())
    _end(started)
    assert deleted == ["P"]


@pytest.mark.parametrize(("action", "asks"), [("download", True), ("login", False)])
def test_an_alternative_download_is_stopped_by_its_own_cancel(
    started: list[Any], action: str, asks: bool
) -> None:
    client = SimpleNamespace(settings=SimpleNamespace(base_url="", user=""))
    panel = AlternativeCatalogPanel(cast(Any, client), lambda _data: 0)
    panel._submit(action, lambda: b"")
    (task,) = running_tasks.tasks()
    assert (task.label, task.asks) == (APP_S.URL_DOWNLOADING, asks)
    assert task.cancel is not None
    task.cancel()
    assert isinstance(panel._stop, threading.Event) and panel._stop.is_set()
    _end(started)
