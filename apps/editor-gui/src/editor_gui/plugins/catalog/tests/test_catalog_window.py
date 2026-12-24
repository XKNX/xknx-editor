"""What the catalog window shows is what gets added, exported or deleted: clicked and typed as a
user does, with a real project and catalog behind it."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from imgui_bundle import imgui

from editor_gui import atomic_file
from editor_gui.plugins.catalog.online_catalog import (
    OnlineCatalogError,
    OnlineCatalogHTTPError,
)
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.catalog.strings import S
from editor_gui.widgets.strings import S as WIDGET_S

from ._catalog_window import (
    BLACK,
    BLACK_ITEM,
    BLACK_ROW,
    NEW,
    OLD,
    WHITE,
    WHITE_ITEM,
    WHITE_NEW_ROW,
    WHITE_ROW,
    CatalogWindow,
    Version,
)
from .test_local_rows import context as context

ALL: tuple[Version, ...] = ((WHITE, OLD), (WHITE, NEW), (BLACK, OLD))
ROWS = {WHITE_ROW: (WHITE, OLD), WHITE_NEW_ROW: (WHITE, NEW), BLACK_ROW: (BLACK, OLD)}
SEARCH, ONLINE_SEARCH = "##catalog_search", "##online_search"
LINE, ROOM = "##catalog_add_line_top", "##catalog_add_space"
# The manufacturer, as the app's master data names it.
GIRA = "GIRA Giersiepen"
ADD = S.CATALOG_DETAIL_ADD


@pytest.fixture
def empty(
    context: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[CatalogWindow]:
    """The window with an empty local catalog, and a project with the lines 1.1 and 1.2, a kitchen
    and a hall."""
    window = CatalogWindow(monkeypatch, tmp_path)
    project = window.project
    area = next(a for a in project.get_areas() if a.area_number == 1)
    project.create_line(area.id, 2, medium_type="MT-0")
    building = project.get_space_tree()[0].id
    for name in ("Kitchen", "Hall"):
        project.create_space(building, "Room", name)
    yield window
    project.close()


@pytest.fixture
def window(empty: CatalogWindow) -> CatalogWindow:
    """The window with every product in the local catalog, listed."""
    empty.provide(*ALL)
    empty.click(GIRA)
    return empty


def _line(window: CatalogWindow, address: str) -> str:
    """The text of a line, as the picker and "Add to" list it."""
    return next(
        text
        for _segment, text in window.project.segment_choices()
        if text.startswith(address)
    )


def _room(name: str) -> str:
    return f"Building / {name}"


def _place(window: CatalogWindow, line: str, room: str) -> None:
    window.pick(LINE, _line(window, line))
    texts = window.plugin._space_options()  # pyright: ignore[reportPrivateUsage]
    window.pick(ROOM, next(text for _id, text in texts if text.endswith(room)))


def _open_project(window: CatalogWindow, name: str) -> None:
    window.project.new(window.folder / f"{name}.xknx")


# -- add ---------------------------------------------------------------------


@pytest.mark.parametrize("row", ROWS)
@pytest.mark.parametrize("way", ["double click", "button", "menu"])
def test_the_product_shown_is_added_where_shown(
    window: CatalogWindow, way: str, row: str
) -> None:
    assert window.listed() == [GIRA, BLACK_ROW, WHITE_NEW_ROW, WHITE_ROW]
    # The menu's line is neither the one chosen nor the one "Automatic" takes.
    _place(window, "1.1" if way == "menu" else "1.2", "Kitchen")
    if way == "double click":
        window.double_click(row)
    elif way == "button":
        window.click(row)
        assert window.devices() == []
        window.click(ADD)
    else:
        window.menu(row, S.CATALOG_ADD_TO, _line(window, "1.2"))
    assert window.devices() == [(*ROWS[row], "1.2", "Kitchen")]
    assert window.told == []


def test_a_filtered_list_adds_the_row_clicked(window: CatalogWindow) -> None:
    window.search(SEARCH, "v2.2")
    (row,) = window.listed()
    window.double_click(row)
    window.search(SEARCH, "5192 01")
    (row,) = window.listed()
    window.menu(row, S.CATALOG_ADD_TO, _line(window, "1.2"))
    assert window.devices() == [
        (WHITE, NEW, "1.1", None),
        (BLACK, OLD, "1.2", None),
    ]


@pytest.mark.parametrize(("row", "other"), [(WHITE_ROW, "Black"), (BLACK_ROW, "White")])
def test_the_button_adds_the_product_whose_details_show(
    window: CatalogWindow, row: str, other: str
) -> None:
    window.click(row)
    # The search hides its row, not its details.
    window.search(SEARCH, other)
    assert row not in " ".join(window.listed())
    assert window.shows(ROWS[row][0])
    window.click(ADD)
    assert window.devices() == [(*ROWS[row], "1.1", None)]


def test_a_product_imported_above_the_selected_one_is_not_added(
    empty: CatalogWindow,
) -> None:
    empty.provide((WHITE, OLD))
    empty.click(GIRA)
    empty.click(WHITE_ROW)
    empty.provide(*ALL)
    assert empty.listed() == [GIRA, BLACK_ROW, WHITE_NEW_ROW, WHITE_ROW]
    empty.click(ADD)
    assert empty.devices() == [(WHITE, OLD, "1.1", None)]


def test_a_product_deleted_elsewhere_is_not_selected_any_more(
    window: CatalogWindow,
) -> None:
    window.click(WHITE_ROW)
    assert window.shows(WHITE)
    # As an MCP client does.
    window.catalog.delete_product(WHITE, OLD)
    assert not window.shows(WHITE)
    window.click(ADD)
    assert window.devices() == [] and window.told == []


def test_the_selection_stays_while_the_catalog_is_in_use(
    window: CatalogWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    window.click(WHITE_ROW)

    class InUse:
        def acquire(self, blocking: bool = True) -> bool:
            assert not blocking
            return False

    with monkeypatch.context() as patch:
        patch.setattr(window.catalog, "_io_lock", InUse())
        patch.setattr(window.plugin._panel, "_catalog_lock", InUse())  # pyright: ignore[reportPrivateUsage]
        assert window.shows(S.LOCAL_EMPTY)
    assert window.shows(WHITE)


def test_a_deleted_line_and_room_are_not_chosen_any_more(window: CatalogWindow) -> None:
    project = window.project
    _place(window, "1.2", "Hall")
    area = next(a for a in project.get_areas() if a.area_number == 1)
    line = next(ln for ln in project.get_lines(area.id) if ln.line_number == 2)
    room = project.device_target_space
    assert room is not None
    project.remove_line(line.id)
    project.remove_space(room)
    assert window.shows(S.CATALOG_ADD_LINE_AUTO)
    assert window.shows(S.CATALOG_ADD_SPACE_NONE)
    # New ones get the ids of the deleted ones, and were never chosen.
    project.create_line(area.id, 3, medium_type="MT-0")
    project.create_space(project.get_space_tree()[0].id, "Room", "Bath")
    assert window.shows(S.CATALOG_ADD_LINE_AUTO)
    assert window.shows(S.CATALOG_ADD_SPACE_NONE)
    window.double_click(BLACK_ROW)
    assert window.devices() == [(BLACK, OLD, "1.1", None)]


# -- delete ------------------------------------------------------------------


@pytest.mark.parametrize("row", ROWS)
def test_only_the_product_asked_about_is_deleted(
    window: CatalogWindow, row: str
) -> None:
    window.menu(row, S.CONTEXT_DELETE)
    assert window.shows(S.DELETE_CONFIRM)
    window.click(S.BTN_CANCEL)
    window.work()
    assert window.versions() == set(ALL)
    window.menu(row, S.CONTEXT_DELETE)
    window.click(S.CONTEXT_DELETE)
    # Nothing is gone before the worker runs, which is told.
    assert window.versions() == set(ALL)
    name = row.split()[0]
    assert window.shows(S.DELETING.format(name=name))
    window.work()
    assert window.versions() == set(ALL) - {ROWS[row]}
    assert row not in window.listed()
    assert window.notices == [S.DELETE_OK.format(name=name)]


def test_escape_deletes_nothing(window: CatalogWindow) -> None:
    window.menu(WHITE_ROW, S.CONTEXT_DELETE)
    window.key(imgui.Key.escape)
    window.work()
    assert not window.shows(S.DELETE_CONFIRM)
    assert window.versions() == set(ALL)


def test_the_question_counts_the_devices_that_lose_their_product(
    window: CatalogWindow,
) -> None:
    window.double_click(WHITE_NEW_ROW)
    window.double_click(WHITE_NEW_ROW)
    window.double_click(WHITE_ROW)
    # The black one has the program too, so the white one's device keeps it.
    window.menu(WHITE_ROW, S.CONTEXT_DELETE)
    assert not any("open project" in text for text in window.texts)
    window.click(S.BTN_CANCEL)
    window.menu(WHITE_NEW_ROW, S.CONTEXT_DELETE)
    assert window.shows(S.DELETE_AFFECTED(2).format(count=2))
    window.click(S.CONTEXT_DELETE)
    window.work()
    # The devices stay in the project, two of them without their program.
    assert len(window.devices()) == 3
    assert len(window.project.unloaded_devices) == 2
    assert len(window.project.devices) == 1


@pytest.mark.parametrize("change", ["device added", "other project"])
def test_the_question_is_asked_again_when_it_concerns_other_devices(
    window: CatalogWindow, change: str
) -> None:
    one, two = (S.DELETE_AFFECTED(n).format(count=n) for n in (1, 2))
    window.double_click(WHITE_NEW_ROW)
    other = window.folder / "A.xknx"
    if change == "other project":
        window.project.save_as(window.folder / "copy.xknx")
        window.double_click(WHITE_NEW_ROW)
        window.menu(WHITE_NEW_ROW, S.CONTEXT_DELETE)
        assert window.shows(two)
        window.project.open(other)
        expected = one
    else:
        window.menu(WHITE_NEW_ROW, S.CONTEXT_DELETE)
        assert window.shows(one)
        product = next(
            p for p in window.catalog.get_products() if p.hardware2program_ref_id == NEW
        )
        window.plugin._on_select(product)  # pyright: ignore[reportPrivateUsage]
        expected = two
    window.click(S.CONTEXT_DELETE)
    window.work()
    assert window.shows(expected) and window.versions() == set(ALL)
    window.click(S.CONTEXT_DELETE)
    window.work()
    assert window.versions() == set(ALL) - {(WHITE, NEW)}


# -- export ------------------------------------------------------------------


def _exported(window: CatalogWindow, path: Path) -> set[Version]:
    folder = window.folder / "again"
    folder.mkdir()
    catalog = CatalogService(folder / "c.xknxcatalog")
    catalog.import_knxprod(path)
    return {
        (p.product_ref_id, p.hardware2program_ref_id) for p in catalog.get_products()
    }


@pytest.mark.parametrize("row", ROWS)
def test_the_exported_file_holds_the_product_shown(
    window: CatalogWindow, row: str
) -> None:
    dest = window.folder / "out.knxprod"
    window.menu(row, S.CONTEXT_EXPORT_KNXPROD)
    order = "5192 01" if row == BLACK_ROW else "5192 00"
    assert window.suggested == f"{order}.knxprod" and not dest.exists()
    window.save_as(dest)
    assert ROWS[row] in _exported(window, dest)
    assert window.notices == [S.EXPORT_KNXPROD_OK.format(name=row.split()[0])]
    assert window.told == []


def test_each_product_is_exported_from_its_own_file(empty: CatalogWindow) -> None:
    empty.provide((WHITE, OLD))
    empty.provide((WHITE, NEW))
    empty.click(GIRA)
    dest = empty.folder / "out.knxprod"
    empty.menu(WHITE_NEW_ROW, S.CONTEXT_EXPORT_KNXPROD)
    empty.save_as(dest)
    assert _exported(empty, dest) == {(WHITE, NEW)}


def test_a_file_without_the_product_shown_is_not_exported(empty: CatalogWindow) -> None:
    # The program of both colours is read from the file it came with first.
    empty.provide((WHITE, OLD))
    empty.provide((BLACK, OLD))
    empty.click(GIRA)
    dest = empty.folder / "out.knxprod"
    empty.menu(BLACK_ROW, S.CONTEXT_EXPORT_KNXPROD)
    empty.save_as(dest)
    assert not dest.exists() and empty.notices == []
    assert empty.told == [S.EXPORT_KNXPROD_UNAVAILABLE.format(name="Black")]


def test_a_canceled_export_writes_nothing(window: CatalogWindow) -> None:
    before = set(window.folder.iterdir())
    window.menu(WHITE_ROW, S.CONTEXT_EXPORT_KNXPROD)
    window.save_as(None)
    assert set(window.folder.iterdir()) == before
    assert window.notices == window.told == []


def test_an_export_that_fails_midway_leaves_the_file_as_it_was(
    window: CatalogWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = window.folder / "out"
    folder.mkdir()
    dest = folder / "mine.knxprod"
    dest.write_bytes(b"an earlier export")
    window.menu(WHITE_ROW, S.CONTEXT_EXPORT_KNXPROD)

    def full(path: Path, data: bytes) -> int:
        with path.open("wb") as file:
            file.write(data[:1000])
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(Path, "write_bytes", full)
        window.save_as(dest)
    assert dest.read_bytes() == b"an earlier export"
    assert list(folder.iterdir()) == [dest]
    assert window.told == [
        S.EXPORT_KNXPROD_FAILED.format(name="White", error="disk full")
    ]
    # The next try works.
    window.menu(WHITE_ROW, S.CONTEXT_EXPORT_KNXPROD)
    window.save_as(dest)
    assert (WHITE, OLD) in _exported(window, dest)


def test_an_export_to_a_folder_that_is_not_there_is_told(
    window: CatalogWindow,
) -> None:
    dest = window.folder / "gone" / "out.knxprod"
    window.menu(WHITE_ROW, S.CONTEXT_EXPORT_KNXPROD)
    window.save_as(dest)
    assert not dest.parent.exists()
    (told,) = window.told
    assert told.startswith(S.EXPORT_KNXPROD_FAILED.format(name="White", error=""))
    assert window.notices == []


def test_a_file_is_written_through_a_link(tmp_path: Path) -> None:
    target, link = tmp_path / "target", tmp_path / "link"
    target.write_bytes(b"old")
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("no links here")
    atomic_file.write_whole(link, b"new")
    assert link.is_symlink() and target.read_bytes() == b"new"


# -- online catalog ----------------------------------------------------------


@pytest.fixture
def online(empty: CatalogWindow) -> CatalogWindow:
    """The Online tab with the catalog fetched."""
    empty.click(S.TAB_ONLINE)
    empty.click(S.BTN_ONLINE_CATALOG)
    empty.work()
    return empty


W_ONLINE, B_ONLINE = "White  (5192 00)", "Black  (5192 01)"


def _browse(online: CatalogWindow) -> None:
    online.click("Gira  (M-0008)")
    online.work()
    for section in ("Dark", "Light"):
        online.click(section)


def test_the_online_products_are_listed_by_manufacturer_and_section(
    online: CatalogWindow,
) -> None:
    assert online.listed() == ["Acme  (M-0009)", "Gira  (M-0008)"]
    online.click("Gira  (M-0008)")
    online.work()
    assert online.listed() == ["Acme  (M-0009)", "Gira  (M-0008)", "Dark", "Light"]
    online.click("Light")
    assert online.listed()[-1] == W_ONLINE
    online.click("Dark")
    assert online.listed()[2:] == ["Dark", B_ONLINE, "Light", W_ONLINE]


@pytest.mark.parametrize(
    ("text", "found"),
    [
        ("519201", [f"{B_ONLINE}  - Gira"]),
        ("gira white", [f"{W_ONLINE}  - Gira"]),
        ("acme", ["Relay  (R1)  - Acme"]),
        ("nothing", []),
    ],
)
def test_the_online_search_shows_what_matches(
    online: CatalogWindow, text: str, found: list[str]
) -> None:
    online.search(ONLINE_SEARCH, text)
    assert online.listed() == found
    count = S.ONLINE_MATCH_COUNT(1).format(count=1) if found else S.ONLINE_NO_PRODUCTS
    assert online.shows(count)


@pytest.mark.parametrize("way", ["double click", "button", "menu"])
@pytest.mark.parametrize("local", [(), ((WHITE, OLD),), ((BLACK, OLD),)])
def test_the_online_product_shown_is_added(
    online: CatalogWindow, way: str, local: tuple[Version, ...]
) -> None:
    # The other colour has the same program, and may be in the local catalog already.
    if local:
        online.provide(*local)
    _browse(online)
    _place(online, "1.1" if way == "menu" else "1.2", "Hall")
    row = next(r for r in online.listed() if r.startswith(B_ONLINE))
    if way == "double click":
        online.double_click(row)
    elif way == "button":
        online.click(row)
        online.click(ADD)
    else:
        online.menu(row, S.CATALOG_ADD_TO, _line(online, "1.2"))
    online.work()
    assert online.online.asked == ([] if (BLACK, OLD) in local else [BLACK_ITEM])
    assert online.devices() == [(BLACK, OLD, "1.2", "Hall")]
    assert online.told == []


def test_the_button_does_not_add_an_online_product_that_is_not_shown(
    online: CatalogWindow,
) -> None:
    _browse(online)
    online.click(W_ONLINE)
    online.search(ONLINE_SEARCH, "black")
    online.click(ADD)
    online.work()
    assert online.devices() == [] and online.online.asked == []
    # Shown again, it is still the one selected.
    online.search(ONLINE_SEARCH, "white")
    online.click(ADD)
    online.work()
    assert online.devices() == [(WHITE, OLD, "1.1", None)]


def test_download_only_fills_the_local_catalog(online: CatalogWindow) -> None:
    _browse(online)
    online.menu(W_ONLINE, S.ONLINE_DOWNLOAD)
    assert online.listed()[-1] == S.ONLINE_DOWNLOADING.format(name="White")
    online.work()
    assert online.versions() == {(WHITE, OLD)} and online.devices() == []
    assert online.listed()[-1] == f"{W_ONLINE}  {S.ONLINE_ALREADY_IMPORTED}"


@pytest.mark.parametrize(
    ("error", "says"),
    [
        (OnlineCatalogError("no route"), [S.ONLINE_FAILED, "no route"]),
        (OnlineCatalogHTTPError("server broke", 503), ["server broke"]),
        (
            OnlineCatalogHTTPError("refused", 403),
            [S.ONLINE_NOT_DOWNLOADABLE, "refused"],
        ),
    ],
)
def test_a_failed_download_tells_why_and_can_be_tried_again(
    online: CatalogWindow, error: Exception, says: list[str]
) -> None:
    _browse(online)
    online.online.error = error
    online.double_click(W_ONLINE)
    online.work()
    online.frame()
    assert online.texts[-len(says) :] == says
    online.click(WIDGET_S.OK)
    assert online.devices() == [] and online.versions() == set()

    online.online.error = None
    online.double_click(W_ONLINE)
    online.work()
    assert online.devices() == [(WHITE, OLD, "1.1", None)]


def test_a_downloaded_file_that_cannot_be_read_is_told(online: CatalogWindow) -> None:
    _browse(online)
    online.online.products[WHITE_ITEM] = b"no archive"
    online.double_click(W_ONLINE)
    online.work()
    online.frame()
    # Not blamed on a missing plug-in or the connection.
    assert S.ONLINE_NOT_DOWNLOADABLE not in online.texts
    assert S.ONLINE_FAILED not in online.texts
    online.click(WIDGET_S.OK)
    assert online.devices() == [] and online.versions() == set()


def test_an_online_catalog_that_is_not_reachable_can_be_fetched_later(
    empty: CatalogWindow,
) -> None:
    empty.click(S.TAB_ONLINE)
    empty.online.error = OnlineCatalogError("no route")
    empty.click(S.BTN_ONLINE_CATALOG)
    empty.work()
    assert empty.shows(S.ONLINE_FAILED) and empty.listed() == []
    empty.online.error = None
    empty.click(S.BTN_ONLINE_CATALOG)
    empty.work()
    assert not empty.shows(S.ONLINE_FAILED)
    # The products of one manufacturer fail alone, until fetched again.
    empty.online.error = OnlineCatalogError("no route")
    empty.click("Gira  (M-0008)")
    empty.work()
    assert empty.shows(S.ONLINE_FAILED)
    empty.online.error = None
    empty.click(S.BTN_ONLINE_CATALOG)
    empty.work()
    empty.work()
    assert empty.listed()[-2:] == ["Dark", "Light"]


def test_missing_products_that_cannot_be_fetched_are_told(
    window: CatalogWindow,
) -> None:
    window.double_click(WHITE_NEW_ROW)
    window.menu(WHITE_NEW_ROW, S.CONTEXT_DELETE)
    window.click(S.CONTEXT_DELETE)
    window.work()
    fetch = S.MISSING_APPS_FETCH(1).format(count=1)
    window.online.error = OnlineCatalogError("no route")
    window.click(fetch)
    assert window.shows(S.MISSING_APPS_FETCHING)
    window.work()
    window.frame()
    assert window.texts[-2:] == [S.ONLINE_FAILED, "no route"]
    window.click(WIDGET_S.OK)
    window.click(fetch)


# -- another project ---------------------------------------------------------


def test_nothing_is_added_to_a_project_opened_during_a_download(
    online: CatalogWindow,
) -> None:
    _browse(online)
    online.double_click(W_ONLINE)
    _open_project(online, "B")
    online.work()
    assert online.devices() == []
    assert online.told == [S.CATALOG_ADD_OTHER_PROJECT]


@pytest.mark.parametrize("dialog", [S.CONTEXT_DELETE, S.CONTEXT_EXPORT_KNXPROD])
def test_nothing_is_added_to_a_project_opened_during_a_dialog(
    window: CatalogWindow, dialog: str
) -> None:
    window.click(BLACK_ROW)
    window.menu(WHITE_ROW, dialog)
    _open_project(window, "B")
    if dialog == S.CONTEXT_DELETE:
        window.click(S.CONTEXT_DELETE)
    else:
        window.save_as(window.folder / "out.knxprod")
        assert (WHITE, OLD) in _exported(window, window.folder / "out.knxprod")
    window.work()
    assert window.devices() == []
    # The line and the room chosen before are not those of this project.
    assert window.shows(S.CATALOG_ADD_LINE_AUTO)
