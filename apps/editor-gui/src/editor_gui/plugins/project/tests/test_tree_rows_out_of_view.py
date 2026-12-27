"""The Group Addresses and Topology trees draw only the rows near their visible part, and
everything done with a row works as if all were drawn: the keyboard, the selected rows, a range
selected with Shift, an open menu, a drag, and going to an address."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.ui import group_addresses, topology
from editor_gui.plugins.project.ui.group_addresses import GroupAddressesPanel
from editor_gui.plugins.project.ui.topology import Area, Line, TopologyPanel
from editor_gui.widgets.tests._tree_input import RIGHT, TreeInput, input_context
from xknxeditor.app.device import Device, UnloadedDevice
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.core.service import GroupAddressInfo, GroupRangeInfo

_KEY = imgui.Key
_ROWS = 200
# The rows are this far apart (see tree._ROW_EXTRA).
_ROW_HEIGHT = 21


@pytest.fixture(autouse=True)
def context() -> Iterator[None]:
    with input_context():
        yield


class _Rows:
    """Counts the rows a panel draws, and draws all of them with ``skip`` off."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.skip = True
        self.drawn: list[str] = []
        self._monkeypatch = monkeypatch

    def watch(self, module: object, draw: str) -> None:
        """Watch the rows without an arrow of ``module``'s panel, drawn with its ``draw``."""
        real = getattr(module, draw)
        out_of_view = getattr(module, "row_out_of_view", lambda **_k: False)

        def drawn(label: str, *args: int) -> object:
            self.drawn.append(label)
            return real(label, *args)

        self._monkeypatch.setattr(module, draw, drawn)
        self._monkeypatch.setattr(
            module,
            "row_out_of_view",
            lambda **args: self.skip and out_of_view(**args),
            raising=False,
        )


@pytest.fixture
def rows(monkeypatch: pytest.MonkeyPatch) -> _Rows:
    return _Rows(monkeypatch)


# -- the Group Addresses tree ---------------------------------------------------------------


class _Addresses:
    """The Group Addresses panel with 200 addresses in the group 1/0 and none in 1/1, recording
    what it asks for. Row 0 is the main group, row 1 is 1/0, row 2 the address 1/0/0."""

    def __init__(self) -> None:
        self.addresses = [
            GroupAddressInfo(
                1000 + i, 2048 + i, f"1/0/{i}", f"Light {i}", None, [], "", "", False
            )
            for i in range(_ROWS)
        ]
        lights = GroupRangeInfo(2, "Lights", 2048, 2303, [], self.addresses, "1/0")
        blinds = GroupRangeInfo(3, "Blinds", 2304, 2559, [], [], "1/1")
        self.tree = [GroupRangeInfo(1, "Main", 2048, 4095, [lights, blinds], [], "1")]
        self.selected: list[tuple[str, int]] = []
        self.deleted: list[int] = []
        self.moved: list[tuple[int, int]] = []
        self.requested: int | None = None
        self.panel = GroupAddressesPanel(
            get_range_tree=lambda: self.tree,
            get_assignments_for_ga=lambda _ga: [],
            get_devices=lambda: [],
            on_create_ga_in=lambda _r, _a, _n: None,
            on_remove_ga=self.deleted.append,
            take_requested_ga=self._take_requested,
            on_create_range=lambda _p, _n, _a: None,
            group_style=lambda: GroupAddressStyle.THREE_LEVEL,
            on_select_element=lambda kind, ident: self.selected.append((kind, ident)),
            on_move_ga=self._move,
        )
        self.input = TreeInput(self.panel.render, "ga_tree")

    def _take_requested(self) -> int | None:
        requested, self.requested = self.requested, None
        return requested

    def _move(self, ga_id: int, range_id: int) -> str | None:
        self.moved.append((ga_id, range_id))
        return None

    def open(self) -> None:
        """Open both groups with the keyboard."""
        self.input.click(60, _ROW_HEIGHT / 2)
        for key in (_KEY.right_arrow, _KEY.down_arrow, _KEY.right_arrow):
            self.input.key(key)
        self.selected.clear()

    def click(self, address: int) -> None:
        """Click the row of ``address``, with the tree scrolled to the top."""
        self.input.click(150, (address + 2.5) * _ROW_HEIGHT)


