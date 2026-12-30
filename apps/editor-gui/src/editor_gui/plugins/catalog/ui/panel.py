from __future__ import annotations

import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import chain
from typing import TYPE_CHECKING, NamedTuple

from imgui_bundle import imgui
from imgui_bundle.imgui import internal

from editor_gui import file_dialogs
from editor_gui.plugins.catalog.strings import S
from editor_gui.plugins.project.ui.move_menu import render_move_menu
from editor_gui.plugins.project.ui.paste_special import (
    MenuGroups,
    ShortcutRow,
    handle_row_keys,
    no_paste,
)
from editor_gui.shortcuts import delete_key
from editor_gui.strings import S as APP_S
from editor_gui.strings import get_locale
from editor_gui.theme import status_color
from editor_gui.widgets.checkbox import checkbox
from editor_gui.widgets.combo import combo
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    dialog_buttons,
    end_dialog,
)
from editor_gui.widgets.dpi import label_column_width, px
from editor_gui.widgets.filter_box import filter_box
from editor_gui.widgets.flow import (
    button_width,
    checkbox_width,
    fits_beside,
    same_line_if_fits,
    text_width,
)
from editor_gui.widgets.limited_text import limited_input
from editor_gui.widgets.project_session import GetSession, one_session
from editor_gui.widgets.spinner import loading
from editor_gui.widgets.strings import S as WIDGET_S
from editor_gui.widgets.tab_request import Tab, TabRequest
from editor_gui.widgets.tabs import begin_tab_bar
from editor_gui.widgets.tree import (
    begin_tree_area,
    keyboard_moved_here,
    label_offset,
    leaf_rows,
    note_row,
    row_height,
    tree_node,
)
from xknxeditor.app import running_tasks
from xknxeditor.app.device_info import application_version_text
from xknxeditor.app.hardware_text import bus_current_text, rail_text
from xknxeditor.app.languages import product_text_languages
from xknxeditor.app.local_time import MISSING, date_text, parse_stamp, stamp_text
from xknxeditor.app.plugins.catalog.messages import S as M
from xknxeditor.app.plugins.catalog.online_catalog import (
    BLOCKED_NO_MARKET,
    OnlineCatalogError,
    OnlineCatalogHTTPError,
)
from xknxeditor.app.plugins.catalog.search_words import (
    having_words,
    product_search_text,
)
from xknxeditor.app.plugins.project.device_names import (
    NumberedNameTooLongError,
    numbered_names,
)
from xknxeditor.proj.core.text_limits import MAX_NAME

if TYPE_CHECKING:
    from xknxeditor.app.plugins.catalog.filters import (
        HiddenProducts,
        OnlineFilters,
        OnlineHits,
    )
    from xknxeditor.app.plugins.catalog.online_catalog import (
        OnlineCatalogItem,
        OnlineCatalogSection,
        OnlineIndexStatus,
        OnlineManufacturer,
    )
    from xknxeditor.catalog import ProductSummary


@dataclass
class _SectionNode:
    """A catalog section in the online tree: its sections below and the products it files."""

    section: OnlineCatalogSection | None
    children: dict[str, _SectionNode] = field(default_factory=dict[str, "_SectionNode"])
    items: list[OnlineCatalogItem] = field(default_factory=list["OnlineCatalogItem"])


def section_tree(items: list[OnlineCatalogItem], locale: str) -> _SectionNode:
    """``items`` filed into their catalog sections; sections and products sorted by their names
    (the sections' in ``locale``), products without a section at the top level."""
    root = _SectionNode(None)
    for item in items:
        node = root
        for section in item.sections:
            node = node.children.setdefault(section.id, _SectionNode(section))
        node.items.append(item)

    def order(node: _SectionNode) -> None:
        node.children = dict(
            sorted(
                node.children.items(),
                key=lambda kv: _section_name(kv[1], locale).lower(),
            )
        )
        node.items.sort(key=lambda i: i.name.lower())
        for child in node.children.values():
            order(child)

    order(root)
    return root


def _online_hint(item: OnlineCatalogItem) -> str:
    """What is shown after a product the online catalog does not hand out: why not."""
    if item.downloadable:
        return ""
    if item.download_block_reason == BLOCKED_NO_MARKET:
        return f"  {S.ONLINE_NOT_OFFERED}"
    return f"  {S.ONLINE_NOT_DOWNLOADABLE}"


_LocalVersions = dict[tuple[str, str], set[int | None]]


def _online_label(
    item: OnlineCatalogItem,
    local: _LocalVersions,
    *,
    with_manufacturer: bool = False,
    locale: str = "",
) -> str:
    """An online product as listed: its name (localized to ``locale`` when given), order number
    and application version, its manufacturer when asked for, and whether the local catalog has it
    already (``local``: the versions by manufacturer and order number)."""
    name = item.name_in(locale) if locale else item.name
    order = f"  ({item.order_number})" if item.order_number else ""
    ver = (
        f"  V{application_version_text(item.application_version)}"
        if item.application_version is not None
        else ""
    )
    mfr = (
        f"  - {item.manufacturer_name}"
        if with_manufacturer and item.manufacturer_name
        else ""
    )
    manufacturer = (
        f"M-{item.manufacturer_id:04X}"
        if item.manufacturer_id
        else item.id.partition("_")[0]
    )
    have = local.get((manufacturer, item.order_number.lower()))
    imported = have is not None and (
        item.application_version is None
        or None in have
        or item.application_version in have
    )
    mark = f"  {S.ONLINE_ALREADY_IMPORTED}" if imported else ""
    return f"{name}{order}{ver}{mfr}{mark}"


def _section_name(node: _SectionNode, locale: str) -> str:
    return node.section.name_in(locale) if node.section is not None else ""


def _label(product: ProductSummary) -> str:
    """The product as listed, on one line: every row is as high as the others."""
    name = product.name or product.product_ref_id
    if product.order_number and product.name:
        name = f"{name}  ({product.order_number})"
    if product.application_version is not None:
        name = f"{name}  V{application_version_text(product.application_version)}"
    return name.replace("\n", " ")


def _key(product: ProductSummary) -> str:
    """Identifies one version of a product in the list."""
    return f"{product.product_ref_id}|{product.hardware2program_ref_id}"


class _ProductRows:
    """Local products listed one below the other, each with the label of its row."""

    def __init__(self, rows: list[tuple[str, ProductSummary]]) -> None:
        self.rows = rows
        self._index = {_key(product): i for i, (_, product) in enumerate(rows)}
        # The widest label, and the font size it was measured at.
        self._widest: tuple[float, float] = (0.0, 0.0)

    def index(self, product: ProductSummary | None) -> int | None:
        """Which row is ``product``'s, None when it is not listed."""
        return None if product is None else self._index.get(_key(product))

    def widest(self) -> float:
        """The width of the widest label."""
        size = imgui.get_font_size()
        if self._widest[0] != size:
            widths = (
                imgui.calc_text_size(label, hide_text_after_double_hash=True).x
                for label, _ in self.rows
            )
            self._widest = (size, max(widths, default=0.0))
        return self._widest[1]


@dataclass(frozen=True)
class _LocalManufacturer:
    """A manufacturer of the local catalog and its products."""

    id: str
    label: str
    products: _ProductRows
    # What a search looks for its words in, for each row: kept, as it is needed at every key typed.
    search_texts: list[str]


def _by_manufacturer(products: list[ProductSummary]) -> list[_LocalManufacturer]:
    """``products`` by manufacturer, both sorted by name."""
    by_manufacturer: dict[str, dict[str, ProductSummary]] = {}
    labels: dict[str, str] = {}
    for product in products:
        labels.setdefault(
            product.manufacturer_id,
            (product.manufacturer_name or product.manufacturer_id).replace("\n", " "),
        )
        # A product version may be listed in several catalog sections.
        by_manufacturer.setdefault(product.manufacturer_id, {}).setdefault(
            _key(product), product
        )
    manufacturers: list[_LocalManufacturer] = []
    for mfr_id in sorted(by_manufacturer, key=lambda m: labels[m].lower()):
        listed = sorted(
            by_manufacturer[mfr_id].values(),
            # Newest version first within a product.
            key=lambda p: (
                (p.name or p.product_ref_id).lower(),
                (p.order_number or "").lower(),
                -(p.application_version or 0),
            ),
        )
        manufacturers.append(
            _LocalManufacturer(
                mfr_id,
                labels[mfr_id],
                _ProductRows([(f"{_label(p)}##{_key(p)}", p) for p in listed]),
                [product_search_text(p) for p in listed],
            )
        )
    return manufacturers


