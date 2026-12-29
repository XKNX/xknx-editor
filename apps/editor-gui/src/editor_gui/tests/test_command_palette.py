"""The command palette lists devices, building parts, functions and group addresses as their lists
name them, each setting where it is, and finds them by any of their words. It compares each entry
once with what is typed, not in every frame."""

from __future__ import annotations

import itertools
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.app import palette, palette_search
from editor_gui.app.palette_places import recent_items
from editor_gui.app.palette_search import PaletteItem, PaletteSearch
from editor_gui.classic import KnxGuiApp
from editor_gui.plugins.keyring.strings import S as KEYRING_S
from editor_gui.plugins.project.tests.device_config_copy_paste_support import (
    _add,
    _fixture,
)
from editor_gui.settings_window import SettingsWindow
from editor_gui.strings import S, set_locale
from editor_gui.widgets.tests._tree_input import input_context
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.settings_model import Setting, SettingsModel, SettingsPage, matches


@pytest.fixture
def project(tmp_path: Path) -> Iterator[ProjectService]:
    """Two floors with a kitchen each, a function, two devices and two group addresses."""
    catalog = CatalogService(tmp_path / "c.xknxcatalog")
    catalog.import_knxprod(_fixture())
    service = ProjectService(catalog)
    service.set_logger(Logger(LogService(), "project"))
    service.new(tmp_path / "p.xknx")
    _add(service, catalog, "Dimmer")
    _add(service, catalog, "")
    house = service.create_space(None, "Building", "Villa")
    ground = service.create_space(house, "Floor", "Ground")
    upper = service.create_space(house, "Floor", "Upper")
    kitchen = service.create_space(ground, "Room", "Kitchen")
    other = service.create_space(upper, "Room", "Kitchen")
    assert kitchen is not None and other is not None
    service.set_space_number(kitchen, "0.12")
    service.create_function(other, "FT-1", "Lamp")
    service.create_group_address("1/2/3", "Kitchen on/off")
    service.create_group_address("1/2/4")
    yield service
    service.close()


class _App(palette.PaletteMixin):
    """The palette of the project ``service`` with the commands ``commands``."""

    def __init__(self, service: Any, commands: list[PaletteItem] | None = None) -> None:
        self._project_service = service
        self.commands = commands or []
        self._palette_search = PaletteSearch()
        self._palette_project_items = ((-1, -1, ""), [])
        self._open_palette()

    def _palette_app(self) -> list[PaletteItem]:
        return list(self.commands)

    def items(self) -> list[PaletteItem]:
        return self._palette_project()

    def type(self, text: str) -> None:
        self._palette_query = text

    def find(self) -> palette_search.PaletteMatches:
        """What a frame shows."""
        return self._palette_search.find(
            self._palette_query, self._palette_app(), self._palette_project(), 60
        )

    def labels(self) -> list[str]:
        return [item.label for item in self.find().rows]


def _item(items: list[PaletteItem], label: str, where: str = "") -> PaletteItem:
    (item,) = [i for i in items if i.label == label and where in i.where]
    return item


def test_the_project_is_named_as_in_its_lists(project: ProjectService) -> None:
    items = _App(project).items()
    unnamed = project.devices[1].display_name
    assert [(item.label, item.where) for item in items] == [
        ("1.1.1  Dimmer", "Device"),
        # An unnamed device shows its product, as in the topology.
        (f"1.1.2  {unnamed}", "Device"),
        (items[2].label, "Buildings"),
        ("Villa", "Buildings"),
        ("Ground", "Villa"),
        ("Kitchen (0.12)", "Villa > Ground"),
        ("Upper", "Villa"),
        ("Kitchen", "Villa > Upper"),
        ("ƒ Lamp  [Switchable Light]", "Villa > Upper > Kitchen"),
        ("1/2/3  Kitchen on/off", "Group Address"),
        ("1/2/4", "Group Address"),
    ]


