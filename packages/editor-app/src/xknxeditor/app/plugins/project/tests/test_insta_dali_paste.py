"""A Gira / Insta DALI gateway that has lamps or sensors keeps them on each of its DALI lines when a
configuration is pasted: with their groups and names, and the lamp each single device controls."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from xknxeditor.app.device import Device
from xknxeditor.app.gira_dali import (
    GiraDaliProjectLine,
    assign_single_device_sa,
    lines_with_device_data,
    lines_with_devices,
    read_ecg_names,
    read_line_config,
    read_project_line,
    read_sensor_names,
)
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.dali.gira import encode_ibn_b64

from .insta_gateway_support import (
    device_types,
    group_members,
    insta_gateway_app,
    long_addresses,
)

# (short address: ECG names, sensor names, short addresses of the single devices, tables)
_State = tuple[Any, ...]


@pytest.fixture(name="project_with", params=[1, 2], ids=["one line", "two lines"])
def _project_with(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[ProjectService, int]]:
    yield from _project(tmp_path, monkeypatch, request.param)


@pytest.fixture(name="project")
def _two_lines(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    for project, _lines in _project(tmp_path, monkeypatch, 2):
        yield project


def _project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, lines: int
) -> Iterator[tuple[ProjectService, int]]:
    service = ProjectService(CatalogService(tmp_path / "catalog.db"))
    service.set_logger(Logger(LogService(), "project"))
    service.new(tmp_path / "gira.xknx")
    app = insta_gateway_app(lines)
    monkeypatch.setattr(service, "_resolve_app", lambda *_args: app)
    monkeypatch.setattr(service, "_application_source", lambda *_args: None)
    try:
        yield service, lines
    finally:
        service.close()


def _device(project: ProjectService, node_id: int) -> Device:
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    return device


def _ref(project: ProjectService, node_id: int, number: int) -> str:
    app = _device(project, node_id).app
    assert app is not None
    return f"{app.id}_P-{number}_R-{number}"


def _set(project: ProjectService, node_id: int, values: dict[int, str]) -> None:
    edits = [(_ref(project, node_id, n), value) for n, value in values.items()]
    project.edit_params(_device(project, node_id), edits, mode="transfer")


def _gateway(project: ProjectService, name: str, values: dict[int, str]) -> int:
    node_id = project.add_device("P-1", "HP-1", name, project._resolve_app("", ""))
    assert node_id is not None
    _set(project, node_id, values)
    # The single devices that are switched on have names, which calculates their texts.
    device = _device(project, node_id)
    lines = (0, 1) if "_A-C030-" in _ref(project, node_id, 1) else (0,)
    edits = [
        (
            _module_ref(project, node_id, f"MD-{line + 1}_M-{single.device_no}", 1),
            f"{name} {single.device_no}",
        )
        for line in lines
        for single in read_line_config(device, line).single_devices
    ]
    project.edit_params(device, edits, mode="transfer")
    return node_id


def _lamps(line: int, first: int, groups: dict[int, tuple[int, ...]]) -> dict[int, str]:
    """A line with lamps at the short addresses 1 and 2 and a sensor at 1, named, in groups."""
    base = 1000 * (line + 1)
    return {
        base + 1: encode_ibn_b64(bytes([first % 256, 1, 2, 3, 4, 5])),
        base + 2: long_addresses({1: first, 2: first + 1}),
        base + 3: group_members(groups),
        base + 4: device_types({1: [6], 2: [8]}),
        base + 5: device_types({2: [2]}),
        base + 6: long_addresses({1: first + 2}),
        base + 22: f"Lamp {first}",
        base + 32: f"Sensor {first}",
    }


def _all_lamps(
    lines: int, first: int, groups: dict[int, tuple[int, ...]]
) -> dict[int, str]:
    return {
        number: value
        for line in range(lines)
        for number, value in _lamps(line, first + 100 * line, groups).items()
    }


def _line(project: ProjectService, node_id: int, line: int) -> GiraDaliProjectLine:
    found = read_project_line(_device(project, node_id), line)
    assert found is not None
    return found


def _loaded(project: ProjectService, node_id: int, line: int) -> list[str | None]:
    """The stored short address of every single device, also of those switched off."""
    device = _device(project, node_id)
    return [
        device.get_param_value(_ref(project, node_id, 1000 * (line + 1) + 40 + n))
        for n in (1, 2, 3)
    ]


def _status(project: ProjectService, node_id: int, line: int) -> list[str | None]:
    """The bit that is loaded beside the short address of every single device."""
    device = _device(project, node_id)
    return [
        device.get_param_value(_ref(project, node_id, 1000 * (line + 1) + 60 + n))
        for n in (1, 2, 3)
    ]


def _state(project: ProjectService, node_id: int, line: int) -> _State:
    """All that tells which lamps are on the line and what controls them."""
    device = _device(project, node_id)
    return (
        _line(project, node_id, line),
        read_ecg_names(device, line),
        read_sensor_names(device, line),
        _loaded(project, node_id, line),
        _status(project, node_id, line),
    )


def _pages(project: ProjectService, node_id: int, line: int) -> list[str | None]:
    """The short addresses on the pages of the single devices that are switched on."""
    device = _device(project, node_id)
    assert device.app is not None
    md = f"{device.app.id}_MD-{line + 1}"
    return [
        device.get_param_value(f"{md}_M-{single.device_no}_MI-1_P-3_R-3")
        for single in read_line_config(device, line).single_devices
    ]


def _module_ref(project: ProjectService, node_id: int, module: str, n: int) -> str:
    app = _device(project, node_id).app
    assert app is not None
    return f"{app.id}_{module}_MI-1_P-{n}_R-{n}"


def _object_name(
    project: ProjectService, node_id: int, line: int, device_no: int
) -> str:
    """The name of the group object of a single device."""
    number = 100 * line + device_no
    (name,) = (
        co.name for co in _device(project, node_id).com_objects if co.number == number
    )
    return name


def _check_pages(project: ProjectService, node_id: int, line: int) -> None:
    """The page of a single device shows the address that is loaded, also in its texts and in the
    name of its group object."""
    device = _device(project, node_id)
    pages = _pages(project, node_id, line)
    assert pages and pages == _loaded(project, node_id, line)[: len(pages)]
    for single in read_line_config(device, line).single_devices:
        address, name, text, full = (
            device.get_param_value(
                _module_ref(project, node_id, f"MD-{line + 1}_M-{single.device_no}", n)
            )
            for n in (3, 1, 6, 7)
        )
        assert (text, full) == (address, f"{address} {name or ''}")
        assert _object_name(project, node_id, line, single.device_no) == (
            f"Switch {full}".rstrip()
        )
    first, name, text, full = (
        device.get_param_value(_ref(project, node_id, n))
        for n in (1041, 1021, 8001, 8002)
    )
    assert (text, full) == (first, f"{first} {name or ''}")


def _paste(
    project: ProjectService, source: int, target: int, **options: Any
) -> list[tuple[str, str]]:
    clip = project.copy_device_config(source)
    assert clip is not None
    lost: list[tuple[str, str]] = []
    done, _params, _links = project.paste_device_config(
        target,
        clip,
        on_lost=lambda device, what: lost.append((device, what)),
        **options,
    )
    assert done
    return lost


def _told(project: ProjectService, source: int) -> list[tuple[str, str]]:
    address = _device(project, source).individual_address
    return [(f"{address} Source", S.COPY_LOST_DALI_DEVICES)]


def test_the_target_keeps_its_lamps_and_gets_the_rest(
    project_with: tuple[ProjectService, int],
) -> None:
    project, lines = project_with
    source = _gateway(project, "Source", _all_lamps(lines, 0x111100, {1: (1,)}))
    target = _gateway(project, "Target", _all_lamps(lines, 0x222200, {2: (1, 2)}))
    for line in range(lines):
        base = 1000 * (line + 1)
        # Another lamp for a single device in both, and one the target has at its default.
        _set(project, source, {base + 41: "31", base + 43: "33", base + 9: "1"})
        _set(project, source, {base + 11: "3", base + 12: "3"})
        _set(project, source, {base + 61: "1", base + 63: "1"})
        _set(project, target, {base + 42: "42", base + 62: "1"})
    source_before = [_state(project, source, line) for line in range(lines)]
    before = [_state(project, target, line) for line in range(lines)]

    assert _paste(project, source, target) == _told(project, source)

    assert [_state(project, target, line) for line in range(lines)] == before
    assert [_state(project, source, line) for line in range(lines)] == source_before
    for line in range(lines):
        assert _loaded(project, target, line) == ["1", "42", "3"]
        assert _status(project, target, line) == ["0", "1", "0"]
        assert _pages(project, target, line) == ["1", "42", "3"]
        _check_pages(project, target, line)
        config = read_line_config(_device(project, target), line)
        assert config.allow_multiple_groups
        assert [group.group_no for group in config.groups] == [1, 2, 3]

    assert project.undo()
    for line in range(lines):
        assert _state(project, target, line) == before[line]
        _check_pages(project, target, line)
        config = read_line_config(_device(project, target), line)
        assert not config.allow_multiple_groups
        assert len(config.groups) == len(config.single_devices) == 2
    assert project.redo()
    assert [_state(project, target, line) for line in range(lines)] == before
    for line in range(lines):
        _check_pages(project, target, line)


def test_a_target_without_lamps_gets_all_of_the_source(
    project_with: tuple[ProjectService, int],
) -> None:
    project, lines = project_with
    source = _gateway(project, "Source", _all_lamps(lines, 0x111100, {1: (1,)}))
    target = _gateway(project, "Target", {})
    for line in range(lines):
        base = 1000 * (line + 1)
        _set(project, source, {base + 42: "42", base + 62: "1"})
        # At its default in the source, so not stored there.
        _set(project, target, {base + 41: "21", base + 61: "1"})

    assert _paste(project, source, target) == []

    for line in range(lines):
        assert _state(project, target, line) == _state(project, source, line)
        assert _loaded(project, target, line) == ["1", "42", "3"]
        assert _status(project, target, line) == ["0", "1", "0"]
        assert _pages(project, target, line) == ["1", "42"]
        _check_pages(project, target, line)


@pytest.mark.parametrize("lamps", [True, False], ids=["lamps", "no lamps"])
def test_names_are_pasted_and_composed_with_the_address_of_the_target(
    project: ProjectService, lamps: bool
) -> None:
    """The names of a single device, of a group and of another module, whose composed name is
    not calculated, all as the user entered them in the source."""
    source = _gateway(project, "Source", _lamps(0, 0x111100, {}))
    target = _gateway(project, "Target", _lamps(0, 0x222200, {}) if lamps else {})
    _set(project, source, {1041: "31", 1021: "First"})
    _set(project, target, {1041: "21"})
    names = {"MD-1_M-1": "Kitchen", "MD-1_M-33": "Hall"}
    edits = [
        (_module_ref(project, source, module, 1), name)
        for module, name in names.items()
    ]
    scene = _module_ref(project, source, "MD-9_M-1", 1)
    edits.append((scene, "Evening"))
    project.edit_params(_device(project, source), edits, mode="transfer")
    _check_pages(project, source, 0)

    _paste(project, source, target)

    device = _device(project, target)
    address = "21" if lamps else "31"
    assert _loaded(project, target, 0)[0] == address
    for module, full in {
        "MD-1_M-1": f"{address} Kitchen",
        "MD-1_M-33": "1 Hall",
    }.items():
        ref = _module_ref(project, target, module, 7)
        assert device.get_param_value(ref) == full
    assert device.get_param_value(scene) == "Evening"
    _check_pages(project, target, 0)
    assert project.undo()
    _check_pages(project, target, 0)
    assert project.redo()
    _check_pages(project, target, 0)


@pytest.mark.parametrize("own", [0, 1])
def test_each_line_is_decided_on_its_own(project: ProjectService, own: int) -> None:
    source = _gateway(project, "Source", _all_lamps(2, 0x111100, {1: (1,)}))
    target = _gateway(project, "Target", _lamps(own, 0x222200, {2: (1, 2)}))
    before = _state(project, target, own)
    assert _paste(project, source, target) == _told(project, source)
    assert _state(project, target, own) == before
    assert _state(project, target, 1 - own) == _state(project, source, 1 - own)


@pytest.mark.parametrize(
    "table",
    [{1002: long_addresses({5: 0x4711})}, {1006: long_addresses({5: 0x4711})}],
    ids=["lamp", "sensor"],
)
def test_one_lamp_or_sensor_keeps_the_whole_line(
    project: ProjectService, table: dict[int, str]
) -> None:
    source = _gateway(project, "Source", _lamps(0, 0x111100, {1: (1,)}))
    target = _gateway(project, "Target", table)
    before = _state(project, target, 0)
    assert _paste(project, source, target) == _told(project, source)
    assert _state(project, target, 0) == before


def test_groups_without_lamps_are_no_lamps_of_the_target(
    project: ProjectService,
) -> None:
    source = _gateway(project, "Source", _lamps(0, 0x111100, {1: (1,)}))
    target = _gateway(project, "Target", {1003: group_members({2: (4,)})})
    assert _paste(project, source, target) == []
    assert _state(project, target, 0) == _state(project, source, 0)


def test_a_table_that_cannot_be_read_is_kept(project: ProjectService) -> None:
    """It may name lamps."""
    source = _gateway(project, "Source", _lamps(0, 0x111100, {1: (1,)}))
    target = _gateway(project, "Target", {1002: encode_ibn_b64(b"short")})
    assert lines_with_devices(_device(project, target)) == {0}
    assert _paste(project, source, target) == _told(project, source)
    ref = _ref(project, target, 1002)
    assert _device(project, target).get_param_value(ref) == encode_ibn_b64(b"short")


def test_fewer_groups_in_the_source_leave_the_groups_of_the_lamps(
    project: ProjectService,
) -> None:
    source = _gateway(project, "Source", {1012: "1"})
    target = _gateway(project, "Target", _lamps(0, 0x222200, {2: (1, 2)}))
    assert _paste(project, source, target) == []
    assert _line(project, target, 0).groups[2] == (1, 2)
    config = read_line_config(_device(project, target), 0)
    assert [group.group_no for group in config.groups] == [1]


@pytest.mark.parametrize(
    ("values", "told"),
    [
        ({1012: "3", 1009: "1"}, False),
        ({1001: encode_ibn_b64(bytes(range(6)))}, False),
        ({1022: "Lamp"}, True),
        ({1032: "Sensor"}, True),
        ({1003: group_members({1: (1,)})}, True),
        ({1043: "40"}, True),
        ({1002: encode_ibn_b64(b"short")}, True),
        # Only on the line whose target has no lamps.
        ({2002: long_addresses({5: 0x4711})}, False),
    ],
    ids=[
        "settings",
        "project ID",
        "lamp name",
        "sensor name",
        "group",
        "single device",
        "unreadable",
        "other line",
    ],
)
def test_it_is_told_when_the_source_had_such_data(
    project: ProjectService, values: dict[int, str], told: bool
) -> None:
    source = _gateway(project, "Source", values)
    target = _gateway(project, "Target", _lamps(0, 0x222200, {}))
    expected = _told(project, source) if told else []
    assert _paste(project, source, target) == expected


def test_it_is_told_as_the_source_was_when_copied(project: ProjectService) -> None:
    source = _gateway(project, "Source", _lamps(0, 0x111100, {}))
    target = _gateway(project, "Target", _lamps(0, 0x222200, {}))
    clip = project.copy_device_config(source)
    assert clip is not None
    _set(project, source, {1002: long_addresses(), 1006: long_addresses()})
    lost: list[str] = []
    project.paste_device_config(
        target, clip, on_lost=lambda _device, what: lost.append(what)
    )
    assert lost == [S.COPY_LOST_DALI_DEVICES]


def test_without_parameters_nothing_is_told(project: ProjectService) -> None:
    source = _gateway(project, "Source", _lamps(0, 0x111100, {}))
    target = _gateway(project, "Target", _lamps(0, 0x222200, {}))
    before = _state(project, target, 0)
    assert _paste(project, source, target, include_params=False) == []
    assert _state(project, target, 0) == before


def test_lamps_changed_places_in_the_source_stay_there(project: ProjectService) -> None:
    """As the dialog of the gateway assigns them: two single devices change places."""
    source = _gateway(project, "Source", _lamps(0, 0x111100, {}))
    assign_single_device_sa(project, _device(project, source), 0, 1, 1, label="Assign")
    assert _pages(project, source, 0) == ["2", "1"]
    target = _gateway(project, "Target", _lamps(0, 0x222200, {}))
    assert _paste(project, source, target) == _told(project, source)
    assert _loaded(project, target, 0) == ["1", "2", "3"]
    assert _pages(project, target, 0) == ["1", "2"]


def test_a_duplicate_has_the_lamps_as_before(project: ProjectService) -> None:
    source = _gateway(project, "Source", _lamps(0, 0x111100, {1: (1,)}))
    lost: list[str] = []
    (copy,) = project.clone_device(
        source, on_lost=lambda _device, what: lost.append(what)
    )
    assert lost == []
    assert _state(project, copy, 0) == _state(project, source, 0)


def test_a_new_gateway_has_no_lamps(project: ProjectService) -> None:
    device = _device(project, _gateway(project, "New", {}))
    assert lines_with_devices(device) == lines_with_device_data(device) == set()


@pytest.mark.parametrize("lamps", [False, True], ids=["new", "with lamps"])
def test_one_paste_brings_the_single_devices(
    project: ProjectService, lamps: bool
) -> None:
    """Also when the settings of the single devices come before their number. The lamps the target
    has stay."""
    source = _gateway(project, "Source", _lamps(0, 0x111100, {1: (1,)}))
    _set(project, source, {1011: "3"})
    app = _device(project, source).app
    assert app is not None
    names = {f"{app.id}_MD-1_M-{n}_MI-1_P-1_R-1": f"Channel {n}" for n in (1, 2, 3)}
    for edit in names.items():
        project.edit_params(_device(project, source), [edit], mode="transfer")
    target = _gateway(
        project, "Target", _lamps(0, 0x222200, {2: (1, 2)}) if lamps else {}
    )
    expected = _state(project, target if lamps else source, 0)
    clip = project.copy_device_config(source)
    assert clip is not None
    clip = replace(clip, params=clip.params[::-1])

    assert project.paste_device_config(target, clip)[0]
    assert _state(project, target, 0) == expected
    device = _device(project, target)
    assert {ref: device.get_param_value(ref) for ref in names} == names
    _check_pages(project, target, 0)
    assert project.paste_device_config(target, clip) == (True, 0, 0)
    assert _state(project, target, 0) == expected


@pytest.mark.parametrize("backwards", [False, True], ids=["stored order", "backwards"])
@pytest.mark.parametrize("own", [None, 0, 1], ids=["new", "lamps on 1", "lamps on 2"])
def test_one_paste_brings_short_addresses_shown_only_with_their_device(
    project: ProjectService,
    monkeypatch: pytest.MonkeyPatch,
    own: int | None,
    backwards: bool,
) -> None:
    """The lamps of the source are pasted before the short addresses of its single devices are
    shown: they still are no lamps of the target, whose lines are decided before the paste."""
    app = insta_gateway_app(2, switched=True)
    monkeypatch.setattr(project, "_resolve_app", lambda *_args: app)
    source = _gateway(project, "Source", _all_lamps(2, 0x111100, {1: (1,)}))
    _set(project, source, {1011: "3", 2011: "3"})
    # The single devices control the lamps 3, 2 and 1.
    _set(project, source, {1041: "3", 1043: "1", 2041: "3", 2043: "1"})
    _set(project, source, {1061: "1", 1063: "1", 2061: "1", 2063: "1"})
    target = _gateway(project, "Target", {1011: "0", 2011: "0"})
    if own is not None:
        _set(project, target, _lamps(own, 0x222200, {2: (1, 2)}))
    before = [_state(project, target, line) for line in range(2)]
    clip = project.copy_device_config(source)
    assert clip is not None
    if backwards:
        clip = replace(clip, params=clip.params[::-1])

    assert project.paste_device_config(target, clip)[0]

    after = [_state(project, target, line) for line in range(2)]
    for line in range(2):
        if line == own:
            assert after[line] == before[line]
        else:
            assert after[line] == _state(project, source, line)
            assert _loaded(project, target, line) == ["3", "2", "1"]
            assert _status(project, target, line) == ["1", "0", "1"]
        assert len(_pages(project, target, line)) == 3
        _check_pages(project, target, line)
    assert project.undo()
    assert [_state(project, target, line) for line in range(2)] == before
    assert project.redo()
    assert [_state(project, target, line) for line in range(2)] == after


@pytest.mark.parametrize("switched", [False, True], ids=["all shown", "switched"])
@pytest.mark.parametrize("own", [None, 0, 1], ids=["new", "lamps on 1", "lamps on 2"])
def test_no_two_single_devices_get_the_same_lamp(
    project: ProjectService,
    monkeypatch: pytest.MonkeyPatch,
    own: int | None,
    switched: bool,
) -> None:
    """Two changed places in the source, two others in the target: what the source has at its
    default is not stored there, but the target gets it too."""
    app = insta_gateway_app(2, switched=switched)
    monkeypatch.setattr(project, "_resolve_app", lambda *_args: app)
    source = _gateway(project, "Source", _all_lamps(2, 0x111100, {1: (1,)}))
    target = _gateway(project, "Target", {})
    for line in range(2):
        base = 1000 * (line + 1)
        _set(project, source, {base + 11: "3"})
        _set(project, target, {base + 11: "3"})
        _set(project, source, {base + 41: "2", base + 42: "1", base + 61: "1"})
        _set(project, target, {base + 41: "3", base + 43: "1", base + 63: "1"})
    if own is not None:
        _set(project, target, _lamps(own, 0x222200, {2: (1, 2)}))
    before = [_state(project, target, line) for line in range(2)]

    assert _paste(project, source, target) == (
        [] if own is None else _told(project, source)
    )

    after = [_state(project, target, line) for line in range(2)]
    for line in range(2):
        if line == own:
            assert after[line] == before[line]
            assert _loaded(project, target, line) == ["3", "2", "1"]
        else:
            assert after[line] == _state(project, source, line)
            assert _loaded(project, target, line) == ["2", "1", "3"]
            assert _status(project, target, line) == ["1", "0", "0"]
        _check_pages(project, target, line)
    clip = project.copy_device_config(source)
    assert clip is not None
    assert project.paste_device_config(target, clip) == (True, 0, 0)
    assert project.undo()
    assert [_state(project, target, line) for line in range(2)] == before
    for line in range(2):
        _check_pages(project, target, line)
    assert project.redo()
    assert [_state(project, target, line) for line in range(2)] == after


def test_single_devices_that_are_switched_off_get_the_address_too(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Their short addresses are not shown, but would be there twice once they are switched on."""
    app = insta_gateway_app(1, switched=True)
    monkeypatch.setattr(project, "_resolve_app", lambda *_args: app)
    source = _gateway(project, "Source", {1011: "3"})
    _set(project, source, {1042: "3", 1043: "2", 1063: "1"})
    _set(project, source, {1011: "1"})
    target = _gateway(project, "Target", {1011: "3"})
    _set(project, target, {1041: "3", 1043: "1", 1062: "1"})
    _set(project, target, {1011: "1"})
    before = _state(project, target, 0)

    assert _paste(project, source, target) == []

    assert _loaded(project, target, 0) == ["1", "3", "2"]
    assert _status(project, target, 0) == ["0", "0", "1"]
    _check_pages(project, target, 0)
    assert project.undo()
    assert _state(project, target, 0) == before
    assert project.redo()
    _set(project, target, {1011: "3"})
    assert _pages(project, target, 0) == ["1", "3", "2"]
    _check_pages(project, target, 0)