def _matching(manufacturers: list[_LocalManufacturer], search: str) -> _ProductRows:
    """The products that have every word of ``search`` in their name, order number, version or
    manufacturer (as the online catalog is searched), each with its manufacturer."""
    return _ProductRows(
        [
            (f"{mfr.label} - {label}", product)
            for mfr in manufacturers
            for label, product in having_words(
                zip(mfr.search_texts, mfr.products.rows, strict=True), search
            )
        ]
    )


def _safe_stem(text: str) -> str:
    """A filesystem-friendly default file name (no path separators or odd characters)."""
    stem = "".join(c if c.isalnum() or c in " -_." else "_" for c in text).strip()
    return stem or "product"


def _same(a: ProductSummary | None, b: ProductSummary) -> bool:
    return a is not None and _key(a) == _key(b)


def _picker_label_width() -> float:
    """Where the line and room pickers, the name and the number of devices start, after their
    labels, one below the other."""
    return label_column_width(
        S.CATALOG_ADD_LINE_LABEL,
        S.CATALOG_ADD_SPACE_LABEL,
        S.CATALOG_DETAIL_NAME,
        S.CATALOG_ADD_COUNT_LABEL,
        minimum=0.0,
    )


def _version_text(product: ProductSummary) -> str:
    if product.application_version is None:
        return "-"
    return application_version_text(product.application_version)


def fetched_date(fetched_at: str | None) -> str:
    """When the product index was fetched (stored in UTC), as a local date in the regional short
    date format; "-" when unknown."""
    moment = parse_stamp(fetched_at)
    return MISSING if moment is None else date_text(moment)


def updated_time(updated: str) -> str:
    """When a product was updated (an ISO time with its offset), in local time in the regional
    date and time formats, to the minute; the text as it is when unreadable."""
    return stamp_text(updated)


def _download_failure(error: Exception) -> str:
    """What kept a product from being downloaded, shown above the error's own text; empty when
    only that says it (e.g. a file that cannot be read)."""
    if isinstance(error, OnlineCatalogHTTPError):
        if error.not_offered:
            return S.ONLINE_NOT_OFFERED_HELP.format(
                menu=APP_S.MENU_FILE, command=APP_S.MENU_LOAD_PRODUCT
            )
        # Refused by the server, which answers other errors with 5xx.
        return S.ONLINE_NOT_DOWNLOADABLE if error.http_status < 500 else ""
    return S.ONLINE_FAILED if isinstance(error, OnlineCatalogError) else ""


# The most devices "Add Device" adds at once.
MAX_ADD_COUNT = 100


class _Add(NamedTuple):
    """An online product to add to the project once it is downloaded, and where: as chosen at the
    click, whatever is chosen for other products meanwhile."""

    item_id: str
    # None: "Automatic".
    segment: int | None
    # None: no room.
    space: int | None
    # The project session: only added to that project.
    session: int
    # How many devices.
    number: int = 1
    # Their name, "" for none.
    name: str = ""


