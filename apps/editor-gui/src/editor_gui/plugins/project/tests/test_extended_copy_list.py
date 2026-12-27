"""The list of what Extended Copy can copy: read from the project once per project state, only the
rows in view drawn, every entry still within reach of the mouse and the keyboard."""

from __future__ import annotations

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui
from imgui_bundle.imgui import internal
from sqlalchemy import event

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import tools
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.extended_copy import (
    ExtendedCopyOptions,
    SourceKind,
    copy_sources,
)
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj.core.addressing import GroupAddressStyle

_KINDS = [kind for kind in SourceKind if kind is not SourceKind.DEVICES]
_ADDRESSES = 200


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    service = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    service.set_logger(Logger(LogService(), "project"))
    service.new(tmp_path / "p.xknx")
    _fill(service)
    yield service
    service.close()


def _fill(proj: ProjectService) -> None:
    with proj.one_undo_step():
        for number in range(_ADDRESSES):
            proj.create_group_address(f"1/1/{number}", f"Light {number}")
        proj.create_group_address("2/1/0", "Blind")
        house = proj.create_space(None, "Building", "House")
        proj.create_space(house, "Floor", "Ground Floor")
        proj.create_trade(None, "Lighting")


class _Window:
    """The Tools window on the Extended Copy tab, wired to ``proj`` as the plugin does, with real
    mouse and keyboard input; ``drawn`` are the ids of the rows the last frame drew."""

    def __init__(self, proj: ProjectService, monkeypatch: pytest.MonkeyPatch) -> None:
        def unused(*_args: Any) -> Any:
            raise AssertionError("not called")

        self.proj = proj
        self.drawn: list[int] = []
        self._places: dict[int, imgui.ImVec2] = {}
        self.texts: list[str] = []
        self.panel = tools.ToolsPanel(
            get_devices=lambda: proj.devices,
            get_device_info=proj.get_device_info,
            is_open=lambda: proj.is_open,
            on_extended_copy=unused,
            on_shift_addresses=unused,
            on_navigate=unused,
            on_replace_device=unused,
            get_space_path=unused,
            get_device_gas=unused,
            get_group_addresses=unused,
            get_group_address_style=lambda: proj.group_address_style,
            on_shift_group_addresses=unused,
            on_diff_projects=unused,
            get_project_generation=lambda: proj.generation,
            get_segment_choices=proj.segment_choices,
            get_copy_sources=proj.extended_copy_sources,
            get_copy_targets=proj.extended_copy_targets,
            get_copy_level=proj.extended_copy_level,
        )
        self.tab = self.panel._copy_tab  # pyright: ignore[reportPrivateUsage]
        real = tools.checkbox

        def checkbox(label: str, value: bool, **kwargs: Any) -> tuple[bool, bool]:
            result = real(label, value, **kwargs)
            text, _, ident = label.rpartition("##cp")
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            self.drawn.append(int(ident))
            self.texts.append(text)
            self._places[int(ident)] = imgui.ImVec2(low.x + 5, (low.y + high.y) / 2)
            return result

        monkeypatch.setattr(tools, "checkbox", checkbox)

    def show(self, kind: SourceKind) -> None:
        self.tab.set_kind(kind)
        self.frames(4)

    def frames(self, count: int = 1) -> None:
        for _ in range(count):
            self.drawn.clear()
            self.texts.clear()
            imgui.get_io().delta_time = 1 / 60
            imgui.new_frame()
            imgui.set_next_window_pos(imgui.ImVec2(0, 0))
            imgui.set_next_window_size(imgui.ImVec2(500, 700))
            imgui.begin("Tools")
            self.panel.render()
            imgui.end()
            imgui.end_frame()

    @property
    def list_window(self) -> Any:
        return next(
            window
            for window in imgui.get_current_context().windows
            if "copy_list" in window.name
        )

    def scroll(self, y: float) -> None:
        internal.set_scroll_y(self.list_window, min(y, self.list_window.scroll_max.y))
        self.frames(3)

    def click(self, ident: int) -> None:
        io = imgui.get_io()
        place = self._places[ident]
        io.add_mouse_pos_event(place.x, place.y)
        self.frames()
        for down in (True, False):
            io.add_mouse_button_event(0, down)
            self.frames()

    def key(self, key: imgui.Key) -> None:
        for down in (True, False):
            imgui.get_io().add_key_event(key, down)
            self.frames()
        self.frames()

    def statements(self, count: int = 3) -> list[str]:
        """What ``count`` frames ask the project's database."""
        asked: list[str] = []

        def record(*args: Any) -> None:
            asked.append(str(args[2]))

        proj = self.proj
        engine = proj._svc._state(proj._pid).engine  # pyright: ignore[reportPrivateUsage, reportArgumentType]
        event.listen(engine, "before_cursor_execute", record)
        try:
            self.frames(count)
        finally:
            event.remove(engine, "before_cursor_execute", record)
        return asked


