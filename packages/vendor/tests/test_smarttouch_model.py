"""SmartTouch structure and edits on a small synthetic application, applied the way the editor
applies them."""

from dataclasses import replace

import pytest

from packages.vendor.tests.smarttouch_fixtures import (
    ALARM,
    CONTROL,
    FLOOR,
    LOGIC,
    PAGES,
    ROOM,
    SLOTS,
    Device,
    S,
    synthetic,
    synthetic_xml,
)
from xknxeditor.prod import parse_application_xml
from xknxeditor.vendor.smarttouch import (
    ROOT,
    Control,
    Page,
    SmartTouch,
    SmartTouchError,
    cells,
    layout,
    model,
)
from xknxeditor.vendor.smarttouch.layout import satisfies
from xknxeditor.vendor.smarttouch.profile import SMARTTOUCH_7


def _limit(monkeypatch: pytest.MonkeyPatch, **limits: int) -> None:
    """Give the panels other limits."""
    profile = replace(SMARTTOUCH_7, **limits)
    monkeypatch.setattr(model, "profile_of", lambda _application_id: profile)


@pytest.fixture
def device() -> Device:
    return Device(synthetic())


def _with_main(device: Device) -> Device:
    device.apply(device.touch().add_main_homepage())
    return device


def test_satisfies_tests_of_when_branches() -> None:
    assert satisfies("1", "1")
    assert satisfies("1 2 3", "2")
    assert satisfies("!=0", "4")
    assert not satisfies("!=0", "0")
    assert satisfies("<5", "4") and not satisfies(">=5", "4")
    assert satisfies("01", "1")
    assert not satisfies(None, "1")
    assert not satisfies("1", None)
    assert not satisfies("<x", "1")


def test_cells_of_a_control() -> None:
    assert cells(5, 1, 1, 4) == {5}
    assert cells(1, 2, 2, 4) == {1, 2, 5, 6}
    assert cells(1, 2, 2, 6) == {1, 2, 7, 8}


def test_layout_follows_the_naming(device: Device) -> None:
    found = layout(device.program)
    assert found is layout(device.program)
    for page in PAGES:
        channel = found.channels[page]
        assert len(channel.slots) == SLOTS
        assert [s.module_exists for s in channel.slots] == found.module_exists(page)
        # The n-th ModuleExists ref gates the n-th module.
        for slot in channel.slots:
            assert slot.chain[-1] == (slot.module_exists, "1")
    assert [s.definition for s in found.channels[3000].slots] == [FLOOR] * 2
    assert [s.definition for s in found.channels[10000].slots] == [ROOM] * 3
    assert found.channels[5200].slots[0].chain[0][1] == "1"
    switch, slider, scene = (found.controls[n] for n in (1, 4, 9))
    assert (switch.min_columns, switch.min_rows, switch.color_scheme) == (1, 1, 1)
    assert (slider.min_columns, slider.min_rows) == (2, 1)
    assert (scene.min_columns, scene.min_rows, scene.color_scheme) == (1, 2, 4)
    never = [r for r in found.refs.values() if not r.writable]
    assert {r.parameter_name for r in never} == {
        "P-0001-oPtr_ControlName",
        "P-0001-NumberDatapoint",
        *(f"P-{p:04X}-oPtr_ControlName" for p in PAGES),
    }


def test_defaults_are_an_empty_panel(device: Device) -> None:
    panel = device.touch().panel
    assert panel.homepages == panel.rooms == panel.floors == ()
    assert panel.alarms == panel.logic_functions == panel.orphans == ()
    assert not panel.alarms_enabled
    assert panel.door_communication
    assert [g.number for g in panel.settings] == [4400, 4200]
    assert all(len(g.refs) == 1 for g in panel.settings)