def test_only_the_group_addresses_near_the_visible_part_are_drawn(rows: _Rows) -> None:
    rows.watch(group_addresses, "row_selectable")
    tree = _Addresses()
    tree.open()
    heights: list[float] = []
    counts: list[int] = []
    for rows.skip in (False, True):
        tree.input.scroll(2000)
        heights.append(tree.input.window.content_size.y)
        rows.drawn.clear()
        tree.input.frames()
        counts.append(len(rows.drawn))
    assert counts[0] == _ROWS
    assert 10 < counts[1] < 40
    assert heights[0] == heights[1]


@pytest.mark.parametrize(
    "keys",
    [
        (_KEY.down_arrow, _KEY.up_arrow, _KEY.up_arrow),
        (_KEY.page_down, _KEY.page_down, _KEY.page_up),
        (_KEY.end, _KEY.up_arrow, _KEY.up_arrow, _KEY.home),
    ],
    ids=["arrows", "page", "end and home"],
)
def test_the_keyboard_selects_the_same_group_addresses(
    rows: _Rows, keys: tuple[imgui.Key, ...]
) -> None:
    rows.watch(group_addresses, "row_selectable")
    tree = _Addresses()
    tree.open()
    selected: list[list[tuple[str, int]]] = []
    for rows.skip in (False, True):
        tree.input.scroll(0)
        tree.selected.clear()
        tree.click(5)
        tree.input.scroll(2500)
        for key in keys:
            tree.input.key(key)
        selected.append(list(tree.selected))
    assert selected[0][0] == ("group_address", 1005)
    assert len(selected[0]) == 1 + len(keys)
    assert selected[1] == selected[0]


def test_the_selected_group_address_is_drawn_out_of_view(rows: _Rows) -> None:
    rows.watch(group_addresses, "row_selectable")
    tree = _Addresses()
    tree.open()
    tree.click(5)
    tree.input.scroll(2500)
    rows.drawn.clear()
    tree.input.frames()
    assert "1/0/5  Light 5##ga1005" in rows.drawn
    assert "1/0/6  Light 6##ga1006" not in rows.drawn
    # So its shortcuts work.
    tree.input.key(_KEY.delete)
    assert tree.deleted == [1005]


