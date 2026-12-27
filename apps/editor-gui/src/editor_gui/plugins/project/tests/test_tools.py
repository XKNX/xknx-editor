"""Tests for the project Tools: pure helpers + the shift/copy orchestration on BulkEdits."""

from __future__ import annotations

import contextlib
from types import SimpleNamespace

from editor_gui.plugins.project.ui.tools import (
    match_by_number,
    shifted_ga,
    topology_findings,
)
from xknxeditor.app.plugins.project.bulk_edits import shifted_ia
from xknxeditor.app.plugins.project.extended_copy import ExtendedCopyOptions, General
from xknxeditor.app.plugins.project.paste import PasteError, paste_error_text
from xknxeditor.app.plugins.project.service_mixins.carry_over import ObjectSettings
from xknxeditor.app.plugins.project.service_mixins.plugin_copy import PluginData
from xknxeditor.app.plugins.project.tests._undo import recording_plugin as _plugin
from xknxeditor.proj.core.addressing import GroupAddressStyle, format_ga


def _co(db_id, number, size="1 Bit", name="co"):
    return SimpleNamespace(db_id=db_id, number=number, object_size=size, name=name)


# --- pure helpers ---------------------------------------------------------


def test_shifted_ia():
    assert shifted_ia("1.1.5", 3) == "1.1.8"
    assert shifted_ia("1.1.5", -4) == "1.1.1"
    assert shifted_ia("1.1.1", -1) is None  # would hit 0 (reserved)
    assert shifted_ia("1.1.255", 1) is None  # out of range
    assert shifted_ia("1.1", 1) is None  # malformed
    assert shifted_ia("a.b.c", 1) is None
    assert shifted_ia("16.1.5", 1) is None  # area out of range
    assert shifted_ia("1.16.5", 1) is None  # line out of range


def test_shifted_ga():
    three = GroupAddressStyle.THREE_LEVEL
    assert shifted_ga((1 << 11) | 1, 2, three) == "1/0/3"
    assert shifted_ga(1, -1, three) is None  # would hit 0 (reserved)
    assert shifted_ga(0xFFFF, 1, three) is None  # out of range
    # The offset is on the raw value, so it can cross a sub/middle-group boundary.
    assert shifted_ga((1 << 11) | 255, 1, three) == "1/1/0"
    assert shifted_ga(5, 3, GroupAddressStyle.FREE) == "8"


def test_topology_findings():
    found = topology_findings(
        [
            (1, "A", "1.1.1"),
            (2, "B", "1.1.1"),  # duplicate
            (3, "C", ""),  # missing
            (4, "D", "1.1"),  # malformed
            (5, "E", "1.1.2"),  # ok
        ]
    )
    by_node = {n: (sev, msg) for n, sev, msg in found}
    assert by_node[2][0] == "error" and "duplicate" in by_node[2][1]
    assert by_node[3][0] == "warning"
    assert by_node[4][0] == "error"
    assert 1 not in by_node and 5 not in by_node  # valid + first occurrence: no finding


# --- orchestration --------------------------------------------------------


class FakeShiftProject:
    def commissioning_conflict(self, node_id, *, activating):
        return None

    def __init__(self, devices):
        self._devices = devices
        self.applied: list[tuple[int, str, str]] = []

    @property
    def devices(self):
        return self._devices

    unloaded_devices = ()

    def set_device_individual_address(self, node_id, old, new):
        self.applied.append((node_id, old, new))
        return True


def test_shift_orders_descending_for_positive_offset():
    # 1.1.1 / 1.1.2 / 1.1.3 shifted +1 must be applied 3->2->1 so no transient collision.
    devs = [
        SimpleNamespace(node_id=i, name=f"d{i}", individual_address=f"1.1.{i}")
        for i in (1, 2, 3)
    ]
    proj = FakeShiftProject(devs)
    changed, errors = _plugin(proj).tools_shift_addresses([1, 2, 3], 1)
    assert changed == 3
    assert errors == []
    assert [nid for nid, _o, _n in proj.applied] == [3, 2, 1]
    assert [new for _i, _o, new in proj.applied] == ["1.1.4", "1.1.3", "1.1.2"]
    # One undo step for the whole move, named after what it did.
    assert proj.steps == ["Shifted 3 addresses"]


def test_shift_reports_out_of_range():
    devs = [SimpleNamespace(node_id=1, display_name="d", individual_address="1.1.255")]
    proj = FakeShiftProject(devs)
    changed, errors = _plugin(proj).tools_shift_addresses([1], 1)
    assert changed == 0
    assert errors == ["1.1.255  d (out of range)"]
    assert proj.applied == []