def test_main_homepage(device: Device) -> None:
    edits = device.touch().add_main_homepage()
    assert edits[0] == (device.touch().layout.named(ROOT, "FunctionCode")[0], "1")
    device.apply(edits)
    st = device.touch()
    assert st.panel.homepages == (Page(ROOT, ROOT, "Homepage", 0, ()),)
    with pytest.raises(ValueError, match="exists already"):
        st.add_main_homepage()
    with pytest.raises(ValueError, match="cannot be deleted"):
        st.delete(ROOT)
    with pytest.raises(ValueError, match="cannot be moved"):
        st.move(ROOT, 0)


def test_homepages_take_the_page_channels_in_order(device: Device) -> None:
    _with_main(device)
    for _ in range(3):
        device.apply(device.touch().add_page())
    homepages = device.touch().panel.homepages
    assert [(p.id, p.name, p.position) for p in homepages] == [
        (ROOT, "Homepage", 0),
        (10100, "Homepage 1", 1),
        (10200, "Homepage 2", 2),
        (10300, "Homepage 3", 3),
    ]
    with pytest.raises(ValueError, match="All page channels are in use"):
        device.touch().add_page()


def test_homepage_limit(device: Device, monkeypatch: pytest.MonkeyPatch) -> None:
    _limit(monkeypatch, max_homepages=2)
    _with_main(device)
    device.apply(device.touch().add_page(name="Second"))
    assert device.touch().panel.homepages[1].name == "Second"
    with pytest.raises(ValueError, match="at most 2 homepages"):
        device.touch().add_page()


def test_new_page_switches_stale_slots_off(device: Device) -> None:
    gate = layout(device.program).channels[10100].slots[1].module_exists
    device.ui.apply_parameter_values({gate: "1"})
    edits = device.touch().add_page()
    assert (gate, "0") in edits
    device.apply(edits)
    assert device.value(gate) == "0"


def test_floors_and_rooms_count_on_the_top_level(device: Device) -> None:
    _with_main(device)
    device.apply(device.touch().add_floor())
    device.apply(device.touch().add_room())
    st = device.touch()
    (room,) = st.panel.rooms
    (floor,) = st.panel.floors
    # Place 0 of the top level is the homepages', the rooms come before the floors.
    assert (room.id, room.name, room.position) == (10000, "Room 1", 1)
    assert (floor.id, floor.name, floor.position) == (3001, "Floor 1", 2)
    assert room.pages == (Page(10100, 10000, "Page 1", 0, ()),)
    device.apply(st.add_room(floor.id, "Kitchen"))
    st = device.touch()
    (kitchen,) = st.panel.floors[0].rooms
    assert (kitchen.id, kitchen.parent, kitchen.position) == (11000, 3001, 0)
    assert kitchen.pages[0].parent == 11000
    with pytest.raises(ValueError, match="cannot hold"):
        st.add_room(room.id)
    with pytest.raises(ValueError, match="cannot hold"):
        st.add_page(floor.id)


def test_room_page_limit(device: Device, monkeypatch: pytest.MonkeyPatch) -> None:
    _limit(monkeypatch, max_room_pages=2)
    device.apply(device.touch().add_room())
    room = device.touch().panel.rooms[0]
    device.apply(device.touch().add_page(room.id))
    assert [p.name for p in device.touch().panel.rooms[0].pages] == ["Page 1", "Page 2"]
    with pytest.raises(ValueError, match="at most 2 pages"):
        device.touch().add_page(room.id)


def test_floor_room_limit_and_free_modules(
    device: Device, monkeypatch: pytest.MonkeyPatch
) -> None:
    _limit(monkeypatch, max_floor_rooms=1)
    device.apply(device.touch().add_floor())
    floor = device.touch().panel.floors[0]
    device.apply(device.touch().add_room(floor.id))
    with pytest.raises(ValueError, match="at most 1 rooms"):
        device.touch().add_room(floor.id)
    device.apply(device.touch().add_floor())
    with pytest.raises(ValueError, match="All modules of channel 3000"):
        device.touch().add_floor()


def test_room_without_free_page_channel(device: Device) -> None:
    _with_main(device)
    for _ in range(3):
        device.apply(device.touch().add_page())
    device.apply(device.touch().add_room())
    assert device.touch().panel.rooms[0].pages == ()


