"""The filters by address in a monitor: set with the context menu of a telegram, shown above the
table, and what they leave alone. Made-up telegrams, clicked with a real mouse on a screen that is
not shown."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import imgui
from xknx.telegram import GroupAddress, IndividualAddress

from editor_gui.plugins.monitor import table
from editor_gui.plugins.monitor.strings import S
from editor_gui.plugins.monitor.tests.telegram_table_support import SHIFT, Table
from xknxeditor.app.plugins.connection.busmonitor import build_busmon_ind, encode_tp1
from xknxeditor.app.plugins.monitor import address_filter
from xknxeditor.app.plugins.monitor.address_filter import (
    AddressFilter,
    AddressFilters,
    AddressKind,
)
from xknxeditor.app.plugins.monitor.formatting import (
    DeviceEntry,
    GroupAddressEntry,
    ProjectIndex,
)
from xknxeditor.app.plugins.monitor.frames import FrameInfo
from xknxeditor.app.plugins.monitor.records import MonitorRecord, RecordKind
from xknxeditor.app.plugins.monitor.service import MonitorKind
from xknxeditor.app.plugins.monitor.statistics import compute
from xknxeditor.app.plugins.monitor.xmlio import import_xml

GROUP, DEVICE = AddressKind.GROUP_ADDRESS, AddressKind.DEVICE


def sent(source: str, destination: str, ticks: int = 0) -> MonitorRecord:
    """A telegram of a device to a group address ("1/1/1") or to a device ("1.1.1")."""
    group = "/" in destination
    target = (GroupAddress if group else IndividualAddress)(destination).raw
    raw = (
        bytes((0x29, 0, 0xBC, 0xE0 if group else 0x60))
        + IndividualAddress(source).raw.to_bytes(2, "big")
        + target.to_bytes(2, "big")
        # a value for a group, else a read of the device's mask version
        + (b"\x01\x00\x81" if group else b"\x01\x03\x00")
    )
    return MonitorRecord(kind=RecordKind.TELEGRAM, ticks=ticks, raw=raw)


def event(kind: RecordKind = RecordKind.CONNECTION_LOST) -> MonitorRecord:
    return MonitorRecord(kind=kind, ticks=0)


def group(address: str, hide: bool = False) -> AddressFilter:
    return AddressFilter(GROUP, GroupAddress(address).raw, hide)


def device(address: str, hide: bool = False) -> AddressFilter:
    return AddressFilter(DEVICE, IndividualAddress(address).raw, hide)


class Filtered(Table):
    """A monitor whose context menu and filter buttons are clicked where they are drawn."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, kind: MonitorKind) -> None:
        super().__init__(monkeypatch, kind)
        self.index = ProjectIndex(
            group_addresses={
                GroupAddress("1/1/1").raw: GroupAddressEntry("1/1/1", "Lamp Switch"),
                GroupAddress("1/1/2").raw: GroupAddressEntry("1/1/2", "Lamp Status"),
            },
            devices={IndividualAddress("1.1.1").raw: DeviceEntry("Actuator")},
        )
        # The items of the context menu in the last frame: where, and whether they can be chosen.
        self.menu: dict[str, tuple[float, float]] = {}
        self.enabled: dict[str, bool] = {}
        # Where each button was drawn: left, top, right.
        self.drawn: dict[str, tuple[float, float, float]] = {}
        menu_item, button = imgui.menu_item, imgui.button

        def note_item(
            label: str, shortcut: str, selected: bool, enabled: bool = True
        ) -> tuple[bool, bool]:
            result = menu_item(label, shortcut, selected, enabled)
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            text = label.split("##")[0]
            self.menu[text] = ((low.x + high.x) / 2, (low.y + high.y) / 2)
            self.enabled[text] = enabled
            return result

        def note_button(label: str, *args: Any) -> bool:
            result = button(label, *args)
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            self.drawn[label] = (low.x, low.y, high.x)
            return result

        monkeypatch.setattr(imgui, "menu_item", note_item)
        monkeypatch.setattr(imgui, "button", note_button)

    def frame(self) -> None:
        self.menu, self.enabled, self.drawn = {}, {}, {}
        super().frame()

    def right_click(self, record: MonitorRecord) -> list[str]:
        """The items of the menu this opens."""
        self.frame()
        io = imgui.get_io()
        io.add_mouse_pos_event(*self.rows[record.number])
        for down in (True, False):
            io.add_mouse_button_event(1, down)
            self.frame()
        self.frame()
        self.frame()
        return list(self.menu)

    def choose(self, record: MonitorRecord, item: str) -> None:
        self.right_click(record)
        position = self.menu[item]
        for down in (False, True, False):
            self._mouse(position, down)
        self.frame()
        assert not self.menu

    @property
    def chips(self) -> list[str]:
        """The texts of the filters shown above the table."""
        return [
            label.split("##")[0].removeprefix(f"{table.ICON_REMOVE} ")
            for label in self.drawn
            if label.startswith(table.ICON_REMOVE)
        ]

    def shown(self, *filters: AddressFilter) -> list[MonitorRecord]:
        """The rows with these filters."""
        self.view.address_filters = AddressFilters(filters)
        self.frame()
        return self.view.view


