"""A programming test names what differs: the setting with its page, the link and the group
object, each with the device's and the project's value, and what belongs to none of them."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any, cast

import pytest

from packages.download.tests.conftest import FakeDevice
from xknxeditor.app.device import Device
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.preflight_names import (
    Differences,
    LinkDifference,
    SettingDifference,
    TestedProject,
    _link_differences,  # pyright: ignore[reportPrivateUsage]
    explain,
    project_tested_with,
    project_under_test,
)
from xknxeditor.app.plugins.project.preflight_text import (
    DifferenceRow,
    difference_rows,
    setting_value_text,
    setting_values,
)
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests import _tested_device as t
from xknxeditor.app.programming import (
    EveryBit,
    classify_preflight,
    parameter_driven_bits,
    runtime_managed_addresses,
    with_device_tables,
)
from xknxeditor.download.preflight import PreflightReport, PropertyDiff, SegmentDiff
from xknxeditor.download.tables import (
    Association,
    GroupTableContents,
    GroupTableMemory,
    in_table_order,
    table_links,
)
from xknxeditor.namespaces.intermediate import (
    ParameterType,
    ParameterTypeTypeNumber,
    ParameterTypeTypeNumberType,
    ParameterTypeTypeNumberUihint,
    ParameterTypeTypeRawData,
    ParameterTypeTypeText,
    ParameterTypeTypeTime,
    ParameterTypeTypeTimeUihint,
    ParameterTypeTypeTimeUnit,
)
from xknxeditor.prod.parser_v2.ui import UiParameter, resolve_widget
from xknxeditor.proj.core.addressing import GroupAddressStyle

every_mask = pytest.mark.parametrize("mask", t.MASKS)
_LINKS = ((1, 0x801, True), (2, 0x802, True), (3, 0x803, True), (3, 0x801, False))


def _explain(device: Device, report: PreflightReport) -> Differences:
    return explain(
        report,
        runtime_managed_addresses(device),
        parameter_driven_bits(device),
        project_under_test(device),
    )


async def _differences(
    mask: str,
    in_device: Mapping[str, str],
    in_project: Mapping[str, str] | None = None,
    device_links: t.Links = _LINKS,
    project_links: t.Links = _LINKS,
    changed: Mapping[int, int] | None = None,
) -> tuple[Differences, Device]:
    """What a test finds on a device loaded with one configuration, for another one."""
    app = t.application(mask)
    bus = t.loaded(mask, t.image_of(t.device_with(mask, in_device, app), device_links))
    bus.memory.update(changed or {})
    device = t.device_with(mask, in_project, app)
    report = await t.tested(device, bus, mask, project_links)
    return _explain(device, report), device


def _settings(
    differences: Differences,
) -> list[tuple[tuple[str, ...], str, str | None, str]]:
    return [
        (s.path, s.parameter.label, s.device_value, s.project_value)
        for s in differences.settings
    ]


@every_mask
async def test_the_device_as_the_project_has_it_differs_in_nothing(mask: str) -> None:
    differences, _ = await _differences(mask, {})
    assert differences == Differences()
    assert len(differences) == 0


@every_mask
async def test_settings_in_one_octet_are_told_apart(mask: str) -> None:
    # The mode has the first two bits of the octet, the lamp the fourth.
    differences, _ = await _differences(mask, {t.LAMP: "1"})
    assert _settings(differences) == [(("General",), "Lamp", "1", "0")]
    assert not differences.unassigned


@every_mask
async def test_a_setting_of_a_channel_has_the_channels_name(mask: str) -> None:
    differences, _ = await _differences(mask, {t.channel_parameter(2): "33"})
    assert _settings(differences) == [(("Channel B", "Switching"), "Delay", "33", "10")]
    assert differences.settings[0].parameter.ref_id == t.channel_parameter(2)


@every_mask
async def test_the_union_member_in_use_is_named_and_marked(mask: str) -> None:
    differences, _ = await _differences(mask, {t.TIME: "60"})
    assert _settings(differences) == [(("General",), "Run Time", "60", "5")]
    assert differences.settings[0].shared


@every_mask
async def test_a_device_with_another_union_member(mask: str) -> None:
    # The device is a dimmer: its level lies where the project has the run time.
    differences, _ = await _differences(mask, {t.MODE: "1", t.LEVEL: "9"})
    assert _settings(differences) == [
        (("General",), "Mode", "1", "0"),
        # The level's octet is the first of the run time's two.
        (("General",), "Run Time", str(9 << 8), "5"),
    ]
    assert [s.shared for s in differences.settings] == [False, True]


@every_mask
async def test_a_setting_the_parameters_do_not_show_is_named_last(mask: str) -> None:
    offset = 0x4404
    differences, _ = await _differences(mask, {t.LAMP: "1"}, changed={offset: 77})
    assert _settings(differences) == [
        (("General",), "Lamp", "1", "0"),
        ((), "Detection", "77", "9"),
    ]
    assert [s.shown for s in differences.settings] == [True, False]


@every_mask
async def test_bits_that_are_no_value_are_given_as_bits(mask: str) -> None:
    # 200 is more than the parameter's highest value, 100.
    differences, device = await _differences(mask, {}, changed={0x4410: 200})
    [setting] = differences.settings
    assert (setting.device_value, setting.device_bits) == (None, "c8")
    [row] = difference_rows(differences, project_under_test(device))
    assert (row.device, row.project) == (
        S.PREFLIGHT_NO_VALUE.format(bytes="0xc8"),
        "10 ms",
    )


@every_mask
async def test_a_setting_in_a_property_is_named(mask: str) -> None:
    differences, _ = await _differences(mask, {t.IN_PROPERTY: "41"})
    assert _settings(differences) == [(("General",), "Limit", "41", "40")]


@every_mask
async def test_links_of_only_one_side_are_told(mask: str) -> None:
    # The address removed from the project is not the last of the table, so all that follow
    # move up, and the last one lies past what the download writes.
    differences, _ = await _differences(
        mask,
        {},
        device_links=[(1, 0x801, True), (2, 0x802, True), (3, 0x803, True)],
        project_links=[(1, 0x801, True), (2, 0x803, True)],
    )
    output, status = "Output  ·  Switch", "Status  ·  Switch"
    assert differences.links == (
        LinkDifference(0x802, 2, output, True, None),
        LinkDifference(0x803, 2, output, None, True),
        LinkDifference(0x803, 3, status, True, None),
    )
    # An object communicates while it is linked: no difference of its own.
    assert not differences.objects
    assert not differences.unassigned


@every_mask
async def test_another_sending_address_is_told(mask: str) -> None:
    first, second = (1, 0x801), (1, 0x802)
    differences, _ = await _differences(
        mask,
        {},
        device_links=[(*first, True), (*second, False)],
        project_links=[(*first, False), (*second, True)],
    )
    name = "Central  ·  Switch"
    assert differences.links == (
        LinkDifference(0x801, 1, name, True, False),
        LinkDifference(0x802, 1, name, False, True),
    )


@every_mask
async def test_a_link_of_an_object_the_project_does_not_use(mask: str) -> None:
    differences, _ = await _differences(
        mask,
        {t.MODE: "1"},
        device_links=[(1, 0x801, True), (4, 0x804, True)],
        project_links=[(1, 0x801, True)],
    )
    assert differences.links == (
        LinkDifference(0x804, 4, "Alarm  ·  Switch", True, None),
    )
    assert not differences.objects


@every_mask
async def test_other_flags_of_a_group_object_are_told(mask: str) -> None:
    app = t.application(mask)
    device = t.device_with(mask, app=app)
    bus = t.loaded(mask, t.image_of(device, _LINKS))
    flags = 0x3800 + 2 + 2 * (2 - 1) if mask == "MV-07B0" else 0x4200 + 5 + 4 * 2
    # The write flag off, the update flag on, the priority High.
    bus.memory[flags] = bus.memory[flags] & ~0x13 | 0x80 | 0x01
    differences = _explain(device, await t.tested(device, bus, mask, _LINKS))
    assert not differences.links and not differences.unassigned
    [row] = difference_rows(differences, project_under_test(device))
    assert row == DifferenceRow(
        "Group object 2: Output  ·  Switch (flags, priority, length)",
        "C - - T U -, High, 1 Bit" if mask == "MV-07B0" else "C - - T U, High, 1 Bit",
        "C - W T - -, Low, 1 Bit" if mask == "MV-07B0" else "C - W T -, Low, 1 Bit",
    )


async def test_a_device_without_tables_has_only_the_projects_links() -> None:
    mask = "MV-07B0"
    device = t.device_with(mask)
    bus = t.loaded(mask, t.image_of(device, _LINKS))
    for index in (1, 2, 3):
        bus.table_references[index] = 0
    links = [(1, 0x801, True)]
    differences = _explain(device, await t.tested(device, bus, mask, links))
    assert differences.links == (
        LinkDifference(0x801, 1, "Central  ·  Switch", None, True),
    )


@every_mask
async def test_tables_that_cannot_be_read_leave_their_octets(
    mask: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.recover import read_config
    from xknxeditor.recover.tables_decode import TableDecodeError

    async def refused(*_: object, **__: object) -> None:
        raise TableDecodeError("no table")

    monkeypatch.setattr(read_config, "read_group_communication", refused)
    differences, device = await _differences(
        mask, {}, project_links=[(1, 0x801, True), (2, 0x805, True)]
    )
    assert not differences.links
    assert differences.unassigned
    rows = list(difference_rows(differences, project_under_test(device)))
    assert all(row.unassigned for row in rows if "Memory 0x" in row.name)
    address = "Memory 0x3004" if mask == "MV-07B0" else "Memory 0x4005"
    unassigned = {row.name: (row.device, row.project) for row in rows}
    # The second group address: 0/0/2 there, 0/0/5 here (its last octet differs).
    assert any(address[:-1] in name for name in unassigned)


@every_mask
async def test_every_configured_octet_is_told(mask: str) -> None:
    """Nothing that counts as a configured difference is left out: a test without names lists
    exactly the octets one with names explains."""
    app = t.application(mask)
    other = {t.MODE: "1", t.LEVEL: "9", t.NAME: "Flur", t.channel_parameter(1): "3"}
    bus = t.loaded(mask, t.image_of(t.device_with(mask, other, app), _LINKS))
    device = t.device_with(mask, app=app)
    report = await t.tested(device, bus, mask, [(1, 0x801, True)])
    runtime, driven = runtime_managed_addresses(device), parameter_driven_bits(device)
    unnamed = explain(
        replace(report, device_tables=None), runtime, driven, TestedProject()
    )
    assert not unnamed.settings and not unnamed.links
    # The records of the group object table have a number without the project too.
    records = sum(
        a != b
        for o in unnamed.objects
        for a, b in zip(o.device, o.project, strict=True)
    )
    listed = sum(len(u.planned) for u in unnamed.unassigned) + records
    assert listed == classify_preflight(report, runtime, driven).config_bytes
    assert not _explain(device, report).unassigned


async def test_a_value_the_download_does_not_write_names_nothing() -> None:
    """Where the download writes something else than the setting's value (a plug-in's image over
    the same memory), its name would be wrong."""
    mask = "MV-0705"
    device = t.device_with(mask)
    report = PreflightReport((SegmentDiff(0x4410, b"\x21", b"\x63"),), ())
    differences = _explain(device, report)
    assert not differences.settings
    [octets] = differences.unassigned
    assert (octets.offset, octets.current, octets.planned) == (0, b"\x21", b"\x63")


async def test_a_property_nothing_is_known_of_is_listed() -> None:
    device = t.device_with("MV-0705")
    prop = PropertyDiff(4, 77, current=b"\x01\x02\x03", planned=b"\x01\x05\x04")
    differences = _explain(device, PreflightReport((), (prop,)))
    [row] = difference_rows(differences, project_under_test(device))
    assert row == DifferenceRow(
        "Not assigned to a setting: Object 4 property 77 + 1",
        "02 03",
        "05 04",
        unassigned=True,
    )


async def test_without_the_parameters_every_octet_is_listed() -> None:
    report = PreflightReport((SegmentDiff(0x4400, b"\x00\x01", b"\x01\x01"),), ())
    differences = explain(report, frozenset(), EveryBit(), TestedProject())
    [row] = difference_rows(differences, TestedProject())
    assert row.name == "Not assigned to a setting: Memory 0x4400"


@every_mask
async def test_an_edit_after_the_start_changes_nothing(mask: str) -> None:
    app = t.application(mask)
    bus = t.loaded(mask, t.image_of(t.device_with(mask, {t.TIME: "60"}, app), _LINKS))
    device = t.device_with(mask, app=app)
    report = await t.tested(device, bus, mask, _LINKS)
    runtime, driven = runtime_managed_addresses(device), parameter_driven_bits(device)
    project = project_under_test(device)
    device.set_param_value(t.TIME, "99")
    device.set_param_value(t.MODE, "1")
    assert _settings(explain(report, runtime, driven, project)) == [
        (("General",), "Run Time", "60", "5")
    ]


@every_mask
async def test_the_devices_tables_are_only_read_when_they_differ(mask: str) -> None:
    device = t.device_with(mask)
    bus: FakeDevice = t.loaded(mask, t.image_of(device, _LINKS))
    same = await t.tested(device, bus, mask, _LINKS)
    assert same.device_tables is None
    other = await t.tested(device, bus, mask, _LINKS[:2])
    assert other.device_tables is not None
    assert other.device_tables.group_addresses == (0x801, 0x802, 0x803)


async def test_the_words_of_links_and_values() -> None:
    differences, device = await _differences(
        "MV-0705",
        {t.TIME: "60", t.LAMP: "1"},
        device_links=[(1, 0x801, True), (1, 0x802, False)],
        project_links=[(1, 0x802, True)],
        changed={0x4404: 77},
    )
    project = project_under_test(
        device, GroupAddressStyle.TWO_LEVEL, {0x802: "Hall light"}
    )
    rows = [
        (row.name, row.device, row.project)
        for row in difference_rows(differences, project)
    ]
    assert rows == [
        ("General > Lamp", "Bright", "Dark"),
        ("General > Run Time", "60 Seconds", "5 Seconds"),
        ("Detection (not shown in the parameters)", "77", "9"),
        (
            "Group object 1: Central  ·  Switch  ·  1/1",
            S.PREFLIGHT_ONLY_DEVICE,
            "-",
        ),
        (
            "Group object 1: Central  ·  Switch  ·  1/2 Hall light",
            S.PREFLIGHT_LINK_RECEIVING,
            S.PREFLIGHT_LINK_SENDING,
        ),
    ]


async def test_settings_of_memory_the_device_did_not_return() -> None:
    mask = "MV-07B0"
    device = t.device_with(mask)
    bus = t.loaded(mask, t.image_of(device, _LINKS))
    bus.table_references[4] = 0
    differences = _explain(device, await t.tested(device, bus, mask, _LINKS))
    names = {s.parameter.label: s for s in differences.settings}
    # A zero is not told apart from an octet that is not there.
    assert set(names) == {"Run Time", "Label", "Delay", "Detection"}
    delay = names["Delay"]
    assert (delay.device_value, delay.device_bits, delay.planned_bits) == (
        None,
        "",
        "0a",
    )
    row = next(difference_rows(differences, project_under_test(device)))
    assert row.device == S.PREFLIGHT_NOT_READ


async def test_a_setting_another_one_writes_into_shows_its_bits() -> None:
    """Of two settings over the same octet the download leaves the later one's value there; the
    bits left of the earlier one are no value of it."""
    app = t.application("MV-0705")
    parameters = app.program.static.parameters
    assert parameters is not None
    lamp, detection = parameters.choice[1], parameters.choice[3]
    # The hidden octet lies over the mode and the lamp, which are written before it.
    detection.choice.offset = 0  # type: ignore[union-attr]
    assert (lamp.name, detection.name) == ("Lamp", "Detection")  # type: ignore[union-attr]
    device = t.device_with("MV-0705", app=app)
    # 9 is planned; 0x19 in the device: the lamp's bit differs too, but the octet is 25 there.
    report = PreflightReport((SegmentDiff(0x4400, b"\x19", b"\x09"),), ())
    differences = _explain(device, report)
    assert _settings(differences) == [((), "Detection", "25", "9")]
    assert not differences.unassigned


async def test_an_image_of_other_contents_is_worked_out_quickly() -> None:
    """No setting's value is where the parameters have it (a plug-in's image): each field has
    to be compared with those written later, not with all."""
    import time

    from xknxeditor.prod.parser_v2.encode import MemWrite

    device = t.device_with("MV-0705")
    project = project_under_test(device)
    assert project.fields is not None
    [byte] = [f for f in project.fields.fields if f.write.param_id == t.HIDDEN[:-4]]
    assert isinstance(byte.write, MemWrite)
    count = 20_000
    project.fields.fields = tuple(
        byte._replace(write=byte.write._replace(offset=n)) for n in range(count)
    )
    segment = SegmentDiff(0x4400, b"\x01" * count, b"\x02" * count, configuration=True)
    started = time.perf_counter()
    differences = explain(
        PreflightReport((segment,), ()), frozenset(), EveryBit(), project
    )
    assert time.perf_counter() - started < 5
    assert not differences.settings
    assert len(differences.unassigned) == 1


def _shown(kind: ParameterType, value: str, suffix: str | None = None) -> str:
    parameter = UiParameter("R-1", "P", value, resolve_widget(kind), suffix=suffix)
    return setting_value_text(parameter, value)


def _type(choice: Any) -> ParameterType:
    return ParameterType(id="PT-1", name="T", choice=choice)


def test_values_are_shown_as_in_the_parameter_view() -> None:
    time = ParameterTypeTypeTime(
        size_in_bit=16,
        unit=ParameterTypeTypeTimeUnit.SECONDS,
        min_inclusive=0,
        max_inclusive=65535,
        uihint=ParameterTypeTypeTimeUihint.DURATION_HHMM,
    )
    # The time alone could be minutes and seconds.
    assert _shown(_type(time), "240") == "240 Seconds (00:04 hh:mm)"
    box = ParameterTypeTypeNumber(
        size_in_bit=1,
        type_value=ParameterTypeTypeNumberType.UNSIGNED_INT,
        min_inclusive=0,
        max_inclusive=1,
        uihint=ParameterTypeTypeNumberUihint.CHECK_BOX,
    )
    assert [_shown(_type(box), v) for v in ("0", "1")] == ["Off", "On"]
    raw = ParameterTypeTypeRawData(max_size=8)
    assert _shown(_type(raw), "AQL/") == "01 02 ff"
    assert _shown(_type(raw), "no base64") == "no base64"
    text = ParameterTypeTypeText(size_in_bit=80)
    assert _shown(_type(text), "") == '""'
    assert _shown(_type(text), "20", "%") == "20 %"


def test_values_that_read_alike_show_their_bits() -> None:
    text = resolve_widget(_type(ParameterTypeTypeText(size_in_bit=16)))
    difference = SettingDifference(
        UiParameter("R-1", "Label", "A", text),
        (),
        True,
        "A",
        "4100",
        "0041",
        False,
        False,
    )
    assert setting_values(difference) == ("A (0x4100)", "A (0x0041)")


async def test_the_open_project_names_its_devices(tmp_path: Path) -> None:
    project = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    project.new(tmp_path / "p.xknx", group_address_style=GroupAddressStyle.TWO_LEVEL)
    try:
        app = t.application("MV-07B0")
        node_id = project.add_device("P-1", "HP-1", "Actuator", app, address=5)
        assert node_id is not None
        project.create_group_address_value(0x802, "Hall light")
        device = project.find_device_by_node_id(node_id)
        assert device is not None
        names = project_tested_with(project, device)
        assert names.address(0x802) == "1/2"
        assert names.address_names == {0x802: "Hall light"}
        assert names.objects[2] == "Output  ·  Switch"
        # A failure leaves a test without names, not without a result.
        assert project_tested_with(project, cast(Any, None)) == TestedProject()
    finally:
        project.close()


# --- what a wrong name could come from ------------------------------------------------------


def _object_xml(number: int, name: str) -> str:
    return (
        f'<ComObject Id="{t.APP}_O-{number}" Name="{name}" Text="{name}" '
        f'Number="{number}" FunctionText="Switch"'
    )


async def _on(
    mask: str,
    device: Device,
    bus: FakeDevice,
    links: t.Links = _LINKS,
) -> Differences:
    return _explain(device, await t.tested(device, bus, mask, links))


@every_mask
async def test_a_failed_read_of_the_tables_leaves_the_result(mask: str) -> None:
    """The procedure can have ended the connection: a new one that fails ends no test."""
    device = t.device_with(mask)
    report = await t.tested(
        device, t.loaded(mask, t.image_of(device, _LINKS)), mask, _LINKS[:1]
    )
    assert device.app is not None

    async def gone() -> Any:
        raise RuntimeError("no connection")

    assert await with_device_tables(device.app, gone, report) is report
    # Nor is one asked for when no table differs.
    same = PreflightReport((SegmentDiff(0x4400, b"\x00", b"\x01"),), ())
    assert await with_device_tables(device.app, gone, same) is same


def test_a_failure_lists_every_octet(monkeypatch: pytest.MonkeyPatch) -> None:
    from xknxeditor.app.plugins.project import preflight_names

    def broken(*_: object) -> None:
        raise ValueError("broken")

    monkeypatch.setattr(preflight_names, "_settings", _once(broken))
    device = t.device_with("MV-0705")
    report = PreflightReport((SegmentDiff(0x4410, b"\x21", b"\x0a"),), ())
    [octets] = _explain(device, report).unassigned
    assert (octets.current, octets.planned) == (b"\x21", b"\x0a")


def _once(broken: Any) -> Any:
    calls: list[int] = []

    def first_fails(*args: Any) -> Any:
        calls.append(1)
        return broken(*args) if len(calls) == 1 else ()

    return first_fails


async def test_links_of_a_device_without_a_group_object_table() -> None:
    mask = "MV-07B0"
    device = t.device_with(mask)
    bus = t.loaded(mask, t.image_of(device, [*_LINKS, (2, 0x901, False)]))
    bus.table_references[3] = 0
    differences = await _on(mask, device, bus)
    assert differences.links == (
        LinkDifference(0x901, 2, "Output  ·  Switch", False, None),
    )


@every_mask
async def test_links_that_are_not_known_leave_their_octets(mask: str) -> None:
    """The association table was not read: an address more tells nothing about it."""
    device = t.device_with(mask)
    swapped = [(1, 0x803, True), (3, 0x801, True), (2, 0x802, True), (2, 0x901, False)]
    links = [(1, 0x801, True), (2, 0x802, True), (3, 0x803, True)]
    bus = t.loaded(mask, t.image_of(device, swapped))
    report = await t.tested(device, bus, mask, links)
    assert report.device_tables is not None
    report = replace(report, device_tables=replace(report.device_tables, links=None))
    differences = _explain(device, report)
    assert differences.links == (LinkDifference(0x901, None, "", True, None),)
    assert differences.unassigned


@pytest.mark.parametrize("mask", t.MASKS[:2])
async def test_the_head_of_the_group_object_table_is_no_link(mask: str) -> None:
    device = t.device_with(mask)
    bus = t.loaded(mask, t.image_of(device, _LINKS))
    bus.memory[0x4201] = 0x77
    differences = await _on(mask, device, bus, _LINKS[:3])
    assert len(differences.links) == 1
    assert [u.current for u in differences.unassigned] == [b"\x77"]


@every_mask
async def test_an_object_that_does_not_communicate_though_linked(mask: str) -> None:
    device = t.device_with(mask)
    bus = t.loaded(mask, t.image_of(device, [*_LINKS, (2, 0x901, False)]))
    flags = 0x3800 + 2 + 2 if mask == "MV-07B0" else 0x4200 + 5 + 4 * 2
    bus.memory[flags] &= ~0x04
    differences = await _on(mask, device, bus)
    assert len(differences.links) == 1
    assert [o.number for o in differences.objects] == [2]


async def test_the_objects_of_a_module_give_no_name() -> None:
    """A module counts its objects from the base its instance gives: the number in its
    definition is another object's."""
    mask = "MV-0705"
    module = (
        f"<ComObjects>{_object_xml(6, 'Forced').replace(t.APP, t.MD)} "
        'ObjectSize="1 Bit" ReadFlag="Disabled" WriteFlag="Enabled" '
        'CommunicationFlag="Enabled" TransmitFlag="Disabled" UpdateFlag="Disabled" '
        'ReadOnInitFlag="Disabled" /></ComObjects>'
        f'<ComObjectRefs><ComObjectRef Id="{t.MD}_O-6_R-6" RefId="{t.MD}_O-6" />'
        "</ComObjectRefs></Static>\n          <Dynamic><Channel"
    )
    app = t.application(mask, {"</Static>\n          <Dynamic><Channel": module})
    names = project_under_test(t.device_with(mask, app=app))
    assert names.unused_objects == {4: "Alarm  ·  Switch"}