def test_controls_on_the_grid(device: Device) -> None:
    _with_main(device)
    st = device.touch()
    edits = st.add_control(ROOT, 1, 0, "Light")
    slot = layout(device.program).channels[ROOT].slots[0]
    assert edits[0] == (slot.module_exists, "1")
    assert edits[1] == (f"{slot.instance}_P-1_R-1", "1")
    device.apply(edits)
    device.apply(device.touch().add_control(ROOT, 9, 3))
    st = device.touch()
    light, scene = st.panel.homepages[0].controls
    assert light == Control(1011, ROOT, 1, 1, "Light", 0, 1, 1, 0, slot.instance)
    assert (scene.id, scene.name, scene.columns, scene.rows) == (1012, "Scene", 1, 2)
    assert device.instances() >= {slot.instance}
    with pytest.raises(ValueError, match="overlaps the control 'Scene'"):
        st.add_control(ROOT, 4, 6)
    with pytest.raises(ValueError, match="does not fit"):
        st.add_control(ROOT, 4, 11)
    with pytest.raises(ValueError, match="does not fit"):
        st.add_control(ROOT, 9, 12)
    with pytest.raises(ValueError, match="not on the page's grid"):
        st.add_control(ROOT, 1, 16)
    with pytest.raises(ValueError, match="Unknown control type"):
        st.add_control(ROOT, 2, 5)
    with pytest.raises(ValueError, match="not a page"):
        st.add_control(1011, 1, 5)
    device.apply(st.add_control(ROOT, 4, 1))
    with pytest.raises(ValueError, match="at most 3 controls"):
        device.touch().add_control(ROOT, 1, 15)


def test_control_slot_with_its_gate_on_is_reused(device: Device) -> None:
    _with_main(device)
    for position in (0, 1, 2):
        device.apply(device.touch().add_control(ROOT, 1, position))
    slot = layout(device.program).channels[ROOT].slots[1]
    fc = f"{slot.instance}_P-1_R-1"
    device.ui.apply_parameter_values({fc: "0"})
    st = device.touch()
    assert [c.slot for c in st.panel.homepages[0].controls] == [1, 3]
    edits = st.add_control(ROOT, 9, 5)
    assert edits[0] == (fc, "9")
    device.apply(edits)
    assert device.touch().item(1012).function_code == 9


def test_move_and_resize_controls(device: Device) -> None:
    _with_main(device)
    device.apply(device.touch().add_control(ROOT, 1, 0))
    device.apply(device.touch().add_control(ROOT, 9, 1))
    st = device.touch()
    with pytest.raises(ValueError, match="overlaps"):
        st.move_control(1011, 5)
    assert st.move_control(1011, 0) == []
    device.apply(st.move_control(1011, 2))
    with pytest.raises(ValueError, match="cannot be 3 columns wide"):
        device.touch().resize_control(1011, 3)
    device.apply(device.touch().resize_control(1011, 2))
    switch = device.touch().item(1011)
    assert isinstance(switch, Control)
    assert (switch.position, switch.columns) == (2, 2)
    with pytest.raises(ValueError, match="has a fixed size"):
        device.touch().resize_control(1012, 2)
    with pytest.raises(ValueError, match="does not fit"):
        device.touch().move_control(1011, 3)
    with pytest.raises(ValueError, match="not a control"):
        device.touch().move_control(ROOT, 3)
    device.touch().check_grid(ROOT)


def test_check_grid_finds_overlaps(device: Device) -> None:
    _with_main(device)
    device.apply(device.touch().add_control(ROOT, 1, 0))
    device.apply(device.touch().add_control(ROOT, 1, 1))
    size = device.touch()._special(
        layout(device.program).channels[ROOT].slots[0], "ControlSize"
    )
    assert size is not None
    device.apply([(size, "1")])
    with pytest.raises(ValueError, match="overlaps"):
        device.touch().check_grid(ROOT)


