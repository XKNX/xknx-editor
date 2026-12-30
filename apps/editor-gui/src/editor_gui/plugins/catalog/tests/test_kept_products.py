"""Downloads from the online and the alternative catalog tell in the catalog window which products
the catalog keeps from a project although the download has other product data for them."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.catalog.plugin import CatalogPlugin
from editor_gui.plugins.catalog.ui import panel as panel_module
from xknxeditor.app.kept_products import kept_and_shared, kept_products_text
from xknxeditor.app.messages import S
from xknxeditor.app.plugins.catalog.online_catalog import OnlineCatalogHTTPError
from xknxeditor.app.runtime import RuntimeHooks, build_runtime
from xknxeditor.app.tests._product_files import MASTER, knxprod, product_xml
from xknxeditor.catalog import DifferingProgram
from xknxeditor.prod import MasterData
from xknxeditor.prod.openknx import monolithic_to_knxprod

# pyright: reportPrivateUsage=false

_PROGRAM, _PROGRAM_2 = (f"M-00FA_H-demo{n}-1_HP-A00{n}-01-0000" for n in (1, 2))


def _name(number: int) -> str:
    return f"demo{number} Demo {number}, text 0"


class _Online:
    """Hands out product 1 or 2 by the item's hardware program, and refuses to bundle them."""

    def cached_index(self) -> None:
        return None

    def cached_manufacturers(self) -> None:
        return None

    def download_product(self, ids: list[str], languages: list[str]) -> bytes:
        if len(ids) > 1:
            raise OnlineCatalogHTTPError("DownloadProduct: 400 Bad Request", 400)
        return knxprod(1 if ids[0].startswith(_PROGRAM) else 2)


@pytest.fixture
def plugin(tmp_path: Path) -> CatalogPlugin:
    """The catalog plugin with the products 1 and 2 of a project, whose application programs
    differ from those of the product files."""
    runtime = build_runtime(
        tmp_path / "c.xknxcatalog", RuntimeHooks(), master=MasterData(None)
    )
    catalog: Any = runtime.api.catalog
    catalog._online_client = _Online()
    for number in (1, 2):
        changed = product_xml(number).replace(b'PeiType="0"', b'PeiType="1"')
        catalog.import_project_archive(monolithic_to_knxprod(changed, MASTER))
    return CatalogPlugin(runtime.api)


def test_an_online_download_tells_the_product_kept(plugin: CatalogPlugin) -> None:
    plugin._panel._download_item(f"{_PROGRAM}_CI-demo1-0")
    assert plugin._panel._kept_products == [f"{S.KNXPROD_IMPORT_DIFFERS}\n{_name(1)}"]
    assert plugin._panel._open_download_error


def test_an_alternative_download_tells_the_product_kept(plugin: CatalogPlugin) -> None:
    assert plugin._import_alternative(knxprod(2)) == 0
    assert plugin._panel._kept_products == [f"{S.KNXPROD_IMPORT_DIFFERS}\n{_name(2)}"]


def test_fetching_missing_applications_tells_the_products_kept(
    plugin: CatalogPlugin, monkeypatch: pytest.MonkeyPatch
) -> None:
    api = plugin._api
    items = [
        SimpleNamespace(id=f"{program}_CI-0", downloadable=True)
        for program in (_PROGRAM, _PROGRAM_2)
    ]
    monkeypatch.setattr(api.catalog, "online_catalog_items", lambda _mid: items)
    monkeypatch.setattr(
        api.project, "missing_program_refs", lambda: [_PROGRAM, _PROGRAM_2]
    )
    plugin._fetch_missing_apps()
    assert plugin._panel._kept_products == [
        f"{S.KNXPROD_IMPORT_DIFFERS}\n{_name(1)}\n{_name(2)}"
    ]


def test_a_download_without_a_difference_tells_nothing(plugin: CatalogPlugin) -> None:
    catalog = plugin._api.catalog
    for product in catalog.get_products():
        catalog.delete_product(product.product_ref_id)
    plugin._panel._download_item(f"{_PROGRAM}_CI-demo1-0")
    assert plugin._import_alternative(knxprod(2)) == 1
    assert plugin._panel._kept_products == []
    assert not plugin._panel._open_download_error


def test_a_program_without_a_listed_product_is_told_by_its_id() -> None:
    program = DifferingProgram(_PROGRAM, kept=True)
    text = kept_products_text([], {program})
    assert text == f"{S.KNXPROD_IMPORT_DIFFERS}\n{_PROGRAM}"
    assert kept_products_text([], []) is None


def test_how_to_use_the_data_of_the_file_is_told_only_for_its_products() -> None:
    kept = DifferingProgram(_PROGRAM, kept=True)
    shared = DifferingProgram(_PROGRAM_2, kept=False)
    advice = "delete the products"
    assert advice in S.KNXPROD_IMPORT_DIFFERS
    alone = kept_products_text([], [shared])
    assert alone is not None and advice not in alone
    assert alone == f"{S.KNXPROD_IMPORT_APPLICATION_DIFFERS}\n{_PROGRAM_2}"
    assert kept_products_text([], [shared, kept]) == (
        f"{S.KNXPROD_IMPORT_DIFFERS}\n{_PROGRAM}\n\n{alone}"
    )


@pytest.mark.parametrize("first", [True, False])
def test_a_program_two_files_differ_from_is_told_once(first: bool) -> None:
    # Either version can be in use once one of the files does not leave the project's.
    programs = [DifferingProgram(_PROGRAM, kept=kept) for kept in (first, not first)]
    assert kept_and_shared(programs) == ([], [_PROGRAM])
    assert kept_and_shared([DifferingProgram(_PROGRAM, kept=True)] * 2) == (
        [_PROGRAM],
        [],
    )


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


@pytest.mark.usefixtures("context")
def test_the_window_shows_it_until_ok(
    plugin: CatalogPlugin, monkeypatch: pytest.MonkeyPatch
) -> None:
    panel = plugin._panel
    shown: list[str] = []
    answers: list[int | None] = [None]
    monkeypatch.setattr(panel_module.imgui, "text_wrapped", shown.append)
    monkeypatch.setattr(panel_module, "begin_dialog", lambda _title, **_: True)
    monkeypatch.setattr(panel_module, "dialog_buttons", lambda *_: answers[-1])
    monkeypatch.setattr(panel_module, "end_dialog", lambda: None)
    monkeypatch.setattr(panel_module.imgui, "close_current_popup", lambda: None)

    def frame() -> list[str]:
        shown.clear()
        imgui.new_frame()
        panel._render_download_error_modal()
        imgui.end_frame()
        return list(shown)

    # Of two downloads that end together, both are told, each once.
    for text in ("first", "second", "first"):
        panel.tell_kept_products(text)
    assert frame() == ["first\n\nsecond"]
    answers.append(0)
    assert frame() == ["first\n\nsecond"]
    assert frame() == []