async def test_a_setting_past_its_segment_names_nothing() -> None:
    """The download leaves it out; its place is another segment's."""
    app = t.application("MV-0705", {f'Value="{18}" />': 'Value="24" />'})
    device = t.device_with("MV-0705", app=app)
    report = PreflightReport(
        (SegmentDiff(0x4418, b"\x32", b"\x0a", configuration=True),), ()
    )
    differences = _explain(device, report)
    assert not differences.settings
    assert len(differences.unassigned) == 1


async def test_bits_beside_a_setting_stay_listed() -> None:
    device = t.device_with("MV-0705")
    # The lamp's bit, and one no setting has.
    segment = SegmentDiff(0x4400, b"\x11", b"\x00", configuration=True)
    differences = _explain(device, PreflightReport((segment,), ()))
    assert _settings(differences) == [(("General",), "Lamp", "1", "0")]
    assert [u.current for u in differences.unassigned] == [b"\x11"]
    # In parameter memory it is a default, as before.
    plain = PreflightReport((replace(segment, configuration=False),), ())
    assert not _explain(device, plain).unassigned


@every_mask
async def test_bits_beside_the_flags_and_the_size_stay_listed(mask: str) -> None:
    device = t.device_with(mask)
    bus = t.loaded(mask, t.image_of(device, _LINKS))
    flags = 0x3800 + 2 + 2 if mask == "MV-07B0" else 0x4200 + 5 + 4 * 2
    bus.memory[flags] ^= 0x10
    bus.memory[flags + 1] ^= 0x80
    differences = await _on(mask, device, bus)
    assert [o.number for o in differences.objects] == [2]
    assert [u.current for u in differences.unassigned] == [b"\x80"]