def test_delete_control_sets_its_parameters_back(device: Device) -> None:
    _with_main(device)
    device.apply(device.touch().add_control(ROOT, 1, 5, "Light"))
    device.apply(device.touch().resize_control(1011, 2))
    slot = layout(device.program).channels[ROOT].slots[0]
    ptr = f"{slot.instance}_P-6_R-6"
    datapoints = f"{slot.instance}_P-7_R-7"
    device.ui.apply_parameter_values({datapoints: "9", ptr: "3"})
    edits = dict(device.touch().delete(1011))
    # Also the parameters the configuration never writes go back to their defaults.
    assert (edits[datapoints], edits[ptr]) == ("4", "0")
    assert (edits[f"{slot.instance}_P-1_R-1"], edits[slot.module_exists]) == ("0", "0")
    device.delete(1011)
    assert device.touch().panel.homepages[0].controls == ()
    assert slot.instance not in device.instances()
    assert device.value(slot.module_exists) == "0"
    # The slot comes back with the defaults, not with what it had.
    device.apply(device.touch().add_control(ROOT, 1, 0))
    assert device.touch().item(1011) == Control(
        1011, ROOT, 1, 1, "Switch", 0, 1, 1, 0, slot.instance
    )
    assert (device.value(datapoints), device.value(ptr)) == ("4", "0")


def test_delete_room_takes_its_pages_and_controls(device: Device) -> None:
    _with_main(device)
    device.apply(device.touch().add_room())
    device.apply(device.touch().add_floor())
    room = device.touch().panel.rooms[0]
    page = room.pages[0]
    device.apply(device.touch().add_control(page.id, 1, 0))
    edits = dict(device.touch().delete(room.id))
    fc = layout(device.program).named(page.id, "FunctionCode")[0]
    gate = layout(device.program).channels[10000].slots[0].module_exists
    assert edits[f"{CONTROL}_M-4_MI-1_P-1_R-1"] == edits[fc] == edits[gate] == "0"
    device.delete(room.id)
    st = device.touch()
    assert st.panel.rooms == ()
    assert st.panel.floors[0].position == 1
    assert device.value(fc) == "0"
    assert (
        device.value(layout(device.program).named(page.id, "ControlName")[0]) == "Page"
    )
    assert not any(
        i.startswith(f"{ROOM}_") or i.startswith(f"{CONTROL}_M-4")
        for i in device.instances()
    )
    with pytest.raises(ValueError, match="No page, room"):
        st.delete(room.id)


def test_delete_page_renumbers_its_siblings(device: Device) -> None:
    _with_main(device)
    for _ in range(3):
        device.apply(device.touch().add_page())
    device.delete(10100)
    assert [(p.id, p.position) for p in device.touch().panel.homepages] == [
        (ROOT, 0),
        (10200, 1),
        (10300, 2),
    ]


def test_move_pages_rooms_and_floors(device: Device) -> None:
    _with_main(device)
    device.apply(device.touch().add_page())
    device.apply(device.touch().add_page())
    device.apply(device.touch().move(10200, 1))
    assert [p.id for p in device.touch().panel.homepages] == [ROOT, 10200, 10100]
    with pytest.raises(ValueError, match=r"out of range 1\.\.2"):
        device.touch().move(10200, 0)
    device.apply(device.touch().add_room())
    device.apply(device.touch().add_floor())
    device.apply(device.touch().add_floor())
    st = device.touch()
    room = st.panel.rooms[0]
    floors = [f.id for f in st.panel.floors]
    device.apply(st.move(floors[1], 0))
    st = device.touch()
    assert [(f.id, f.position) for f in st.panel.floors] == [
        (floors[1], 2),
        (floors[0], 3),
    ]
    device.apply(st.move(room.id, 0, floors[0]))
    st = device.touch()
    assert st.panel.rooms == ()
    assert [(f.id, f.position) for f in st.panel.floors] == [
        (floors[1], 1),
        (floors[0], 2),
    ]
    moved = st.panel.floors[1].rooms[0]
    assert (moved.id, moved.parent, moved.position) == (room.id, floors[0], 0)
    # A homepage becomes a room page.
    device.apply(st.move(10100, 1, room.id))
    st = device.touch()
    assert [p.id for p in st.panel.floors[1].rooms[0].pages] == [10300, 10100]
    assert [p.id for p in st.panel.homepages] == [ROOT, 10200]
    with pytest.raises(ValueError, match="Floors are on the top level"):
        st.move(floors[0], 0, room.id)
    with pytest.raises(ValueError, match="cannot hold"):
        st.move(room.id, 0, room.id)