def test_choosing_an_entry_of_the_project_shows_it(project: ProjectService) -> None:
    items = _App(project).items()
    _item(items, "1.1.1  Dimmer").action()
    selected = project.selected_device
    assert selected is not None and selected.name == "Dimmer"
    assert project.take_focus_editor()
    _item(items, "1/2/3  Kitchen on/off").action()
    ga = project.take_requested_group_address()
    assert ga is not None
    shown = project.get_group_address(ga)
    assert shown is not None and shown.address == "1/2/3"
    assert project.take_focus_group_addresses()
    assert not project.take_focus_buildings()

    _item(items, "Kitchen", "Upper").action()
    kind, ident = project.take_requested_building_element() or ("", 0)
    room = project.find_space(ident)
    assert kind == "space" and room is not None and room.functions
    assert project.take_focus_buildings()
    _item(items, "ƒ Lamp  [Switchable Light]").action()
    assert project.take_requested_building_element() == (
        "function",
        room.functions[0].id,
    )
    assert project.take_focus_buildings()


def test_an_entry_deleted_meanwhile_does_nothing(project: ProjectService) -> None:
    items = _App(project).items()
    project.remove_device(project.devices[0].node_id)
    project.remove_group_address(project.group_addresses[0].id)
    lamp = project.get_space_tree()[1].children[1].children[0].functions[0]
    project.remove_function(lamp.id)
    project.remove_space(project.get_space_tree()[1].id)
    project.selected_device = None
    for label in ("1.1.1  Dimmer", "1/2/3  Kitchen on/off", "Kitchen (0.12)"):
        _item(items, label).action()
    _item(items, "ƒ Lamp  [Switchable Light]").action()
    assert project.selected_device is None
    assert not project.take_focus_editor()
    assert project.take_requested_group_address() is None
    assert not project.take_focus_group_addresses()
    assert project.take_requested_building_element() is None
    assert not project.take_focus_buildings()


def test_the_project_entries_are_built_again_only_after_a_change(
    project: ProjectService,
) -> None:
    app = _App(project)
    first = app.items()
    assert app.items() is first
    project.set_device_description(project.devices[0].node_id, "", "In the cabinet")
    changed = app.items()
    assert changed is not first
    assert changed[0].description == "In the cabinet"
    # The devices built anew (another product language).
    project.refresh_catalog_resolution(rebuild=True)
    assert app.items() is not changed


@contextmanager
def _counted(monkeypatch: pytest.MonkeyPatch) -> Iterator[Counter[str]]:
    """How often each text was compared with what is typed."""
    real: Callable[..., Any] = palette_search._compare  # pyright: ignore[reportPrivateUsage]
    counts: Counter[str] = Counter()

    def compare(words: Any, texts: Any) -> Any:
        counts.update(texts.all)
        return real(words, texts)

    with monkeypatch.context() as patch:
        patch.setattr(palette_search, "_compare", compare)
        yield counts


