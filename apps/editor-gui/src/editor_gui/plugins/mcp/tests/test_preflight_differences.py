"""An MCP client reads which settings, links and group objects a test of the programming found
different, with both values, as the user sees them in the window."""

from __future__ import annotations

from typing import Any

from editor_gui.plugins.mcp.tests.test_evaluate_result import (
    evaluate as evaluate,
)
from editor_gui.plugins.mcp.tools.connection import preflight_differences
from editor_gui.plugins.project.preflight_names import (
    Differences,
    TestedProject,
    UnassignedBytes,
    explain,
    project_under_test,
)
from editor_gui.plugins.project.program_queue import TestView
from editor_gui.plugins.project.tests import _tested_device as t
from editor_gui.programming import parameter_driven_bits, runtime_managed_addresses
from xknxeditor.download.preflight import PreflightReport, PropertyDiff, SegmentDiff
from xknxeditor.proj.core.addressing import GroupAddressStyle

_MASK = "MV-07B0"


async def _tested_device() -> tuple[Any, PreflightReport]:
    app = t.application(_MASK)
    values = {t.TIME: "60", t.channel_parameter(2): "33"}
    links = [(1, 0x801, True), (1, 0x803, False), (2, 0x802, True)]
    bus = t.loaded(_MASK, t.image_of(t.device_with(_MASK, values, app), links))
    # The hidden setting and a value the channel's parameter cannot have.
    bus.memory.update({0x4404: 77, 0x4410: 200})
    device = t.device_with(_MASK, app=app)
    planned = [(1, 0x801, False), (1, 0x803, True), (3, 0x802, True)]
    return device, await t.tested(device, bus, _MASK, planned)


async def test_the_differences_with_both_values() -> None:
    device, report = await _tested_device()
    project = project_under_test(device, GroupAddressStyle.FREE, {0x802: "Hall"})
    found = preflight_differences(
        explain(
            report,
            runtime_managed_addresses(device),
            parameter_driven_bits(device),
            project,
        ),
        project,
    )
    channel = {"label": "Delay", "project_value": "10", "project_text": "10 ms"}
    assert found["settings"] == [
        {
            "ref_id": t.TIME,
            "label": "Run Time",
            "path": ["General"],
            "device_value": "60",
            "project_value": "5",
            "device_text": "60 Seconds",
            "project_text": "5 Seconds",
            "shared_memory": True,
        },
        {
            **channel,
            "ref_id": t.channel_parameter(1),
            "path": ["Channel A", "Switching"],
            "device_value": None,
            "device_text": "0xc8 (not a valid value)",
            "reason": "invalid",
        },
        {
            **channel,
            "ref_id": t.channel_parameter(2),
            "path": ["Channel B", "Switching"],
            "device_value": "33",
            "device_text": "33 ms",
        },
        {
            "ref_id": t.HIDDEN,
            "label": "Detection",
            "path": [],
            "device_value": "77",
            "project_value": "9",
            "device_text": "77",
            "project_text": "9",
            "hidden": True,
        },
    ]
    central = {"object_number": 1, "object_name": "Central  ·  Switch"}
    assert found["links"] == [
        {
            **central,
            "group_address": "2049",
            "group_address_name": "",
            "device": "sending",
            "project": "receiving",
        },
        {
            **central,
            "group_address": "2051",
            "group_address_name": "",
            "device": "receiving",
            "project": "sending",
        },
        {
            "object_number": 2,
            "object_name": "Output  ·  Switch",
            "group_address": "2050",
            "group_address_name": "Hall",
            "device": "sending",
            "project": "not_linked",
            "only_in": "device",
        },
        {
            "object_number": 3,
            "object_name": "Status  ·  Switch",
            "group_address": "2050",
            "group_address_name": "Hall",
            "device": "not_linked",
            "project": "sending",
            "only_in": "project",
        },
    ]
    assert found["group_objects"] == found["unassigned"] == []


def test_bytes_nothing_is_known_of_are_listed_with_their_place() -> None:
    table = SegmentDiff(0x200, b"\x00\x01", b"\x01\x02", filter_table=True)
    prop = PropertyDiff(4, 77, current=b"\x01", planned=b"\x05")
    found = preflight_differences(
        Differences(
            unassigned=(
                UnassignedBytes(table, 1, b"\x01", b"\x02"),
                UnassignedBytes(prop, 0, b"", b"\x05"),
            )
        ),
        TestedProject(),
    )
    assert found["unassigned"] == [
        {
            "memory": "0x0200",
            "filter_table": True,
            "offset": 1,
            "current": "01",
            "planned": "02",
        },
        {"object": "4", "property": 77, "offset": 0, "current": "", "planned": "05"},
    ]


async def test_the_tool_names_them_as_the_project_was_at_the_start(
    evaluate: Any,
) -> None:
    queue, _project, run = evaluate
    device, queue.report = await _tested_device()
    items: list[Any] = []
    program = queue.program

    def started(node_id: int, scope: Any, **options: Any) -> Any:
        item = program(node_id, scope, **options)
        item.test_view = TestView(
            runtime_managed_addresses(device),
            parameter_driven_bits(device),
            "",
            project_under_test(device),
        )
        items.append(item)
        return item

    queue.on_program = started
    evaluated = await run()
    differences = evaluated["differences"]
    assert [s["label"] for s in differences["settings"]] == [
        "Run Time",
        "Delay",
        "Delay",
        "Detection",
    ]
    assert len(differences["links"]) == 4
    # The bytes stay listed as before.
    assert evaluated["locations"] and evaluated["result"] == "different"
    # The finished operation, kept in the list, holds the application no longer.
    [item] = items
    assert item.test_view.project == TestedProject()