def test_move_limits(device: Device, monkeypatch: pytest.MonkeyPatch) -> None:
    _limit(monkeypatch, max_room_pages=1)
    device.apply(device.touch().add_room())
    device.apply(device.touch().add_page())
    room = device.touch().panel.rooms[0]
    with pytest.raises(ValueError, match="at most 1 pages"):
        device.touch().move(10200, 0, room.id)


def test_move_a_room_to_a_full_floor(
    device: Device, monkeypatch: pytest.MonkeyPatch
) -> None:
    _limit(monkeypatch, max_floor_rooms=1)
    device.apply(device.touch().add_floor())
    device.apply(device.touch().add_room(3001))
    device.apply(device.touch().add_room())
    with pytest.raises(SmartTouchError) as refused:
        device.touch().move(11000, 0, 3001)
    assert refused.value.key == "floor_rooms"
    # Within the full floor its room can still be moved.
    assert device.touch().move(10000, 0) == []


def test_the_first_page_of_a_new_room_takes_the_first_place(device: Device) -> None:
    """Its channel may keep a position from before."""
    position = layout(device.program).named(10100, "Position")[0]
    device.ui.apply_parameter_values({position: "4"})
    device.apply(device.touch().add_room())
    assert [p.position for p in device.touch().panel.rooms[0].pages] == [0]


def test_move_to_the_homepages_up_to_the_limit(
    device: Device, monkeypatch: pytest.MonkeyPatch
) -> None:
    _limit(monkeypatch, max_homepages=3)
    _with_main(device)
    device.apply(device.touch().add_page())
    device.apply(device.touch().add_room())
    room = device.touch().panel.rooms[0]
    device.apply(device.touch().add_page(room.id))
    page, other = (p.id for p in device.touch().panel.rooms[0].pages)
    device.apply(device.touch().move(page, 2, ROOT))
    assert [p.id for p in device.touch().panel.homepages] == [ROOT, 10100, page]
    with pytest.raises(ValueError, match="at most 3 homepages"):
        device.touch().move(other, 1, ROOT)


def test_rename_and_name_length(device: Device) -> None:
    _with_main(device)
    device.apply(device.touch().add_room())
    st = device.touch()
    room = st.panel.rooms[0]
    device.apply(st.rename(room.id, "Bath"))
    device.apply(device.touch().rename(ROOT, "Start"))
    st = device.touch()
    assert (st.panel.rooms[0].name, st.panel.homepages[0].name) == ("Bath", "Start")
    assert st.rename(room.id, "Bath") == []
    with pytest.raises(ValueError, match="longer than 36 bytes"):
        st.rename(room.id, "ä" * 19)
    st.rename(room.id, "ä" * 18)


def test_orphans(device: Device) -> None:
    device.apply(device.touch().add_room())
    page = device.touch().panel.rooms[0].pages[0]
    parent = layout(device.program).named(page.id, "ParentId")[0]
    device.ui.apply_parameter_values({parent: "12000"})
    st = device.touch()
    assert st.panel.rooms[0].pages == ()
    (orphan,) = st.panel.orphans
    assert isinstance(orphan, Page) and orphan.parent == 12000
    device.delete(page.id)
    assert device.touch().panel.orphans == ()
    room = device.touch().panel.rooms[0]
    device.apply(device.touch().add_floor())
    device.apply(device.touch().move(room.id, 0, 3001))
    device.delete(3001)
    assert device.touch().panel.orphans == device.touch().panel.rooms == ()