@pytest.mark.parametrize("held", ["AQ==", "AQI=", "AQIDBAU="])
async def test_raw_data_of_another_length(held: str) -> None:
    """Only the length and the data are written: the rest of the field is not compared."""
    mask = "MV-0705"
    app = t.application(
        mask,
        {
            '<TypeText SizeInBit="64" />': '<TypeRawData MaxSize="6" />',
            'Value="Hall"': 'Value="qrs="',
            "<Data>AA==</Data>": "",
        },
    )
    bus = t.loaded(mask, t.image_of(t.device_with(mask, {t.NAME: held}, app), _LINKS))
    device = t.device_with(mask, app=app)
    differences = await _on(mask, device, bus)
    [setting] = differences.settings
    device_text, project_text = setting_values(setting)
    assert project_text == "aa bb"
    if held == "AQIDBAU=":
        assert (setting.device_value, setting.partly) == (None, True)
        assert device_text == S.PREFLIGHT_PARTLY.format(bytes="0x000000050102")
    else:
        assert (setting.device_value, setting.partly) == (held, False)


def _tables(
    links: t.Links, *, one_octet: bool
) -> tuple[GroupTableContents, GroupTableContents]:
    """The contents a download writes, and as they are read back."""
    addresses = tuple(sorted({address for _, address, _ in links}))
    rows = in_table_order(
        [Association(addresses.index(a), n, sending=s) for n, a, s in links]
    )
    planned = table_links(rows, addresses, first_index=0, low_object_octet=one_octet)
    read = tuple(
        replace(x, group_object_number=x.group_object_number & 0xFF) for x in planned
    )
    memory = GroupTableMemory() if one_octet else None
    return (
        GroupTableContents(addresses, planned, memory),
        GroupTableContents(addresses, read if one_octet else planned),
    )