def test_shift_aborts_on_collision_with_unselected_device():
    # Shifting 1.1.1 by +1 lands on 1.1.2, which another (unselected) device already occupies.
    devs = [
        SimpleNamespace(node_id=1, display_name="a", individual_address="1.1.1"),
        SimpleNamespace(node_id=2, display_name="b", individual_address="1.1.2"),
    ]
    proj = FakeShiftProject(devs)
    changed, errors = _plugin(proj).tools_shift_addresses([1], 1)
    assert changed == 0
    assert errors == ["1.1.1  a, 1.1.2  b: Address 1.1.2 is already in use."]
    assert proj.applied == []  # nothing written (all-or-nothing)


class FakeShiftGaProject:
    def group_address_conflict(self, ga_ids):
        return None

    def __init__(self, gas, style=GroupAddressStyle.THREE_LEVEL):
        self._gas = gas
        self.group_address_style = style
        self.applied: list[tuple[int, str]] = []

    @property
    def group_addresses(self):
        return self._gas

    def renumber_group_addresses(self, addresses):
        self.applied.extend(addresses)


def _ga(gid, raw):
    three = GroupAddressStyle.THREE_LEVEL
    return SimpleNamespace(
        id=gid, raw=raw, address=format_ga(raw, three), name=f"g{gid}"
    )


def test_shift_ga_orders_descending_for_positive_offset():
    # 1/0/1 .. 1/0/3 shifted +1 must be applied high->low so no transient collision.
    base = 1 << 11
    gas = [_ga(1, base + 1), _ga(2, base + 2), _ga(3, base + 3)]
    proj = FakeShiftGaProject(gas)
    changed, errors = _plugin(proj).tools_shift_group_addresses([1, 2, 3], 1)
    assert changed == 3
    assert errors == []
    assert [gid for gid, _a in proj.applied] == [3, 2, 1]
    assert [a for _g, a in proj.applied] == ["1/0/4", "1/0/3", "1/0/2"]


def test_shift_ga_reports_out_of_range():
    gas = [_ga(1, 0xFFFF)]
    proj = FakeShiftGaProject(gas)
    changed, errors = _plugin(proj).tools_shift_group_addresses([1], 1)
    assert changed == 0
    assert errors == ["31/7/255 g1 (out of range)"]
    assert proj.applied == []


def test_shift_ga_aborts_on_collision_with_unselected():
    base = 1 << 11
    gas = [_ga(1, base + 1), _ga(2, base + 2)]  # only ga 1 is selected
    proj = FakeShiftGaProject(gas)
    changed, errors = _plugin(proj).tools_shift_group_addresses([1], 1)
    assert changed == 0
    assert errors == ["g1, g2: Address 1/0/2 is already in use."]
    assert proj.applied == []


class FakeCopyProject:
    def __init__(self, error: Exception | None = None):
        self.calls: list[tuple[list[int], ExtendedCopyOptions, bool]] = []
        self._error = error

    def extended_copy(self, node_ids, options, *, accept_losses=False, on_lost=None):
        if self._error is not None:
            raise self._error
        self.calls.append((node_ids, options, accept_losses))
        return list(range(101, 101 + options.count * len(node_ids)))

    def extended_copy_preview(self, node_ids, options):
        if self._error is not None:
            raise self._error
        return {"devices": [{"copy": 1}] * options.count * len(node_ids)}


def test_match_by_number():
    old = [_co(1, 1, "1 Bit"), _co(2, 2, "1 Byte")]
    new = [_co(9, 1, "1 Bit", "x"), _co(8, 2, "4 Byte", "y")]  # #2 size mismatch
    pairs = match_by_number(old, new)
    assert pairs[0][1] is not None and pairs[0][1].name == "x"
    assert pairs[1][1] is None  # size mismatch -> no match
    # number absent in replacement
    assert match_by_number([_co(1, 9)], new)[0][1] is None