@pytest.fixture
def window(proj: ProjectService, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Window]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 700)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.config_flags |= imgui.ConfigFlags_.nav_enable_keyboard
    io.config_input_trickle_event_queue = False
    yield _Window(proj, monkeypatch)
    imgui.destroy_context(ctx)


def _ids(proj: ProjectService, kind: SourceKind) -> list[int]:
    return [ident for ident, _text in proj.extended_copy_sources(kind)]


# -- reading ----------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", list(SourceKind))
def test_a_frame_without_a_change_asks_the_database_nothing(
    window: _Window, kind: SourceKind
) -> None:
    window.show(kind)
    # Everything chosen too: the level of group ranges is asked for every one of them.
    window.tab.selected.update(_ids(window.proj, kind))
    window.frames()
    assert window.statements() == []


def test_an_edit_its_undo_and_redo_show_in_the_next_frame(window: _Window) -> None:
    proj = window.proj
    window.show(SourceKind.GROUP_ADDRESSES)
    first = window.drawn[0]
    assert window.texts[0] == "1/1/0 Light 0"
    proj.rename_group_address(first, "Lamp")
    window.frames()
    assert window.texts[0] == "1/1/0 Lamp"
    assert proj.undo()
    window.frames()
    assert window.texts[0] == "1/1/0 Light 0"
    assert proj.redo()
    window.frames()
    assert window.texts[0] == "1/1/0 Lamp"

    window.show(SourceKind.BUILDING_PARTS)
    assert window.texts[-2:] == ["House", "  Ground Floor"]
    proj.rename_space(window.drawn[-1], "Attic")
    window.frames()
    assert window.texts[-1] == "  Attic"


def test_a_copy_shows_in_the_next_frame(window: _Window) -> None:
    """It can be copied itself, and be a target."""
    proj, kind = window.proj, SourceKind.BUILDING_PARTS
    window.show(kind)
    rows = window.drawn.copy()
    house, floor = rows[-2:]
    before = proj.extended_copy_targets(kind, [floor])
    options = ExtendedCopyOptions(source=kind, target_id=house)
    (copy,) = proj.extended_copy([floor], options)
    window.frames()
    assert window.drawn == [*rows, copy]
    assert (copy, "  Ground Floor") in proj.extended_copy_targets(kind, [floor])
    assert proj.undo()
    window.frames()
    assert window.drawn == rows
    assert proj.extended_copy_targets(kind, [floor]) == before


def test_another_project_shows_its_own_entries(window: _Window, tmp_path: Path) -> None:
    window.show(SourceKind.GROUP_ADDRESSES)
    window.click(window.drawn[1])
    assert len(window.tab.selected) == 1
    window.proj.new(tmp_path / "other.xknx")
    window.frames()
    window.show(SourceKind.GROUP_ADDRESSES)
    assert window.drawn == [] and window.tab.selected == set()
    window.proj.create_group_address("5/0/1", "Other")
    window.frames(3)
    assert window.texts == ["5/0/1 Other"]


def test_projects_at_the_same_revision_do_not_share_the_list(
    proj: ProjectService, tmp_path: Path
) -> None:
    kind = SourceKind.BUILDING_PARTS
    for name in ("Barn", "Mill"):
        proj.new(tmp_path / f"{name}.xknx", building_name=name)
        assert proj.revision == 0
        assert [text for _ident, text in proj.extended_copy_sources(kind)] == [name]
        assert [text for _ident, text in proj.extended_copy_targets(kind, [])] == [name]