@pytest.fixture
def new_monitor(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[..., Filtered]]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1200, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.set_ini_filename("")
    io.config_mac_osx_behaviors = False
    yield lambda kind=MonitorKind.GROUP: Filtered(monkeypatch, kind)
    imgui.destroy_context(context)


@pytest.fixture
def monitor(new_monitor: Callable[..., Filtered]) -> Filtered:
    return new_monitor()


ONLY_LAMP = "Only Group Address 1/1/1"
ONLY_ACTUATOR = "Only Device 1.1.1"
HIDE_LAMP = "Hide Group Address 1/1/1"
HIDE_ACTUATOR = "Hide Device 1.1.1"


# --- the context menu -----------------------------------------------------


@pytest.mark.parametrize("kind", list(MonitorKind))
def test_the_menu_sets_each_filter(
    new_monitor: Callable[..., Filtered], kind: MonitorKind
) -> None:
    monitor = new_monitor(kind)
    lamp, other, sensor = (
        sent("1.1.1", "1/1/1"),
        sent("1.1.1", "1/1/10"),
        sent("1.1.10", "1/1/1"),
    )
    monitor.record(lamp, other, sensor)
    assert monitor.right_click(lamp) == [
        ONLY_LAMP,
        ONLY_ACTUATOR,
        HIDE_LAMP,
        HIDE_ACTUATOR,
    ]
    for item, expected in (
        (ONLY_LAMP, [lamp, sensor]),
        (ONLY_ACTUATOR, [lamp, other]),
        (HIDE_LAMP, [other]),
        (HIDE_ACTUATOR, [sensor]),
    ):
        monitor.view.address_filters = AddressFilters()
        monitor.choose(lamp, item)
        assert monitor.view.view == expected, item


def test_the_menu_has_only_what_the_telegram_has(monitor: Filtered) -> None:
    to_device, broadcast, lost = sent("1.1.1", "1.1.2"), sent("1.1.1", "0/0/0"), event()
    unreadable = MonitorRecord(kind=RecordKind.TELEGRAM, ticks=0, raw=b"\x29\x00")
    monitor.record(to_device, broadcast, lost, unreadable)
    assert monitor.right_click(to_device) == [ONLY_ACTUATOR, HIDE_ACTUATOR]
    assert monitor.right_click(broadcast) == [ONLY_ACTUATOR, HIDE_ACTUATOR]
    for record in (lost, unreadable):
        assert monitor.right_click(record) == []
        # Nor an empty one.
        flags = imgui.PopupFlags_.any_popup_id | imgui.PopupFlags_.any_popup_level
        assert not imgui.is_popup_open("", flags)


def test_a_filter_that_is_set_cannot_be_chosen_again(monitor: Filtered) -> None:
    lamp = sent("1.1.1", "1/1/1")
    monitor.record(lamp)
    monitor.choose(lamp, ONLY_LAMP)
    monitor.right_click(lamp)
    assert monitor.enabled == {
        ONLY_LAMP: False,
        ONLY_ACTUATOR: True,
        HIDE_LAMP: True,
        HIDE_ACTUATOR: True,
    }


def test_the_menu_stays_open_when_its_telegram_drops_out(monitor: Filtered) -> None:
    """The log is full, and new telegrams push the oldest out."""
    lamp = sent("1.1.1", "1/1/1")
    monitor.log.set_max_records(10)
    monitor.record(lamp)
    monitor.right_click(lamp)
    new = [sent("1.1.2", f"1/1/{1 + n % 2}") for n in range(10)]
    monitor.record(*new)
    for _ in range(3):
        monitor.frame()
    assert lamp not in monitor.view.view
    for down in (False, True, False):
        monitor._mouse(monitor.menu[ONLY_LAMP], down)  # pyright: ignore[reportPrivateUsage]
    monitor.frame()
    assert monitor.view.view == new[::2]


