"""A panel is configured, compiled to the device's memory and read back from it, on small
synthetic panels of each family."""

import re
from dataclasses import replace

import pytest

from packages.vendor.tests.smarttouch_fixtures import Device, synthetic
from packages.vendor.tests.smarttouch_memory_fixtures import (
    BLOCK,
    FTS_DISPLAY,
    LITTLE_ENDIAN,
    OFF,
    ROOMTOUCH,
    SMARTTOUCH_7,
    SMARTTOUCH_10,
    Family,
    panel,
    panel_xml,
)
from xknxeditor.prod import parse_application_xml
from xknxeditor.vendor.smarttouch import ROOT, layout
from xknxeditor.vendor.smarttouch.recover import (
    Plan,
    editable_refs,
    gate_values,
    plan,
    read_ranges,
    table_entries,
    table_size,
)

pytestmark = pytest.mark.usefixtures("own_layouts")

FAMILIES = pytest.mark.parametrize(
    "family",
    [SMARTTOUCH_7, LITTLE_ENDIAN, SMARTTOUCH_10, ROOMTOUCH, FTS_DISPLAY],
    ids=["smarttouch_7", "little_endian", "smarttouch_10", "roomtouch", "fts_display"],
)


def _plan(family: Family) -> Plan:
    found = plan(panel(family).program)
    assert found is not None
    return found


def _segment(device: Device, family: Family) -> bytes:
    return device.ui.encode_to_memory()[_plan(family).segment]


def _set_named(device: Device, channel: int, special: str, value: str) -> None:
    device.apply([(device.touch().layout.named(channel, special)[0], value)])


def _configured(family: Family) -> Device:
    """A panel with pages, every control type and one or two of each kind of function."""
    device = Device(panel(family))
    if family.upright:
        _set_named(device, 4400, "PanelPresentation", "1")
    device.apply(device.touch().add_main_homepage())
    device.apply(device.touch().add_page(name="Second"))
    touch = device.touch()
    # A page with a layout of its own starts with one cell: widen it for two controls.
    first, second = (p.id for p in touch.panel.homepages)
    if touch.grid(first) == (1, 1):
        _set_named(device, first, "PanelControlNumber", "2")
    device.apply(device.touch().add_control(first, 4, 0, "Dim"))
    device.apply(device.touch().add_control(first, 1, 2, "Light"))
    device.apply(device.touch().add_control(second, 9, 0))
    if family.rooms:
        device.apply(device.touch().add_floor("Ground"))
        device.apply(device.touch().add_room(3001, "Bath"))
        device.apply(device.touch().add_room(name="Hall"))
    if 5200 in device.touch().layout.channels:
        _set_named(device, 5200, "UseAlarmmessages", "1")
        device.apply(device.touch().add_alarm("Fire"))
    for kind in device.touch().profile.functions:
        if kind.channel in device.touch().layout.channels and kind.key != "alarms":
            device.apply(device.touch().add_function(kind.key))
            device.apply(device.touch().add_function(kind.key))
    # The second logic function is of the second kind, which shares the first one's flag.
    logic = device.touch().panel.logic_functions[1]
    device.apply([(f"{logic.instance}_P-1_R-1", "2")])
    return device


def _read_back(family: Family, segment: bytes) -> Device:
    """A new device with what the memory tells: every stored parameter, and the gates, which
    count more than the first of several types sharing a flag that decoding it gives."""
    found = _plan(family)
    device = Device(panel(family))
    gates = gate_values(found, segment)
    device.ui.apply_parameter_values(dict(gates))
    segments = {found.segment: segment}
    stored = device.ui.decode_stored_parameters(segments, {})
    values = {
        ref_id: value
        for ref_id, ref in layout(device.program).refs.items()
        if (value := stored.get(ref.parameter_id)) is not None
        and ref_id in layout(device.program).order
    }
    values |= {
        ref_id: value
        for ref_id, value in device.ui.decode_module_parameters(segments, {}).items()
        if value is not None
    }
    device.ui.apply_parameter_values({**values, **gates})
    return device


def _active_values(device: Device) -> dict[str, str | None]:
    return {r: device.value(r) for r in device.ui.active_parameter_ref_ids()}


@FAMILIES
def test_a_configured_panel_comes_back(family: Family) -> None:
    device = _configured(family)
    segment = _segment(device, family)
    recovered = _read_back(family, segment)
    assert recovered.touch().panel == device.touch().panel
    assert _active_values(recovered) == _active_values(device)
    assert _segment(recovered, family) == segment
    assert recovered.touch().repair() == []


@FAMILIES
def test_a_new_panel_comes_back_empty(family: Family) -> None:
    device = Device(panel(family))
    segment = _segment(device, family)
    values = gate_values(_plan(family), segment)
    gates = [g for g in _plan(family).gates if g.module_exists is not None]
    assert all(values[g.module_exists or ""] == "0" for g in gates)
    assert _active_values(_read_back(family, segment)) == _active_values(device)