def test_a_key_typed_compares_each_entry_once(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = _App(project, [PaletteItem("Undo", "Edit", lambda: None)])
    total = len(app.items()) + 1
    with _counted(monkeypatch) as counts:
        for _ in range(3):
            app.find()
        assert not counts
        for text in ("k", "ki", "ki", "kit"):
            changed = text != app._palette_query  # pyright: ignore[reportPrivateUsage]
            counts.clear()
            app.type(text)
            for _ in range(5):
                assert app.find().rows
            assert len(counts) == (total if changed else 0)
            assert set(counts.values()) <= {1}
        # Another thread holds the project for a moment: what it lists is not compared again.
        counts.clear()
        monkeypatch.setattr(app, "_palette_project", list)
        assert app.find().rows == []
        monkeypatch.undo()
    with _counted(monkeypatch) as counts:
        assert app.find().rows
        assert not counts


def test_changes_show_at_once(project: ProjectService) -> None:
    app = _App(project)
    app.type("kitchen")
    before = app.labels()
    ga = project.create_group_address("1/2/5", "Kitchen blind")
    assert ga is not None
    # Behind the others named so, before the function in a kitchen.
    assert before[-1].startswith("ƒ Lamp")
    assert app.labels() == [*before[:-1], "1/2/5  Kitchen blind", before[-1]]
    project.undo()
    assert app.labels() == before
    # A new name of the same number of entries.
    room = next(i for i in range(1, 50) if (s := project.find_space(i)) and s.number)
    project.rename_space(room, "Larder")
    assert app.labels() == [label for label in before if "0.12" not in label]
    app.type("larder")
    assert app.labels() == ["Larder (0.12)"]


def test_another_project_and_language_show_at_once(
    project: ProjectService, tmp_path: Path
) -> None:
    app = _App(project)
    app.type("lamp")
    assert app.labels() == ["ƒ Lamp  [Switchable Light]"]
    set_locale("de")
    try:
        (german,) = app.labels()
        assert german.startswith("ƒ Lamp  [") and "Switchable" not in german
    finally:
        set_locale("en")
    project.new(tmp_path / "other.xknx")
    assert app.labels() == []
    project.create_group_address("1/1/1", "Lamp")
    assert app.labels() == ["1/1/1  Lamp"]


def test_a_command_shows_as_long_as_it_can_run() -> None:
    app = _App(SimpleNamespace(is_open=False))
    ran: list[str] = []
    undo = PaletteItem("Undo", "Edit", lambda: ran.append("undo"))
    redo = PaletteItem("Redo", "Edit", lambda: ran.append("redo"))
    app.type("edit")
    assert app.labels() == []
    app.commands = [undo]
    assert app.labels() == ["Undo"]
    app.commands = [redo]
    assert app.labels() == ["Redo"]
    # The same row with something else to run.
    app.commands = [redo._replace(action=lambda: ran.append("new"))]
    app.find().rows[0].action()
    assert ran == ["new"]


def _entries(*names: str) -> list[PaletteItem]:
    """``"name|description"`` each."""
    return [
        PaletteItem(label, "Here", lambda: None, description=description)
        for label, _, description in (name.partition("|") for name in names)
    ]


def test_what_only_a_description_finds_comes_last() -> None:
    commands = _entries("Lamp test", "Blind|lamp behind it")
    project = _entries("Fan|Beside the LAMP", "Hall lamp|lamp", "Socket")
    search = PaletteSearch()
    assert [i.label for i in search.find("lamp", commands, project, 9).rows] == [
        "Lamp test",
        "Hall lamp",
        "Blind",
        "Fan",
    ]
    # A word in the name and one in the description.
    assert [i.label for i in search.find("beside fan", commands, project, 9).rows] == [
        "Fan"
    ]
    assert search.find("beside hall", commands, project, 9).rows == []


def _place(label: str, where: str) -> PaletteItem:
    return PaletteItem(label, where, lambda: None)


def _rows(query: str, *commands: PaletteItem, project: tuple[PaletteItem, ...] = ()):
    found = PaletteSearch().find(query, commands, project, 9).rows
    return [(item.label, item.where) for item in found]


def test_the_name_typed_comes_first_then_names_then_places() -> None:
    described = PaletteItem("Fan", "Device", lambda: None, description="Kitchen")
    commands = (
        described,
        _place("Lamp", "Villa > Kitchen"),
        _place("Kitchenette", "Villa"),
    )
    project = (
        _place("Socket", "Kitchen"),
        _place("Old kitchen", "Villa"),
        _place("Kitchen", "Villa"),
    )
    assert _rows("kitchen", *commands, project=project) == [
        ("Kitchen", "Villa"),
        ("Kitchenette", "Villa"),
        ("Old kitchen", "Villa"),
        ("Lamp", "Villa > Kitchen"),
        ("Socket", "Kitchen"),
        ("Fan", "Device"),
    ]


def test_each_word_counts_for_the_order() -> None:
    commands = (
        _place("Show All", "View > Window"),
        _place("Window to show", "View"),
        _place("Show Window", "KNX Secure"),
    )
    # Not the name in this order, but both words are in it.
    assert _rows("window show", *commands) == [
        ("Window to show", "View"),
        ("Show Window", "KNX Secure"),
        ("Show All", "View > Window"),
    ]
    assert _rows("  SHOW   window ", *commands)[0] == ("Show Window", "KNX Secure")
    # A word of the place still finds one of several of the same name.
    assert _rows("show secure", *commands) == [("Show Window", "KNX Secure")]


@pytest.mark.parametrize(
    ("typed", "label"),
    [
        # The ellipsis of an item that opens a dialog is not typed.
        ("settings", "Settings…"),
        ("settings…", "Settings…"),
        ("1/2/5 blind", "1/2/5  Blind"),
        # Longer when its case is ignored.
        ("strasse", "Straße"),
        ("GERÄT", "Gerät"),
    ],
)
def test_a_name_typed_in_full_is_found_as_it_is_written(typed: str, label: str) -> None:
    other = _place(f"More {label}", "Here")
    assert _rows(typed, other, _place(label, "Here"))[0] == (label, "Here")


def test_nothing_typed_keeps_the_order() -> None:
    commands = (_place("Undo", "Edit"), PaletteItem("A", "", list, description="b"))
    project = (_place("Kitchen", "Villa"),)
    assert [label for label, _ in _rows(" ", *commands, project=project)] == [
        "Undo",
        "A",
        "Kitchen",
    ]


def test_show_window_in_german_is_the_one_of_knx_secure() -> None:
    """ "Alle anzeigen" is in the menu "Fenster", so it has both words of "Fenster anzeigen" too."""
    set_locale("de")
    try:
        commands = (
            _place(S.MENU_SHOW_ALL, f"{S.MENU_VIEW} > {S.MENU_PANELS}"),
            _place(KEYRING_S.MENU_SHOW_WINDOW, KEYRING_S.MENU_KEYRING),
        )
        shown = [label for label, _ in _rows("fenster anzeigen", *commands)]
        assert shown == [KEYRING_S.MENU_SHOW_WINDOW, S.MENU_SHOW_ALL]
    finally:
        set_locale("en")


def test_many_names_in_the_project_do_not_push_out_the_commands() -> None:
    commands = [_place("Topology", "Window"), _place("Show Window", "KNX Secure")]
    project = [_place(f"Window contact {i}", "Group Address") for i in range(9)]
    project.append(_place("Window", "Villa"))
    rows, more = PaletteSearch().find("window", commands, project, 5)
    assert [item.label for item in rows] == [
        "Window",
        "Show Window",
        "Window contact 0",
        "Window contact 1",
        "Topology",
    ]
    assert more == 7


@pytest.mark.parametrize("query", ["", "lamp"])
def test_it_counts_what_is_not_shown(query: str) -> None:
    commands = _entries("Lamp 1", "Lamp 2")
    project = _entries("Lamp 3|lamp", "Four lamp", "Lamp 5")
    search = PaletteSearch()
    rows, more = search.find(query, commands, project, 3)
    assert [i.label for i in rows] == ["Lamp 1", "Lamp 2", "Lamp 3"]
    assert more == 2
    assert search.find(query, commands, project, 5).more == 0
    assert search.find("four", commands, project, 3).more == 0


class _Screen:
    """The palette drawn on a screen ``width`` pixels wide. ``texts`` has the texts of its list in
    the last frame, each with where it was drawn."""

    def __init__(
        self, app: _App, width: float, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        self.app = app
        self.texts: list[tuple[str, float, float, float]] = []
        imgui.get_io().display_size = imgui.ImVec2(width, 700)
        for name in ("text", "text_disabled"):
            monkeypatch.setattr(imgui, name, self._noted(getattr(imgui, name)))

    def _noted(self, real: Callable[[str], None]) -> Callable[[str], None]:
        def text(value: str) -> None:
            real(value)
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            self.texts.append((value, low.x, high.x, low.y))

        return text

    def frames(self, count: int = 3) -> None:
        for _ in range(count):
            imgui.get_io().delta_time = 1 / 60
            self.texts.clear()
            imgui.new_frame()
            self.app._render_command_palette()  # pyright: ignore[reportPrivateUsage]
            imgui.end_frame()

    def type(self, text: str) -> None:
        self.frames()
        imgui.get_io().add_input_characters_utf8(text)
        self.frames()

    def key(self, key: imgui.Key) -> None:
        for down in (True, False):
            imgui.get_io().add_key_event(key, down)
            self.frames(1)
        self.frames(1)

    @property
    def window(self) -> Any:
        """The list in the palette."""
        return next(
            w for w in imgui.get_current_context().windows if "cmd_list" in w.name
        )

    def check_texts_fit(self, width: float) -> None:
        popup = self.window.parent_window
        assert popup.pos.x >= 0 and popup.pos.x + popup.size.x <= width
        inner = self.window.inner_rect
        assert self.texts
        for text, left, right, _ in self.texts:
            assert inner.min.x <= left and right <= inner.max.x, text

    def shown(self) -> list[str]:
        return [text for text, *_ in self.texts]


_LONG = "Room with a name that is much longer than a phone is wide, and longer"


@pytest.mark.parametrize("width", [1000, 375])
def test_every_text_stays_in_the_window(
    width: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    service = SimpleNamespace(is_open=False)
    path = "House > East wing > Second floor on the garden side > Corridor"
    items = [
        PaletteItem(_LONG * 2, path, lambda: None, show_where=True),
        PaletteItem("Kitchen", path, lambda: None, show_where=True),
        PaletteItem(_LONG, "Device", lambda: None, "Ctrl+K"),
        PaletteItem("Fan", "Device", lambda: None, description=f"{_LONG} at the oak"),
    ]
    with input_context():
        screen = _Screen(_App(service, items), width, monkeypatch)
        screen.frames()
        room = next(t for t in screen.shown() if t.startswith("House > "))
        assert room.endswith("Corridor")
        assert (room == path) == (width == 1000)
        screen.check_texts_fit(width)
        # Why it was found: the part of the description with the word.
        screen.type("oak")
        assert screen.shown()[0] == "Fan"
        assert any("oak" in text for text in screen.shown())
        screen.check_texts_fit(width)


@pytest.mark.parametrize("width", [1000, 375])
@pytest.mark.parametrize("query", ["", "house", "recent", "/a/House.xknx"])
def test_projects_of_the_same_name_show_their_whole_folder(
    width: int, query: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    ends = [f"{'archive of the year ' * 3}/a/House.xknx", "projects/2026/a/House.xknx"]
    # They differ in the middle or at the end, and one part is wider than the window.
    paths = [
        f"/home/{customer}/{'x' * 120}/{end}"
        for customer, end in [
            ("Miller", ends[0]),
            ("Smith", ends[0]),
            ("Smith", ends[1]),
        ]
    ]
    paths.append("/a/House.xknx")
    opened: list[str] = []
    items = recent_items("File > Open Recent", paths, opened.append)
    # The whole path typed is the first one, before those that end with it.
    shown = paths[-1:] + paths[:-1] if query == paths[-1] else paths
    with input_context():
        screen = _Screen(
            _App(SimpleNamespace(is_open=False), items), width, monkeypatch
        )
        screen.type(query)
        screen.check_texts_fit(width)
        rows = "".join(screen.shown()).split("House.xknx")
        assert rows == ["", *(str(Path(path).parent) for path in shown)]
        # One row beside its name, the others below in lines that end with a whole part if possible.
        tops = [top for *_, top in screen.texts]
        assert len(set(tops)) == len(tops) - 1
        assert str(Path("/home/Miller/x")).removesuffix("x") in screen.shown()
        screen.key(imgui.Key.enter)
        assert opened == shown[:1]


@pytest.mark.parametrize(
    "folder",
    [
        "/",
        "C:\\Users\\me\\KNX",
        "\\\\server\\share\\KNX",
        "名" * 40,
        "a/" * 60,
        "x" * 90,
    ],
)
@pytest.mark.parametrize("room", [5, 40, 300])
def test_the_lines_of_a_folder_are_all_of_it(folder: str, room: float) -> None:
    with input_context():
        imgui.new_frame()
        lines = palette._folder_lines(folder, room)  # pyright: ignore[reportPrivateUsage]
        assert "".join(lines) == folder
        assert all(
            len(line) == 1 or imgui.calc_text_size(line).x <= room for line in lines
        )
        imgui.end_frame()


def test_rows_with_more_lines_do_not_overlap(monkeypatch: pytest.MonkeyPatch) -> None:
    items = _entries("One|oak", "Two|oak", "Oak tree")
    with input_context():
        screen = _Screen(_App(SimpleNamespace(is_open=False), items), 1000, monkeypatch)
        screen.type("oak")
        assert screen.shown() == [
            "Oak tree",
            "Here",
            "One",
            "Here",
            "oak",
            "Two",
            "Here",
            "oak",
        ]
        line = imgui.get_text_line_height_with_spacing()
        tops = sorted({top for *_, top in screen.texts})
        assert [round(b - a) for a, b in itertools.pairwise(tops)] == [round(line)] * 4
        # The list is as high as its rows.
        assert screen.window.scroll_max.y == 0


def test_the_arrow_keys_keep_their_row_in_sight(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chosen: list[int] = []
    items = [
        PaletteItem(f"Fan {n}", "", lambda n=n: chosen.append(n), description="oak")
        for n in range(80)
    ]
    with input_context():
        screen = _Screen(_App(SimpleNamespace(is_open=False), items), 1000, monkeypatch)
        screen.type("oak")
        assert screen.shown()[-1] == "20 more matches"
        for _ in range(20):
            screen.key(imgui.Key.down_arrow)
        screen.frames()
        inner = screen.window.inner_rect
        (top,) = [top for text, *_, top in screen.texts if text == "Fan 20"]
        assert inner.min.y <= top <= inner.max.y - 2 * imgui.get_text_line_height()
        screen.key(imgui.Key.enter)
        assert chosen == [20]


def test_typing_on_marks_the_first_row_again(monkeypatch: pytest.MonkeyPatch) -> None:
    chosen: list[int] = []
    items = [
        PaletteItem(f"Fan {n}", "", lambda n=n: chosen.append(n)) for n in range(50)
    ]
    with input_context():
        screen = _Screen(_App(SimpleNamespace(is_open=False), items), 1000, monkeypatch)
        screen.type("fan")
        for _ in range(40):
            screen.key(imgui.Key.down_arrow)
        assert screen.window.scroll.y > 0
        # Still more rows than fit, and the first one is in sight again.
        screen.type(" ")
        assert screen.window.scroll.y == 0
        for _ in range(2):
            screen.key(imgui.Key.down_arrow)
        screen.key(imgui.Key.backspace)
        screen.key(imgui.Key.enter)
        assert chosen == [0]


def test_one_more_match_is_said_in_the_singular(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    items = _entries(*(f"Fan {n}" for n in range(61)))
    with input_context():
        screen = _Screen(_App(SimpleNamespace(is_open=False), items), 1000, monkeypatch)
        screen.frames()
        assert screen.shown()[-1] == "1 more match"
        screen.app.commands.pop()
        screen.frames()
        assert "match" not in screen.shown()[-1]


def test_each_setting_opens_its_page() -> None:
    page = SettingsPage(
        "connection",
        lambda: "Connection",
        [Setting("serial", lambda: "Use Serial Number", "bool", get=lambda: True)],
    )
    window = SettingsWindow(SettingsModel(lambda: [page]))
    opened: list[str] = []
    window.open = lambda key="": opened.append(key)  # type: ignore[method-assign]
    app = SimpleNamespace(_settings_window=window)
    (item,) = KnxGuiApp._palette_settings(app)  # pyright: ignore[reportPrivateUsage]
    assert item.label == "Use Serial Number"
    assert item.where == f"{S.SETTINGS_TITLE} > Connection"
    item.action()
    assert opened == ["connection"]


def test_an_entry_is_found_by_its_words_and_where_it_is() -> None:
    item = PaletteItem("1.0.5  Glastaster II Smart", "Device", lambda: None)
    assert matches("glas 1.0.5", (item.label, item.where))
    assert matches("device smart", (item.label, item.where))
    assert not matches("aktor", (item.label, item.where))
