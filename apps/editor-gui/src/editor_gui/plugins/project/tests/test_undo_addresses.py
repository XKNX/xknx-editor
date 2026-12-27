"""Undo and redo of a step that changes the individual addresses of several devices: the device
list, the address a download goes to and the project file have the same address for each."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Callable, Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest

from editor_gui.plugins.project.tests.device_reuse_support import (
    _APP_ID,
    _fixture,
    _walk,
)
from editor_gui.widgets.toasts import log_toast
from xknxeditor.app.device import Device, device_label
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _project_with_device,
)
from xknxeditor.app.plugins.connection.messages import S as CONNECTION_S
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.program_queue import DownloadTarget
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.prod.parser_v2.ui import UiParameter

_BEFORE = ["1.1.1", "1.1.2", "1.1.3", "1.1.4"]


@pytest.fixture
def logs() -> LogService:
    return LogService()


@pytest.fixture
def proj(tmp_path: Path, logs: LogService) -> Iterator[ProjectService]:
    """Four devices on line 1.1."""
    catalog = CatalogService(tmp_path / "c.xknxcatalog")
    catalog.import_knxprod(_fixture())
    product = next(p for p in catalog.get_products() if p.application_id == _APP_ID)
    app = catalog.get_application(_APP_ID)
    assert app is not None
    service = ProjectService(catalog)
    service.set_logger(Logger(logs, "project"))
    service.new(tmp_path / "p.xknx")
    for name in "ABCD":
        service.add_device(
            product.product_ref_id, product.hardware2program_ref_id, name, app
        )
    assert _addresses(service) == _BEFORE
    yield service
    service.close()


def _ids(proj: ProjectService) -> list[int]:
    return sorted(d.node_id for d in proj.devices)


def _addresses(proj: ProjectService) -> list[str]:
    """The addresses of the devices, the same in the project file, in the device list and as
    the target of a download."""
    pid = proj._pid
    assert pid is not None
    stored = [proj._svc.individual_address(pid, i) or "" for i in _ids(proj)]
    listed = {d.node_id: d for d in proj.devices}
    assert [listed[i].individual_address for i in _ids(proj)] == stored
    targets = [DownloadTarget.capture(proj, listed[i]) for i in _ids(proj)]
    assert [t.address for t in targets] == stored
    assert all(t.matches(proj) for t in targets)
    return stored


def _loaded(proj: ProjectService) -> list[bool]:
    pid = proj._pid
    assert pid is not None
    return [proj._svc.device(pid, i).individual_address_loaded for i in _ids(proj)]


def _load(proj: ProjectService, positions: Sequence[int]) -> None:
    pid = proj._pid
    assert pid is not None
    for position in positions:
        proj._svc.set_device_commissioning(
            pid,
            _ids(proj)[position],
            individual_address_loaded=True,
            download=True,
        )
    proj._bump()


def _line(proj: ProjectService, area: int, line: int) -> int:
    pid = proj._pid
    assert pid is not None
    return next(
        ln.id
        for a in proj._svc.topology(pid, 0).areas
        for ln in a.lines
        if (a.address, ln.address) == (area, line)
    )


def _renumber_line(proj: ProjectService) -> None:
    assert proj.set_topology_address("line", _line(proj, 1, 1), "7") is None


def _renumber_area(proj: ProjectService) -> None:
    area = next(a.id for a in proj.get_areas() if a.area_number == 1)
    assert proj.set_topology_address("area", area, "9") is None


def _move_line(proj: ProjectService) -> None:
    area = proj.create_area(3, "Three")
    assert area is not None
    assert proj.move_line(_line(proj, 1, 1), area) is None


def _move_each_device(proj: ProjectService) -> None:
    with proj.one_undo_step("Moved"):
        for node_id, old in zip(_ids(proj), _BEFORE, strict=True):
            new = f"1.1.{100 + int(old.rsplit('.', 1)[1])}"
            assert proj.set_device_individual_address(node_id, old, new)


_STEPS: list[tuple[Callable[[ProjectService], None], list[str]]] = [
    (_renumber_line, ["1.7.1", "1.7.2", "1.7.3", "1.7.4"]),
    (_renumber_area, ["9.1.1", "9.1.2", "9.1.3", "9.1.4"]),
    (_move_line, ["3.1.1", "3.1.2", "3.1.3", "3.1.4"]),
    (_move_each_device, ["1.1.101", "1.1.102", "1.1.103", "1.1.104"]),
]


@pytest.mark.parametrize("loaded", [[], [1], [1, 3], [0, 1, 2, 3]])
@pytest.mark.parametrize(
    ("step", "after"), _STEPS, ids=["line", "area", "move_line", "each_device"]
)
def test_undo_and_redo_give_every_device_its_address(
    proj: ProjectService,
    step: Callable[[ProjectService], None],
    after: list[str],
    loaded: list[int],
) -> None:
    _load(proj, loaded)
    was_loaded = [i in loaded for i in range(4)]
    devices = {d.node_id: d for d in proj.devices}
    step(proj)
    assert _addresses(proj) == after
    assert not any(_loaded(proj))
    for _ in range(2):
        assert proj.undo()
        assert _addresses(proj) == _BEFORE
        assert _loaded(proj) == was_loaded
        assert proj.redo()
        assert _addresses(proj) == after
        assert not any(_loaded(proj))
    # Only their addresses changed: none was built again.
    assert all(d is devices[d.node_id] for d in proj.devices)


def test_undo_of_a_step_with_addresses_and_a_parameter(proj: ProjectService) -> None:
    _load(proj, [2])
    first = proj.devices[0]
    ref = next(
        node.ref_id for node in _walk(first.get_ui()) if isinstance(node, UiParameter)
    )
    pid = proj._pid
    assert pid is not None
    with proj.one_undo_step("Both"):
        proj._svc.set_parameter(pid, first.node_id, ref, "1")
        _renumber_line(proj)
    others = proj.devices[1:]
    assert proj.undo()
    assert _addresses(proj) == _BEFORE
    assert not proj.devices[0].edited_in_place
    assert all(a is b for a, b in zip(proj.devices[1:], others, strict=True))
    assert proj.redo()
    assert _addresses(proj) == ["1.7.1", "1.7.2", "1.7.3", "1.7.4"]


def test_undo_of_a_step_on_two_devices_refreshes_both(proj: ProjectService) -> None:
    a, b, *_ = proj.devices
    with proj.one_undo_step("Data"):
        for device in (a, b):
            proj.persist_device_blob(device, "test-config", b"configuration")
    assert [len(d.binary_data) for d in proj.devices] == [1, 1, 0, 0]
    assert proj.undo()
    assert [len(d.binary_data) for d in proj.devices] == [0, 0, 0, 0]
    assert proj.redo()
    assert [len(d.binary_data) for d in proj.devices] == [1, 1, 0, 0]


def test_undo_of_group_numbers_with_a_device_keeps_the_others(
    proj: ProjectService,
) -> None:
    """A renumbered group with the panel data that names its addresses, as one step: only that
    device is built again."""
    ga = proj.create_group_address("1/1/1", "Light")
    assert ga is not None
    group = next(r for r in proj.get_group_range_tree() if r.address == "1")
    pid = proj._pid
    assert pid is not None
    device, *others = proj.devices
    with proj.one_undo_step("Group", structural=False):
        proj._svc.set_group_range_number(pid, group.id, 5)
        proj.persist_device_blob(device, "test-config", b"5/1/1")
    structure = proj._structure
    assert proj.undo()
    assert proj._structure == structure
    assert proj.devices[0].binary_data == []
    assert all(a is b for a, b in zip(proj.devices[1:], others, strict=True))
    assert proj.redo()
    assert proj._structure == structure
    assert [r.data for r in proj.devices[0].binary_data] == [b"5/1/1"]


@pytest.mark.parametrize("count", [1, 2])
def test_undo_of_loaded_states_keeps_every_device(
    proj: ProjectService, count: int
) -> None:
    """The devices are not built from them, nor from the room they are in."""
    pid = proj._pid
    assert pid is not None
    building = proj.create_space(None, "Building", "House")
    room = proj.create_space(building, "Room", "Room")
    assert room is not None
    devices = proj.devices
    with proj.one_undo_step("Loaded", structural=False):
        for node_id in _ids(proj)[:count]:
            proj._svc.set_device_commissioning(
                pid, node_id, individual_address_loaded=True
            )
            if count > 1:
                assert proj.set_device_space(node_id, room) is None
    revision, structure = proj.revision, proj._structure
    assert proj.undo()
    assert _loaded(proj) == [False] * 4
    assert proj.redo()
    assert _loaded(proj) == [i < count for i in range(4)]
    assert proj.devices is devices
    assert proj._structure == structure
    assert proj.revision > revision


def test_undo_gives_devices_without_their_product_their_name_and_address(
    tmp_path: Path,
) -> None:
    """They are listed apart, and nothing builds them."""
    catalog, proj, product = _project_with_device(tmp_path)
    try:
        node_id = proj.devices[0].node_id
        deletion = catalog.delete_product(product)
        assert deletion is not None
        proj.forget_deleted_product(deletion, rebuild=True)

        def listed() -> list[tuple[str, str]]:
            return [(d.name, d.individual_address) for d in proj.unloaded_devices]

        assert (proj.devices, listed()) == ([], [("Button", "1.1.1")])
        pid = proj._pid
        assert pid is not None
        proj._svc.set_device_commissioning(
            pid, node_id, individual_address_loaded=True, download=True
        )
        with proj.one_undo_step("Renamed"):
            proj._svc.set_device_name(pid, node_id, "Switch")
            proj._svc.set_device_commissioning(pid, node_id, parameters_loaded=True)
        assert listed() == [("Switch", "1.1.1")]
        assert proj.undo()
        assert listed() == [("Button", "1.1.1")]
        _renumber_line(proj)
        assert listed() == [("Button", "1.7.1")]
        assert proj.undo()
        assert listed() == [("Button", "1.1.1")]
    finally:
        proj.close()


def test_undo_keeps_devices_whose_hardware_the_catalog_lacks(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Their application is found through its own id; they are not built again either."""
    pid = proj._pid
    assert pid is not None
    rows = [
        ["device", i, {"hardware2program_ref_id": "M-0008_H-1_HP-1"}]
        for i in _ids(proj)
    ]
    proj._svc.set_fields(pid, rows)
    proj._app_cache.clear()
    proj._bump()
    _load(proj, [1])
    assert all(d.app is not None for d in proj.devices)
    built: list[int] = []
    build = proj._build_device

    def counted(row: Any) -> Device | None:
        built.append(row.id)
        return build(row)

    monkeypatch.setattr(proj, "_build_device", counted)
    _renumber_line(proj)
    assert proj.undo()
    assert _addresses(proj) == _BEFORE
    assert proj.redo()
    assert _addresses(proj) == ["1.7.1", "1.7.2", "1.7.3", "1.7.4"]
    assert built == []