def test_object_numbers_above_an_octet_on_an_older_mask() -> None:
    links = [(1, 0x801, True), (257, 0x803, True)]
    planned, _ = _tables(links, one_octet=True)
    _, device = _tables([*links, (2, 0x804, True)], one_octet=True)
    rows, told = _link_differences(planned, device, TestedProject())
    # Objects 1 and 257 are one there; both sides have them alike.
    assert rows == (LinkDifference(0x804, 2, "", True, None),)
    assert told
    # Which of the two the device lacks cannot be told.
    both = [(1, 0x801, True), (257, 0x801, True)]
    planned, _ = _tables(both, one_octet=True)
    _, device = _tables(both[:1], one_octet=True)
    assert _link_differences(planned, device, TestedProject()) == ((), False)


def test_a_link_of_an_object_whose_number_is_not_certain() -> None:
    planned, _ = _tables([(3, 0x801, True)], one_octet=True)
    _, device = _tables([(3, 0x801, True), (4, 0x802, True)], one_octet=True)
    project = TestedProject(object_numbers={3, 4, 260})
    rows, told = _link_differences(planned, device, project)
    assert not told
    assert rows == ()


async def test_the_flags_of_an_object_linked_on_neither_side_are_told() -> None:
    """The device has flags for an object the project does not use, and no link of it: another
    link that differs does not tell it."""
    mask = "MV-07B0"
    device = t.device_with(mask)
    bus = t.loaded(mask, t.image_of(device, _LINKS))
    record = 0x3800 + 2 + 2 * (4 - 1)
    assert (bus.memory[record], bus.memory[record + 1]) == (0, 0)
    bus.memory[record] = 0x53
    differences = await _on(mask, device, bus, _LINKS[:3])
    assert len(differences.links) == 1
    assert [(o.number, o.device) for o in differences.objects] == [(4, (0x53, 0))]


def test_why_the_device_has_no_value() -> None:
    parameter = UiParameter("R-1", "Label", "5", None)
    reasons = {
        (value, bits, partly): SettingDifference(
            parameter, (), True, value, bits, "05", partly, False
        ).reason
        for value, bits, partly in (
            ("7", "07", False),
            (None, "c8", False),
            (None, "07", True),
            (None, "", False),
        )
    }
    assert list(reasons.values()) == [None, "invalid", "partly", "not_read"]