class CatalogPanel:
    def __init__(
        self,
        get_products: Callable[[], list[ProductSummary]],
        on_select: Callable[[ProductSummary, int | None], None],
        get_spaces: Callable[[], list[tuple[int, str]]] | None = None,
        get_online_manufacturers: Callable[[], list[OnlineManufacturer] | None]
        | None = None,
        on_online_refresh: Callable[[], None] | None = None,
        fetch_online_items: Callable[[int], list[OnlineCatalogItem]] | None = None,
        download_online_item: Callable[[str], None] | None = None,
        get_missing_app_count: Callable[[], int] | None = None,
        fetch_missing_apps: Callable[[], None] | None = None,
        build_online_index: Callable[
            [Callable[[int, int], None], Callable[[], bool]], object
        ]
        | None = None,
        get_online_index_status: Callable[[], OnlineIndexStatus] | None = None,
        search_online_products: Callable[[str, int, bool], OnlineHits] | None = None,
        online_filters: OnlineFilters | None = None,
        find_local_product: Callable[[str], ProductSummary | None] | None = None,
        can_add_to_project: Callable[[], bool] | None = None,
        plan_delete_product: Callable[[ProductSummary], int | None] | None = None,
        delete_product: Callable[[ProductSummary], None] | None = None,
        export_product: Callable[[ProductSummary, str], None] | None = None,
        get_lines: Callable[[], list[tuple[int, str]]] | None = None,
        get_line: Callable[[], int | None] = lambda: None,
        set_line: Callable[[int | None], None] = lambda _s: None,
        on_add_to_line: Callable[[ProductSummary, int | None, int | None], None]
        | None = None,
        on_add_several: Callable[
            [ProductSummary, int | None, int | None, int, str], None
        ]
        | None = None,
        tell_refused: Callable[[str], None] = lambda _text: None,
        get_space: Callable[[], int | None] | None = None,
        set_space: Callable[[int | None], None] | None = None,
        get_session: GetSession = one_session,
        can_add_now: Callable[[], bool] = lambda: True,
        catalog_lock: threading.RLock | None = None,
    ) -> None:
        """``get_lines`` lists the lines (and sub-segments) a new device can go on, as (segment
        id, text); ``get_line`` is the one chosen (None: automatic), ``set_line`` chooses
        one; ``get_space`` and ``set_space`` the same of the room (None: no room; kept by the
        panel when not given). ``on_add_to_line`` adds a product on a line (segment id, None:
        automatic) into a room (space id or None) right away, ``on_add_several`` several devices
        of it (their number and name last; without it there are no fields for the two).
        ``find_local_product`` gives
        the local product an online one (by item id) was imported as, None while it is not in
        the local catalog. A product still downloading is only added in the ``get_session`` it
        was chosen in. Once downloaded, it waits while ``can_add_now`` says that adding would be
        dropped, and while another thread holds ``catalog_lock``: the catalog looks empty then."""
        self._get_session = get_session
        self._get_lines = get_lines
        self._on_add_to_line = on_add_to_line
        self._on_add_several = on_add_several
        # How many devices "Add Device" adds, in both tabs; 1 again after each click on it.
        self._count = 1
        # The name "Add Device" gives the devices, as typed; empty again after each click too.
        self._name = ""
        self._tell_refused = tell_refused
        self._get_line = get_line
        self._set_line = set_line
        self._get_products = get_products
        self._on_select = on_select
        # The room picker at the top: lists (space_id, path) so a device can be placed into a
        # space on creation instead of always landing in "Without space". ``_add_space_id`` is
        # the room chosen (None = no room) for "Add Device", a double-click and "Add to".
        self._get_spaces = get_spaces
        self._space: int | None = None
        self._get_space: Callable[[], int | None] = get_space or (lambda: self._space)
        self._set_space: Callable[[int | None], None] = set_space or self._keep_space
        self._search: str = ""
        # Online catalog (manufacturer list from the KNX service).
        self._get_online_manufacturers = get_online_manufacturers
        self._on_online_refresh = on_online_refresh
        self._online_loading = False
        self._online_error = False
        # Show the browse tree immediately after a restart when a manufacturer list is already
        # cached on disk (no re-fetch needed); only truly-never-fetched starts hidden.
        self._online_shown = (
            get_online_manufacturers is not None
            and get_online_manufacturers() is not None
        )
        self._online_search: str = ""
        # Online product browse/download (per-manufacturer index + .knxprod download).
        self._fetch_online_items = fetch_online_items
        self._download_online_item = download_online_item
        self._online_lock = threading.Lock()
        self._online_items: dict[int, list[OnlineCatalogItem] | None] = {}
        # The local products last read, and their versions by order number.
        self._local_versions: tuple[list[ProductSummary], _LocalVersions] = ([], {})
        # The local products last read by manufacturer, and what the search last found of them.
        self._local_groups: tuple[list[ProductSummary], list[_LocalManufacturer]] = (
            [],
            [],
        )
        self._local_hits: tuple[list[_LocalManufacturer], str, _ProductRows] | None = (
            None
        )
        # Manufacturer id -> (products, (search text, language, market and language filters, whether
        # hidden ones are shown), section tree, those the filters hide) of the tree last built.
        self._online_trees: dict[
            int,
            tuple[
                list[OnlineCatalogItem],
                tuple[object, ...],
                _SectionNode,
                HiddenProducts | None,
            ],
        ] = {}
        # Where the products the filters hide are shown all the same, until the filters change:
        # in the search (until it is emptied) and in these manufacturers.
        self._search_shows_hidden = False
        self._manufacturers_show_hidden: set[int] = set()
        self._online_items_loading: set[int] = set()
        # The products downloading, each with where to add it then (see _pending_adds).
        self._online_downloading: dict[str, list[_Add]] = {}
        self._selected_product: ProductSummary | None = None
        # The local products it was last looked up in (see _follow_products).
        self._selected_from: list[ProductSummary] | None = None
        # The online product selected (its item id), highlighted and added by "Add Device".
        self._selected_online: str | None = None
        # Whether its row was in the list last drawn: "Add Device" adds only what is shown.
        self._online_selection_shown = False
        # Fetch missing project applications from the online catalog.
        self._get_missing_app_count = get_missing_app_count
        self._fetch_missing_apps = fetch_missing_apps
        self._fetching_missing = False
        # Full product index (all manufacturers) for cross-manufacturer order-number search.
        self._build_online_index = build_online_index
        self._tab_request = TabRequest()
        self._get_online_index_status = get_online_index_status
        self._search_online_products = search_online_products
        self._online_filters = online_filters
        # The filters and the index the flat search results were computed with.
        self._flat_filters: object = None
        self._flat_index: OnlineIndexStatus | None = None
        self._index_building = False
        self._index_progress: tuple[int, int] = (0, 0)
        self._index_cancel = False
        # Flat search result cache: recomputed only when the query changes or a build finishes
        # (_flat_query = None forces a recompute), never per frame over the whole index.
        self._flat_query: str | None = None
        self._flat_results: list[OnlineCatalogItem] = []
        self._flat_total = 0
        self._flat_hidden: HiddenProducts | None = None
        # An online product is added as the local product it was imported as
        # (``find_local_product``), downloaded first when it is not in the local catalog yet. The
        # ones downloaded and still to add, oldest first: set from the download worker threads
        # under _online_lock, added on the GUI thread.
        self._find_local_product = find_local_product
        self._can_add_to_project = can_add_to_project
        self._can_add_now = can_add_now
        self._catalog_lock = catalog_lock or threading.RLock()
        self._pending_adds: deque[_Add] = deque()
        # A failed online download: its error text (set by the worker under _online_lock), shown
        # in a modal window on the GUI thread instead of failing silently.
        self._download_error: str | None = None
        # What kept it from being downloaded (see _download_failure).
        self._download_failure = ""
        self._open_download_error = False
        # What the catalog keeps from a project although a download has other product data (see
        # tell_kept_products), shown in the same window.
        self._kept_products: list[str] = []
        # Delete a local product: the planner returns the number of project devices that would
        # lose their product data (None when the product is gone); the delete runs on a worker.
        self._plan_delete_product = plan_delete_product
        self._delete_product = delete_product
        self._delete_target: ProductSummary | None = None
        self._delete_affected = 0
        self._open_delete_popup = False
        self._deleting: str | None = None
        # Whether the selected product's row was drawn this frame (the Delete key acts on it).
        self._selected_shown = False
        # The product whose context menu is open.
        self._menu_product: ProductSummary | None = None
        # Export a local product's original .knxprod archive. The save dialog is polled each frame
        # (desktop or browser); on a chosen path the callback copies the stored archive there.
        self._export_product_cb = export_product
        self._export_dialog: file_dialogs.SaveFileDialog | None = None
        self._export_target: ProductSummary | None = None
        self.render_alternative: Callable[[], None] | None = None

    def _keep_space(self, space_id: int | None) -> None:
        """Keep the room chosen in the panel (when no ``set_space`` keeps it elsewhere)."""
        self._space = space_id

    @property
    def _add_space_id(self) -> int | None:
        """The room chosen at the top (None: no room)."""
        return self._get_space()

    @_add_space_id.setter
    def _add_space_id(self, space_id: int | None) -> None:
        self._set_space(space_id)

    def _tabs(self) -> list[tuple[Tab, Callable[[], None]]]:
        """The tabs in their order, with what draws them."""
        tabs: list[tuple[Tab, Callable[[], None]]] = [
            (Tab("local", S.TAB_LOCAL), self._render_local_catalog)
        ]
        if self._get_online_manufacturers is not None:
            tabs.append((Tab("online", S.TAB_ONLINE), self._render_online_catalog))
        if self.render_alternative is not None:
            tabs.append(
                (Tab("alternative", S.TAB_ALTERNATIVE), self.render_alternative)
            )
        return tabs

    def tabs(self) -> list[Tab]:
        """The tabs there are."""
        return [tab for tab, _render in self._tabs()]

    def open_tab(self, key: str) -> None:
        """Bring a tab to the front once the panel is shown."""
        self._tab_request.ask(key)

    def refresh_online(self) -> None:
        """Fetch the online catalog, as its button does."""
        self._start_online_refresh()

    def render(self) -> None:
        self._render_missing_apps_banner()
        # Local vs Online as tabs instead of stacked sections, so each gets the full panel height.
        if begin_tab_bar("##catalog_tabs"):
            for tab, render in self._tabs():
                flags = self._tab_request.flags(tab.key)
                label = f"{tab.label}###catalog_{tab.key}"
                if imgui.begin_tab_item(label, None, flags)[0]:
                    render()
                    imgui.end_tab_item()
            imgui.end_tab_bar()
        self._render_delete_modal()
        self._render_download_error_modal()
        self._poll_export()

    def _render_local_catalog(self) -> None:
        self._follow_products()
        self._search = filter_box("##catalog_search", S.LOCAL_SEARCH_HINT, self._search)
        self._render_add_row()
        # Only the tree scrolls; the search and the rows above it stay.
        begin_tree_area("##catalog_tree")
        self._render_local_tree()
        imgui.end_child()

    def _follow_products(self) -> None:
        """Keep the product selected as the catalog has it now: read again after an import, and
        none once it is deleted (also by an MCP client), so its details and "Add Device" go."""
        selected = self._selected_product
        # The catalog looks empty while another thread holds it: the selection is kept.
        if selected is None or not self._catalog_lock.acquire(blocking=False):
            return
        try:
            products = self._get_products()
        finally:
            self._catalog_lock.release()
        if products is self._selected_from:
            return
        self._selected_from = products
        self._selected_product = next((p for p in products if _same(selected, p)), None)

    def _render_local_tree(self) -> None:
        """The local products below the search, by manufacturer, and the chosen one's
        details; the Delete key deletes the chosen one while its row shows (as its menu's
        "Delete")."""
        self._selected_shown = False
        self._render_local_rows()
        product = self._selected_product
        if self._selected_shown and product is not None:
            handle_row_keys(
                ShortcutRow(
                    None,
                    no_paste,
                    on_delete=(lambda: self._request_delete(product))
                    if self._can_delete()
                    else None,
                    named=False,
                )
            )

    def _can_delete(self) -> bool:
        """Whether a product can be deleted now (none is being deleted)."""
        return self._delete_product is not None and self._deleting is None

    def _render_local_rows(self) -> None:
        deleting = self._deleting
        if deleting is not None:
            imgui.text_disabled(S.DELETING.format(name=deleting))

        search = self._search.lower().strip()
        products = self._get_products()
        if not products:
            imgui.text_disabled(S.LOCAL_EMPTY)
            return

        if self._local_groups[0] is not products:
            self._local_groups = (products, _by_manufacturer(products))
        manufacturers = self._local_groups[1]

        # Every tree node carries a unique ##id (product ref / manufacturer id) so duplicate display
        # labels never collide into the same imgui ID (which triggers a "conflicting ID" error).
        if search:
            hits = self._local_hits
            if hits is None or hits[0] is not manufacturers or hits[1] != search:
                found = _matching(manufacturers, search)
                hits = self._local_hits = (manufacturers, search, found)
            self._render_products(hits[2])
        else:
            for mfr in manufacturers:
                if tree_node(f"{mfr.label}##{mfr.id}"):
                    with leaf_rows(nodes=True):
                        self._render_products(mfr.products)
                    imgui.tree_pop()

        self._render_product_detail()

    def _render_missing_apps_banner(self) -> None:
        """Offer to download applications missing from the local catalog for the open project."""
        if self._get_missing_app_count is None or self._fetch_missing_apps is None:
            return
        if self._fetching_missing:
            imgui.text_disabled(S.MISSING_APPS_FETCHING)
            imgui.separator()
            return
        count = self._get_missing_app_count()
        if count <= 0:
            return
        if imgui.button(S.MISSING_APPS_FETCH(count).format(count=count)):
            self._fetching_missing = True
            running_tasks.start(
                S.MISSING_APPS_FETCHING, self._run_fetch_missing, name="catalog-fetch"
            )
        imgui.separator()

    def _run_fetch_missing(self) -> None:
        try:
            assert self._fetch_missing_apps is not None
            self._fetch_missing_apps()
        except Exception as exc:  # also logged by the plugin
            self._tell_download_error(exc)
        finally:
            self._fetching_missing = False

    def _render_add_row(self, online: bool = False) -> None:
        """The line and the room a new device goes on and into, and "Add Device" for the
        product selected (grayed out while none is), as a double-click on it does; ``online``:
        of the Online tab, whose product is downloaded first when it is not local yet."""
        line_shown = self._render_line_picker()
        pickers_shown = self._render_space_picker() or line_shown
        if self._on_add_several is not None:
            self._render_name()
            self._render_count()
            pickers_shown = True
        if pickers_shown:
            same_line_if_fits(button_width(S.CATALOG_DETAIL_ADD))
        ready = (
            self._selected_online is not None and self._online_selection_shown
            if online
            else self._selected_product is not None
        )
        names = self._names()
        imgui.begin_disabled(not ready or names is None)
        clicked = imgui.button(S.CATALOG_DETAIL_ADD)
        imgui.end_disabled()
        if names is None:
            imgui.text_wrapped(S.CATALOG_ADD_NAME_TOO_LONG)
        elif len(names) > 1 and names[0]:
            imgui.text_wrapped(f"{names[0]} … {names[-1]}")
        if not clicked:
            return
        count, self._count = self._count, 1
        name, self._name = self._name.strip(), ""
        if online and self._selected_online is not None:
            self._add_online(self._selected_online, count=count, name=name)
        elif self._selected_product is not None:
            self._request_add(self._selected_product, count, name)

    def _names(self) -> list[str] | None:
        """The names of the devices "Add Device" adds; None when one would be too long."""
        try:
            return numbered_names(self._name, self._count)
        except NumberedNameTooLongError:
            return None

    def _render_name(self) -> None:
        """The name of the devices "Add Device" adds, below the pickers, in their column."""
        imgui.align_text_to_frame_padding()
        imgui.text(S.CATALOG_DETAIL_NAME)
        imgui.same_line(_picker_label_width())
        imgui.set_next_item_width(min(px(240.0), imgui.get_content_region_avail().x))
        _, self._name = limited_input(
            "##catalog_add_name", self._name, MAX_NAME, S.CATALOG_ADD_NAME_HINT
        )

    def _render_count(self) -> None:
        """How many devices "Add Device" adds, with its label: beside the name when it fits there
        together with the button, else below it, in its column."""
        label, width = S.CATALOG_ADD_COUNT_LABEL, px(110.0)
        gap = imgui.get_style().item_spacing.x
        together = (
            text_width(label) + width + button_width(S.CATALOG_DETAIL_ADD) + 2 * gap
        )
        in_row = fits_beside(together)
        if in_row:
            imgui.same_line()
        imgui.align_text_to_frame_padding()
        imgui.text(label)
        imgui.same_line(0.0 if in_row else _picker_label_width())
        imgui.set_next_item_width(width)
        _, count = imgui.input_int("##catalog_add_count", self._count)
        self._count = max(1, min(count, MAX_ADD_COUNT))

    def _render_products(self, listed: _ProductRows) -> None:
        """The rows of ``listed`` that show. The others only take their room, but for the selected
        one (the Delete key acts on it), the one whose context menu is open (the menu would close)
        and the first one (where Tab goes from the last)."""
        flags = (
            imgui.TreeNodeFlags_.leaf
            | imgui.TreeNodeFlags_.no_tree_push_on_open
            | imgui.TreeNodeFlags_.span_avail_width
        )
        right = imgui.get_cursor_screen_pos().x + label_offset() + listed.widest()
        clipper = imgui.ListClipper()
        clipper.begin(len(listed.rows), row_height())
        kept = (
            listed.index(self._selected_product),
            listed.index(self._menu_product),
            0 if listed.rows else None,
        )
        for i in kept:
            if i is not None:
                clipper.include_item_by_index(i)
        while clipper.step():
            for i in range(clipper.display_start, clipper.display_end):
                self._render_product(*listed.rows[i], flags)
        # As wide as with every row drawn: the sideways scroll range stays the same while the tree
        # scrolls up and down.
        extent = internal.get_current_window().dc.cursor_max_pos
        extent.x = max(extent.x, right)

    def _render_product(self, label: str, product: ProductSummary, flags: int) -> None:
        """A product's row: selected (highlighted) by a click, added by a double-click."""
        if _same(self._selected_product, product):
            flags |= imgui.TreeNodeFlags_.selected
            self._selected_shown = True
        tree_node(label, flags)
        self._handle_product_click(product)
        self._render_product_context_menu(product)

    def _handle_product_click(self, product: ProductSummary) -> None:
        if keyboard_moved_here():
            self._selected_product = product
        if imgui.is_item_clicked():
            self._selected_product = product  # single click selects (shows detail)
            if imgui.is_mouse_double_clicked(0):
                self._request_add(product)  # double click adds to the project

    def _request_add(
        self, product: ProductSummary, count: int = 1, name: str = ""
    ) -> None:
        """Add ``product`` to the project, ``count`` devices named ``name``: on the line and into
        the room chosen at the top."""
        if (count > 1 or name) and self._on_add_several is not None:
            self._on_add_several(
                product, self._get_line(), self._add_space_id, count, name
            )
        else:
            self._on_select(product, self._add_space_id)

    def _add_to_line(self, product: ProductSummary, segment: int) -> None:
        """Add ``product`` on the line (segment) ``segment``, into the room chosen at the top."""
        if self._on_add_to_line is not None:
            self._on_add_to_line(product, segment, self._add_space_id)

    def _render_add_to_menu(self, before: Callable[[], object]) -> int | None:
        """ "Add to" of a product's menu: every line and sub-segment; the one chosen (its
        segment id), or None. ``before`` runs right before it shows."""
        if self._on_add_to_line is None or self._get_lines is None:
            return None
        lines = [
            (f"{text}##addto{segment}", segment) for segment, text in self._get_lines()
        ]
        chosen = render_move_menu(lines, None, label=S.CATALOG_ADD_TO, before=before)
        return chosen[0] if chosen is not None else None

    def _render_product_context_menu(self, product: ProductSummary) -> None:
        if (
            self._delete_product is None
            and self._export_product_cb is None
            and self._on_add_to_line is None
        ):
            return
        if imgui.begin_popup_context_item(f"##catalog_ctx_{_key(product)}"):
            self._menu_product = product
            groups = MenuGroups()
            segment = self._render_add_to_menu(groups.show)
            if segment is not None:
                self._add_to_line(product, segment)
            groups.next()
            if (
                self._export_product_cb is not None
                and groups.show()
                and imgui.menu_item(S.CONTEXT_EXPORT_KNXPROD, "", False)[0]
            ):
                self._start_export(product)
            groups.next()
            if (
                self._delete_product is not None
                and groups.show()
                and imgui.menu_item(
                    S.CONTEXT_DELETE, delete_key(), False, self._deleting is None
                )[0]
            ):
                self._request_delete(product)
            imgui.end_popup()
        elif _same(self._menu_product, product):
            self._menu_product = None

    def _start_export(self, product: ProductSummary) -> None:
        """Ask where to save the product's original ``.knxprod`` archive."""
        stem = _safe_stem(
            product.order_number or product.name or product.product_ref_id
        )
        self._export_target = product
        self._export_dialog = file_dialogs.save_file(
            S.EXPORT_KNXPROD_TITLE,
            f"{stem}.knxprod",
            [S.EXPORT_KNXPROD_FILTER, "*.knxprod"],
        )

    def _poll_export(self) -> None:
        if self._export_dialog is None or not self._export_dialog.ready():
            return
        dest = self._export_dialog.result()
        self._export_dialog = None
        product, self._export_target = self._export_target, None
        if dest and product is not None and self._export_product_cb is not None:
            self._export_product_cb(product, dest)

    def _request_delete(self, product: ProductSummary) -> None:
        """Open the delete confirmation, with the number of project devices it affects."""
        affected = (
            self._plan_delete_product(product)
            if self._plan_delete_product is not None
            else 0
        )
        if affected is None:
            return
        self._delete_target = product
        self._delete_affected = affected
        self._open_delete_popup = True

    def _render_download_error_modal(self) -> None:
        """A modal window shown when an online download failed (e.g. the server refuses a
        plugin-gated product), instead of failing silently, and when the catalog keeps other
        product data than the download has."""
        title = S.ONLINE_DOWNLOAD
        with self._online_lock:
            if self._open_download_error:
                imgui.open_popup(title)
                self._open_download_error = False
            message = self._download_error
            failure = self._download_failure
            kept = "\n\n".join(self._kept_products)
        if not begin_dialog(title, width=QUESTION_WIDTH):
            return
        if failure:
            imgui.text_wrapped(failure)
            imgui.spacing()
        if message:
            imgui.push_text_wrap_pos(0.0)
            imgui.text_disabled(message)
            imgui.pop_text_wrap_pos()
        if kept:
            imgui.text_wrapped(kept)
        if dialog_buttons(WIDGET_S.OK) == 0:
            with self._online_lock:
                # Not what came up in this moment: the window opens again for it.
                if not self._open_download_error:
                    self._download_error = None
                    self._download_failure = ""
                    self._kept_products.clear()
            imgui.close_current_popup()
        end_dialog()

    def _render_delete_modal(self) -> None:
        title = S.DELETE_TITLE
        if self._open_delete_popup:
            imgui.open_popup(title)
            self._open_delete_popup = False
        if not begin_dialog(title, width=QUESTION_WIDTH):
            return
        product = self._delete_target
        imgui.text_wrapped(S.DELETE_CONFIRM)
        if product is not None:
            imgui.spacing()
            rows = (
                (S.CATALOG_DETAIL_NAME, product.name or product.product_ref_id),
                (S.CATALOG_DETAIL_ORDER, product.order_number or "-"),
                (S.CATALOG_DETAIL_VERSION, _version_text(product)),
            )
            label_w = label_column_width(*(label for label, _ in rows), minimum=150.0)
            for label, value in rows:
                imgui.text_disabled(label)
                imgui.same_line(label_w)
                imgui.text_wrapped(value)
        if self._delete_affected > 0:
            imgui.spacing()
            imgui.push_style_color(imgui.Col_.text, status_color("warning"))
            imgui.text_wrapped(
                S.DELETE_AFFECTED(self._delete_affected).format(
                    count=self._delete_affected
                )
            )
            imgui.pop_style_color()
        clicked = dialog_buttons(S.CONTEXT_DELETE, S.BTN_CANCEL)
        if clicked == 0 and self._affects_more():
            pass  # The question stays, with the devices it is about now.
        elif clicked == 0:
            if product is not None:
                self._start_delete(product)
            self._delete_target = None
            imgui.close_current_popup()
        elif clicked == 1:
            self._delete_target = None
            imgui.close_current_popup()
        end_dialog()

    def _affects_more(self) -> bool:
        """Whether deleting the product asked about affects other devices than the question says:
        the project was edited or another one opened since. The question then says how many."""
        if self._delete_target is None or self._plan_delete_product is None:
            return False
        affected = self._plan_delete_product(self._delete_target)
        # None: gone meanwhile, or the catalog is in use; deleting it finds out.
        if affected is None or affected == self._delete_affected:
            return False
        self._delete_affected = affected
        return True

    def _start_delete(self, product: ProductSummary) -> None:
        if self._delete_product is None or self._deleting is not None:
            return
        self._deleting = product.name or product.product_ref_id
        if _same(self._selected_product, product):
            self._selected_product = None
        running_tasks.start(
            S.DELETING.format(name=self._deleting),
            lambda: self._run_delete(product),
            name="catalog-delete",
        )

    def _run_delete(self, product: ProductSummary) -> None:
        assert self._delete_product is not None
        try:
            self._delete_product(product)
        except Exception:
            pass  # error already logged by the plugin
        finally:
            if _same(self._selected_product, product):
                self._selected_product = None
            self._deleting = None

    def _render_product_detail(self) -> None:
        product = self._selected_product
        if product is None:
            return
        imgui.separator()
        imgui.text_disabled(S.CATALOG_DETAIL_TITLE)
        rows = (
            (S.CATALOG_DETAIL_NAME, product.name or product.product_ref_id),
            (S.CATALOG_DETAIL_ORDER, product.order_number or "-"),
            (
                S.CATALOG_DETAIL_MANUFACTURER,
                product.manufacturer_name or product.manufacturer_id,
            ),
            (S.CATALOG_DETAIL_RAIL, rail_text(product, S.CATALOG_YES, S.CATALOG_NO)),
            (
                S.CATALOG_DETAIL_BUS_CURRENT,
                bus_current_text(product, S.CATALOG_BUS_CURRENT_ESTIMATED),
            ),
            (
                S.CATALOG_DETAIL_APPLICATION,
                product.application_name or product.application_id or "-",
            ),
            (S.CATALOG_DETAIL_VERSION, _version_text(product)),
            (S.CATALOG_DETAIL_APPLICATION_ID, product.application_id or "-"),
            (S.CATALOG_DETAIL_PRODUCT_REF, product.product_ref_id),
        )
        label_w = label_column_width(*(label for label, _ in rows), minimum=150.0)
        for label, value in rows:
            imgui.text_disabled(label)
            imgui.same_line(label_w)
            imgui.text_wrapped(value)

    def _render_line_picker(self) -> bool:
        """The line a new device goes on, "Automatic" first (the room's Current Line, else the
        first TP line below a main line; told when hovered). Hidden when no line getter is wired
        or the project has no lines. Whether it was shown."""
        if self._get_lines is None:
            return False
        # There seem to be no lines while another thread holds the project: the one chosen is kept.
        if not self._catalog_lock.acquire(blocking=False):
            return False
        try:
            lines = self._get_lines()
        finally:
            self._catalog_lock.release()
        chosen = self._get_line()
        # A line that is gone is not chosen any more: a new one can get its id.
        if chosen is not None and all(sid != chosen for sid, _ in lines):
            chosen = None
            self._set_line(None)
        if not lines:
            return False
        options: list[tuple[int | None, str]] = [
            (None, S.CATALOG_ADD_LINE_AUTO),
            *lines,
        ]
        current = next((i for i, (sid, _) in enumerate(options) if sid == chosen), 0)
        imgui.align_text_to_frame_padding()
        imgui.text(S.CATALOG_ADD_LINE_LABEL)
        imgui.same_line(_picker_label_width())
        imgui.set_next_item_width(px(240.0))
        changed, picked = combo(
            "##catalog_add_line_top", current, [label for _, label in options]
        )
        if imgui.is_item_hovered():
            imgui.set_tooltip(S.CATALOG_ADD_LINE_AUTO_HINT)
        if changed:
            self._set_line(options[picked][0])
        return True

    def _render_space_picker(self) -> bool:
        """Room label and combo before the Add button: pick a space to place the new device in
        (or none). Hidden when no space getter is wired or the project has no spaces yet; returns
        whether it was shown."""
        if self._get_spaces is None:
            return False
        # There seem to be no rooms while another thread holds the project: the one chosen is kept.
        if not self._catalog_lock.acquire(blocking=False):
            return False
        try:
            spaces = self._get_spaces()
        finally:
            self._catalog_lock.release()
        if not spaces:
            self._add_space_id = None
            return False
        options = [(None, S.CATALOG_ADD_SPACE_NONE), *spaces]
        # Drop a stale selection (e.g. the chosen space was deleted) so Add never targets a gone id.
        if self._add_space_id is not None and all(
            sid != self._add_space_id for sid, _ in spaces
        ):
            self._add_space_id = None
        current = next(
            (i for i, (sid, _) in enumerate(options) if sid == self._add_space_id), 0
        )
        imgui.align_text_to_frame_padding()
        imgui.text(S.CATALOG_ADD_SPACE_LABEL)
        imgui.same_line(_picker_label_width())
        imgui.set_next_item_width(px(240.0))
        changed, picked = combo(
            "##catalog_add_space", current, [label for _, label in options]
        )
        if changed:
            self._add_space_id = options[picked][0]
        return True

    def _render_online_catalog(self) -> None:
        """Online manufacturer list from the KNX catalog service (button + tree).

        ``get_online_manufacturers`` is called every frame; it must return the cached list
        (or None) without touching the network. The fetch itself runs on a worker thread."""
        online = (
            self._get_online_manufacturers()
            if (self._get_online_manufacturers is not None)
            else None
        )
        imgui.set_next_item_width(px(160.0))
        if imgui.button(S.BTN_ONLINE_CATALOG):
            self._start_online_refresh()
        if self._online_loading:
            imgui.same_line()
            loading("##online-loading", S.ONLINE_LOADING)
        elif self._online_error:
            imgui.same_line()
            imgui.text_colored(status_color("error"), S.ONLINE_FAILED)
        self._render_index_controls()
        self._render_online_filters()

        leaf_flags = (
            imgui.TreeNodeFlags_.leaf
            | imgui.TreeNodeFlags_.no_tree_push_on_open
            | imgui.TreeNodeFlags_.span_avail_width
        )
        imgui.separator()

        # The search runs against the full product index (all manufacturers), so an order number
        # like "AKD-0424" finds devices even before the manufacturer-name list is fetched or a
        # node is expanded. An empty query falls back to the manufacturer browse tree below.
        self._online_search = filter_box(
            "##online_search", S.ONLINE_SEARCH_HINT, self._online_search
        )
        self._render_add_row(online=True)
        query = self._online_search.lower().strip()
        # Only the tree scrolls; the search and the rows above it stay.
        begin_tree_area("##online_catalog_tree")
        self._online_selection_shown = False
        self._render_online_tree(online, query, leaf_flags)
        imgui.end_child()

    def _render_online_tree(
        self,
        online: list[OnlineManufacturer] | None,
        query: str,
        leaf_flags: int,
    ) -> None:
        """The online products below the search: those found for ``query``, else the
        manufacturers to open."""
        filters = self._online_filters.key() if self._online_filters else None
        # The index can also be fetched by an MCP client; one this panel fetches counts once done.
        index = self._flat_index
        if self._get_online_index_status is not None and not self._index_building:
            index = self._get_online_index_status()
        if (
            query != self._flat_query
            or filters != self._flat_filters
            or index != self._flat_index
        ):  # None sentinel (after a build) always forces a recompute
            if filters != self._flat_filters:
                self._search_shows_hidden = False
                self._manufacturers_show_hidden.clear()
            if not query:
                self._search_shows_hidden = False
            self._flat_filters = filters
            self._flat_index = index
            self._recompute_flat(query)
        if query:
            self._render_flat_results(leaf_flags)
            return

        if online is None or not self._online_shown:
            return
        shown = sorted(
            (m for m in online if self._manufacturer_matches(m, query)),
            key=lambda m: m.name.lower(),
        )
        for mfr in shown:
            name_hit = (
                not query or query in mfr.name.lower() or query in f"m-{mfr.id:04d}"
            )
            if tree_node(f"{mfr.name}  (M-{mfr.id:04d})##online_mfr_{mfr.id}"):
                self._render_online_products(
                    mfr.id, leaf_flags, "" if name_hit else query
                )
                imgui.tree_pop()

    def _manufacturer_matches(self, mfr: OnlineManufacturer, query: str) -> bool:
        if not query:
            return True
        if query in mfr.name.lower() or query in f"m-{mfr.id:04d}":
            return True
        with (
            self._online_lock
        ):  # keep manufacturers whose already-loaded products match
            items = self._online_items.get(mfr.id)
        return bool(items) and any(
            query in i.name.lower() or query in i.order_number.lower() for i in items
        )

    def _render_online_products(
        self, manufacturer_id: int, leaf_flags: int, query: str = ""
    ) -> None:
        """Products of one online manufacturer: fetched on first expand, added on double-click.

        ``query`` (the online search text) filters the products by name / order number."""
        with self._online_lock:
            items = self._online_items.get(manufacturer_id)
            failed = items is None and manufacturer_id in self._online_items
            fetching = manufacturer_id in self._online_items_loading
            downloading = set(self._online_downloading)
        if items is None:
            if failed:
                imgui.text_disabled(S.ONLINE_FAILED)
                return
            if not fetching:
                self._start_fetch_items(manufacturer_id)
            loading(f"##products-loading-{manufacturer_id}", S.ONLINE_LOADING_PRODUCTS)
            return
        tree, hidden = self._section_tree(manufacturer_id, items, query)
        if not tree.children and not tree.items:
            if not hidden:
                imgui.text_disabled(S.ONLINE_NO_PRODUCTS)
            elif self._render_hidden(hidden, f"mfr_{manufacturer_id}"):
                self._manufacturers_show_hidden.add(manufacturer_id)
            return
        self._render_section(
            tree, manufacturer_id, leaf_flags, downloading, bool(query)
        )

    def _section_tree(
        self, manufacturer_id: int, items: list[OnlineCatalogItem], query: str
    ) -> tuple[_SectionNode, HiddenProducts | None]:
        """The products matching ``query`` filed into their sections, and those the filters hide;
        kept while the products, the filter and the language stay the same."""
        locale = product_text_languages()
        filters = self._online_filters
        show_hidden = manufacturer_id in self._manufacturers_show_hidden
        state = (query, locale, filters.key() if filters else None, show_hidden)
        cached = self._online_trees.get(manufacturer_id)
        if cached is not None and cached[0] is items and cached[1] == state:
            return cached[2], cached[3]
        matching = [
            i
            for i in items
            if not query
            or query in i.name.lower()
            or query in i.name_in(locale).lower()
            or query in i.order_number.lower()
        ]
        shown, hidden = matching, None
        if filters is not None and not show_hidden:
            shown = list(filter(filters.predicate(), matching))
            hidden = filters.hidden(matching)
        tree = section_tree(shown, locale)
        self._online_trees[manufacturer_id] = (items, state, tree, hidden)
        return tree, hidden

    def _render_hidden(self, hidden: HiddenProducts, key: str) -> bool:
        """How many products the filters hide, and which filter does it, with a button (its id
        from ``key``); True once it is clicked, to show them."""
        for count, text in (
            (hidden.market, S.ONLINE_HIDDEN_BY_MARKET),
            (hidden.language, S.ONLINE_HIDDEN_BY_LANGUAGE),
            (hidden.both, S.ONLINE_HIDDEN_BY_BOTH),
        ):
            if count:
                imgui.align_text_to_frame_padding()
                imgui.push_text_wrap_pos(0.0)
                imgui.text_disabled(text(count).format(count=count))
                imgui.pop_text_wrap_pos()
        same_line_if_fits(button_width(S.ONLINE_SHOW_HIDDEN))
        return imgui.button(f"{S.ONLINE_SHOW_HIDDEN}##show_hidden_{key}")

    def _render_section(
        self,
        node: _SectionNode,
        manufacturer_id: int,
        leaf_flags: int,
        downloading: set[str],
        open_all: bool,
    ) -> None:
        """A section's sections below it, as tree nodes, then its products."""
        locale = product_text_languages()
        for child in node.children.values():
            assert child.section is not None
            if open_all:
                imgui.set_next_item_open(True, imgui.Cond_.always)
            label = child.section.name_in(locale)
            if tree_node(f"{label}##online_sec_{manufacturer_id}_{child.section.id}"):
                self._render_section(
                    child, manufacturer_id, leaf_flags, downloading, open_all
                )
                imgui.tree_pop()
        local = self._local_versions_by_order()
        for item in node.items:
            self._render_online_item(item, leaf_flags, downloading, local)

    def _render_online_item(
        self,
        item: OnlineCatalogItem,
        leaf_flags: int,
        downloading: set[str],
        local: _LocalVersions,
    ) -> None:
        label = _online_label(item, local, locale=product_text_languages())
        with leaf_rows(nodes=True):
            if item.id in downloading:
                self._note_selection(item)
                note = S.ONLINE_DOWNLOADING.format(
                    name=item.name_in(product_text_languages())
                )
                note_row(f"{note}##online_item_{item.id}", leaf_flags)
                return
            # Never block a download client-side: a gated product (plugin/market) stays a
            # normal, clickable row and only shows a hint; the actual download is still
            # attempted and the server decides.
            hint = _online_hint(item)
            self._render_online_row(
                f"{label}{hint}##online_item_{item.id}", item, leaf_flags
            )

    def _note_selection(self, item: OnlineCatalogItem) -> bool:
        """Whether the row drawn now, of ``item``, is the selected one, which is shown then."""
        selected = self._selected_online == item.id
        self._online_selection_shown |= selected
        return selected

    def _render_online_row(
        self, label: str, item: OnlineCatalogItem, flags: int
    ) -> None:
        """An online product's row: selected (highlighted) by a click, added by a double-click
        (downloaded first when it is not local yet; without a project only downloaded); its
        menu has "Add to" and "Download"."""
        if self._note_selection(item):
            flags |= imgui.TreeNodeFlags_.selected
        tree_node(label, flags)
        if keyboard_moved_here():
            self._selected_online = item.id
        if imgui.is_item_clicked():
            self._selected_online = item.id
            if imgui.is_mouse_double_clicked(0):
                if self._can_add_to_project is None or self._can_add_to_project():
                    self._add_online(item.id)
                else:
                    self._start_download(item.id)
        if imgui.begin_popup_context_item(f"##online_ctx_{item.id}"):
            groups = MenuGroups()
            segment = self._render_add_to_menu(groups.show)
            if segment is not None:
                self._add_online(item.id, segment)
            groups.next()
            if (
                self._download_online_item is not None
                and groups.show()
                and imgui.menu_item(S.ONLINE_DOWNLOAD, "", False)[0]
            ):
                self._start_download(item.id)
            imgui.end_popup()

    def _add_online(
        self,
        item_id: str,
        segment: int | None = None,
        count: int = 1,
        name: str = "",
    ) -> None:
        """Add the online product ``item_id`` to the project (on ``segment``, else ``count``
        devices named ``name`` on the line chosen, into the room chosen): right away when it is
        in the local catalog, else once it is downloaded."""
        local = (
            self._find_local_product(item_id)
            if self._find_local_product is not None
            else None
        )
        if local is None:
            if segment is None and self._get_line is not None:
                segment = self._get_line()
            self._start_download(
                item_id,
                _Add(
                    item_id,
                    segment,
                    self._add_space_id,
                    self._get_session(),
                    count,
                    name,
                ),
            )
        elif segment is None:
            self._request_add(local, count, name)
        else:
            self._add_to_line(local, segment)

    def _start_fetch_items(self, manufacturer_id: int) -> None:
        if self._fetch_online_items is None:
            return
        with self._online_lock:
            if manufacturer_id in self._online_items_loading:
                return
            self._online_items_loading.add(manufacturer_id)
        threading.Thread(
            target=self._fetch_items, args=(manufacturer_id,), daemon=True
        ).start()

    def _fetch_items(self, manufacturer_id: int) -> None:
        assert self._fetch_online_items is not None
        try:
            items = self._fetch_online_items(manufacturer_id)
        except Exception:
            items = None  # Retry on the next explicit refresh, not on every frame.
        with self._online_lock:
            self._online_items[manufacturer_id] = items
            self._online_items_loading.discard(manufacturer_id)

    def _start_download(self, item_id: str, add: _Add | None = None) -> None:
        """Download the online product ``item_id`` into the local catalog (on a worker); with
        ``add``, add it to the project once that worked, also when it is downloading already. The
        same ``add`` again changes nothing."""
        if self._download_online_item is None:
            return
        with self._online_lock:
            running = item_id in self._online_downloading
            adds = self._online_downloading.setdefault(item_id, [])
            if add is not None and add not in adds:
                adds.append(add)
        if running:
            return
        running_tasks.start(
            S.ONLINE_DOWNLOADING.format(name=self._online_name(item_id)),
            lambda: self._download_item(item_id),
            name="catalog-download",
        )

    def _online_name(self, item_id: str) -> str:
        """The name of the online product ``item_id`` as the tab shows it."""
        with self._online_lock:
            groups = [items or [] for items in self._online_items.values()]
        shown = chain(self._flat_results, *groups)
        locale = product_text_languages()
        names = (item.name_in(locale) for item in shown if item.id == item_id)
        return next(names, item_id)

    def _download_item(self, item_id: str) -> None:
        assert self._download_online_item is not None
        ok = False
        try:
            self._download_online_item(item_id)
            ok = True
        except Exception as exc:
            self._tell_download_error(exc)  # also logged by the plugin
        finally:
            with self._online_lock:
                adds = self._online_downloading.pop(item_id, [])
                # Added on the GUI thread (add_downloaded), only after a successful import.
                if ok:
                    self._pending_adds.extend(adds)

    def _tell_download_error(self, error: Exception) -> None:
        """Have the next frame show why a download failed (called on its worker)."""
        with self._online_lock:
            self._download_error = str(error) or type(error).__name__
            self._download_failure = _download_failure(error)
            self._open_download_error = True

    def tell_kept_products(self, text: str) -> None:
        """Have the next frame show ``text``: which products of a download the catalog keeps from
        a project (called on any thread)."""
        with self._online_lock:
            if text not in self._kept_products:
                self._kept_products.append(text)
            self._open_download_error = True

    def add_downloaded(self) -> None:
        """Add the online product downloaded first (to add it). Called every frame, also while the
        panel is not shown. One per frame: adding it is a task of its own, which the next one has
        to wait for."""
        if not self._pending_adds or not self._can_add_now():
            return
        # Not waited for on the GUI thread: the next frame tries again.
        if not self._catalog_lock.acquire(blocking=False):
            return
        try:
            with self._online_lock:
                add = self._pending_adds.popleft()
            if add.session != self._get_session():
                # It is in the local catalog now, but its line is another one in this project.
                self._tell_refused(M.CATALOG_ADD_OTHER_PROJECT)
                return
            local = (
                self._find_local_product(add.item_id)
                if self._find_local_product is not None
                else None
            )
        finally:
            self._catalog_lock.release()
        if local is None:
            self._tell_refused(M.CATALOG_ADD_NO_APP)
            return
        if (add.number > 1 or add.name) and self._on_add_several is not None:
            self._on_add_several(local, add.segment, add.space, add.number, add.name)
        elif self._on_add_to_line is not None:
            self._on_add_to_line(local, add.segment, add.space)
        else:
            self._on_select(local, add.space)

    # --- full product index: build + flat cross-manufacturer search ------

    def _render_index_controls(self) -> None:
        """Status (while building: progress + cancel) on the line of the fetch button. The index is
        built automatically after 'fetch online catalog' — there is no separate build button."""
        if self._get_online_index_status is None or self._build_online_index is None:
            return
        imgui.same_line()
        if self._index_building:
            done, total = self._index_progress
            loading(
                "##index-building",
                S.ONLINE_INDEX_BUILDING.format(done=done, total=total or "?"),
            )
            imgui.same_line()
            if imgui.button(S.ONLINE_INDEX_CANCEL):
                self._index_cancel = True
            return
        status = self._get_online_index_status()
        if status.products:
            text = S.ONLINE_INDEX_STATUS.format(
                date=fetched_date(status.fetched_at),
                manufacturers=S.ONLINE_INDEX_MANUFACTURERS(status.manufacturers).format(
                    count=status.manufacturers
                ),
                products=S.ONLINE_INDEX_PRODUCTS(status.products).format(
                    count=status.products
                ),
            )
        else:
            text = S.ONLINE_INDEX_NONE
        # Beside the fetch button when it fits, else on its own line, wrapped (narrow screens).
        if not fits_beside(imgui.calc_text_size(text).x):
            imgui.new_line()
        imgui.push_style_color(
            imgui.Col_.text, imgui.get_style_color_vec4(imgui.Col_.text_disabled)
        )
        imgui.text_wrapped(text)
        imgui.pop_style_color()

    def _render_online_filters(self) -> None:
        """The market and the product language the products are shown for, with how many of the
        index's products that leaves; the row wraps on narrow screens. Nothing before the online
        catalog was fetched: there are no products to choose from."""
        filters = self._online_filters
        if filters is None:
            return
        status = self._get_online_index_status
        if status is not None and not status().products:
            return
        markets = filters.markets()
        if markets:
            locale = get_locale()
            names = [S.ONLINE_ALL_MARKETS]
            names += [m.name_in(locale) for m in markets]
            ids = [None, *(m.id for m in markets)]
            current = ids.index(filters.market) if filters.market in ids else 0
            imgui.align_text_to_frame_padding()
            imgui.text_unformatted(S.ONLINE_MARKET)
            imgui.same_line()
            imgui.set_next_item_width(px(180.0))
            changed, chosen = combo("##online_market", current, names)
            if changed:
                filters.set_market(ids[chosen])
            label = S.ONLINE_ONLY_PRODUCT_LANGUAGE.format(
                language=filters.product_language_name()
            )
            same_line_if_fits(checkbox_width(label))
        else:
            label = S.ONLINE_ONLY_PRODUCT_LANGUAGE.format(
                language=filters.product_language_name()
            )
        changed, only = checkbox(label, filters.only_product_language, centred=True)
        if changed:
            filters.set_only_product_language(only)
        counts = filters.counts()
        if counts is not None and counts[0] != counts[1]:
            text = S.ONLINE_FILTERED_COUNT.format(shown=counts[0], total=counts[1])
            # Beside the checkbox the text keeps the checkbox label's line.
            if fits_beside(imgui.calc_text_size(text).x):
                imgui.same_line()
            else:
                imgui.align_text_to_frame_padding()
            imgui.text_disabled(text)

    def _recompute_flat(self, query: str) -> None:
        """Refresh the cached flat search results for ``query`` (only called on query change)."""
        self._flat_query = query
        if not query or self._search_online_products is None:
            self._flat_results, self._flat_total, self._flat_hidden = [], 0, None
            return
        self._flat_results, self._flat_total, self._flat_hidden = (
            self._search_online_products(query, 300, self._search_shows_hidden)
        )

    def _render_flat_results(self, leaf_flags: int) -> None:
        """Flat cross-manufacturer product hits for the current query; double-click adds."""
        if self._get_online_index_status is not None:
            status = self._get_online_index_status()
            if not status.products:
                imgui.text_disabled(S.ONLINE_SEARCH_BUILD_HINT)
                return
        if not self._flat_results and not self._flat_hidden:
            imgui.text_disabled(S.ONLINE_NOTHING_FOUND)
            return
        if self._flat_total > len(self._flat_results):
            imgui.text_disabled(
                S.ONLINE_FLAT_CAPPED(self._flat_total).format(
                    shown=len(self._flat_results), total=self._flat_total
                )
            )
        elif self._flat_total:
            imgui.text_disabled(
                S.ONLINE_MATCH_COUNT(self._flat_total).format(count=self._flat_total)
            )
        if self._flat_hidden and self._render_hidden(self._flat_hidden, "search"):
            self._search_shows_hidden = True
            self._flat_query = None  # search again
        with self._online_lock:
            downloading = set(self._online_downloading)
        local = self._local_versions_by_order()
        locale = product_text_languages()
        for item in self._flat_results:
            label = _online_label(item, local, with_manufacturer=True, locale=locale)
            if item.id in downloading:
                self._note_selection(item)
                note = S.ONLINE_DOWNLOADING.format(name=item.name_in(locale))
                note_row(f"{note}##flat_{item.id}", leaf_flags)
                continue
            hint = _online_hint(item)
            self._render_online_row(f"{label}{hint}##flat_{item.id}", item, leaf_flags)

    def _local_versions_by_order(self) -> _LocalVersions:
        """Map manufacturer and lower-case order number to application versions in the local
        catalog, so online search hits can be marked as already imported. Built once per product
        list: the catalog returns the same one until it changes."""
        products = self._get_products()
        if self._local_versions[0] is products:
            return self._local_versions[1]
        out: _LocalVersions = {}
        for product in products:
            if product.order_number:
                key = (product.manufacturer_id, product.order_number.lower())
                out.setdefault(key, set()).add(product.application_version)
        self._local_versions = (products, out)
        return out

    def _run_build_index(self) -> None:
        """Fetch the full product index anew, or go on with an unfinished one. Runs inline on the
        online-fetch worker thread after the manufacturer list is fetched, so no separate
        button/thread is needed."""
        if self._build_online_index is None or self._index_building:
            return
        self._index_building = True
        self._index_cancel = False
        self._index_progress = (0, 0)
        try:
            self._build_online_index(
                self._on_build_progress, lambda: self._index_cancel
            )
            status = self._get_online_index_status
            if status is not None and not status().remaining:
                # The products of the manufacturers opened before are as old as the old index.
                with self._online_lock:
                    self._online_items = {}
        except Exception:
            self._online_error = True  # already logged by the plugin
        finally:
            self._index_building = False
            self._flat_query = (
                None  # force the flat search to recompute with the new data
            )

    def _on_build_progress(self, done: int, total: int) -> None:
        self._index_progress = (done, total)

    def _start_online_refresh(self) -> None:
        """Fetch the manufacturer list off the UI thread (urllib blocks)."""
        if self._online_loading or self._on_online_refresh is None:
            return
        self._online_loading = True
        self._online_error = False
        threading.Thread(target=self._fetch_online, daemon=True).start()

    def _fetch_online(self) -> None:
        if self._on_online_refresh is None:
            return
        try:
            self._on_online_refresh()
            with self._online_lock:
                self._online_items = {
                    mid: items
                    for mid, items in self._online_items.items()
                    if items is not None
                }
            self._online_shown = True
        except Exception:
            self._online_error = True
            self._online_loading = False
            return
        self._online_loading = False
        # Fetch the full product index right after it, so order-number search works across all
        # manufacturers without a separate button.
        self._run_build_index()
