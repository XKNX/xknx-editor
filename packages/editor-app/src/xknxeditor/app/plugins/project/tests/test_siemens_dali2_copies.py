"""The lamps and sensors assigned in a Siemens DALI-2 gateway belong to its DALI lines: no copy of
it has them, and every way of copying tells so."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from xknxeditor.app.device import Device
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.bulk_edits import BulkEdits
from xknxeditor.app.plugins.project.extended_copy import (
    ExtendedCopyOptions,
    SourceKind,
)
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.paste import PasteTarget
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.service_mixins.plugin_copy import CopiedParameters
from xknxeditor.app.plugins.project.tests._couplers import segment_of
from xknxeditor.app.plugins.project.tests.siemens_dali2_support import (
    build_siemens_dali2_app,
    cached_blob,
)
from xknxeditor.app.siemens_dali2_assignments import (
    ALL_KINDS,
    BLOB_NAME,
    has_assignments,
    mapping_parameter_ref_ids,
    read_assignments,
)
from xknxeditor.catalog.core.hardware import ProgramSummary
from xknxeditor.proj.core.paste import PasteOptions

# A lamp, a brightness sensor, a presence detector and a push button on each DALI line.
_ASSIGNED = {
    f"DaliLine.{line}.{name}": value
    for line in (0, 1)
    for name, value in {
        "EcgMapping.0.ShortAddress": "5",
        "EcgMapping.0.Rnd": str(0x112233 + line),
        "EcgMapping.0.ChannelIdx": "1",
        "BSensMapping.1.ShortAddress": "6",
        "BSensMapping.1.InstanceNumber": "1",
        "BSensMapping.1.Rnd": "4711",
        "BSensMapping.1.ChannelIdx": "0",
        "BSensMapping.1.Resolution": "12",
        "PSensMapping.0.ShortAddress": "6",
        "PSensMapping.0.InstanceNumber": "0",
        "PSensMapping.0.Rnd": "4711",
        "PSensMapping.0.ChannelIdx": "0",
        "KeyMapping.2.ShortAddress": "7",
        "KeyMapping.2.InstanceNumber": "3",
        "KeyMapping.2.Rnd": "4712",
        "KeyMapping.2.ChannelIdx": "2",
    }.items()
}
_PLANNED = {
    "DaliLine.0.ChannelCount": "8",
    "DaliLine.1.ChannelCount": "7",
    "DaliLine.0.KeyPairCount": "3",
}

Lost = list[tuple[str, str]]
Told = Callable[[str, str], None]


@pytest.fixture
def project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[ProjectService]:
    service = ProjectService(CatalogService(tmp_path / "catalog.db"))
    service.set_logger(Logger(LogService(), "project"))
    service.new(tmp_path / "siemens.xknx")
    app = build_siemens_dali2_app(twin=True)
    monkeypatch.setattr(service, "_resolve_app", lambda *_args: app)
    monkeypatch.setattr(service, "_application_source", lambda *_args: None)
    yield service
    service.close()


def _device(project: ProjectService, node_id: int) -> Device:
    device = project.find_device_by_node_id(node_id)
    assert device is not None
    return device


def _set(project: ProjectService, node_id: int, values: dict[str, str]) -> None:
    device = _device(project, node_id)
    assert device.dynamic_ui is not None
    edits: list[tuple[str, str]] = []
    for name, value in values.items():
        ref = device.dynamic_ui.find_parameter_ref("name", name)
        assert ref is not None, name
        edits.append((ref, value))
    project.edit_params(device, edits, mode="transfer")


def _gateway(project: ProjectService, name: str, values: dict[str, str]) -> int:
    node_id = project.add_device("P-1", "HP-1", name, project._resolve_app("", ""))
    assert node_id is not None
    _set(project, node_id, values)
    return node_id


def _source(project: ProjectService) -> int:
    return _gateway(project, "Gateway", _PLANNED | _ASSIGNED)


def _values(project: ProjectService, node_id: int) -> dict[str, str]:
    """The stored values of the device by the name of the parameter."""
    ui = _device(project, node_id).dynamic_ui
    row = project._device_row(node_id)
    assert ui is not None and row is not None
    return {
        ui.indexer.parameter_name(p.ref_id) or p.ref_id: p.value for p in row.parameters
    }


def _assigned(project: ProjectService, node_id: int) -> list[tuple[int, str, int]]:
    """The line, kind and short address of everything assigned in the gateway."""
    found: list[tuple[int, str, int]] = []
    for line in (0, 1):
        state = read_assignments(_device(project, node_id), line)
        slots = dict(
            zip(
                ALL_KINDS,
                (state.ecgs, state.brightness, state.presence, state.keys),
                strict=True,
            )
        )
        found += [(line, kind, s.short_address) for kind in slots for s in slots[kind]]
    return found


def _told() -> tuple[Lost, Told]:
    lost: Lost = []
    return lost, lambda device, what: lost.append((device, what))


def _new_device(project: ProjectService, make: Callable[[], Any]) -> int:
    before = {d.node_id for d in project.devices}
    make()
    (new_id,) = {d.node_id for d in project.devices} - before
    return new_id


def _to_line(project: ProjectService, node_id: int) -> tuple[int, int]:
    """Put the device on a new line 5.1: the line and its area."""
    area = project.create_area(5)
    assert area is not None
    line = project.create_line(area, 1)
    assert line is not None
    project.move_device_to_segment(node_id, segment_of(project, 5, 1))
    return line, area


def _duplicate(project: ProjectService, source: int, on_lost: Told | None) -> None:
    project.clone_device(source, on_lost=on_lost)


def _paste(project: ProjectService, source: int, on_lost: Told | None) -> None:
    target = PasteTarget("segment", project.device_segments()[source])
    project.paste("device", [source], target, PasteOptions(), on_lost)


def _paste_line(project: ProjectService, source: int, on_lost: Told | None) -> None:
    line, area = _to_line(project, source)
    project.paste("line", [line], PasteTarget("area", area), PasteOptions(), on_lost)


def _paste_room(project: ProjectService, source: int, on_lost: Told | None) -> None:
    house = project.create_space(None, "Building", "House")
    assert house is not None
    room = project.create_space(house, "Room", "Plant")
    assert room is not None
    assert project.set_device_space(source, room) is None
    # Copies of a room are made on its Current Line.
    line, _area = _to_line(project, source)
    project.set_space_default_line(room, line)
    target = PasteTarget("space", house)
    project.paste("space", [room], target, PasteOptions(), on_lost)


def _extended(project: ProjectService, source: int, on_lost: Told | None) -> None:
    project.extended_copy([source], ExtendedCopyOptions(), on_lost=on_lost)


def _extended_line(project: ProjectService, source: int, on_lost: Told | None) -> None:
    line, _area = _to_line(project, source)
    options = ExtendedCopyOptions(source=SourceKind.LINES)
    project.extended_copy([line], options, accept_losses=True, on_lost=on_lost)


WAYS = pytest.mark.parametrize(
    "copy", [_duplicate, _paste, _paste_line, _paste_room, _extended, _extended_line]
)
_Way = Callable[[ProjectService, int, Told | None], None]


@WAYS
@pytest.mark.parametrize("discovered", [False, True])
def test_a_copy_has_no_assigned_devices_and_tells_so(
    project: ProjectService, copy: _Way, discovered: bool
) -> None:
    source = _source(project)
    if discovered:
        project.persist_device_blob(_device(project, source), BLOB_NAME, cached_blob())
    before = _values(project, source)
    assert len(_assigned(project, source)) == 8
    lost, on_lost = _told()

    new_id = _new_device(project, lambda: copy(project, source, on_lost))

    assert _assigned(project, new_id) == []
    # Everything else as in the source, and nothing of the assignments left behind.
    assert _values(project, new_id) == {
        name: value for name, value in before.items() if name not in _ASSIGNED
    }
    assert _values(project, new_id).items() >= _PLANNED.items()
    assert _values(project, source) == before
    data = S.COPY_LOST_PLUGIN_DATA.format(name=BLOB_NAME)
    label = f"{_device(project, source).individual_address} Gateway"
    expected = [S.COPY_LOST_DALI_DEVICES, *([data] if discovered else [])]
    assert lost == [(label, what) for what in expected]


@WAYS
def test_the_copy_is_one_undo_step(project: ProjectService, copy: _Way) -> None:
    source = _source(project)
    new_id = _new_device(project, lambda: copy(project, source, None))
    assert project.undo()
    assert project.find_device_by_node_id(new_id) is None
    assert len(_assigned(project, source)) == 8
    assert project.redo()
    assert _assigned(project, new_id) == []


@WAYS
def test_nothing_is_told_of_a_gateway_without_assigned_devices(
    project: ProjectService, copy: _Way
) -> None:
    # Stored, as after unassigning, but no lamp.
    free = {
        name: "16777215" if name.endswith("Rnd") else "255"
        for name in _ASSIGNED
        if "Mapping" in name
    }
    source = _gateway(project, "Gateway", _PLANNED | _ASSIGNED)
    _set(project, source, free)
    lost, on_lost = _told()
    copy(project, source, on_lost)
    assert lost == []


def test_each_of_several_copies_tells_it(project: ProjectService) -> None:
    source = _source(project)
    lost, on_lost = _told()
    created = project.clone_device(source, 2, on_lost=on_lost)
    segment = PasteTarget("segment", project.device_segments()[source])
    created += project.paste(
        "device", [source], segment, PasteOptions(count=2), on_lost
    )
    assert len(created) == 4
    assert [what for _device, what in lost] == [S.COPY_LOST_DALI_DEVICES] * 4
    assert not any(_assigned(project, node_id) for node_id in created)


def test_a_copy_without_parameters_does_not_name_the_devices(
    project: ProjectService,
) -> None:
    source = _source(project)
    lost, on_lost = _told()
    (copy,) = project.clone_device(source, include_params=False, on_lost=on_lost)
    assert _assigned(project, copy) == []
    assert lost == []


@pytest.mark.parametrize("line", [0, 1])
def test_devices_on_one_line_are_enough_to_tell(
    project: ProjectService, line: int
) -> None:
    lamps = {n: v for n, v in _ASSIGNED.items() if n.startswith(f"DaliLine.{line}.Ecg")}
    source = _gateway(project, "Gateway", lamps)
    assert has_assignments(_device(project, source))
    lost, on_lost = _told()
    project.clone_device(source, on_lost=on_lost)
    assert [what for _device, what in lost] == [S.COPY_LOST_DALI_DEVICES]


# -- Paste Configuration -------------------------------------------------------------------------


@pytest.mark.parametrize("channels", ["8", "1"])
def test_a_pasted_configuration_keeps_the_devices_of_the_target(
    project: ProjectService, channels: str
) -> None:
    source = _source(project)
    _set(project, source, {"DaliLine.0.ChannelCount": channels})
    own = {
        "DaliLine.0.EcgMapping.3.ShortAddress": "9",
        "DaliLine.0.EcgMapping.3.Rnd": "777",
        "DaliLine.0.EcgMapping.3.ChannelIdx": "3",
        "DaliLine.1.KeyMapping.0.ShortAddress": "10",
        "DaliLine.1.KeyMapping.0.InstanceNumber": "2",
        "DaliLine.1.KeyMapping.0.Rnd": "778",
        "DaliLine.1.KeyMapping.0.ChannelIdx": "0",
    }
    target = _gateway(project, "Target", own)
    clip = project.copy_device_config(source)
    assert clip is not None
    label = f"{_device(project, source).individual_address} Gateway"
    before = _values(project, target)
    lost, on_lost = _told()

    assert project.paste_device_config(target, clip, on_lost=on_lost)[0]

    assert lost == [(label, S.COPY_LOST_DALI_DEVICES)]
    assert _assigned(project, target) == [(0, "ecg", 9), (1, "key", 10)]
    values = _values(project, target)
    assert values.items() >= own.items()
    assert values["DaliLine.0.ChannelCount"] == channels
    assert project.undo()
    assert _values(project, target) == before


def test_a_pasted_configuration_tells_only_assigned_devices(
    project: ProjectService,
) -> None:
    source = _gateway(project, "Plain", _PLANNED)
    target = _source(project)
    lost, on_lost = _told()
    clip = project.copy_device_config(source)
    assert clip is not None
    assert project.paste_device_config(target, clip, on_lost=on_lost)[0]
    assert lost == []
    # The links alone bring no parameters: nothing of them is missing.
    clip = project.copy_device_config(target)
    assert clip is not None
    assert project.paste_device_config(
        source, clip, include_params=False, on_lost=on_lost
    )[0]
    assert lost == []


# -- Replace Device and the application update ---------------------------------------------------


def test_a_replacement_names_the_devices_of_the_template_once(
    project: ProjectService,
) -> None:
    template = _source(project)
    old = _gateway(project, "Old", {})
    log = SimpleNamespace(info=lambda *_args, **_fields: None)
    edits = BulkEdits(SimpleNamespace(project=project, log=log))  # type: ignore[arg-type]  # pyright: ignore[reportArgumentType]
    known = {d.node_id for d in project.devices}
    _links, errors = edits.tools_replace_device(old, template)
    assert errors == [S.COPY_LOST_DALI_DEVICES]
    (new_id,) = {d.node_id for d in project.devices} - known
    assert _assigned(project, new_id) == []
    assert _values(project, new_id).items() >= _PLANNED.items()


def test_an_application_update_keeps_the_assigned_devices(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = build_siemens_dali2_app(twin=True, version="03")
    monkeypatch.setattr(project, "_resolve_app", lambda *_args: old)
    source = _source(project)
    before = _assigned(project, source)
    assert len(before) == 8
    new = build_siemens_dali2_app(twin=True, version="30")
    update = ProgramSummary(
        id="HP-2",
        hardware_id="H-1",
        application_id=new.id,
        application_name="DALI-2",
        application_number=39452,
        application_version=0x30,
        registration_status="Registered",
    )
    monkeypatch.setattr(project, "local_update_target", lambda _device: update)
    monkeypatch.setattr(project._catalog, "get_application", lambda _app_id: new)
    assert project.update_application(_device(project, source)) is not None
    monkeypatch.setattr(project, "_resolve_app", lambda *_args: new)
    project._bump()
    app = _device(project, source).app
    assert app is not None and app.id == new.id
    assert _assigned(project, source) == before


# -- what the copies get -------------------------------------------------------------------------


def test_the_parameters_of_another_device_need_no_device(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _source(project)
    values = {ref for ref, _ in _stored(project, source)}
    other = SimpleNamespace(id="M-0001_A-1234-10-ABCD")
    monkeypatch.setattr(project, "_resolve_app", lambda *_args: other)
    monkeypatch.setattr(
        project, "find_device_by_node_id", lambda _node: pytest.fail("built")
    )
    copied = project.parameters_to_copy(source)
    assert copied is not None and not copied.dali_devices
    assert {ref for ref, _ in copied.values} == values


def test_a_gateway_that_cannot_be_read_is_not_copied(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = _source(project)
    segment = PasteTarget("segment", project.device_segments()[source])
    count = len(project.devices)
    with monkeypatch.context() as patch:
        patch.setattr(project, "find_device_by_node_id", lambda _node: None)
        assert project.parameters_to_copy(source) is None
        with pytest.raises(ValueError, match="product data"):
            project.clone_device(source)
        lost, on_lost = _told()
        assert project.paste("device", [source], segment, PasteOptions(), on_lost) == []
        assert [what for _device, what in lost] == [S.COPY_LOST_DEVICE]
    assert len(project.devices) == count
    assert project.parameters_to_copy(source + 100) is None


def test_only_the_assignments_are_left_out(project: ProjectService) -> None:
    source = _source(project)
    excluded = mapping_parameter_ref_ids(_device(project, source))
    row = project._device_row(source)
    assert row is not None
    for parameter in row.parameters:
        parameter.customized_text = f"Text of {parameter.ref_id}"
    copied = project.parameters_to_copy(source)
    assert copied is not None and copied.dali_devices
    assert copied.labels == {
        ref: {"customized_text": f"Text of {ref}"} for ref, _ in copied.values
    }
    assert list(copied.values) == [
        (ref, value) for ref, value in _stored(project, source) if ref not in excluded
    ]
    CopiedParameters("Gateway", dali_devices=True).tell_lost(None)


def _stored(project: ProjectService, node_id: int) -> list[tuple[str, str]]:
    row = project._device_row(node_id)
    assert row is not None
    return [(p.ref_id, p.value) for p in row.parameters]