def test_what_is_read_during_an_import_does_not_stay(proj: ProjectService) -> None:
    """An import holds the project on its own thread; the reads are empty only meanwhile."""
    ranges = SourceKind.GROUP_RANGES
    main, middle = _ids(proj, ranges)[:2]
    proj.rename_group_address(_ids(proj, SourceKind.GROUP_ADDRESSES)[0], "Lamp")

    def read() -> tuple[int, int, str | None]:
        return (
            len(proj.extended_copy_sources(ranges)),
            len(proj.extended_copy_targets(ranges, [middle])),
            proj.extended_copy_level(ranges, [main]),
        )

    with ThreadPoolExecutor(1) as importer:
        importer.submit(proj.io_lock.acquire).result()
        meanwhile = read()
        # The targets of middle groups also without asking for the level first.
        targets = proj._copy_targets(ranges, "middle")  # pyright: ignore[reportPrivateUsage]
        importer.submit(proj.io_lock.release).result()
    assert (meanwhile, targets) == ((0, 0, None), [])
    assert read() == (4, 2, "main")


def test_a_project_of_another_style_gets_its_own_levels(
    proj: ProjectService, tmp_path: Path
) -> None:
    ranges, addresses = SourceKind.GROUP_RANGES, SourceKind.GROUP_ADDRESSES
    main, middle = _ids(proj, ranges)[:2]
    assert proj.extended_copy_level(ranges, [main]) == "main"
    assert proj.extended_copy_level(ranges, [middle]) == "middle"
    assert proj.extended_copy_level(ranges, [main, middle]) == "main"
    assert proj.extended_copy_level(ranges, [-1]) is None
    assert proj.extended_copy_level(addresses, [main]) is None
    assert proj.extended_copy_targets(ranges, [main]) == []
    assert proj.extended_copy_targets(ranges, [middle])[0][0] == main

    proj.new(tmp_path / "free.xknx", group_address_style=GroupAddressStyle.FREE)
    lights = proj.create_free_group_range(None, "Lights", 100, 109)
    assert lights is not None
    assert proj.extended_copy_level(ranges, [lights]) == "free"
    assert proj.extended_copy_targets(ranges, [lights]) == [(lights, "100-109 Lights")]


def test_edits_tried_out_or_taken_back_do_not_stay(proj: ProjectService) -> None:
    """While a device is programmed an edit is tried out first, and a failing step undone."""
    kind = SourceKind.GROUP_ADDRESSES

    def check() -> list[tuple[int, str]]:
        installation = proj._installation()  # pyright: ignore[reportPrivateUsage]
        stored = copy_sources(installation, kind, GroupAddressStyle.THREE_LEVEL)
        assert proj.extended_copy_sources(kind) == stored
        return stored

    before = check()
    proj.set_programming_guard(lambda node: "busy" if node is None else None)
    assert proj.set_group_address_address(before[0][0], "1/1/250")
    moved = check()
    assert (before[0][0], "1/1/250 Light 0") in moved
    assert proj.undo()
    assert check() == before
    with pytest.raises(ValueError, match="stop"), proj.one_undo_step(atomic=True):
        proj.create_group_address("3/0/1", "New")
        assert "3/0/1 New" in [text for _ident, text in check()]
        raise ValueError("stop")
    assert check() == before


# -- drawing ----------------------------------------------------------------------------------


def test_only_the_rows_in_view_are_drawn_and_can_be_checked(window: _Window) -> None:
    kind = SourceKind.GROUP_ADDRESSES
    ids = _ids(window.proj, kind)
    window.show(kind)
    assert window.drawn[0] == ids[0]
    assert len(window.drawn) < 20
    height = window.list_window.content_size.y

    window.scroll(1e9)
    assert window.list_window.content_size.y == height
    assert window.drawn[-1] == ids[-1]
    assert len(window.drawn) < 20
    at = window.list_window.scroll.y
    window.click(ids[-3])
    window.click(ids[-2])
    assert window.tab.selected == {ids[-3], ids[-2]}
    window.click(ids[-3])
    assert window.tab.selected == {ids[-2]}
    # Neither a click nor an edit moves the list.
    window.proj.rename_group_address(ids[0], "Lamp")
    window.frames(3)
    assert window.list_window.scroll.y == at
    # Out of view it stays checked, in list order, until it is gone from the project.
    window.scroll(0.0)
    window.click(ids[1])
    assert window.tab.source_ids([]) == [ids[1], ids[-2]]
    window.proj.remove_group_address(ids[-2])
    window.frames()
    assert window.tab.source_ids([]) == [ids[1]]


