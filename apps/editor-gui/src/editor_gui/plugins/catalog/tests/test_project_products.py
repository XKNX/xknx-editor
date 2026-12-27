"""Products that came with a project without ``Catalog.xml``, in the window's Local tab: added to
another project, deleted without what the open project uses, and told apart when exported."""

from __future__ import annotations

from pathlib import Path

import pytest

from editor_gui.plugins.catalog.strings import S
from xknxeditor.app.plugins.catalog.messages import S as M
from xknxeditor.app.plugins.catalog.tests._catalog_window import (
    BLACK,
    NEW,
    OLD,
    WHITE,
)
from xknxeditor.app.plugins.catalog.tests.project_products_support import (
    project_archive,
)

from ._catalog_window import BLACK_ROW, WHITE_ROW, CatalogWindow
from .catalog_window_support import empty as empty
from .local_rows_support import context as context

GIRA = "GIRA Giersiepen"
PROJECT_ROW = "Button interface, 2-gang Komfort  (5192 00)  V2.1"


@pytest.fixture
def window(empty: CatalogWindow) -> CatalogWindow:
    empty.catalog.import_project_archive(project_archive((WHITE, OLD), (BLACK, OLD)))
    empty.click(GIRA)
    return empty


def _delete(window: CatalogWindow, row: str) -> None:
    window.menu(row, S.CONTEXT_DELETE)
    window.click(S.CONTEXT_DELETE)
    window.work()


def test_a_product_of_one_project_is_added_to_another(window: CatalogWindow) -> None:
    window.project.new(window.folder / "Another.xknx")
    assert window.listed() == [GIRA, BLACK_ROW, PROJECT_ROW]
    window.double_click(PROJECT_ROW)
    window.double_click(BLACK_ROW)
    assert [device[:2] for device in window.devices()] == [(WHITE, OLD), (BLACK, OLD)]
    assert window.told == []
    # Both can be edited: their application program is there.
    devices = window.project.devices
    assert len(devices) == 2 and all(d.app is not None for d in devices)


def test_a_power_supply_of_a_project_is_added_to_another(empty: CatalogWindow) -> None:
    empty.catalog.import_project_archive(project_archive((BLACK, OLD), needs_none=True))
    empty.click(GIRA)
    # It has no application program, so no version either.
    row = BLACK_ROW.removesuffix("  V2.1")
    assert empty.listed() == [GIRA, row]
    empty.double_click(row)
    assert [device[:2] for device in empty.devices()] == [(BLACK, OLD)]
    assert empty.told == []


def test_the_product_file_replaces_the_row(window: CatalogWindow) -> None:
    window.provide((WHITE, OLD), (BLACK, OLD))
    assert window.listed() == [GIRA, BLACK_ROW, WHITE_ROW]


def test_deleting_keeps_what_the_project_uses(window: CatalogWindow) -> None:
    window.double_click(PROJECT_ROW)
    _delete(window, PROJECT_ROW)
    assert window.listed() == [GIRA, BLACK_ROW]
    # The last product of the program. The device stays as it is: nothing to warn about.
    window.menu(BLACK_ROW, S.CONTEXT_DELETE)
    assert window.shows(S.DELETE_CONFIRM)
    assert not window.shows(S.DELETE_AFFECTED(1).format(count=1))
    window.click(S.CONTEXT_DELETE)
    window.work()
    assert window.versions() == set()
    assert window.shows(S.LOCAL_EMPTY)
    assert len(window.project.devices) == 1
    assert window.project.unloaded_devices == []
    assert window.catalog.has_product_file(OLD)


def test_deleting_what_no_device_uses_removes_the_file(window: CatalogWindow) -> None:
    source = window.catalog.get_program_source(OLD)
    assert source is not None
    _delete(window, PROJECT_ROW)
    assert Path(source[0]).exists()
    _delete(window, BLACK_ROW)
    assert not Path(source[0]).exists()
    assert window.catalog.get_program_source(OLD) is None


def test_exporting_says_why_it_cannot_be_done(window: CatalogWindow) -> None:
    window.menu(PROJECT_ROW, S.CONTEXT_EXPORT_KNXPROD)
    dest = window.folder / "out.knxprod"
    window.save_as(dest)
    name = PROJECT_ROW.partition("  (")[0]
    assert window.told == [M.EXPORT_KNXPROD_NO_CATALOG.format(name=name)]
    assert not dest.exists()


def test_the_import_reports_the_products_as_new(empty: CatalogWindow) -> None:
    archive = project_archive((WHITE, NEW))
    added = empty.catalog.import_project_archive(archive)
    assert [(p.product_ref_id, p.hardware2program_ref_id) for p in added] == [
        (WHITE, NEW)
    ]
    assert empty.catalog.import_project_archive(archive) == []
