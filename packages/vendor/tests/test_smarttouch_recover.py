"""Reading a SmartTouch back: the function table, the parts of the segment to read and the gates
its flags and blocks tell."""

from packages.vendor.tests.smarttouch_fixtures import Device, product
from xknxeditor.vendor.smarttouch import LOGIC_FUNCTIONS, ROOT, layout
from xknxeditor.vendor.smarttouch.recover import (
    OFF,
    Entry,
    Gate,
    Kind,
    Plan,
    editable_refs,
    gate_values,
    plan,
    read_ranges,
    table_entries,
    table_size,
)

ON = b"\xb0\x00"


def _table(*entries: tuple[int, bytes]) -> bytes:
    data = len(entries).to_bytes(2, "big")
    for offset, flag in entries:
        data += offset.to_bytes(4, "big") + flag
    return data


def test_table_entries() -> None:
    data = _table((28, ON), (76, OFF))
    assert table_entries(data) == [Entry(28, ON), Entry(76, OFF)]
    assert table_size(2) == len(data)
    # Cut short: the entries it holds.
    assert table_entries(data[:-1]) == [Entry(28, ON)]
    assert table_entries(b"\x00\x00") == []


def _plan(table: int = 100) -> Plan:
    return Plan("RS", table, (), frozenset({"RS"}))


def _segment(table: bytes, at: int = 100, size: int = 200) -> bytes:
    data = bytearray(size)
    data[at : at + len(table)] = table
    return bytes(data)


def test_read_ranges_take_the_blocks_switched_on() -> None:
    entries = ((10, ON), (20, OFF), (30, OFF), (40, ON), (60, OFF))
    device = _table(*entries)
    # The third entry is switched on by default only, the last on the device only.
    default = _segment(_table((10, ON), (20, OFF), (30, ON), (40, OFF), (60, OFF)))
    assert read_ranges(_plan(), device, default) == [(0, 20), (30, 60)]
    device = _table((10, OFF), (20, OFF), (30, OFF), (40, OFF), (60, ON))
    assert read_ranges(_plan(), device, default) == [(0, 20), (30, 40), (60, 100)]


def test_read_ranges_read_all_of_a_table_that_does_not_fit() -> None:
    default = _segment(_table((10, ON), (20, OFF)))
    assert read_ranges(_plan(), _table((20, ON), (10, OFF)), default) is None
    assert read_ranges(_plan(), _table((10, ON)), default) is None
    assert read_ranges(_plan(), _table((10, ON), (120, OFF)), default) is None
    assert read_ranges(_plan(), _table(), default) is None


def _control_plan() -> Plan:
    """A page gate and two control gates whose types 1 and 2 share a flag and fix the byte at
    the start of their block to 11 and 22."""
    page = Gate(0, "page_fc", (Kind("0", OFF), Kind("1", ON)))
    controls = tuple(
        Gate(
            2 + 2 * n,
            f"fc{n}",
            (
                Kind("0", OFF),
                Kind("1", ON, ((10 + n, b"\x0b"),)),
                Kind("2", ON, ((10 + n, b"\x16"),)),
                Kind("3", b"\xd0\x05"),
            ),
            f"exists{n}",
            (("page_fc", "1"), ("use", "!=0")),
            ((f"id{n}", str(7 + n)),),
        )
        for n in range(3)
    )
    return Plan("RS", 50, (page, *controls), frozenset({"RS"}))


def test_gate_values() -> None:
    segment = bytearray(20)
    segment[0:2] = ON
    segment[2:4], segment[10] = ON, 22
    segment[4:6] = OFF
    segment[6:8] = b"\xd0\x05"
    values = gate_values(_control_plan(), bytes(segment))
    assert values == {
        "page_fc": "1",
        "exists0": "1",
        "fc0": "2",
        "id0": "7",
        "exists1": "0",
        "exists2": "1",
        "fc2": "3",
        "id2": "9",
    }
    # A switched on instance on a page switched off by its own flag: that flag counts.
    segment[0:2] = OFF
    assert gate_values(_control_plan(), bytes(segment))["page_fc"] == "0"


def test_gate_values_leave_a_kind_the_block_does_not_tell() -> None:
    segment = bytearray(20)
    segment[2:4], segment[10] = ON, 99
    values = gate_values(_control_plan(), bytes(segment))
    assert values["exists0"] == "1" and "fc0" not in values
    # The page's own flag names no value: the chain of an instance switched on gives it.
    assert values["page_fc"] == "1"


def test_gate_values_give_nothing_for_flags_beyond_the_end() -> None:
    segment = bytearray(20)
    segment[0:2] = segment[2:4] = ON
    segment[4:6] = OFF
    # Cut in the middle of the second instance's flag, and before the first one's.
    values = gate_values(_control_plan(), bytes(segment[:5]))
    assert values == {"page_fc": "1", "exists0": "1", "id0": "7"}
    assert gate_values(_control_plan(), bytes(segment[:2])) == {"page_fc": "1"}
    assert gate_values(_control_plan(), b"") == {}


# -- the real SmartTouch 7 application (optional local product file) -----------------------


def test_plan_of_the_application() -> None:
    application = product()
    found = plan(application.program)
    assert found is not None
    assert found.table == 423342 and found.segment.endswith("_RS-04-00000")
    modules = [g for g in found.gates if g.module_exists is not None]
    assert (len(found.gates), len(modules)) == (675, 639)
    # Every flag of the table is a gate's.
    image = Device(application).ui.encode_to_memory()[found.segment]
    entries = table_entries(image[found.table :])
    flags = {found.table + table_size(n) - 2 for n in range(1, len(entries) + 1)}
    assert {g.address for g in found.gates} == flags
    # The defaults switch no module instance on.
    values = gate_values(found, image)
    assert all(values[g.module_exists or ""] == "0" for g in modules)
    refs = layout(application.program).refs
    editable = editable_refs(application.program)
    assert all(refs[r].writable for r in editable)
    names = {refs[r].parameter_name.rsplit("-", 1)[-1] for r in editable}
    assert {"ControlId", "ParentId", "Position", "FunctionCode"} <= names
    assert not {"ControlType", "SizeOfConfigBlock", "ApplicationId"} & names


def test_gates_of_a_configured_panel() -> None:
    application = product()
    found = plan(application.program)
    assert found is not None
    device = Device(application)
    device.apply(device.touch().add_main_homepage())
    for function_code, position in ((1, 0), (4, 2), (9, 4), (12, 15)):
        device.apply(device.touch().add_control(ROOT, function_code, position))
    device.apply(device.touch().add_logic_function())
    instance = device.touch().panel.logic_functions[0].instance
    device.apply([(f"{instance}_P-2_R-2", "5")])
    device.apply(device.touch().add_room())
    values = gate_values(found, device.ui.encode_to_memory()[found.segment])
    touch = device.touch()
    slots = touch.layout.channels[ROOT].slots
    assert [
        values[touch.layout.suffixed(slots[c.slot - 1], "FunctionCode")[0]]
        for c in touch.panel.homepages[0].controls
    ] == ["1", "4", "9", "12"]
    assert values[f"{instance}_P-2_R-2"] == "5"
    # The configuration numbers a logic function in its channel.
    assert values[f"{instance}_P-3_R-3"] == str(LOGIC_FUNCTIONS)
    assert values[f"{instance}_P-4_R-4"] == str(LOGIC_FUNCTIONS)
    on = [g for g in found.gates if values.get(g.module_exists or "") == "1"]
    assert len(on) == 4 + 1 + 1