def test_alarms_need_to_be_enabled(device: Device) -> None:
    with pytest.raises(ValueError, match="not enabled"):
        device.touch().add_alarm()
    enable = layout(device.program).named(5200, "UseAlarmmessages")[0]
    device.apply([(enable, "1")])
    device.apply(device.touch().add_alarm())
    device.apply(device.touch().add_alarm())
    st = device.touch()
    assert st.panel.alarms_enabled
    assert [(a.id, a.name) for a in st.panel.alarms] == [
        (5201, "Message 1"),
        (5202, "Message 2"),
    ]
    with pytest.raises(ValueError, match="All modules of channel 5200"):
        st.add_alarm()
    # The name is read-only in the parameters, yet it is renamed.
    device.apply(st.rename(5201, "Fire"))
    st = device.touch()
    assert st.panel.alarms[0].name == "Fire"
    device.delete(5201)
    st = device.touch()
    assert [a.id for a in st.panel.alarms] == [5202]
    assert not any(i.startswith(f"{ALARM}_M-1_") for i in device.instances())
    device.apply(st.add_alarm())
    assert device.touch().panel.alarms[0].name == "Message 1"


def test_logic_functions(device: Device) -> None:
    device.apply(device.touch().add_logic_function())
    st = device.touch()
    (logic,) = st.panel.logic_functions
    assert (logic.id, logic.name, logic.function_code) == (5100, "Channel 1", 1)
    assert logic.instance == f"{LOGIC}_M-1_MI-1"
    with pytest.raises(ValueError, match="longer than 26 bytes"):
        st.rename(5100, "x" * 27)
    device.apply(st.rename(5100, "x" * 26))
    device.delete(5100)
    assert device.touch().panel.logic_functions == ()
    with pytest.raises(ValueError, match="has no channel 5300"):
        device.touch().add_scene_actuator()


def test_check_edit(device: Device) -> None:
    _with_main(device)
    device.apply(device.touch().add_control(ROOT, 1, 0))
    st = device.touch()
    instance = layout(device.program).channels[ROOT].slots[0].instance
    name = st._special(layout(device.program).channels[ROOT].slots[0], "ControlName")
    assert name is not None
    st.check_edit(name, "Lamp")
    with pytest.raises(ValueError, match="longer than 36"):
        st.check_edit(name, "x" * 37)
    for locked in (
        f"{instance}_P-1_R-1",
        f"{instance}_P-2_R-2",
        layout(device.program).channels[ROOT].slots[0].module_exists,
        layout(device.program).named(ROOT, "FunctionCode")[0],
    ):
        with pytest.raises(ValueError, match="kept by the configuration"):
            st.check_edit(locked, "1")
    low, high = f"{instance}_P-9_R-9", f"{instance}_P-10_R-10"
    st.check_edit(low, "20")
    st.check_edit(high, "10")
    with pytest.raises(ValueError, match="minimum must not be above its maximum"):
        st.check_edit(low, "21")
    with pytest.raises(ValueError, match="minimum must not be above its maximum"):
        st.check_edit(high, "9")
    size = f"{instance}_P-8_R-8"
    st.check_edit(size, "1")
    device.apply(device.touch().add_control(ROOT, 1, 1))
    with pytest.raises(ValueError, match="overlaps"):
        device.touch().check_edit(size, "1")
    with pytest.raises(ValueError, match="Unknown parameter"):
        st.check_edit(f"{S}_P-999_R-999", "1")


def test_page_link_targets(device: Device) -> None:
    _with_main(device)
    device.apply(device.touch().add_room())
    assert device.touch().page_link_targets() == [ROOT, 10100, 4400, 4300, 4200]
    door = layout(device.program).named(4200, "Usdoco")[0]
    enable = layout(device.program).named(5200, "UseAlarmmessages")[0]
    device.apply([(door, "0"), (enable, "1")])
    assert device.touch().page_link_targets() == [ROOT, 10100, 4400, 4300, 5200]


