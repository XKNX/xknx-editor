"""Importing a VisuControl file: one undo step, which links stay, and what is refused.

The device is made up (``mdt_visucontrol``), so nothing here needs the product file.
"""

import base64
import struct
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.service_mixins import mdt
from xknxeditor.app.plugins.project.tests.mdt_service_support import (
    add_application_device,
    add_device,
)
from xknxeditor.app.plugins.project.tests.mdt_service_support import project as project
from xknxeditor.app.plugins.project.tests.mdt_visucontrol import (
    APP_ID,
    BLOB_SIZE,
    configuration,
    item,
    visucontrol_application,
)
from xknxeditor.vendor.mdt.visucontrol import Configuration, pack_json


@pytest.fixture(autouse=True)
def data_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An empty data folder: the import takes the sizes of the datapoint types from the
    master data another test, or the editor itself, may have left in the usual one."""
    folder = tmp_path / "data"
    folder.mkdir()
    monkeypatch.setattr(mdt, "config_dir", lambda: folder)
    return folder


@pytest.fixture
def node(project: ProjectService) -> int:
    """A device with three group objects from a file, linked to four group addresses."""
    result = add_application_device(project, visucontrol_application())
    first = configuration(item(1, "Light"), item(2, "Blind"), item(3, "Dimmer", 5))
    assert project.import_mdt_visucontrol(result, first.write()) == []
    objects = _objects(project, result)
    for value, number, sending in (
        (0x0A01, 1, True),
        (0x0A02, 1, False),
        (0x0A03, 2, True),
        (0x0A04, 3, True),
    ):
        group = project.create_group_address_value(value, f"GA {value}")
        assert group is not None
        project.link_com_object_to_ga(objects[number].db_id, group, is_sending=sending)
    return result


def _objects(project: ProjectService, node: int) -> dict[int, Any]:
    device = project.find_device_by_node_id(node)
    assert device is not None
    return {co.number: co for co in device.get_visible_com_objects()}


def _links(project: ProjectService, node: int) -> dict[int, list[tuple[int, bool]]]:
    """The group addresses (ids) of each group object, and whether it sends on them."""
    return {
        number: [
            (link.group_address_id, link.is_sending)
            for link in project.get_links_for_com_object(co.db_id)
        ]
        for number, co in _objects(project, node).items()
    }


def _state(project: ProjectService, node: int) -> tuple[Any, ...]:
    device = project.find_device_by_node_id(node)
    assert device is not None and device.dynamic_ui is not None
    return (
        Configuration.read(project.export_mdt_visucontrol(node)).parts[1:4],
        project.device_binary_data(device, "FunctionTexts"),
        {
            ref: device.get_param_value(ref)
            for ref in device.dynamic_ui.parameter_ref_ids()
        },
        {
            number: (co.id, co.db_id, co.name, co.object_size, co.dpt, co.flags)
            for number, co in _objects(project, node).items()
        },
        _links(project, node),
    )


def test_import_is_one_step_and_reports_exactly_the_links_it_removes(
    project: ProjectService, node: int
) -> None:
    before = _state(project, node)
    kept = _links(project, node)[1]
    assert len(kept) == 2
    cursor = project.cursor
    # Object 1 stays, 2 is no longer used, 3 becomes a switch, 4 is new.
    config = configuration(
        item(1, "Ceiling"), item(3, "Dimmer"), item(4, "Scene", 5), scenes=b"new"
    )
    lost = project.import_mdt_visucontrol(node, config.write())
    assert project.cursor == cursor + 1
    assert sorted(link["address"] for link in lost) == ["1/2/3", "1/2/4"]
    assert {link["group_address_id"] for link in lost} == {
        group for number in (2, 3) for group, _ in before[4][number]
    }
    assert {link["com_object_ref_id"] for link in lost} == {
        before[3][2][0],
        before[3][3][0],
    }
    device = project.find_device_by_node_id(node)
    assert device is not None and device.last_lost_links == lost
    assert _links(project, node) == {1: kept, 3: [], 4: []}
    objects = _objects(project, node)
    assert {n: (co.name, co.object_size) for n, co in objects.items()} == {
        1: ("Ceiling", "1 Bit"),
        3: ("Dimmer", "1 Bit"),
        4: ("Scene", "1 Byte"),
    }
    flags = objects[1].flags
    assert (flags.communication, flags.write) == (True, True)
    assert not (flags.read or flags.transmit or flags.update or flags.read_on_init)
    after = _state(project, node)
    assert after[0] == config.parts[1:4]
    assert project.undo()
    assert _state(project, node) == before
    assert project.redo()
    assert _state(project, node) == after


@pytest.mark.parametrize(
    ("dpt", "subtype", "stays"), [(1, 1, True), (1, 8, False), (5, 1, False)]
)
def test_link_stays_only_with_the_same_datapoint_type(
    project: ProjectService, node: int, dpt: int, subtype: int, stays: bool
) -> None:
    rest = (item(1, "Light"), item(3, "Dimmer", 5))
    lost = project.import_mdt_visucontrol(
        node, configuration(item(2, "Blind", dpt, subtype), *rest).write()
    )
    assert [link["address"] for link in lost] == ([] if stays else ["1/2/3"])
    links = _links(project, node)
    assert len(links[2]) == stays
    assert len(links[1]) == 2 and len(links[3]) == 1


def test_parts_missing_in_the_file_keep_their_content(
    project: ProjectService, node: int
) -> None:
    config = configuration(item(1, "Light"), scheduler=b"", scenes=b"")
    project.import_mdt_visucontrol(node, config.write())
    parts = Configuration.read(project.export_mdt_visucontrol(node)).parts
    assert parts[1:4] == (config.parts[1], b"scheduler", b"scenes")


def test_exported_file_changes_nothing_when_imported_again(
    project: ProjectService, node: int
) -> None:
    before = _state(project, node)
    assert (
        project.import_mdt_visucontrol(node, project.export_mdt_visucontrol(node)) == []
    )
    assert _state(project, node) == before


def _write(*parts: bytes) -> bytes:
    return b"".join(struct.pack("<I", len(part)) + part for part in parts)


def _damaged_database(config: Configuration) -> bytes:
    database = bytearray(config.parts[1])
    database[8] ^= 0xFF
    return _write(config.parts[0], bytes(database), *config.parts[2:])


def _file(change: Callable[[Configuration], bytes]) -> bytes:
    return change(configuration(item(1, "Light")))


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"", "Not an MDT VisuControl"),
        (b"no configuration", "part length"),
        (_file(lambda c: c.write()[:-3]), "part length"),
        (_file(_damaged_database), "compressed configuration"),
        (_file(lambda c: _write(*c.parts[:-1], b"##FF0007|other")), "Not an MDT"),
        (
            _file(lambda c: _write(pack_json({}), *c.parts[1:])),
            "exactly one source version",
        ),
        (configuration(item(5, "Too many")).write(), "outside the product capacity"),
        (configuration(item(1, "Value", 9)).write(), "cannot activate"),
        (configuration(item(1, "Unknown", 250)).write(), "Unsupported data point"),
        (
            configuration(item(1, "Light"), scenes=bytes(BLOB_SIZE + 1)).write(),
            "does not fit the product image",
        ),
    ],
    ids=[
        "empty",
        "text",
        "truncated",
        "damaged",
        "other manufacturer",
        "no version",
        "object number",
        "object size",
        "datapoint type",
        "too large",
    ],
)
def test_unusable_file_changes_nothing(
    project: ProjectService, node: int, data: bytes, message: str
) -> None:
    before, cursor = _state(project, node), project.cursor
    with pytest.raises(ValueError, match=message):
        project.import_mdt_visucontrol(node, data)
    assert project.cursor == cursor
    assert _state(project, node) == before


def test_the_master_data_knows_more_datapoint_types(
    project: ProjectService, node: int, data_folder: Path
) -> None:
    """A type only the master data has is no unknown one, but this product has no group object
    of its size."""
    (data_folder / "knx_master.xml").write_text(
        '<KNX xmlns="http://knx.org/xml/project/23"><MasterData Id="MD-1" Version="308" Signature="">'
        '<DatapointTypes><DatapointType Id="DPT-250" Number="250" Name="250.xxx" '
        'Text="colour" SizeInBit="24" /></DatapointTypes></MasterData></KNX>',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="cannot activate communication object 1"):
        project.import_mdt_visucontrol(
            node, configuration(item(1, "Known", 250)).write()
        )


def test_other_devices_are_refused(project: ProjectService, node: int) -> None:
    symbols = add_device(project, "M-0083_A-0054-14-0D63", address=6)
    data = configuration(item(1, "Light")).write()
    cursor = project.cursor
    for other in (symbols, 999):
        with pytest.raises(ValueError, match="no MDT VisuControl"):
            project.import_mdt_visucontrol(other, data)
        with pytest.raises(ValueError, match="no MDT VisuControl"):
            project.export_mdt_visucontrol(other)
    with pytest.raises(ValueError, match="no MDT symbol"):
        project.set_mdt_symbol(node, 2, None)
    assert project.cursor == cursor


@pytest.mark.parametrize("programmed", ["device", "peer"])
def test_import_waits_for_the_programming(
    project: ProjectService, node: int, programmed: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Also for that of another device whose group communication the import changes."""
    before, cursor = _state(project, node), project.cursor
    refused: list[str] = []

    if programmed == "peer":
        # As if the step changed the group communication of that peer.
        monkeypatch.setattr(project, "_devices_conflict", lambda _: "programming")

    def programming(asked: int | None) -> str | None:
        return None if asked == node and programmed == "peer" else "programming"

    project.set_programming_guard(programming, refused.append)
    data = configuration(item(1, "Light")).write()
    assert project.import_mdt_visucontrol(node, data) == []
    assert refused == ["programming"]
    assert project.cursor == cursor
    assert _state(project, node) == before