@FAMILIES
def test_every_flag_of_the_table_is_a_gates(family: Family) -> None:
    found = _plan(family)
    entries = table_entries(_segment(Device(panel(family)), family)[found.table :])
    assert {g.address for g in found.gates} == {
        found.table + table_size(n) - len(OFF) for n in range(1, len(entries) + 1)
    }


@FAMILIES
def test_the_parts_to_read_hold_the_whole_configuration(family: Family) -> None:
    """The defaults with the function table and only the parts named are the whole segment."""
    found = _plan(family)
    default = _segment(Device(panel(family)), family)
    segment = _segment(_configured(family), family)
    ranges = read_ranges(found, segment[found.table :], default)
    assert ranges is not None
    data = bytearray(default)
    data[found.table :] = segment[found.table :]
    for start, end in ranges:
        data[start:end] = segment[start:end]
    assert bytes(data) == segment
    assert sum(end - start for start, end in ranges) < found.table


def test_deleted_items_do_not_come_back() -> None:
    device = _configured(SMARTTOUCH_7)
    logic = device.touch().panel.logic_functions
    for item_id in (1011, logic[0].id, 10000, 3001):
        if item_id == 3001:
            assert device.touch().panel.floors[0].rooms == ()
        device.delete(item_id)
    recovered = _read_back(SMARTTOUCH_7, _segment(device, SMARTTOUCH_7)).touch().panel
    assert recovered == device.touch().panel
    assert [c.name for c in recovered.homepages[0].controls] == ["Light"]
    assert [f.id for f in recovered.logic_functions] == [logic[1].id]
    assert recovered.floors == ()


def test_a_damaged_block_leaves_only_its_own_type_open() -> None:
    device = _configured(SMARTTOUCH_7)
    segment = bytearray(_segment(device, SMARTTOUCH_7))
    values = gate_values(_plan(SMARTTOUCH_7), bytes(segment))
    slots = device.touch().layout.channels[ROOT].slots
    code = device.touch().layout.suffixed(slots[0], "FunctionCode")[0]
    assert values[code] == "4"
    # The block after the settings' and the page's; its first two bytes name the type.
    assert segment[2 * BLOCK : 2 * BLOCK + 2] == b"\x00\x04"
    segment[2 * BLOCK : 2 * BLOCK + 2] = b"\xff\xff"
    damaged = gate_values(_plan(SMARTTOUCH_7), bytes(segment))
    assert damaged == {r: v for r, v in values.items() if r != code}


def test_a_flag_of_no_type_leaves_the_type_open() -> None:
    found = _plan(SMARTTOUCH_7)
    segment = bytearray(_segment(_configured(SMARTTOUCH_7), SMARTTOUCH_7))
    gate = next(g for g in found.gates if g.module_exists is not None)
    segment[gate.address : gate.address + 2] = b"\x12\x34"
    values = gate_values(found, bytes(segment))
    assert values[gate.module_exists or ""] == "1"
    assert gate.function_code not in values


@pytest.mark.parametrize("cut", [0, 1, 2, 3, 7, 8, 9])
def test_a_cut_function_table_tells_no_more_than_it_holds(cut: int) -> None:
    found = _plan(SMARTTOUCH_7)
    segment = _segment(_configured(SMARTTOUCH_7), SMARTTOUCH_7)
    whole = gate_values(found, segment)
    part = gate_values(found, segment[: found.table + cut])
    assert part.items() <= whole.items()
    # Only a whole first entry (the count, an offset and a flag) tells its page is on.
    page = layout(panel(SMARTTOUCH_7).program).named(ROOT, "FunctionCode")[0]
    assert part == ({page: "1"} if cut >= table_size(1) else {})
    assert read_ranges(found, segment[found.table : found.table + cut], segment) is None


def test_editable_refs_are_the_hidden_ones_the_configuration_writes() -> None:
    program = panel(SMARTTOUCH_7).program
    refs = layout(program).refs
    names = {refs[r].parameter_name.rsplit("-", 1)[-1] for r in editable_refs(program)}
    assert names == {
        "FunctionCode",
        "ControlId",
        "ParentId",
        "Position",
        "ModuleExists",
        "AsLinkPage",
        "FuncTable",
    }


def test_no_plan_without_a_function_table() -> None:
    assert plan(synthetic().program) is None


@pytest.mark.parametrize(
    ("app", "pattern", "replacement"),
    [
        # The table's offset is no number.
        (
            "M-0007_A-6136-32-0002",
            rb'(Name="Ext-P-FuncTable"[^>]* Value=")\d+',
            rb"\1?",
        ),
        # No FunctionCode has flags.
        ("M-0007_A-6136-32-0003", rb' BinaryValue="[^"]*"', b""),
    ],
)
def test_no_plan_for_a_table_that_cannot_be_read(
    app: str, pattern: bytes, replacement: bytes
) -> None:
    xml, count = re.subn(
        pattern, replacement, panel_xml(replace(SMARTTOUCH_7, app=app))
    )
    assert count
    assert plan(parse_application_xml(xml, app[:6])[0].program) is None