def test_the_texts_follow_an_address_that_is_not_shown(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = insta_gateway_app(1, switched=True)
    monkeypatch.setattr(project, "_resolve_app", lambda *_args: app)
    source = _gateway(project, "Source", {1011: "0"})
    target = _gateway(project, "Target", {1011: "3"})
    _set(project, target, {1041: "3", 1043: "1"})
    _set(project, target, {1011: "0"})

    def texts() -> list[str | None]:
        device = _device(project, target)
        return [device.get_param_value(_ref(project, target, n)) for n in (8001, 8002)]

    assert texts() == ["3", "3 "]
    assert _paste(project, source, target) == []
    assert _loaded(project, target, 0) == ["1", "2", "3"]
    assert texts() == ["1", "1 "]
    assert project.undo()
    assert _loaded(project, target, 0) == ["3", "2", "1"]
    assert texts() == ["3", "3 "]


def test_a_source_at_its_default_gives_its_addresses(project: ProjectService) -> None:
    source = _gateway(project, "Source", {})
    target = _gateway(project, "Target", {1041: "2", 1042: "1", 1061: "1"})
    assert _paste(project, source, target) == []
    assert _state(project, target, 0) == _state(project, source, 0)
    assert _loaded(project, target, 0) == ["1", "2", "3"]
    _check_pages(project, target, 0)


def test_a_target_at_its_default_gets_the_changed_addresses(
    project: ProjectService,
) -> None:
    source = _gateway(project, "Source", {1041: "2", 1042: "1", 1061: "1"})
    target = _gateway(project, "Target", {})
    assert _paste(project, source, target) == []
    assert _state(project, target, 0) == _state(project, source, 0)
    _check_pages(project, target, 0)


def test_without_parameters_the_addresses_stay(project: ProjectService) -> None:
    source = _gateway(project, "Source", {})
    target = _gateway(project, "Target", {1041: "2", 1042: "1"})
    _paste(project, source, target, include_params=False)
    assert _loaded(project, target, 0) == ["2", "1", "3"]