# --- which telegrams match ------------------------------------------------


def test_the_exact_address_is_compared(monitor: Filtered) -> None:
    # 1.1.1 and 2/1/1 are the same 16 bits.
    assert IndividualAddress("1.1.1").raw == GroupAddress("2/1/1").raw
    one, ten, hundred = (sent("1.1.9", f"1/1/{n}") for n in (1, 10, 100))
    from_device = sent("1.1.1", "1/1/10")
    to_group = sent("1.1.9", "2/1/1")
    to_device = sent("1.1.9", "1.1.1")
    monitor.record(one, ten, hundred, from_device, to_group, to_device)
    everything = monitor.log.snapshot()
    for entry, expected in (
        (group("1/1/1"), [one]),
        (group("2/1/1"), [to_group]),
        (device("1.1.1"), [from_device]),
    ):
        assert monitor.shown(entry) == expected
        hidden = AddressFilter(entry.kind, entry.address, hide=True)
        assert monitor.shown(hidden) == [r for r in everything if r not in expected]


def test_several_filters_together(monitor: Filtered) -> None:
    a1, a2, a3 = (sent("1.1.1", f"1/1/{n}") for n in (1, 2, 3))
    b1, b2, b3 = (sent("1.1.2", f"1/1/{n}") for n in (1, 2, 3))
    c1 = sent("1.1.3", "1/1/1")
    monitor.record(a1, a2, a3, b1, b2, b3, c1)
    only = group("1/1/1"), group("1/1/2")
    assert monitor.shown(*only) == [a1, a2, b1, b2, c1]
    devices = device("1.1.1"), device("1.1.2")
    assert monitor.shown(*devices) == [a1, a2, a3, b1, b2, b3]
    assert monitor.shown(*only, *devices) == [a1, a2, b1, b2]
    assert monitor.shown(*only, device("1.1.1")) == [a1, a2]
    assert monitor.shown(group("1/1/1", True), group("1/1/2", True)) == [a3, b3]
    assert monitor.shown(*only, device("1.1.2", True)) == [a1, a2, c1]
    # Hidden in any case, also when asked for.
    assert monitor.shown(*only, group("1/1/1", True)) == [a2, b2]


@pytest.mark.parametrize(
    "kind", [kind for kind in RecordKind if kind is not RecordKind.TELEGRAM]
)
def test_rows_that_are_no_telegram(monitor: Filtered, kind: RecordKind) -> None:
    lamp, row = sent("1.1.1", "1/1/1"), event(kind)
    monitor.record(lamp, row)
    assert monitor.shown(group("1/1/1")) == [lamp]
    assert monitor.shown(device("1.1.1")) == [lamp]
    assert monitor.shown(group("1/1/1", True)) == [row]
    assert monitor.shown(device("1.1.1", True)) == [row]


def test_frames_of_the_bus_monitor(new_monitor: Callable[..., Filtered]) -> None:
    monitor = new_monitor(MonitorKind.BUS)
    tp1 = encode_tp1(source=0x1101, destination=0x0901, group=True, tpdu=b"\x00\x81")
    lamp, ack = (
        MonitorRecord(RecordKind.TELEGRAM, 0, build_busmon_ind(frame))
        for frame in (tp1, b"\xcc")
    )
    monitor.record(lamp, ack)
    assert monitor.right_click(ack) == []
    assert monitor.shown(group("1/1/1")) == [lamp]
    assert monitor.shown(device("1.1.1", True)) == [ack]


# --- the filters above the table ------------------------------------------


def test_the_filters_are_named_and_removed(monitor: Filtered) -> None:
    records = [
        sent("1.1.1", "1/1/1"),
        event(),
        sent("1.1.2", "1/1/2"),
        sent("1.1.1", "1/1/9"),
    ]
    monitor.record(*records)
    monitor.frame()
    assert monitor.chips == []
    monitor.shown(group("1/1/1"), device("1.1.1"), group("1/1/9", True))
    assert monitor.chips == [
        "Only: 1/1/1 Lamp Switch",
        "Only: 1.1.1 Actuator",
        "Hidden: 1/1/9",
    ]
    assert monitor.view.view == records[:1]
    monitor.screen.click(f"{table.ICON_REMOVE} Only: 1/1/1 Lamp Switch")
    assert monitor.view.address_filters == AddressFilters(
        (device("1.1.1"), group("1/1/9", True))
    )
    assert monitor.view.view == records[:1]
    monitor.screen.click(S.FILTER_REMOVE_ALL)
    monitor.frame()
    assert monitor.chips == []
    assert monitor.view.view == records


