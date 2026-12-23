"""The local catalog tree sorts its products once per product list and draws only the rows that
show, besides the selected one: the Delete key acts on it wherever it is."""

from __future__ import annotations

from collections.abc import Callable, Iterator

import pytest
from imgui_bundle import hello_imgui, imgui

from editor_gui.plugins.catalog.ui import panel as panel_module
from editor_gui.plugins.catalog.ui.panel import CatalogPanel
from xknxeditor.catalog import ProductSummary

# Drives the panel's own state in place of typing and clicking.
# pyright: reportPrivateUsage=false

_COUNT = 400


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.set_ini_filename("")
    io.display_size = imgui.ImVec2(1000, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


def _product(i: int, name: str = "", version: int = 0x10) -> ProductSummary:
    return ProductSummary(
        product_ref_id=f"P-{i}",
        hardware2program_ref_id=f"H-{i}-{version}",
        name=name or f"Actuator {i:03}",
        order_number=f"A{i:03}",
        application_id=None,
        manufacturer_id=f"M-{i % 2}",
        manufacturer_name=("Beta", "alpha")[i % 2],
        application_version=version,
    )


class _Catalog:
    """A panel on ``products`` with every manufacturer open, and what its last frame drew."""

    def __init__(
        self, products: list[ProductSummary], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self.products = products
        self.panel = CatalogPanel(
            get_products=lambda: self.products,
            on_select=lambda *_args: None,
            export_product=lambda *_args: None,
        )
        self.drawn: list[str] = []
        self.scroll_max = imgui.ImVec2(0, 0)
        self.scroll_y: float | None = None
        tree_node, detail = panel_module.tree_node, self.panel._render_product_detail

        def record(label: str, flags: int = 0) -> bool:
            self.drawn.append(label.split("##")[0])
            if not flags & imgui.TreeNodeFlags_.leaf:
                imgui.set_next_item_open(True)
            return tree_node(label, flags)

        def record_end() -> None:
            # Called at the end of the scrolling tree.
            detail()
            self.scroll_max = imgui.ImVec2(
                imgui.get_scroll_max_x(), imgui.get_scroll_max_y()
            )
            if self.scroll_y is not None:
                imgui.set_scroll_y(self.scroll_y)

        monkeypatch.setattr(panel_module, "tree_node", record)
        monkeypatch.setattr(self.panel, "_render_product_detail", record_end)

    def frame(self, times: int = 3) -> list[str]:
        for _ in range(times):
            self.drawn.clear()
            imgui.new_frame()
            imgui.set_next_window_pos(imgui.ImVec2(0, 0))
            imgui.set_next_window_size(imgui.ImVec2(400, 300))
            imgui.begin("Catalog")
            self.panel._render_local_catalog()
            imgui.end()
            imgui.end_frame()
        return list(self.drawn)


@pytest.mark.usefixtures("context")
def test_the_products_are_sorted_by_manufacturer_and_name_newest_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    old, new = _product(1, "Dimmer", 0x10), _product(1, "Dimmer", 0x21)
    # One version may be listed in several catalog sections.
    catalog = _Catalog(
        [old, _product(2, "relay"), _product(3, "Button"), new, old], monkeypatch
    )
    assert catalog.frame() == [
        "alpha",
        "Button  (A003)  V1.0",
        "Dimmer  (A001)  V2.1",
        "Dimmer  (A001)  V1.0",
        "Beta",
        "relay  (A002)  V1.0",
    ]
    catalog.panel._search = "DIMMER"
    assert catalog.frame() == [
        "alpha - Dimmer  (A001)  V2.1",
        "alpha - Dimmer  (A001)  V1.0",
    ]
    # The manufacturer, the order number and the version are searched too.
    for search in ("beta", "a002"):
        catalog.panel._search = search
        assert catalog.frame() == ["Beta - relay  (A002)  V1.0"]
    catalog.panel._search = "v2.1"
    assert catalog.frame() == ["alpha - Dimmer  (A001)  V2.1"]


@pytest.mark.usefixtures("context")
def test_the_products_are_sorted_once_until_the_catalog_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sorted_lists: list[int] = []
    by_manufacturer = panel_module._by_manufacturer

    def counted(
        products: list[ProductSummary],
    ) -> list[panel_module._LocalManufacturer]:
        sorted_lists.append(len(products))
        return by_manufacturer(products)

    monkeypatch.setattr(panel_module, "_by_manufacturer", counted)
    catalog = _Catalog([_product(1), _product(3)], monkeypatch)
    catalog.frame()
    catalog.panel._search = "actuator"
    assert len(catalog.frame()) == 2
    assert sorted_lists == [2]
    # A product was deleted, another one imported: the search shows it at once.
    catalog.products = [_product(3), _product(5), _product(7)]
    assert [row.split("  ")[0] for row in catalog.frame(1)] == [
        "alpha - Actuator 003",
        "alpha - Actuator 005",
        "alpha - Actuator 007",
    ]
    assert sorted_lists == [2, 3]


@pytest.mark.usefixtures("context")
@pytest.mark.parametrize("search", ["", "actuator"])
def test_only_the_rows_that_show_and_the_selected_one_are_drawn(
    search: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    products = [_product(i) for i in range(_COUNT)]
    catalog = _Catalog(products, monkeypatch)
    catalog.panel._search = search
    assert len(catalog.frame()) < 60
    height = catalog.scroll_max.y
    assert height > _COUNT * 15
    assert not catalog.panel._selected_shown

    # Far below the visible part: still there for the Delete key, and nothing moves.
    catalog.panel._selected_product = products[301]
    assert any("Actuator 301" in row for row in catalog.frame())
    assert catalog.panel._selected_shown
    assert len(catalog.drawn) < 60
    catalog.panel._selected_product = _product(_COUNT + 1)
    catalog.frame()
    assert not catalog.panel._selected_shown

    # The last rows are at the end of the scroll range.
    catalog.panel._selected_product = None
    catalog.frame()
    assert catalog.scroll_max.y == pytest.approx(height)
    catalog.scroll_y = height
    assert "Actuator 398" in catalog.frame()[-1]
    assert len(catalog.drawn) < 60


@pytest.mark.usefixtures("context")
def test_an_open_context_menu_stays_when_its_row_scrolls_away(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    catalog = _Catalog([_product(i) for i in range(_COUNT)], monkeypatch)
    catalog.panel._search = "actuator"
    menus: list[bool] = []
    show_menu = catalog.panel._render_add_to_menu

    def record(before: Callable[[], object]) -> int | None:
        menus.append(True)
        return show_menu(before)

    monkeypatch.setattr(catalog.panel, "_render_add_to_menu", record)
    catalog.frame()
    io = imgui.get_io()
    io.add_mouse_pos_event(120, 150)
    catalog.frame()
    io.add_mouse_button_event(1, True)
    catalog.frame(1)
    io.add_mouse_button_event(1, False)
    catalog.frame()
    assert menus

    catalog.scroll_y = catalog.scroll_max.y
    catalog.frame()
    menus.clear()
    catalog.frame(1)
    assert menus
    # Closed with a click beside it, its row is left out again.
    io.add_mouse_pos_event(900, 700)
    catalog.frame(1)
    io.add_mouse_button_event(0, True)
    catalog.frame(1)
    io.add_mouse_button_event(0, False)
    catalog.frame()
    assert catalog.panel._menu_product is None


@pytest.mark.usefixtures("context")
def test_a_line_break_in_a_name_does_not_make_its_row_higher(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    product = _product(1, "Push button\n4-gang")
    product.manufacturer_name = "Alpha\nBeta"
    product.order_number = "A\n001"
    catalog = _Catalog([product], monkeypatch)
    assert catalog.frame() == ["Alpha Beta", "Push button 4-gang  (A 001)  V1.0"]
    # Found as it is shown.
    for search in ("alpha beta", "button 4-gang"):
        catalog.panel._search = search
        assert catalog.frame() == ["Alpha Beta - Push button 4-gang  (A 001)  V1.0"]


@pytest.mark.usefixtures("context")
def test_a_long_name_keeps_the_sideways_scroll_range_wherever_the_tree_is(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    products = [_product(i) for i in range(_COUNT)]
    products[200].name = "A very long name " * 10
    catalog = _Catalog(products, monkeypatch)
    catalog.panel._search = "a"
    catalog.frame()
    widest = catalog.scroll_max.x
    assert widest > 100
    for scroll_y in (0.0, catalog.scroll_max.y / 2, catalog.scroll_max.y):
        catalog.scroll_y = scroll_y
        catalog.frame()
        assert catalog.scroll_max.x == widest


@pytest.mark.usefixtures("context")
def test_the_tree_does_not_jump_where_a_row_is_not_whole_pixels_high(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # At 110 % scaling a row is a fraction of a pixel higher.
    monkeypatch.setattr(hello_imgui, "dpi_window_size_factor", lambda: 1.1)
    catalog = _Catalog([_product(i) for i in range(_COUNT)], monkeypatch)
    catalog.panel._search = "actuator"
    catalog.frame()
    at_the_top = catalog.scroll_max.y
    # Now the first row is far above the top of the screen, where imgui rounds the other way.
    catalog.scroll_y = at_the_top / 2
    catalog.frame()
    assert catalog.scroll_max.y == at_the_top


@pytest.mark.usefixtures("context")
def test_the_local_versions_follow_the_product_list(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    catalog = _Catalog(
        [_product(1, version=0x10), _product(1, version=0x21)], monkeypatch
    )
    versions = catalog.panel._local_versions_by_order()
    assert versions == {("M-1", "a001"): {0x10, 0x21}}
    assert catalog.panel._local_versions_by_order() is versions
    catalog.products = [_product(2)]
    assert catalog.panel._local_versions_by_order() == {("M-0", "a002"): {0x10}}
