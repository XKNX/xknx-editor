"""The memory preview shows what a full download writes, the group tables too."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from xknxeditor.app import memory_read
from xknxeditor.app.device import Device
from xknxeditor.app.memory_read import (
    MemoryReadRequest,
    PreviewSegment,
    preview_segments,
    shows_group_tables,
)
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.prod import Application
from xknxeditor.prod.errors import EncodingError

from .planned_memory_support import (
    APP,
    bcu2_application,
    full_download,
    link,
    new_project,
    packed_application,
    planned_octets,
)

_A066 = (
    Path(__file__).parents[8]
    / "packages/proj/tests/fixtures/xknx_test_project_no_password.knxproj"
)
_VALUE = f"{APP}_P-1_R-1"


def _a066(tmp_path: Path) -> tuple[ProjectService, int]:
    project = new_project(tmp_path)
    project.import_knxproj(_A066, tmp_path / "i.xknx")
    return project, project.devices[0].node_id


def _made_up(tmp_path: Path, app: Application) -> tuple[ProjectService, int]:
    project = new_project(tmp_path)
    assert project.add_device("P-1", "HP-1", "A", app, address=5) is not None
    return project, project.devices[0].node_id


@pytest.fixture
def packed(tmp_path: Path) -> Iterator[tuple[ProjectService, int]]:
    project, node = _made_up(tmp_path, packed_application())
    yield project, node
    project.close()


def _device(project: ProjectService, node: int) -> Device:
    device = project.find_device_by_node_id(node)
    assert device is not None
    return device


@pytest.mark.parametrize("loaded", [False, True])
@pytest.mark.parametrize(
    ("build", "numbers"),
    [
        (_a066, (4, 11, 11, 70)),
        (lambda path: _made_up(path, packed_application()), (0, 1, 1, 3)),
        (lambda path: _made_up(path, bcu2_application()), (0, 1, 1, 3)),
    ],
    ids=["A066 mask 0701", "packed mask 0705", "mask 0021"],
)
async def test_the_preview_is_what_a_full_download_writes(
    build: Callable[[Path], tuple[ProjectService, int]],
    numbers: tuple[int, ...],
    loaded: bool,
    tmp_path: Path,
) -> None:
    project, node = build(tmp_path)
    try:
        for n, number in enumerate(numbers, 1):
            link(project, node, number, f"5/0/{n}")
        device = _device(project, node)
        memory = project.planned_memory(device)
        assert memory.tables_error is None
        shown = planned_octets(memory)
        written = {
            address: octet
            for address, octet in (
                await full_download(project, device, loaded=loaded)
            ).items()
            if address in shown
        }
        assert written
        assert {a: shown[a] for a in written} == written
        if not loaded:
            determined = {a for a, octet in shown.items() if octet is not None}
            assert determined == set(written)
        # The segments are those of the parameters alone, so a read takes the same ranges.
        requests = {k: s.request for k, s in preview_segments(device, None).items()}
        assert {k: s.request for k, s in memory.segments.items()} == requests
    finally:
        project.close()


def test_octets_outside_the_tables_are_planned_too(tmp_path: Path) -> None:
    """Mask 0021: the pointer to the association table, at 0111h, is set by the download."""
    project, node = _made_up(tmp_path, bcu2_application())
    device = _device(project, node)
    ((key, before),) = preview_segments(device, None).items()
    segment = project.planned_memory(device).segments[key]
    assert before.data[0x11] == 0xA5
    assert segment.data[0x11] == 0x3B and not segment.undetermined[0x11]
    assert (segment.data[0xF0], segment.data[0xF1]) == (9, 0xA5)
    project.close()


def test_links_change_the_tables(packed: tuple[ProjectService, int]) -> None:
    project, node = packed

    def tables() -> tuple[list[int | None], int | None]:
        shown = planned_octets(project.planned_memory(_device(project, node)))
        return [shown[0x4000 + n] for n in range(9)], shown[0x4403 + 4 * 2 + 2]

    # The count alone, then the packed association table without an entry.
    addresses, flags = tables()
    assert addresses[:4] == [1, None, None, 0]
    assert flags is not None and not flags & 0x04
    com_object = link(project, node, 2, "5/0/1")
    addresses, flags = tables()
    # The count, the device's own address left out, 5/0/1, one association of object 2.
    assert addresses == [2, None, None, 0x28, 0x01, 1, 1, 2, None]
    assert flags is not None and flags & 0x04
    linked = project.get_links_for_com_object(com_object)[0]
    project.unlink_com_object_from_ga(linked.id)
    addresses, flags = tables()
    assert addresses[:4] == [1, None, None, 0]
    assert flags is not None and not flags & 0x04
    assert project.undo()
    assert tables()[0][3:5] == [0x28, 0x01]


def test_a_device_without_an_address_shows_no_tables(tmp_path: Path) -> None:
    project = new_project(tmp_path)
    app = packed_application()
    assert project.add_device("P-1", "HP-1", "A", app) is not None
    project.park_device(project.devices[0].node_id)
    device = project.devices[0]
    memory = project.planned_memory(device)
    assert memory.tables_error == S.MEMORY_TABLES_NO_ADDRESS
    shown = planned_octets(memory)
    assert {shown[a] for a in range(0x4000, 0x4040 + 81)} == {None}
    assert {shown[a] for a in range(0x4400, 0x4400 + 3 + 16)} == {None}
    assert shown[0x4400 + 3 + 16 + 4] == 9
    project.close()


def test_too_many_links_leave_the_parameters(tmp_path: Path) -> None:
    project, node = _made_up(tmp_path, packed_application())
    whole = project.planned_memory(_device(project, node))
    # The product data declares 30 group addresses.
    for n in range(1, 34):
        link(project, node, n % 4, f"5/0/{n}")
    memory = project.planned_memory(_device(project, node))
    assert memory.tables_error and "MaxEntries=30" in memory.tables_error
    assert memory.segments.keys() == whole.segments.keys()
    shown = planned_octets(memory)
    assert {shown[a] for a in range(0x4000, 0x4041)} == {None}
    assert shown[0x4400 + 3 + 16 + 4] == 9
    project.close()


def test_a_value_that_cannot_be_encoded_is_an_error(
    packed: tuple[ProjectService, int],
) -> None:
    project, node = packed
    device = _device(project, node)
    device.apply_param_values({_VALUE: "abc"})
    with pytest.raises(EncodingError):
        project.planned_memory(device)


def _counted(project: ProjectService, monkeypatch: pytest.MonkeyPatch) -> list[int]:
    collected: list[int] = []
    collect = project.group_communication_for

    def counted(device: Device) -> Any:
        collected.append(device.node_id)
        return collect(device)

    monkeypatch.setattr(project, "group_communication_for", counted)
    return collected


def test_the_links_are_collected_once_per_change(
    packed: tuple[ProjectService, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    project, node = packed
    collected = _counted(project, monkeypatch)
    for _ in range(3):
        project.planned_memory(_device(project, node))
    assert collected == [node]
    link(project, node, 0, "5/0/1")
    for _ in range(3):
        project.planned_memory(_device(project, node))
    assert collected == [node, node]


@pytest.mark.parametrize("kind", ["coupler", "relative tables", "no tables"])
def test_the_links_are_not_collected_for_other_devices(
    kind: str,
    packed: tuple[ProjectService, int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project, node = packed
    collected = _counted(project, monkeypatch)
    device = _device(project, node)
    assert device.app is not None
    static = device.app.program.static
    if kind == "coupler":
        monkeypatch.setattr(project, "_coupler_device", lambda _program: object())
    elif kind == "relative tables":
        # System B: the tables lie in the memory of their objects.
        for table in (
            static.address_table,
            static.association_table,
            static.com_object_table,
        ):
            assert table is not None
            monkeypatch.setattr(table, "code_segment", None)
    else:
        for name in ("address_table", "association_table", "com_object_table"):
            monkeypatch.setattr(static, name, None)
    memory = project.planned_memory(device)
    assert memory.segments == preview_segments(device, None)
    assert memory.tables_error is None and collected == []


def test_tables_in_properties_are_not_shown(monkeypatch: pytest.MonkeyPatch) -> None:
    app = packed_application()
    assert shows_group_tables(app)
    monkeypatch.setattr(memory_read, "property_group_tables", lambda _mask: True)
    assert not shows_group_tables(app)


def test_the_undetermined_bytes_as_ranges() -> None:
    def ranges(undetermined: bytes) -> list[tuple[int, int]]:
        request = MemoryReadRequest("x", 0, 5)
        return PreviewSegment(request, bytes(5), undetermined).undetermined_ranges()

    assert ranges(b"") == ranges(bytes(5)) == []
    assert ranges(b"\1\0\1\1\0") == [(0, 1), (2, 2)]
    assert ranges(b"\0\0\0\1\1") == [(3, 2)]