def _logic(device: Device) -> tuple[str, str, str]:
    """A logic function: its FunctionCode, the parameter of function 1 and that of 2."""
    device.apply(device.touch().add_logic_function())
    instance = device.touch().panel.logic_functions[0].instance
    return (f"{instance}_P-2_R-2", f"{instance}_P-5_R-5", f"{instance}_P-6_R-6")


def test_delete_resets_values_a_function_hides(device: Device) -> None:
    fc, operation, inputs = _logic(device)
    device.apply([(operation, "1")])
    device.apply([(fc, "2"), (inputs, "5")])
    assert not device.active(operation)
    edits = dict(device.touch().delete(5100))
    assert (edits[operation], edits[inputs]) == ("0", "2")
    device.delete(5100)
    # The slot is used again with the defaults, not with what was set before.
    device.apply(device.touch().add_logic_function())
    assert device.touch().panel.logic_functions[0].instance in operation
    assert device.value(operation) == "0"
    device.apply([(fc, "2")])
    assert device.value(inputs) == "2"


def test_inactive_logic_function_stays_addressable(device: Device) -> None:
    fc, _operation, _inputs = _logic(device)
    device.apply([(fc, "0")])
    st = device.touch()
    (logic,) = st.panel.logic_functions
    assert (logic.id, logic.function_code) == (5100, 0)
    assert st.item(5100) == logic
    device.apply(st.rename(5100, "Off"))
    device.apply([(fc, "2")])
    assert device.touch().panel.logic_functions[0].function_code == 2
    device.apply([(fc, "0")])
    device.delete(5100)
    assert device.touch().panel.logic_functions == ()
    # Its slot is free again.
    device.apply(device.touch().add_logic_function())
    assert [f.id for f in device.touch().panel.logic_functions] == [5100]


def test_ranges_pair_minimum_and_maximum_by_name(device: Device) -> None:
    _with_main(device)
    device.apply(device.touch().add_control(ROOT, 1, 0))
    instance = layout(device.program).channels[ROOT].slots[0].instance
    object_min, object_max, shown_min, shown_max = (
        f"{instance}_P-{n}_R-{n}" for n in range(11, 15)
    )
    device.apply([(shown_max, "10")])
    st = device.touch()
    # The displayed minimum is checked against the displayed maximum (10), not against the
    # first maximum of the control (20, or the object maximum 100).
    with pytest.raises(SmartTouchError, match="minimum must not be above") as refused:
        st.check_edit(shown_min, "15")
    assert refused.value.key == "minimum_above_maximum"
    assert refused.value.values == {"parameter": "P-0001-Midiva_Min"}
    st.check_edit(shown_min, "10")
    st.check_edit(object_min, "50")
    with pytest.raises(SmartTouchError):
        st.check_edit(object_max, "-1")
    st.check_edit(shown_max, "0")
    with pytest.raises(SmartTouchError):
        st.check_edit(shown_max, "-1")
    # A value that is no number is left to the check of its type.
    st.check_edit(shown_min, "x")


def test_orphan_moves_to_a_parent(device: Device) -> None:
    device.apply(device.touch().add_room())
    device.apply(device.touch().add_room())
    first, second = device.touch().panel.rooms
    page = first.pages[0]
    parent = layout(device.program).named(page.id, "ParentId")[0]
    device.ui.apply_parameter_values({parent: "12000"})
    assert device.touch().panel.orphans[0].id == page.id
    device.apply(device.touch().move(page.id, 1, second.id))
    st = device.touch()
    assert st.panel.orphans == ()
    assert [(p.id, p.position) for p in st.panel.rooms[1].pages] == [
        (second.pages[0].id, 0),
        (page.id, 1),
    ]