def test_a_group_out_of_view_is_asked_for_as_a_whole(
    rows: _Rows, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows.watch(group_addresses, "row_selectable")
    asked: list[int] = []
    out_of_view = group_addresses.row_out_of_view

    def asking(*, keep: bool = False, rows: int = 1) -> bool:
        asked.append(rows)
        return out_of_view(keep=keep, rows=rows)

    monkeypatch.setattr(group_addresses, "row_out_of_view", asking)
    tree = _Addresses()
    blinds = tree.tree[0].children[1].group_addresses
    blinds.extend(
        GroupAddressInfo(
            2000 + i, 2304 + i, f"1/1/{i}", f"Blind {i}", None, [], "", "", False
        )
        for i in range(60)
    )
    heights: list[float] = []
    tree.requested = 1005
    tree.input.frames(4)
    # Selected in the second group, then in the first: the second one is out of view.
    for selected, single in ((2050, 260), (1005, 200)):
        tree.requested = selected
        tree.input.frames(4)
        tree.input.scroll(0)
        heights.append(tree.input.window.content_size.y)
        asked.clear()
        tree.input.frames()
        assert asked.count(1) == single
    assert heights[0] == heights[1]
    # The selected one is drawn there, so its shortcuts work.
    tree.requested = 2050
    tree.input.frames(4)
    tree.input.scroll(0)
    rows.drawn.clear()
    tree.input.frames()
    assert "1/1/50  Blind 50##ga2050" in rows.drawn
    assert "1/1/51  Blind 51##ga2051" not in rows.drawn


def test_going_to_a_group_address_scrolls_to_it(rows: _Rows) -> None:
    rows.watch(group_addresses, "row_selectable")
    tree = _Addresses()
    # Both groups are closed.
    tree.requested = 1150
    tree.input.frames(4)
    assert tree.selected == [("group_address", 1150)]
    top = (150 + 2) * _ROW_HEIGHT
    window = tree.input.window
    assert window.scroll.y < top < window.scroll.y + window.size.y - _ROW_HEIGHT


def test_a_group_addresss_menu_stays_open_when_scrolled_away() -> None:
    tree = _Addresses()
    tree.open()
    tree.input.click(150, 7.5 * _ROW_HEIGHT, RIGHT)
    assert tree.input.open_menus == 1
    tree.input.scroll(2500)
    assert tree.input.open_menus == 1


def test_a_group_address_is_dragged_past_the_visible_part(rows: _Rows) -> None:
    rows.watch(group_addresses, "row_selectable")
    tree = _Addresses()
    tree.open()
    tree.input.move(150, 7.5 * _ROW_HEIGHT)
    tree.input.button(True)
    tree.input.move(170, 8.5 * _ROW_HEIGHT)
    tree.input.frames()
    # To the group 1/1, the last row.
    tree.input.scroll(100_000)
    window = tree.input.window
    tree.input.move(100, window.size.y - _ROW_HEIGHT / 2)
    rows.drawn.clear()
    tree.input.frames()
    # Drawn, so that its text stays at the pointer (imgui shows "..." without it).
    assert "1/0/5  Light 5##ga1005" in rows.drawn
    tree.input.button(False)
    assert tree.moved == [(1005, 3)]


# -- the Topology tree ----------------------------------------------------------------------


class _Devices:
    """The Topology panel with 200 devices on the line 1.1, every tenth without its product
    data, and none on 1.2, recording what it asks for. Row 0 is the area, row 1 the line 1.1,
    row 2 the device 1.1.1."""

    def __init__(self) -> None:
        self.loaded: list[Device] = []
        self.unloaded: list[UnloadedDevice] = []
        for i in range(_ROWS):
            if i % 10 == 9:
                self.unloaded.append(
                    UnloadedDevice(1000 + i, f"Device {i}", "", f"1.1.{i + 1}", None)
                )
            else:
                self.loaded.append(
                    Device(1000 + i, f"Device {i}", None, f"1.1.{i + 1}")
                )
        self.selected: set[int] = set()
        self.selected_line: int | None = None
        self.selections: list[tuple[int, list[int]]] = []
        self.moved: list[tuple[int, int]] = []
        lines = [
            Line(3, 1, 0, "", main_segment_id=30),
            Line(1, 1, 1, "Office", main_segment_id=10),
            Line(4, 1, 2, "Garage", main_segment_id=20),
        ]
        segments = {1000 + i: 10 for i in range(_ROWS)}
        self.panel = TopologyPanel(
            get_devices=lambda: self.loaded,
            get_unloaded_devices=lambda: self.unloaded,
            get_areas=lambda: [Area(1, 1, "Main")],
            get_lines=lambda _area: lines,
            on_select_device=lambda _d: None,
            on_move_device=lambda d, _a, line: self.moved.append((d.node_id, line)),
            on_create_area=lambda _n, _t, _m: None,
            on_remove_area=lambda _a: None,
            on_create_line=lambda _a, _n, _t, _m: None,
            on_remove_line=lambda _l: None,
            on_select_devices=lambda device, ids: self._select(device.node_id, ids),
            get_selected_node_ids=lambda: set(self.selected),
            get_selected_topology=lambda: (
                None if self.selected_line is None else ("line", self.selected_line)
            ),
            get_device_segments=lambda: segments,
        )
        self.input = TreeInput(self.panel.render, "topology_tree")

    def _select(self, node_id: int, ids: list[int]) -> None:
        self.selected = set(ids)
        self.selections.append((node_id, ids))

    def click(self, device: int) -> None:
        """Click the row of ``device``, with the tree scrolled to the top."""
        self.input.click(150, (device + 2.5) * _ROW_HEIGHT)


def _device_rows(rows: _Rows) -> list[str]:
    return [label for label in rows.drawn if "Device" in label]


def test_only_the_devices_near_the_visible_part_are_drawn(rows: _Rows) -> None:
    rows.watch(topology, "tree_node")
    tree = _Devices()
    heights: list[float] = []
    counts: list[int] = []
    for rows.skip in (False, True):
        tree.input.scroll(2000)
        heights.append(tree.input.window.content_size.y)
        rows.drawn.clear()
        tree.input.frames()
        counts.append(len(_device_rows(rows)))
    assert counts[0] == _ROWS
    assert 10 < counts[1] < 45
    assert heights[0] == heights[1]


@pytest.mark.parametrize("held", [(), (_KEY.mod_shift,)], ids=["alone", "with Shift"])
@pytest.mark.parametrize(
    "keys",
    [
        (_KEY.down_arrow, _KEY.up_arrow, _KEY.up_arrow),
        (_KEY.page_down, _KEY.page_down, _KEY.page_up),
        (_KEY.end, _KEY.up_arrow, _KEY.up_arrow),
    ],
    ids=["arrows", "page", "end"],
)
def test_the_keyboard_selects_the_same_devices(
    rows: _Rows, keys: tuple[imgui.Key, ...], held: tuple[imgui.Key, ...]
) -> None:
    rows.watch(topology, "tree_node")
    tree = _Devices()
    selections: list[list[tuple[int, list[int]]]] = []
    for rows.skip in (False, True):
        tree.input.scroll(0)
        tree.selections.clear()
        tree.click(5)
        tree.input.scroll(2500)
        for key in keys:
            tree.input.key(key, *held)
        selections.append(list(tree.selections))
    assert selections[0][0] == (1005, [1005])
    assert len(selections[0]) > 1
    assert any(len(ids) > 1 for _device, ids in selections[0]) == bool(held)
    assert selections[1] == selections[0]


def test_a_shift_click_selects_the_devices_not_drawn_too(rows: _Rows) -> None:
    rows.watch(topology, "tree_node")
    tree = _Devices()
    tree.click(5)
    tree.input.scroll(2500)
    imgui.get_io().add_key_event(_KEY.mod_shift, True)
    tree.input.click(150, 10 * _ROW_HEIGHT)
    imgui.get_io().add_key_event(_KEY.mod_shift, False)
    clicked, selected = tree.selections[-1]
    assert clicked > 1100
    assert selected == [d.node_id for d in tree.loaded if 1005 <= d.node_id <= clicked]


def test_the_selected_devices_are_drawn_out_of_view(rows: _Rows) -> None:
    rows.watch(topology, "tree_node")
    tree = _Devices()
    tree.click(5)
    tree.input.scroll(2500)
    rows.drawn.clear()
    tree.input.frames()
    assert any(label.endswith("##dev1005") for label in rows.drawn)
    assert not any(label.endswith("##dev1006") for label in rows.drawn)
    # So its shortcuts work: the Delete key asks before it deletes the device.
    tree.input.key(_KEY.delete)
    targets = tree.panel._delete_targets  # pyright: ignore[reportPrivateUsage]
    assert [device.node_id for device in targets] == [1005]


# A device, and one without its product data.
@pytest.mark.parametrize("device", [5, 9])
def test_a_devices_menu_stays_open_when_scrolled_away(device: int) -> None:
    tree = _Devices()
    tree.input.click(150, (device + 2.5) * _ROW_HEIGHT, RIGHT)
    assert tree.input.open_menus == 1
    tree.input.scroll(2500)
    assert tree.input.open_menus == 1


# Pressed, a device is selected; of several selected before a line, which do not show as selected
# then, only the one pressed is dragged.
@pytest.mark.parametrize("line", [None, 1], ids=["one", "several, a line selected"])
def test_devices_are_dragged_past_the_visible_part(
    rows: _Rows, line: int | None
) -> None:
    rows.watch(topology, "tree_node")
    tree = _Devices()
    if line is not None:
        tree.selected = {1005, 1007}
        tree.selected_line = line
    tree.input.move(150, 7.5 * _ROW_HEIGHT)
    tree.input.button(True)
    tree.input.move(170, 8.5 * _ROW_HEIGHT)
    tree.input.frames()
    # To the line 1.2, the last row.
    tree.input.scroll(100_000)
    window = tree.input.window
    tree.input.move(100, window.size.y - _ROW_HEIGHT / 2)
    rows.drawn.clear()
    tree.input.frames()
    assert any(label.endswith("##dev1005") for label in rows.drawn)
    tree.input.button(False)
    assert tree.moved == [(1005, 2)]