def test_sizes_come_from_the_master_data_of_the_project(
    project: ProjectService, node: int
) -> None:
    """Also for a datapoint type that xknx does not know."""
    assert project._pid is not None
    project._svc.project(project._pid).knx_master_xml = (
        b'<KNX xmlns="http://knx.org/xml/project/20"><MasterData Id="MD-1" Version="1" Signature="QUJD">'
        b'<DatapointTypes><DatapointType Id="DPT-250" Number="250" Name="250.xxx" '
        b'Text="made up" SizeInBit="8"><DatapointSubtypes /></DatapointType>'
        b"</DatapointTypes></MasterData></KNX>"
    )
    project._bump(structural=False)
    project.import_mdt_visucontrol(node, configuration(item(1, "New", 250)).write())
    assert _objects(project, node)[1].object_size == "1 Byte"


def test_recovered_blobs_give_the_group_objects(
    project: ProjectService, node: int
) -> None:
    objects = {number: co.id for number, co in _objects(project, node).items()}
    assert project.recover_mdt_dca(node, {}) == objects
    with pytest.raises(ValueError, match="does not match"):
        project.recover_mdt_dca(node, {"M0083-A0041": {}})
    with pytest.raises(ValueError, match="no longer exists"):
        project.recover_mdt_dca(999, {})
    layout = add_device(project, "M-0083_A-018C-10-0000", address=6)
    assert project.recover_mdt_dca(layout, {}) is None


def test_stored_parts_are_those_of_the_file(project: ProjectService, node: int) -> None:
    device = project.find_device_by_node_id(node)
    assert device is not None
    value = device.get_param_value(f"{APP_ID}_P-3_R-3")
    assert base64.b64decode(value or "") == b"scheduler"
    assert device.get_param_value(f"{APP_ID}_P-1_R-1") == "2048"
