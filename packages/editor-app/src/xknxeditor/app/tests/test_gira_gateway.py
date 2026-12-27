"""Gira gateway operations against a project and an offline bus."""

from pathlib import Path

import pytest

from packages.dali.tests.gira_gateway_support import Programmer
from xknxeditor.app.device import Device
from xknxeditor.app.gira_gateway import (
    configuration,
    discovery_callback,
    discovery_counts,
    finish_commissioning,
    prepare_bus_operation,
    sync_inventory,
)
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.gira_gateway_support import (
    add_device,
    synthetic_application,
)
from xknxeditor.dali.connection import DaliCommissioningError
from xknxeditor.dali.gira_gateway import GiraGateway, GiraGatewayBusState
from xknxeditor.dali.gira_gateway_model import GiraGatewayEcg


@pytest.fixture
def project(tmp_path: Path) -> ProjectService:
    project = ProjectService(CatalogService(tmp_path / "catalog.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    project.new(tmp_path / "test.xknx")
    return project


def test_overlapping_searches_keep_progress_per_gateway(
    project: ProjectService,
) -> None:
    first, second = add_device(project), add_device(project)
    update_first = discovery_callback(project, first)
    update_first(1, 0)
    update_second = discovery_callback(project, second)
    update_second(5, 2)
    update_first(3, 1)
    assert discovery_counts(project, first) == (3, 1)
    assert discovery_counts(project, second) == (5, 2)

    restart = discovery_callback(project, first)
    assert discovery_counts(project, first) is None
    restart(2, 0)
    update_first(4, 2)
    assert discovery_counts(project, first) == (2, 0)


@pytest.fixture
def gateway_device() -> Device:
    # The programmer reports ABCDEF as the project identifier.
    values = {
        721: str(0x4142),
        722: str(0x4344),
        723: str(0x4546),
        747: "1",
        65224: "1",
        1602: "1",
        14702: "1",
        12702: "3",
    }
    values.update(GiraGatewayEcg(1, long_address=0x456789).parameters())
    values.update(
        GiraGatewayEcg(
            2, long_address=0x123456, found_type=8, assigned=True, groups=(1, 32)
        ).parameters()
    )
    return Device(
        node_id=1,
        name="TW",
        individual_address="1.1.1",
        app=synthetic_application(values),
    )


@pytest.mark.parametrize(
    "action, number, value, frame, session",
    [
        ("switch", 255, 1, "0a ff 01 00 00", False),
        ("brightness", 64, 254, "0c 40 fe 00 00", False),
        ("colour", 12, 0, "65 0c 19 64 ff", False),
        ("group_switch", 32, 0, "14 20 00 00 00", False),
        ("group_brightness", 17, 42, "16 11 2a 00 00", False),
        ("group_colour", 32, 0, "67 20 19 64 00", False),
        ("group_dim", 7, 1, "18 07 01 00 00", True),
        ("group_dim", 7, 8, "18 07 08 00 00", False),
        ("effect_start", 2, 0, "28 02 01 00 00", True),
        ("effect_stop", 2, 0, "28 02 00 00 00", False),
        ("effect_step", 2, 2, "29 02 02 00 00", False),
        ("effect_step", 2, 3, "29 02 10 00 00", False),
    ],
)
async def test_control_target_and_session(
    gateway_device: Device,
    action: str,
    number: int,
    value: int,
    frame: str,
    session: bool,
) -> None:
    programmer = Programmer()
    operation = prepare_bus_operation(
        gateway_device, action=action, number=number, value=value, kelvin=6500
    )
    assert operation.requires_session is session
    await operation.execute(GiraGateway(programmer))
    assert programmer.writes == [(7, 209, bytes.fromhex(frame), 1, 1, False)]


@pytest.mark.parametrize("action", ["group_switch", "effect_start", "scene"])
async def test_project_mismatch_prevents_writes(
    gateway_device: Device, action: str
) -> None:
    programmer = Programmer()
    programmer.tables[212] = b"ABCDEG"
    operation = prepare_bus_operation(
        gateway_device, action=action, number=2 if action == "effect_start" else 1
    )
    with pytest.raises(DaliCommissioningError, match="project configuration differs"):
        await operation.execute(GiraGateway(programmer))
    assert not programmer.writes


@pytest.mark.parametrize(
    "action, response, expected",
    [
        ("read_colour", "66 04 0a 8c 00", 2700),
        ("group_read_colour", "68 04 19 64 00", 6500),
        ("group_read_brightness", "17 04 ad 00 00", 173),
    ],
)
async def test_readback(
    gateway_device: Device, action: str, response: str, expected: int
) -> None:
    programmer = Programmer([bytes(5), bytes.fromhex(response), bytes(5)])
    operation = prepare_bus_operation(gateway_device, action=action, number=4)
    assert await operation.execute(GiraGateway(programmer, poll_interval=0)) == expected
    assert programmer.writes[0][2] == bytes.fromhex(response)[:2] + bytes(3)


@pytest.mark.parametrize("addresses", [True, False])
async def test_program_only_assigned_gear(
    gateway_device: Device, addresses: bool
) -> None:
    command = 4 if addresses else 3
    programmer = Programmer([bytes(5), bytes(5), bytes([command, 2, 1, 0, 0])])
    operation = prepare_bus_operation(
        gateway_device,
        action="program_addresses" if addresses else "program_groups",
        partial=False,
    )
    await operation.execute(GiraGateway(programmer))
    tables = (
        [(210, b"\x12\x34\x56", 2), (214, b"\x08", 2)]
        if addresses
        else [(211, b"\x01\x00\x00\x80", 2)]
    )
    assert [(pid, data, index) for _, pid, data, _, index, _ in programmer.writes] == [
        *tables,
        (209, bytes([command, 2, 1, 0, 0]), 1),
        (209, b"\xff\x00\x00\x00\x00", 1),
    ]


@pytest.mark.parametrize(
    "action, number, value, error",
    [
        ("brightness", 255, 20, "ECG"),
        ("brightness", 1, 255, "Brightness"),
        ("switch", 1, 2, "Switch value"),
        ("group_dim", 32, 2, "Dimming value"),
        ("group_switch", 33, 1, "Group"),
        ("effect_start", 1, 0, "Create the effect"),
        ("effect_step", 2, 4, "Step"),
        ("scene_read", 2, 0, "Create the scene"),
        ("identify", 64, 0, "Identification duration"),
        ("program_all", 1, 0, "Unknown Gira bus action"),
    ],
)
def test_invalid_control_rejected_before_connection(
    gateway_device: Device, action: str, number: int, value: int, error: str
) -> None:
    with pytest.raises(ValueError, match=error):
        prepare_bus_operation(gateway_device, action=action, number=number, value=value)


def test_address_assignment_needs_distinct_discovered_addresses(
    gateway_device: Device,
) -> None:
    for numbers in ([], [2, 2]):
        with pytest.raises(ValueError, match="distinct configured ECGs"):
            prepare_bus_operation(
                gateway_device, action="program_addresses", numbers=numbers
            )
    with pytest.raises(ValueError, match="distinct discovered long addresses"):
        prepare_bus_operation(
            gateway_device, action="program_addresses", numbers=[2, 3]
        )


@pytest.mark.parametrize("action", ["clear_groups", "reset"])
def test_clear_assignments_preserves_names_and_undo_restores_inventory(
    project: ProjectService, action: str
) -> None:
    gear = GiraGatewayEcg(1, name="Desk", groups=(3,), assigned=True)
    app = synthetic_application({742: "0", **gear.parameters()})
    node = project.add_device("P-1", "HP-1", "TW", app)
    device = project.find_device_by_node_id(node)
    assert device is not None
    discovered = GiraGatewayEcg(1, long_address=123456, found_type=8)
    scan = GiraGatewayBusState(7, b"ABCDEF", (discovered,))
    before = configuration(device)
    sync_inventory(project, device, scan, expected=before)
    current = configuration(device)
    assert current == before | {65015: "0", 501: "123456", 26701: "8", 28701: "8"}
    with pytest.raises(ValueError, match="changed during commissioning"):
        finish_commissioning(project, device, expected=before, action=action)
    finish_commissioning(project, device, expected=current, action=action)
    expected = current | {65015: "1", 742: "1", 27701: "0"}
    if action == "reset":
        expected.update({501: "0", 26701: "0", 28701: "0"})
    live = project.find_device_by_node_id(node)
    assert live is not None and configuration(live) == expected
    assert project.undo()
    restored = project.find_device_by_node_id(node)
    assert restored is not None and configuration(restored) == current