def _invalid(address: str) -> str:
    return CONNECTION_S.USB_ADDRESS_INVALID.format(address=f"'{address}'")


@pytest.mark.parametrize(
    ("address", "reason"),
    [
        (
            "1.1.2",
            lambda proj: S.TOPOLOGY_ADDRESS_IN_USE.format(
                address=device_label(proj.devices[1])
            ),
        ),
        ("1.1.300", lambda _proj: _invalid("1.1.300")),
        ("abc", lambda _proj: _invalid("abc")),
        ("", lambda _proj: _invalid("")),
        ("1.7.3", lambda _proj: S.ADDRESS_NO_LINE.format(line="1.7")),
    ],
)
def test_a_refused_address_is_told_once_with_its_reason(
    proj: ProjectService,
    logs: LogService,
    address: str,
    reason: Callable[[ProjectService], str],
) -> None:
    told: list[str] = []
    proj.set_programming_guard(lambda _node: None, told.append)
    first = proj.devices[0]
    assert not proj.set_device_individual_address(first.node_id, "1.1.1", address)
    # The record of the log makes no second toast.
    (record,) = (r for r in logs.get_records() if r.level == "warning")
    toast = log_toast(record.level, record.plugin, record.event, record.payload)
    assert (told, toast) == ([reason(proj)], None)
    assert record.payload["address"] == address
    assert _addresses(proj) == _BEFORE