class FakeReplaceProject:
    def programming_conflict(self, node_id):
        return None

    def commissioning_conflict(self, node_id, *, activating):
        return self.programming_conflict(node_id)

    def secure_commissioning_of(self, node_id):
        return False

    def __init__(self):
        self.target = SimpleNamespace(
            node_id=1,
            name="Old",
            display_name="Old",
            individual_address="1.1.1",
            get_visible_com_objects=lambda: [_co(1, 1, "1 Bit", "on/off")],
        )
        self.template = SimpleNamespace(
            node_id=2,
            name="Tmpl",
            individual_address="1.1.2",
            get_visible_com_objects=lambda: [_co(2, 1, "1 Bit", "switch")],
        )
        self.new_dev = SimpleNamespace(
            node_id=100,
            name="Tmpl (copy)",
            individual_address="",
            get_visible_com_objects=lambda: [_co(3, 1, "1 Bit", "switch")],
        )
        self.links = {1: [SimpleNamespace(group_address_id=10, is_sending=True)]}
        self.linked: list[tuple[int, int, bool]] = []
        self.removed: list[int] = []
        self.unlinked: list[int] = []
        self.cloned: list[tuple[int, int | None, int | None]] = []

    def find_device_by_node_id(self, nid):
        if nid in self.removed:
            return None
        return {1: self.target, 2: self.template, 100: self.new_dev}.get(nid)

    def device_segments(self):
        return {n: s for n, s in {1: 7, 2: 8}.items() if n not in self.unlinked}

    def get_links_for_com_object(self, db_id):
        return self.links.get(db_id, [])

    def additional_address_count(self, device):
        return 0

    def additional_addresses(self, nid):
        return []

    def whole_copy(self, replaced):
        assert replaced is self.target
        return contextlib.nullcontext()

    def unlink_device(self, nid):
        self.unlinked.append(nid)

    def clone_device(
        self,
        node_id,
        count=1,
        *,
        include_objects=True,
        segment_id=None,
        address=None,
        require_additional_addresses=False,
        unassigned=False,
        on_lost=None,
        link_plugin_groups=True,
        include_place=True,
    ):
        # The settings of the template's objects belong to its place, as its IP settings do.
        assert not include_objects
        assert not include_place
        # The address is free, and the target still there, so the copy gets another id.
        assert (self.unlinked, self.removed) == ([1], [])
        self.cloned.append((node_id, segment_id, address))
        return [100]

    def device_place(self, nid):
        return None

    def plugin_data(self, nid):
        return PluginData()

    def copy_plugin_groups(self, nid, targets, data, on_lost):
        assert (nid, targets) == (100, {})

    def own_object_settings(self, device):
        return None

    def object_settings(self, device):
        settings = {"flags": {}, "priority": None, "datapoint_type": None}
        texts = {"description": None, "texts": {}, "acknowledges": None}
        return [
            ObjectSettings(
                number=co.number, size=co.object_size, label="", **settings, **texts
            )
            for co in device.get_visible_com_objects()
        ]

    def apply_object_settings(self, nid, settings, *, reset):
        assert (nid, reset) == (100, False)
        return []

    def set_device_name(self, nid, old, new):
        if nid == 100:
            self.new_dev.name = new

    def remove_device(self, nid):
        self.removed.append(nid)

    def link_com_object_to_ga(self, co, ga, is_sending=False, *, on_refused=None):
        self.linked.append((co, ga, is_sending))
        return len(self.linked)


def test_replace_device_keeps_links_and_reuses_address():
    proj = FakeReplaceProject()
    mapped, errors = _plugin(proj).tools_replace_device(1, 2)
    assert mapped == 1
    assert errors == []
    assert proj.removed == [1]  # old device gone
    # The replacement took the target's segment and device number.
    assert proj.cloned == [(2, 7, 1)]
    assert (
        3,
        10,
        True,
    ) in proj.linked  # GA 10 re-attached to the new object, still sending


def test_extended_copy_is_one_undo_step_named_after_the_copies():
    proj = FakeCopyProject()
    options = ExtendedCopyOptions(count=2, associations=General.CREATE)
    created, errors = _plugin(proj).tools_extended_copy([1], options)
    assert (created, errors) == (2, [])
    assert proj.calls == [([1], options, False)]
    assert proj.steps == ["Created 2 copies"]


def test_extended_copy_reports_when_not_everything_can_be_created():
    proj = FakeCopyProject(PasteError("lost_group_addresses"))
    created, errors = _plugin(proj).tools_extended_copy([1], ExtendedCopyOptions())
    assert created == 0
    assert errors == [paste_error_text(PasteError("lost_group_addresses"))]
    assert errors[0].startswith("Some associations get lost")
    assert paste_error_text(PasteError("lost_devices")).startswith(
        "Some devices will get lost"
    )


def test_extended_copy_preview_reports_unknown_devices():
    proj = FakeCopyProject(KeyError("No Device with id 7"))
    plugin = _plugin(proj)
    assert plugin.tools_extended_copy_preview([7], ExtendedCopyOptions()) == (
        None,
        ["No Device with id 7"],
    )
    assert plugin.tools_extended_copy([7], ExtendedCopyOptions()) == (
        0,
        ["No Device with id 7"],
    )