@pytest.mark.parametrize("parent", ["3001", "10100"])
def test_orphan_page_under_an_item_that_holds_no_pages(
    device: Device, parent: str
) -> None:
    """Its parent is a floor, or the page itself: it can still be moved and deleted."""
    _with_main(device)
    device.apply(device.touch().add_floor())
    device.apply(device.touch().add_page())
    ref = layout(device.program).named(10100, "ParentId")[0]
    device.ui.apply_parameter_values({ref: parent})
    assert [p.id for p in device.touch().panel.orphans] == [10100]
    device.apply(device.touch().move(10100, 1, ROOT))
    assert [p.id for p in device.touch().panel.homepages] == [ROOT, 10100]
    device.ui.apply_parameter_values({ref: parent})
    device.delete(10100)
    panel = device.touch().panel
    assert panel.orphans == () and [p.id for p in panel.homepages] == [ROOT]
    assert [f.id for f in panel.floors] == [3001]


def test_orphan_room_under_an_item_that_holds_no_rooms(device: Device) -> None:
    device.apply(device.touch().add_room())
    device.apply(device.touch().add_room())
    touch = device.touch()
    ref = touch.layout.suffixed(touch.layout.channels[10000].slots[1], "ParentId")[0]
    device.ui.apply_parameter_values({ref: "10000"})
    assert [r.id for r in device.touch().panel.orphans] == [11000]
    device.apply(device.touch().move(11000, 0, ROOT))
    assert [r.id for r in device.touch().panel.rooms] == [11000, 10000]
    device.ui.apply_parameter_values({ref: "10000"})
    device.delete(11000)
    panel = device.touch().panel
    assert panel.orphans == () and [r.id for r in panel.rooms] == [10000]


def test_refusals_name_their_rule(device: Device) -> None:
    _with_main(device)
    st = device.touch()
    with pytest.raises(SmartTouchError) as refused:
        st.rename(ROOT, "ä" * 19)
    assert (refused.value.key, refused.value.values) == (
        "name_too_long",
        {"name": "ä" * 19, "limit": 36},
    )
    assert str(refused.value) == f"The name {'ä' * 19!r} is longer than 36 bytes"
    assert isinstance(refused.value, ValueError)
    device.apply(st.add_control(ROOT, 4, 0, "Dim"))
    with pytest.raises(SmartTouchError) as refused:
        device.touch().add_control(ROOT, 1, 1)
    assert (refused.value.key, refused.value.values) == ("overlaps", {"name": "Dim"})
    with pytest.raises(SmartTouchError) as refused:
        device.touch().add_control(ROOT, 4, 3)
    assert refused.value.key == "does_not_fit"
    with pytest.raises(SmartTouchError) as refused:
        device.touch().add_control(ROOT, 1, 16)
    assert refused.value.key == "off_grid"
    with pytest.raises(SmartTouchError) as refused:
        device.touch().resize_control(1011, 4)
    assert refused.value.values == {"name": "Dim", "columns": 4}
    for _ in range(3):
        device.apply(device.touch().add_page())
    with pytest.raises(SmartTouchError) as refused:
        device.touch().add_page()
    assert refused.value.key in SmartTouchError.LIMITS


def test_texts_follow_the_program_not_the_cached_layout(device: Device) -> None:
    german = parse_application_xml(
        synthetic_xml()
        .replace(b'Text="Settings 4400"', b'Text="Einstellungen 4400"')
        .replace(
            f'Text="Switch" Value="1" Id="{S}_PT-CTRL_EN-1"'.encode(),
            f'Text="Schalter" Value="1" Id="{S}_PT-CTRL_EN-1"'.encode(),
        )
        .replace(b'Text="Use alarms"', b'Text="Meldungen nutzen"'),
        "M-00FA",
    )[0].program
    english = device.touch()
    assert english.texts.channels[4400] == "Settings 4400"
    st = SmartTouch(german, lambda _ref: None, lambda _ref: True)
    assert st.layout is english.layout
    assert st.panel.settings[0].text == "Einstellungen 4400"
    assert (st.texts.controls[1], english.texts.controls[1]) == ("Schalter", "Switch")
    use = st.layout.refs[st.layout.named(5200, "UseAlarmmessages")[0]]
    assert st.texts.parameter(use) == "Meldungen nutzen"