def test_the_filters_go_on_in_the_next_line(monitor: Filtered) -> None:
    long = GroupAddressEntry("1/1/1", "A lamp with a very long name " * 5)
    monitor.index.group_addresses[GroupAddress("1/1/1").raw] = long
    monitor.record(sent("1.1.1", "1/1/1"))
    monitor.screen.size = (360, 700)
    monitor.shown(*(group(f"1/1/{n}") for n in range(1, 6)))
    drawn = {
        label: rect
        for label, rect in monitor.drawn.items()
        if label.startswith((table.ICON_REMOVE, S.FILTER_REMOVE_ALL))
    }
    assert len(drawn) == 6
    window = 60 + 360  # where imgui puts a window at first
    assert all(right <= window for _left, _top, right in drawn.values())
    assert len({top for _left, top, _right in drawn.values()}) > 2
    # In a wide window they are beside each other.
    monitor.screen.size = (1000, 700)
    monitor.shown(*(group(f"1/1/{n}") for n in range(2, 6)))
    tops = {
        rect[1]
        for label, rect in monitor.drawn.items()
        if label.startswith(table.ICON_REMOVE)
    }
    assert len(tops) == 1


def test_a_name_with_number_signs_is_shown(monitor: Filtered) -> None:
    entry = GroupAddressEntry("1/1/1", "Lamp ## 1")
    monitor.index.group_addresses[GroupAddress("1/1/1").raw] = entry
    monitor.record(sent("1.1.1", "1/1/1"))
    monitor.shown(group("1/1/1"))
    assert monitor.chips == ["Only: 1/1/1 Lamp # # 1"]


# --- with the text field, export and print --------------------------------


def test_the_text_field_and_the_filters_count_together(monitor: Filtered) -> None:
    lamp, status, other = (
        sent("1.1.1", "1/1/1"),
        sent("1.1.1", "1/1/2"),
        sent("1.1.2", "1/1/1"),
    )
    monitor.record(lamp, status, other)
    monitor.view.filter = "actuator"
    assert monitor.shown() == [lamp, status]
    assert monitor.shown(group("1/1/1")) == [lamp]
    monitor.view.filter = ""
    monitor.frame()
    assert monitor.view.view == [lamp, other]


@pytest.mark.parametrize("text", ["", "actuator"])
def test_the_filtered_telegrams_are_exported(
    monitor: Filtered, tmp_path: Path, text: str
) -> None:
    lamp, status, other = (
        sent("1.1.1", "1/1/1", 1),
        sent("1.1.1", "1/1/2", 2),
        sent("1.1.2", "1/1/1", 3),
    )
    monitor.record(lamp, status, other)
    monitor.view.filter = text
    monitor.shown(group("1/1/1"))
    expected = [lamp] if text else [lamp, other]
    path = tmp_path / "part.xml"
    monitor.export(path, S.SCOPE_FILTERED.format(count=len(expected)))
    written = import_xml(path.read_bytes()).records
    assert [r.raw for r in written] == [r.raw for r in expected]
    monitor.press(table.ICON_PRINT, S.TOOL_PRINT)
    assert S.SCOPE_FILTERED.format(count=len(expected)) in monitor.screen.buttons
    monitor.screen.click(S.BTN_CANCEL)
    # All of them are still all of them.
    path = tmp_path / "all.xml"
    monitor.export(path, S.SCOPE_ALL.format(count=3))
    assert len(import_xml(path.read_bytes()).records) == 3


# --- what the filters leave alone -----------------------------------------


def test_everything_is_still_recorded(monitor: Filtered) -> None:
    before = [sent("1.1.1", "1/1/1"), sent("1.1.2", "1/1/2"), event()]
    monitor.record(*before)
    monitor.shown(group("1/1/1"), device("1.1.2", True))
    after = [sent("1.1.2", "1/1/2"), sent("1.1.1", "1/1/1"), sent("1.1.3", "1/1/3")]
    monitor.record(*after)
    monitor.frame()
    assert monitor.view.view == [before[0], after[1]]
    # The log is what is saved, and what the statistics, the timeline and the health checks read.
    assert monitor.log.snapshot() == [*before, *after]
    assert len(monitor.service.telegrams()) == 5
    counted = compute(monitor.log.snapshot(), monitor.index)
    assert counted.total == 5
    assert monitor.shown() == [*before, *after]