def test_the_keyboard_reaches_the_rows_out_of_view(window: _Window) -> None:
    kind = SourceKind.GROUP_ADDRESSES
    ids = _ids(window.proj, kind)
    window.show(kind)
    window.click(ids[0])
    for _ in range(30):
        window.key(imgui.Key.down_arrow)
    window.key(imgui.Key.space)
    assert window.tab.selected == {ids[0], ids[30]}
    # The row in focus keeps it while it is scrolled out of view.
    window.scroll(1e9)
    window.key(imgui.Key.down_arrow)
    window.key(imgui.Key.space)
    assert window.tab.selected == {ids[0], ids[30], ids[31]}
    # Tab goes from the last row to the first, which is out of view.
    window.key(imgui.Key.end)
    window.key(imgui.Key.space)
    window.key(imgui.Key.tab)
    window.key(imgui.Key.space)
    assert window.tab.selected == {ids[30], ids[31], ids[-1]}


def test_all_and_none_take_the_rows_out_of_view_too(
    window: _Window, monkeypatch: pytest.MonkeyPatch
) -> None:
    kind = SourceKind.GROUP_ADDRESSES
    ids = _ids(window.proj, kind)
    window.show(kind)
    button = imgui.button
    pressed = f"{S.TOOLS_SELECT_ALL}##copy_all"
    monkeypatch.setattr(
        imgui, "button", lambda label, *args: button(label, *args) or label == pressed
    )
    window.panel._copy_filter = " light "  # pyright: ignore[reportPrivateUsage]
    window.frames()
    # "Blind" in main group 2 does not match.
    assert window.tab.selected == set(ids[:-1])
    pressed = f"{S.TOOLS_SELECT_NONE}##copy_none"
    window.panel._copy_filter = "light 19"  # pyright: ignore[reportPrivateUsage]
    window.frames()
    assert window.tab.selected == set(ids[:-1]) - {ids[19], *ids[190:200]}
    # The kept list itself is as it was.
    assert _ids(window.proj, kind) == ids


def test_the_filter_follows_edits(window: _Window) -> None:
    proj = window.proj
    window.show(SourceKind.GROUP_ADDRESSES)
    window.panel._copy_filter = "BLIND"  # pyright: ignore[reportPrivateUsage]
    window.frames(3)
    assert window.texts == ["2/1/0 Blind"]
    proj.rename_group_address(window.drawn[0], "Shutter")
    window.frames(2)
    assert window.texts == []
    window.panel._copy_filter = "shutter"  # pyright: ignore[reportPrivateUsage]
    window.frames(3)
    assert window.texts == ["2/1/0 Shutter"]


def test_a_name_with_line_breaks_takes_one_row(window: _Window) -> None:
    ids = _ids(window.proj, SourceKind.GROUP_ADDRESSES)
    window.show(SourceKind.GROUP_ADDRESSES)
    height = window.list_window.content_size.y
    window.proj.rename_group_address(ids[0], "Light\nHall\nleft")
    window.frames(3)
    assert window.texts[0] == "1/1/0 Light Hall left"
    assert window.list_window.content_size.y == height


def test_a_product_name_with_line_breaks_takes_one_row(window: _Window) -> None:
    panel = window.panel
    device = SimpleNamespace(
        node_id=1, name="", display_name="Dimmer", individual_address="1.1.1"
    )
    info: Any = SimpleNamespace(product_name="Dimmer 4-fold")
    panel._get_devices = lambda: [device]  # type: ignore[list-item, return-value]  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]
    panel._info_cache[1] = info  # pyright: ignore[reportPrivateUsage]
    window.show(SourceKind.DEVICES)
    assert window.drawn == [1]
    height = window.list_window.content_size.y
    device.display_name = "Dimmer\nwhite"
    info.product_name = "Dimmer 4-fold\nflush mounted"
    window.frames(3)
    assert window.list_window.content_size.y == height