def test_each_monitor_has_filters_of_its_own(
    new_monitor: Callable[..., Filtered],
) -> None:
    monitor = new_monitor(MonitorKind.GROUP)
    monitor.shown(group("1/1/1"))
    others = [
        table.TelegramView(kind, monitor.service, monitor.connection)
        for kind in (MonitorKind.BUS, MonitorKind.ACTIVITY)
    ]
    assert [bool(view.address_filters) for view in others] == [False, False]
    others[0].address_filters = AddressFilters((device("1.1.1"),))
    assert not others[1].address_filters
    assert monitor.view.address_filters == AddressFilters((group("1/1/1"),))
    monitor.service.clear_address_filters()
    assert not any(view.address_filters for view in (monitor.view, *others))


def test_selecting_copying_and_double_clicks_with_a_filter(monitor: Filtered) -> None:
    chosen: list[int] = []
    monitor.view._on_select_device = chosen.append  # pyright: ignore[reportPrivateUsage]
    records = [sent("1.1.1", f"1/1/{1 + n % 2}", n) for n in range(8)]
    monitor.record(*records)
    monitor.click(records[1])
    lamps = records[::2]
    monitor.shown(group("1/1/1"))
    assert monitor.marked == [records[1]]
    monitor.click(lamps[0])
    monitor.click(lamps[2], SHIFT)
    assert monitor.marked == lamps[:3]
    assert len(monitor.copied()) == 3
    assert chosen == []
    monitor.click(lamps[3])
    monitor.click(lamps[3])
    assert chosen == [IndividualAddress("1.1.1").raw]
    monitor.shown()
    assert monitor.marked == [lamps[3]]


def test_a_right_click_keeps_the_marked_rows(monitor: Filtered) -> None:
    records = [sent("1.1.1", "1/1/1", n) for n in range(5)]
    monitor.record(*records)
    monitor.click(records[0])
    monitor.click(records[3], SHIFT)
    assert monitor.right_click(records[2])
    assert monitor.marked == records[:4]


def test_the_table_scrolls_along_with_new_telegrams(monitor: Filtered) -> None:
    monitor.record(*[sent("1.1.1", f"1/1/{1 + n % 2}", n) for n in range(200)])
    monitor.shown(group("1/1/1"))
    for _ in range(3):
        monitor.frame()
    monitor.record(sent("1.1.1", "1/1/2"), last := sent("1.1.1", "1/1/1"))
    for _ in range(3):
        monitor.frame()
    assert last.number in monitor.rows


# --- a large recording ----------------------------------------------------


@pytest.fixture
def checked(monkeypatch: pytest.MonkeyPatch) -> list[FrameInfo | None]:
    """The rows the filters were asked about."""
    asked: list[FrameInfo | None] = []
    passes = address_filter.AddressFilters.passes

    def note(self: AddressFilters, frame: FrameInfo | None) -> bool:
        asked.append(frame)
        return passes(self, frame)

    monkeypatch.setattr(address_filter.AddressFilters, "passes", note)
    return asked


def test_each_telegram_is_checked_once(
    monitor: Filtered, checked: list[FrameInfo | None]
) -> None:
    monitor.record(*[sent("1.1.1", f"1/1/{1 + n % 2}", n) for n in range(200)])
    monitor.frame()
    assert checked == []
    monitor.shown(group("1/1/1"))
    assert len(checked) == 200
    # Nor when a name in the project changes: the addresses do not.
    monitor.index.revision = "changed"
    for _ in range(3):
        monitor.frame()
    assert len(checked) == 200
    monitor.record(new := sent("1.1.1", "1/1/1"))
    for _ in range(3):
        monitor.frame()
    assert len(checked) == 201
    assert checked[-1] is new.frame


def test_a_full_log_is_filtered_in_small_steps(
    monitor: Filtered,
    checked: list[FrameInfo | None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """256 rows a frame, when each is as slow as can be."""
    monitor.record(*[sent("1.1.1", f"1/1/{1 + n % 2}", n) for n in range(1000)])
    monitor.frame()
    monkeypatch.setattr(table, "_FILTER_BUDGET", -1.0)
    monitor.shown(group("1/1/1"))
    done = [len(checked)]
    while monitor.view.filtering:
        monitor.frame()
        done.append(len(checked))
        # Only the rows in view are drawn, and get their texts.
        assert len(monitor.rows) < 60
        assert len(monitor.formatted) < 60
    assert done == [256, 512, 768, 1000]
    assert monitor.view.view == monitor.log.snapshot()[::2]
