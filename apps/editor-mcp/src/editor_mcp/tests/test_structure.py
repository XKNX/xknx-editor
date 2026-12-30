"""MCP tools for removing and copying devices, building functions, group ranges, restarting and
resetting a device and commissioning a DALI gateway."""

from __future__ import annotations

from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastmcp import Client
from xknx.telegram import IndividualAddress

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build, _build_ctx, _data
from editor_mcp.tests.structure_support import _device, _error, _needs_fixture
from xknxeditor.app.plugins.project.messages import S as PROJECT_S
from xknxeditor.app.plugins.project.tests.extended_copy_preview_support import (
    add_supply,
)
from xknxeditor.app.plugins.project.tests.several_devices_support import (
    count_full_reads,
)
from xknxeditor.dali import DaliBusState
from xknxeditor.dali.model import (
    GROUP_SINGLE,
    EcgState,
    GroupState,
    Scene,
    SceneValue,
    Template,
    TemplateCommand,
)
from xknxeditor.download.errors import MasterResetRefused, RestartUnconfirmed
from xknxeditor.download.master_reset import MasterResetResult
from xknxeditor.proj.core.medium import MEDIUM_RF, MEDIUM_TP


def _done(result: Any = None) -> Future[Any]:
    future: Future[Any] = Future()
    future.set_result(result)
    return future


@_needs_fixture
async def test_a_copy_of_an_rf_device(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client)
        monkeypatch.setattr(
            project._catalog, "program_media", lambda _program: ({MEDIUM_RF}, False)
        )
        # On the TP line its hardware does not suit, a copy may go nowhere.
        await _error(client, "project_copy_device", "incompatible", node_id=node_id)
        assert len(project.devices) == 1

        area = next(a.id for a in project.get_areas() if a.area_number == 1)
        line = project.find_line(project.create_line(area, 2, medium_type=MEDIUM_RF))
        project.move_device_to_segment(node_id, line.main_segment_id)
        copies = await _data(client, "project_copy_device", node_id=node_id, count=2)
        addresses = [
            project.find_device_by_node_id(n).individual_address
            for n in copies["node_ids"]
        ]
        assert addresses == ["1.2.2", "1.2.3"]


@_needs_fixture
async def test_new_devices_and_copies_go_below_a_tp_main_line(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        for area in reversed(project.get_areas()):
            for line in project.get_lines(area.id):
                project.set_line_medium(line.id, MEDIUM_TP)
        node_id = await _device(client)
        (product,) = (await _data(client, "catalog_list_products"))["items"]
        ref = product["product_ref_id"]
        batch = await _data(
            client,
            "project_batch",
            operations=[{"op": "add_device", "params": {"product_ref_id": ref}}],
            dry_run=False,
        )
        copies = await _data(client, "project_copy_device", node_id=node_id)
        assert batch["results"][0]["status"] == "ok"
        assert len(copies["node_ids"]) == 1
        assert sorted(d.individual_address for d in project.devices) == [
            "1.1.1",
            "1.1.2",
            "1.1.3",
        ]


@_needs_fixture
async def test_copy_and_remove_devices(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client)

        copies = (await _data(client, "project_copy_device", node_id=node_id, count=2))[
            "node_ids"
        ]
        assert len(copies) == 2
        assert len(project.devices) == 3
        await _error(
            client, "project_copy_device", "count must be", node_id=node_id, count=0
        )

        pasted = await _data(
            client,
            "project_copy_device_configuration",
            source_node_id=node_id,
            target_node_ids=copies,
        )
        assert pasted["count"] == 2
        assert all(item["ok"] for item in pasted["items"])

        # Pasted to both devices, one undo takes it back from both.
        source = project.find_device_by_node_id(node_id)
        assert source is not None
        combine = "M-0008_A-7072-21-5CC3-O000A_P-106_R-153"
        old = source.get_param_value(combine)
        project.edit_params(source, [(combine, "1")])

        def values() -> list[str | None]:
            devices = [project.find_device_by_node_id(n) for n in copies]
            return [d and d.get_param_value(combine) for d in devices]

        arguments = {"source_node_id": node_id, "target_node_ids": copies}
        steps = len(project.history())
        assert len(project.devices) == 3
        with pytest.MonkeyPatch.context() as patched:
            reads = count_full_reads(project, patched)
            await _data(client, "project_copy_device_configuration", **arguments)
            assert values() == ["1", "1"]
            assert reads == []
        assert len(project.history()) == steps + 1
        await _data(client, "project_undo")
        assert values() == [old, old]

        # A target that is refused leaves the others as they were, too.
        project.set_programming_guard(
            lambda node: "busy" if node in (None, copies[1]) else None
        )
        await _error(client, "project_copy_device_configuration", "busy", **arguments)
        project.set_programming_guard(lambda _node: None)
        assert values() == [old, old]
        assert project.redo()
        assert values() == ["1", "1"]

        removed = await _data(client, "project_remove_device", node_id=copies[0])
        assert removed == {
            "status": "removed",
            "node_id": copies[0],
            "devices_with_loaded_key": [],
        }
        assert len(project.devices) == 2
        await _data(client, "project_undo")
        assert len(project.devices) == 3
        await _error(client, "project_remove_device", "no device", node_id=999999)


async def test_building_functions_and_their_group_addresses(tmp_path: Path) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        building = (await _data(client, "project_spaces"))["items"][0]["id"]
        space_id = (
            await _data(
                client,
                "project_create_space",
                space_type="Room",
                name="Hall",
                parent_id=building,
            )
        )["space_id"]
        created = await _data(
            client, "project_create_function", space_id=space_id, name="Ceiling light"
        )
        function_id = created["function_id"]
        assert created["function_type"] == "FT-1"

        await _data(
            client,
            "project_set_function_type",
            function_id=function_id,
            function_type="FT-6",
        )
        ga_id = (await _data(client, "project_create_group_address", address="1/1/1"))[
            "group_address_id"
        ]
        link = await _data(
            client,
            "project_add_function_group_address",
            function_id=function_id,
            group_address_id=ga_id,
            role="SwitchOnOff",
        )

        def _function(spaces: list[dict[str, Any]]) -> dict[str, Any] | None:
            for space in spaces:
                for function in space.get("functions", []):
                    if function["id"] == function_id:
                        return function
                found = _function(space.get("children", []))
                if found is not None:
                    return found
            return None

        function = _function((await _data(client, "project_spaces"))["items"])
        assert function is not None
        assert function["function_type"] == "FT-6"
        assert [g["group_address_id"] for g in function["group_addresses"]] == [ga_id]

        await _data(
            client, "project_remove_function_group_address", link_id=link["link_id"]
        )
        await _error(
            client,
            "project_remove_function_group_address",
            "no function group address",
            link_id=link["link_id"],
        )
        await _data(client, "project_remove_function", function_id=function_id)
        assert _function((await _data(client, "project_spaces"))["items"]) is None
        await _error(
            client, "project_remove_function", "no function", function_id=function_id
        )
        await _error(
            client,
            "project_create_function",
            "no space",
            space_id=999999,
            name="x",
        )


async def test_group_ranges_are_created_and_removed(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        main = await _data(client, "project_create_group_range", name="Lights")
        assert main["type"] == "main_group"
        middle = await _data(
            client,
            "project_create_group_range",
            name="Switching",
            parent_id=main["group_range_id"],
        )
        assert middle["type"] == "middle_group"
        assert middle["address"].startswith(f"{main['address']}/")

        await _data(
            client,
            "project_remove_group_range",
            group_range_id=main["group_range_id"],
        )
        assert project.element_details("group_range", middle["group_range_id"]) is None
        await _error(
            client,
            "project_remove_group_range",
            "no group range",
            group_range_id=main["group_range_id"],
        )
        await _error(
            client,
            "project_create_group_range",
            "no group range",
            name="x",
            parent_id=999999,
        )


@_needs_fixture
async def test_restart_and_master_reset_go_to_the_connection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = _build_ctx(tmp_path)
    mcp = build_server(ctx)
    service = ctx.api.connection
    calls: list[tuple[str, Any]] = []
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client)
        await _error(
            client, "connection_restart_device", "no KNX connection", node_id=node_id
        )

        monkeypatch.setattr(service, "_xknx", object())
        await _data(
            client, "project_set_individual_address", node_id=node_id, address="1.1.9"
        )
        monkeypatch.setattr(
            service,
            "restart_device",
            lambda device: calls.append(("restart", device.node_id)) or _done(),
        )
        monkeypatch.setattr(
            service,
            "master_reset_device",
            lambda device, code, **_: calls.append(("reset", code)) or outcome[0],
        )
        outcome = [_done(MasterResetResult(confirmed=True, process_time=3))]
        recorded: list[int] = []
        monkeypatch.setattr(
            ctx.api.project,
            "record_factory_reset",
            lambda device: recorded.append(device.node_id),
        )
        assert (await _data(client, "connection_restart_device", node_id=node_id))[
            "status"
        ] == "restarted"
        unknown = RestartUnconfirmed(IndividualAddress("1.1.7"))
        with monkeypatch.context() as patch:
            patch.setattr(service, "restart_device", lambda device: _done(unknown))
            restarted = await _data(
                client, "connection_restart_device", node_id=node_id
            )
        assert restarted["status"] == "restart_not_confirmed"
        await _data(
            client,
            "connection_master_reset_device",
            node_id=node_id,
            reset="RESET_PARAMETERS",
        )
        await _data(
            client,
            "connection_master_reset_device",
            node_id=node_id,
            reset="FACTORY_RESET",
        )
        assert calls == [("restart", node_id), ("reset", 5), ("reset", 2)]
        # Only a factory reset gives a secure device its certificate key back.
        assert recorded == [node_id]

        # Not one the device did not confirm, or refused.
        async def factory_reset() -> Any:
            return await _data(
                client,
                "connection_master_reset_device",
                node_id=node_id,
                reset="FACTORY_RESET",
            )

        assert await factory_reset() == {
            "status": "reset",
            "node_id": node_id,
            "reset": "FACTORY_RESET",
            "process_time": 3,
        }
        assert recorded == [node_id, node_id]
        outcome[0] = _done(MasterResetResult(confirmed=False))
        assert await factory_reset() == {
            "status": "not_confirmed",
            "node_id": node_id,
            "reset": "FACTORY_RESET",
            "process_time": None,
        }
        refused: Future[Any] = Future()
        refused.set_exception(MasterResetRefused(2, 0, 2))
        outcome[0] = refused
        await _error(
            client,
            "connection_master_reset_device",
            "refused master reset .*unsupported erase code",
            node_id=node_id,
            reset="FACTORY_RESET",
        )
        assert recorded == [node_id, node_id]


class _Commissioner:
    """A stand-in for the DALI commissioner that records what the tools ask of it."""

    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []

    def _scan(self) -> DaliBusState:
        return DaliBusState(
            channel=0,
            firmware=(1, 2, 3),
            ecgs=[
                EcgState(slot=0, present=True, group_index=1, ets_ecg_index=0),
                EcgState(
                    slot=1, present=True, group_index=GROUP_SINGLE, ets_ecg_index=1
                ),
                EcgState(slot=2, present=False),
            ],
            groups=[GroupState(index=1, ecg_count=1)],
        )

    async def scan(self) -> DaliBusState:
        self.calls.append(("scan",))
        return self._scan()

    async def new_installation(self, *, on_progress: Any = None) -> DaliBusState:
        self.calls.append(("new",))
        return self._scan()

    async def blink_ecg(self, slot: int, start: bool) -> None:
        self.calls.append(("blink_ecg", slot, start))

    async def switch_group(self, group: int, on: bool) -> None:
        self.calls.append(("switch_group", group, on))

    async def broadcast(self, on: bool) -> None:
        self.calls.append(("broadcast", on))

    async def commission(self, assignments: list[Any]) -> bool:
        self.calls.append(
            ("commission", [(a.slot, a.ets_index, a.group_index) for a in assignments])
        )
        return True

    async def read_scenes(self) -> list[Scene]:
        self.calls.append(("read_scenes",))
        scenes = [Scene(index=i, knx_scene=i + 1) for i in range(16)]
        scenes[0] = Scene(
            index=0,
            fade_time=3,
            knx_scene=50,
            values=[
                SceneValue(0, 0, 153, bytes.fromhex("64190000")),
                SceneValue(0, 16 + 5, 254, flags=2),
            ],
        )
        return scenes

    async def read_templates(self) -> list[Template]:
        self.calls.append(("read_templates",))
        templates = [Template(index, mode=1) for index in range(16)]
        templates[0].groups = (2,)
        templates[0].commands = [
            TemplateCommand(16, 6, 0, bytes((76, 0, 0, 0)), 200, 31),
            TemplateCommand(4, 7, 0, (3000).to_bytes(2, "little") + bytes(2), 15, 127),
        ]
        return templates

    async def write_scenes(
        self, scenes: list[Any], *, levels_only: bool = False
    ) -> None:
        assert levels_only
        self.calls.append(
            (
                "scenes",
                [
                    (
                        s.index,
                        s.knx_scene,
                        [(v.target_index, v.level) for v in s.values],
                    )
                    for s in scenes
                ],
            )
        )


def _saved_templates() -> bytes:
    """A gc16 backup whose first template has one command."""
    from xml.etree import ElementTree as ET

    from xknxeditor.dali.backup_store import BackupStore, backup_store_element

    root = backup_store_element(BackupStore.defaults(individual_address="1.1.20"))
    slot = root.find("templates/Tpl[@index='0']")
    assert slot is not None
    for child in list(slot):
        slot.remove(child)
    slot.set("mode", "Enabled")
    slot.set("description", "Hall")
    slot.append(
        ET.fromstring(
            '<Members><TplItem itemtype="Dali.DcaApp.Group" itemindex="2"/></Members>'
        )
    )
    slot.append(
        ET.fromstring(
            '<Commands><TplCmd func="SetMaxOnValue" value="30" fadeIn="VFadeIn200" '
            'time="06:00" weekdays="0011111"/></Commands>'
        )
    )
    return ET.tostring(root, encoding="unicode").encode("utf-16-le")


async def test_a_read_only_dali_gateway_is_scanned_but_not_changed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    ctx = _build_ctx(tmp_path)
    mcp = build_server(ctx)
    service = ctx.api.connection
    commissioner = _Commissioner()
    gateway = SimpleNamespace(
        node_id=7,
        name="Gateway",
        individual_address="1.1.20",
        app=SimpleNamespace(id="M-0064_A-7313-11-A4B6-O00EF"),
        dynamic_ui=None,
        binary_data=[],
    )
    monkeypatch.setattr(service, "_xknx", object())
    monkeypatch.setattr(
        ctx.api.project, "find_device_by_node_id", lambda node_id: gateway
    )
    monkeypatch.setattr(
        ctx.api.project,
        "get_device_info",
        lambda node_id: SimpleNamespace(order_number="MTN6725-0004"),
    )
    run_dali = service.run_dali

    def run(device: Any, op: Any, *, channel: int = 0, writes: bool = True) -> Any:
        if writes:  # the real service, which has to refuse it
            return run_dali(device, op, channel=channel, writes=writes)
        return _done(asyncio.run(op(commissioner)))

    monkeypatch.setattr(service, "run_dali", run)

    async with Client(mcp) as client:
        scan = await _data(client, "connection_dali_scan", node_id=7, channel=1)
        assert len(scan["ecgs"]) == 2
        await _data(client, "connection_dali_read_scenes", node_id=7, channel=1)
        alone = await _data(
            client, "connection_dali_read_templates", node_id=7, channel=1
        )
        assert not alone["compared"] and "same" not in alone["templates"][0]
        gateway.binary_data = [
            SimpleNamespace(name="DaliGC16-Backup-Store.1", data=_saved_templates())
        ]
        result = await _data(
            client, "connection_dali_read_templates", node_id=7, channel=1
        )
        assert result["compared"] and result["comparison_error"] is None
        (template,) = result["templates"]
        assert (template["name"], template["mode"]) == ("Hall", "Enabled")
        assert template["groups"] == [2] and template["project"]["groups"] == [2]
        assert template["same"] is False
        assert [(c["time"], c["value"], c["in"]) for c in template["commands"]] == [
            ("06:00", "30", "both"),
            ("07:00", "3000", "gateway"),
        ]
        assert template["commands"][0]["weekdays"] == "0011111"
        read = list(commissioner.calls)
        for tool, options in (
            ("connection_dali_identify", {"action": "blink", "slot": 0}),
            ("connection_dali_identify", {"action": "off"}),
            ("connection_dali_installation", {"installation": "new"}),
            (
                "connection_dali_program_groups",
                {"channel": 1, "groups": [{"slot": 0, "group": 2}]},
            ),
            (
                "connection_dali_program_scenes",
                {
                    "channel": 1,
                    "scenes": [{"scene": 0, "levels": [{"group": 1, "level": 128}]}],
                },
            ),
            ("connection_dali_replace", {"revision": ""}),
        ):
            await _error(client, tool, "only read this DALI", node_id=7, **options)
        assert commissioner.calls == read

        # Application version 4.0 of the same gateway is written.
        gateway.app = SimpleNamespace(id="M-0064_A-7313-40-94C6-O00EF")

        def write(
            device: Any, op: Any, *, channel: int = 0, writes: bool = True
        ) -> Any:
            assert writes and not service.read_only_refused(device)
            return _done(asyncio.run(op(commissioner)))

        monkeypatch.setattr(service, "run_dali", write)
        await _data(
            client,
            "connection_dali_identify",
            node_id=7,
            channel=1,
            action="blink",
            slot=1,
        )
        assert len(commissioner.calls) == len(read) + 1


# Their saved data is tested in test_e64pro.py.
_P64_SIBLINGS = (
    "M-0064_A-7311-21-35AD-O00EF",
    "M-006C_A-C031-21-DA28-O00EF",
    "M-019C_A-C031-21-9348-O00EF",
    "M-0077_A-DA11-21-A287-O00EF",
)


@pytest.mark.parametrize(
    ("app_id", "order_number", "channels"),
    [
        ("M-0048_A-DA22-21-9D41-O00EF", "4940301", 1),
        ("M-0048_A-DA23-21-174E-O00EF", "4940302", 2),
        ("M-0064_A-7312-40-C823-O00EF", "MTN6725-0003", 1),
        ("M-0064_A-7312-11-E511-O00EF", "MTN6725-0003", 1),
        ("M-00EF_A-DA22-11-9CCD", "4101-145-11", 1),
        ("M-00EF_A-DA23-11-6593", "4101-145-21", 2),
        ("M-00B6_A-DA22-11-489B-O00EF", "EK-BF1-TP-D1", 1),
        ("M-00B6_A-DA23-11-18C6-O00EF", "EK-BF1-TP-D2", 2),
        ("M-019C_A-C030-11-DF04-O00EF", "GRDALI-TW02-KNX", 2),
        ("M-019C_A-C02F-40-462D-O00EF", "GRDALI-TW01-KNX", 1),
        ("M-019C_A-C030-40-B402-O00EF", "GRDALI-TW02-KNX", 2),
        ("M-006C_A-C02F-40-06FB-O00EF", "IC01D01DAL", 1),
        ("M-0064_A-7311-21-35AD-O00EF", "MTN6725-0101", 1),
        ("M-006C_A-C031-21-DA28-O00EF", "IC01D03DAL", 1),
        ("M-019C_A-C031-21-9348-O00EF", "GRDALI-TW13-KNX", 1),
        ("M-0077_A-DA11-21-A287-O00EF", "INKNXDAL0640300", 1),
        # Without an order number, by the application.
        ("M-00B6_A-DA23-11-18C6-O00EF", "", 2),
        ("M-019C_A-C02F-40-462D-O00EF", "", 1),
    ],
)
async def test_gateways_only_read_so_far_are_read_only_over_mcp(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    app_id: str,
    order_number: str,
    channels: int,
) -> None:
    import asyncio

    ctx = _build_ctx(tmp_path)
    mcp = build_server(ctx)
    service = ctx.api.connection
    commissioner = _Commissioner()
    gateway = SimpleNamespace(
        node_id=7,
        name="Gateway",
        individual_address="1.1.20",
        app=SimpleNamespace(id=app_id),
        dynamic_ui=None,
        binary_data=[],
    )
    monkeypatch.setattr(service, "_xknx", object())
    monkeypatch.setattr(
        ctx.api.project, "find_device_by_node_id", lambda node_id: gateway
    )
    monkeypatch.setattr(
        ctx.api.project,
        "get_device_info",
        lambda node_id: SimpleNamespace(order_number=order_number),
    )
    run_dali = service.run_dali

    def run(device: Any, op: Any, *, channel: int = 0, writes: bool = True) -> Any:
        if writes:
            return run_dali(device, op, channel=channel, writes=writes)
        return _done(asyncio.run(op(commissioner)))

    monkeypatch.setattr(service, "run_dali", run)

    async with Client(mcp) as client:
        last_channel = channels - 1
        scan = await _data(
            client, "connection_dali_scan", node_id=7, channel=last_channel
        )
        assert len(scan["ecgs"]) == 2
        await _data(
            client, "connection_dali_read_scenes", node_id=7, channel=last_channel
        )
        await _data(
            client, "connection_dali_read_templates", node_id=7, channel=last_channel
        )
        await _error(
            client,
            "connection_dali_scan",
            f"DALI channel 0 to {last_channel}",
            node_id=7,
            channel=channels,
        )
        read = list(commissioner.calls)
        levels = [{"group": 1, "level": 128}]
        # One that keeps its data like the Theben P64 V2 needs saved data to plan a replacement.
        replacement = (
            []
            if app_id in _P64_SIBLINGS
            else [("connection_dali_replace", {"revision": ""})]
        )
        for tool, options in (
            ("connection_dali_identify", {"action": "blink", "slot": 0}),
            ("connection_dali_installation", {"installation": "new"}),
            (
                "connection_dali_program_groups",
                {"groups": [{"slot": 0, "group": 2}]},
            ),
            (
                "connection_dali_program_scenes",
                {"scenes": [{"scene": 0, "levels": levels}]},
            ),
            *replacement,
        ):
            await _error(
                client,
                tool,
                "only read this DALI",
                node_id=7,
                channel=last_channel,
                **options,
            )
        assert commissioner.calls == read


async def test_dali_commissioning_of_a_gateway(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    ctx = _build_ctx(tmp_path)
    mcp = build_server(ctx)
    service = ctx.api.connection
    project = ctx.api.project
    commissioner = _Commissioner()
    gateway = SimpleNamespace(
        node_id=7,
        individual_address="1.1.20",
        app=SimpleNamespace(id="M-0083_A-0154-40-0F69"),
        binary_data=[],  # no backup data yet: a write also reads the gateway's scenes
    )
    other = SimpleNamespace(
        node_id=8, individual_address="1.1.21", app=SimpleNamespace(id="M-0083_A-0001")
    )
    monkeypatch.setattr(service, "_xknx", object())
    monkeypatch.setattr(
        project,
        "find_device_by_node_id",
        lambda node_id: {7: gateway, 8: other}.get(node_id),
    )
    monkeypatch.setattr(
        project,
        "get_device_info",
        lambda node_id: SimpleNamespace(order_number="SCN-DA641.03"),
    )

    def run_dali(
        device: Any, op: Any, *, channel: int = 0, writes: bool = True
    ) -> Future[Any]:
        return _done(asyncio.run(op(commissioner)))

    monkeypatch.setattr(service, "run_dali", run_dali)
    saved: list[tuple[Any, ...]] = []

    def persist(
        project: Any,
        device: Any,
        scan: DaliBusState,
        assignments: list[Any],
        scenes: list[Any],
        channel: int,
        *,
        label: str,
        gateway: Any = None,
    ) -> bool:
        saved.append(
            (
                device.node_id,
                [(a.slot, a.group_index) for a in assignments],
                len(scenes),
                channel,
                len(gateway.scenes),
                len(gateway.templates),
            )
        )

        return True

    monkeypatch.setattr("xknxeditor.app.programming_dali.persist_dali_backup", persist)

    async with Client(mcp) as client:
        await _error(
            client,
            "connection_dali_program_groups",
            "scan the channel first",
            node_id=7,
            groups=[],
        )
        scan = await _data(client, "connection_dali_scan", node_id=7)
        assert scan["firmware"] == "1.2.3"
        assert [(e["slot"], e["ecg_number"], e["group"]) for e in scan["ecgs"]] == [
            (0, 0, 1),
            (1, 1, "single"),
        ]
        assert scan["groups"][0]["index"] == 1
        calls = list(commissioner.calls)
        await _error(
            client,
            "connection_dali_program_groups",
            "no changes to program",
            node_id=7,
            groups=[],
        )
        for target in ({"slot": -1}, {"slot": 64}, {"group": -1}, {"group": 16}):
            await _error(
                client,
                "connection_dali_identify",
                "must be",
                node_id=7,
                action="blink",
                **target,
            )
        assert commissioner.calls == calls
        await _error(
            client, "connection_dali_scan", "channel 0 to 0", node_id=7, channel=1
        )
        await _error(client, "connection_dali_scan", "not a DALI gateway", node_id=8)

        await _data(
            client, "connection_dali_identify", node_id=7, action="blink", slot=1
        )
        await _data(
            client, "connection_dali_identify", node_id=7, action="off", group=3
        )
        await _data(client, "connection_dali_identify", node_id=7, action="on")
        await _error(
            client,
            "connection_dali_identify",
            "blink needs a slot or a group",
            node_id=7,
            action="blink",
        )

        programmed = await _data(
            client,
            "connection_dali_program_groups",
            node_id=7,
            groups=[{"slot": 1, "group": 4}],
        )
        assert programmed == {
            "node_id": 7,
            "channel": 0,
            "programmed": 1,
            "assignments": [{"slot": 1, "ecg_number": 1, "group": 4}],
            "saved": True,
        }
        await _error(
            client,
            "connection_dali_program_groups",
            "no ECG at slot",
            node_id=7,
            groups=[{"slot": 2, "group": 4}],
        )
        await _error(
            client,
            "connection_dali_program_groups",
            "group must be",
            node_id=7,
            groups=[{"slot": 1, "group": 16}],
        )

        scenes = await _data(
            client,
            "connection_dali_program_scenes",
            node_id=7,
            scenes=[{"scene": 2, "levels": [{"group": 4, "level": 128}]}],
        )
        assert scenes["programmed"] == 1

        calls = list(commissioner.calls)
        read = await _data(client, "connection_dali_read_scenes", node_id=7)
        assert commissioner.calls == [*calls, ("read_scenes",)]
        assert (read["node_id"], read["channel"], read["knx_mapping"]) == (7, 0, True)
        assert len(read["scenes"]) == 16
        assert read["scenes"][0] == {
            "scene": 0,
            "knx_scene": 50,
            "fade_time": 3,
            "values": [
                {"group": 0, "level": 153, "colour": "64190000", "flags": 0},
                {"ecg": 5, "level": 254, "colour": "00000000", "flags": 2},
            ],
        }
        assert read["scenes"][1] == {
            "scene": 1,
            "knx_scene": 2,
            "fade_time": 0,
            "values": [],
        }
        await _error(
            client,
            "connection_dali_read_scenes",
            "channel 0 to 0",
            node_id=7,
            channel=1,
        )
        await _error(
            client, "connection_dali_read_scenes", "not a DALI gateway", node_id=8
        )

        installed = await _data(
            client, "connection_dali_installation", node_id=7, installation="new"
        )
        assert len(installed["ecgs"]) == 2

        monkeypatch.setattr(project, "_generation", project.generation + 1)
        await _error(
            client,
            "connection_dali_program_groups",
            "scan the channel first",
            node_id=7,
            groups=[{"slot": 1, "group": 4}],
        )

    assert ("blink_ecg", 1, True) in commissioner.calls
    assert ("switch_group", 3, False) in commissioner.calls
    assert ("broadcast", True) in commissioner.calls
    assert ("commission", [(1, 1, 4)]) in commissioner.calls
    assert ("scenes", [(2, 3, [(4, 128)])]) in commissioner.calls
    assert ("new",) in commissioner.calls
    # Each write persists only its own completed edits.
    # Each write without backup data also read the gateway's 16 scenes and templates for the
    # new blob.
    assert saved == [(7, [(1, 4)], 0, 0, 16, 16), (7, [], 1, 0, 16, 16)]


async def test_restart_reset_and_dali_run_in_the_operations_queue(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With the editor's Operations queue, the tools queue their bus operation there (labelled
    as started by an MCP client) and return its result; nothing goes to the bus directly."""
    import asyncio

    from xknxeditor.app.plugins.project.program_queue import (
        ORIGIN_MCP,
        OperationState,
        QueueItem,
    )

    ctx = _build_ctx(tmp_path)
    mcp = build_server(ctx)
    service = ctx.api.connection
    project = ctx.api.project
    commissioner = _Commissioner()
    gateway = SimpleNamespace(
        node_id=7,
        individual_address="1.1.20",
        app=SimpleNamespace(id="M-0083_A-0154-40-0F69"),
    )
    siemens = SimpleNamespace(
        node_id=9,
        individual_address="1.1.22",
        app=SimpleNamespace(id="M-0001_A-9837-11-0001"),
        binary_data=[SimpleNamespace(name="BLOB_PARA", data=b"<DaliDevice/>")],
    )
    monkeypatch.setattr(service, "_xknx", object())
    monkeypatch.setattr(
        project,
        "find_device_by_node_id",
        lambda node_id: {7: gateway, 9: siemens}.get(node_id),
    )
    monkeypatch.setattr(
        project,
        "get_device_info",
        lambda node_id: SimpleNamespace(order_number="SCN-DA641.03"),
    )
    direct: list[str] = []
    for name in (
        "restart_device",
        "master_reset_device",
        "run_dali",
        "run_siemens_dca_program",
    ):
        monkeypatch.setattr(service, name, lambda *a, _n=name, **k: direct.append(_n))
    recorded: list[int] = []
    monkeypatch.setattr(
        project, "record_factory_reset", lambda device: recorded.append(device.node_id)
    )
    queued: list[tuple[int, str, str, dict[str, Any]]] = []
    outcome: dict[str, Any] = {"state": OperationState.FINISHED, "message": None}

    def queue_action(
        node_id: int, kind: str, *, origin: str, **options: Any
    ) -> QueueItem | None:
        if project.find_device_by_node_id(node_id) is None:
            return None
        item = QueueItem(
            node_id=node_id,
            address="",
            name="",
            scope=None,
            origin=origin,
            ended=Future(),
        )
        queued.append(
            (node_id, kind, origin, {k: v for k, v in options.items() if k != "op"})
        )
        if "op" in options:
            item.result = asyncio.run(options["op"](commissioner))
        elif kind == "siemens_dca":
            item.result = 4
        elif kind == "reset":
            item.result = MasterResetResult(confirmed=False)
        elif kind == "restart":
            item.result = outcome.get("restart")
        item.state = outcome["state"]
        item.message = outcome["message"]
        assert item.ended is not None
        item.ended.set_result(item)
        return item

    ctx.api.queue_action = queue_action
    async with Client(mcp) as client:
        restarted = await _data(client, "connection_restart_device", node_id=7)
        first = restarted.pop("operation_id")
        assert restarted == {"status": "restarted", "node_id": 7}
        outcome["restart"] = RestartUnconfirmed(IndividualAddress("1.1.7"))
        restarted = await _data(client, "connection_restart_device", node_id=7)
        assert restarted["status"] == "restart_not_confirmed"
        queued.pop()
        reset = await _data(
            client,
            "connection_master_reset_device",
            node_id=7,
            reset="FACTORY_RESET",
        )
        assert reset["status"] == "not_confirmed"
        scan = await _data(client, "connection_dali_scan", node_id=7)
        assert scan["firmware"] == "1.2.3"
        await _data(client, "connection_dali_identify", node_id=7, action="on")
        await _data(
            client, "connection_dali_identify", node_id=7, action="off", group=3
        )
        await _data(
            client, "connection_dali_installation", node_id=7, installation="new"
        )
        programmed = await _data(client, "connection_siemens_dali_program", node_id=9)
        # Six operations were queued in between.
        assert programmed == {"node_id": 9, "writes": 4, "operation_id": first + 7}
        outcome.update(
            state=OperationState.FAILED, message="The device did not respond"
        )
        await _error(client, "connection_restart_device", "did not respond", node_id=7)
    assert direct == []
    # The editor's queue records a factory reset itself.
    assert recorded == []
    assert [(n, k, o) for n, k, o, _ in queued] == [
        (7, "restart", ORIGIN_MCP),
        (7, "reset", ORIGIN_MCP),
        (7, "dali", ORIGIN_MCP),
        (7, "dali", ORIGIN_MCP),
        (7, "dali", ORIGIN_MCP),
        (7, "dali", ORIGIN_MCP),
        (9, "siemens_dca", ORIGIN_MCP),
        (7, "restart", ORIGIN_MCP),
    ]
    options = [o for _, _, _, o in queued]
    assert options[1] == {"erase_code": 2}
    # Named in the queue as the tab's buttons.
    assert [o.get("text") for o in options[2:6]] == [
        PROJECT_S.DALI_SCAN,
        PROJECT_S.DALI_ALL_ON,
        PROJECT_S.DALI_SWITCH_OFF,
        PROJECT_S.DALI_NEW_INSTALLATION,
    ]
    assert options[6] == {"data": b"<DaliDevice/>"}
    assert ("switch_group", 3, False) in commissioner.calls


async def test_a_function_moves_into_another_space(tmp_path: Path) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        building = (await _data(client, "project_spaces"))["items"][0]["id"]
        rooms = [
            (
                await _data(
                    client,
                    "project_create_space",
                    space_type="Room",
                    name=name,
                    parent_id=building,
                )
            )["space_id"]
            for name in ("Hall", "Kitchen")
        ]
        function_id = (
            await _data(
                client, "project_create_function", space_id=rooms[0], name="Light"
            )
        )["function_id"]
        moved = await _data(
            client, "project_move_function", function_id=function_id, space_id=rooms[1]
        )
        assert moved == {"function_id": function_id, "space_id": rooms[1]}
        children = (await _data(client, "project_spaces"))["items"][0]["children"]
        kitchen = next(c for c in children if c["id"] == rooms[1])
        assert [f["id"] for f in kitchen["functions"]] == [function_id]
        await _data(client, "project_undo")
        children = (await _data(client, "project_spaces"))["items"][0]["children"]
        hall = next(c for c in children if c["id"] == rooms[0])
        assert [f["id"] for f in hall["functions"]] == [function_id]
        with pytest.raises(Exception, match="no space with id"):
            await client.call_tool(
                "project_move_function", {"function_id": function_id, "space_id": 999}
            )


async def test_groups_and_group_addresses_are_added_as_the_add_dialog_does(
    tmp_path: Path,
) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        mains = await _data(
            client,
            "project_create_group_range",
            count=2,
            allocation="start_with",
            start_with=20,
        )
        assert [
            project.element_details("group_range", i).address  # type: ignore[union-attr]
            for i in mains["group_range_ids"]
        ] == ["20", "21"]
        assert mains["name"] == PROJECT_S.GA_DEFAULT_MAIN_GROUP
        middle = await _data(
            client,
            "project_create_group_range",
            parent_id=mains["group_range_id"],
            number=3,
            name="Blinds",
        )
        assert middle["address"] == "20/3"
        added = await _data(
            client,
            "project_add_group_addresses",
            group_range_id=middle["group_range_id"],
            count=3,
            allocation="start_with",
            start_with=10,
        )
        assert added["addresses"] == ["20/3/10", "20/3/11", "20/3/12"]
        await _data(client, "project_undo")
        listed = (await _data(client, "project_list_group_addresses"))["items"]
        assert "20/3/10" not in {ga["address"] for ga in listed}
        # A main group holds middle groups in three-level style, not group addresses.
        await _error(
            client,
            "project_add_group_addresses",
            "holds group addresses",
            group_range_id=mains["group_range_id"],
        )
        await _error(
            client,
            "project_create_group_range",
            "count 1",
            number=4,
            count=2,
        )


async def test_several_functions_get_the_name_of_their_type(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        space_id = project.get_space_tree()[0].id
        added = await _data(
            client,
            "project_create_function",
            space_id=space_id,
            function_type="FT-6",
            count=2,
        )
        assert len(added["function_ids"]) == 2
        assert added["name"] == PROJECT_S.SPACES_FN_TYPE_DIM
        custom = await _data(
            client, "project_create_function", space_id=space_id, function_type="FT-0"
        )
        assert custom["name"] == PROJECT_S.SPACES_DEFAULT_FUNCTION
        await _data(client, "project_undo")
        await _data(client, "project_undo")
        assert project.get_space_tree()[0].functions == []


async def test_free_style_ranges_and_addresses_are_added(tmp_path: Path) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(
            client,
            "project_new",
            path=str(tmp_path / "free.xknx"),
            group_address_style="Free",
        )
        ranges = await _data(
            client,
            "project_create_group_range",
            count=2,
            capacity=100,
            allocation="start_with",
            start_with=5000,
        )
        assert ranges["spans"] == ["5000-5099", "5100-5199"]
        assert ranges["name"] == PROJECT_S.GA_DEFAULT_GROUP_RANGE
        inner = await _data(
            client, "project_create_group_range", parent_id=ranges["group_range_id"]
        )
        # A quarter of the range it is in.
        assert inner["spans"] == ["5000-5023"]
        added = await _data(
            client,
            "project_add_group_addresses",
            group_range_id=ranges["group_range_ids"][1],
            count=2,
            allocation="start_with",
            start_with=5150,
        )
        assert added["addresses"] == ["5150", "5151"]
        await _error(
            client,
            "project_create_group_range",
            "number",
            number=3,
        )


async def test_a_function_gets_new_group_addresses_linked(tmp_path: Path) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        building = (await _data(client, "project_spaces"))["items"][0]["id"]
        function_id = (
            await _data(
                client, "project_create_function", space_id=building, name="Light"
            )
        )["function_id"]
        await _data(client, "project_create_group_address", address="1/2/5")
        ranges = (await _data(client, "project_list_group_ranges"))["items"]
        middle = next(r["id"] for r in ranges if r["address"] == "1/2")
        added = await _data(
            client,
            "project_add_group_addresses",
            group_range_id=middle,
            count=2,
            function_id=function_id,
            role="SwitchOnOff",
        )
        spaces = (await _data(client, "project_spaces"))["items"]
        (function,) = spaces[0]["functions"]
        assert [(g["text"], g["role"]) for g in function["group_addresses"]] == [
            (address, "SwitchOnOff") for address in added["addresses"]
        ]
        assert {g["name"] for g in function["group_addresses"]} == {
            PROJECT_S.GA_DEFAULT_GROUP_ADDRESS
        }
        # One undo step takes the addresses and their links.
        await _data(client, "project_undo")
        spaces = (await _data(client, "project_spaces"))["items"]
        assert "group_addresses" not in spaces[0]["functions"][0]
        await _error(
            client,
            "project_add_group_addresses",
            "no function with id 999",
            group_range_id=middle,
            function_id=999,
        )


async def test_a_function_takes_the_roles_of_its_type(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        building = (await _data(client, "project_spaces"))["items"][0]["id"]
        light, custom = [
            (
                await _data(
                    client,
                    "project_create_function",
                    space_id=building,
                    function_type=function_type,
                )
            )["function_id"]
            for function_type in ("FT-1", "FT-0")
        ]
        await _data(client, "project_create_group_address", address="1/2/5")
        ranges = (await _data(client, "project_list_group_ranges"))["items"]
        middle = next(r["id"] for r in ranges if r["address"] == "1/2")
        before = project.cursor
        for tool, args in (
            ("project_add_function_group_address", {"group_address": "1/2/5"}),
            ("project_add_group_addresses", {"group_range_id": middle}),
            (
                "project_add_group_addresses",
                {"group_range_id": middle, "dpt": "1.001"},
            ),
        ):
            await _error(
                client,
                tool,
                "its roles are SwitchOnOff, InfoOnOff",
                function_id=light,
                role="Status",
                **args,
            )
            assert project.cursor == before
            # A custom function has none of its own, and without one it follows from the type.
            await _data(client, tool, function_id=custom, role="Status", **args)
            await _data(client, tool, function_id=light, **args)
            before = project.cursor


async def test_new_group_addresses_get_the_datapoint_type_of_their_role(
    tmp_path: Path,
) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        building = (await _data(client, "project_spaces"))["items"][0]["id"]
        light = (
            await _data(
                client,
                "project_create_function",
                space_id=building,
                function_type="FT-6",
            )
        )["function_id"]
        await _data(client, "project_create_group_address", address="1/2/5")
        ranges = (await _data(client, "project_list_group_ranges"))["items"]
        middle = next(r["id"] for r in ranges if r["address"] == "1/2")

        async def added(**args: Any) -> str | None:
            before = project.cursor
            result = await _data(
                client, "project_add_group_addresses", group_range_id=middle, **args
            )
            found = await _data(
                client,
                "project_get_group_address",
                group_address_id=result["group_address_ids"][0],
            )
            await _data(client, "project_undo")
            assert project.cursor == before  # one step, with the type and the link
            return found["datapoint_type"]

        assert await added() is None
        assert await added(function_id=light) is None
        assert await added(function_id=light, role="DimmingControl") == "DPST-3-7"
        assert await added(function_id=light, role="DimmingControl", dpt="3") == "DPT-3"
        assert await added(dpt="5.001", count=2) == "DPST-5-1"
        await _error(
            client,
            "project_add_group_addresses",
            "unrecognized datapoint type",
            group_range_id=middle,
            dpt="x.y",
        )


async def test_free_style_ranges_move_into_ranges_and_to_the_top(
    tmp_path: Path,
) -> None:
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(
            client,
            "project_new",
            path=str(tmp_path / "free.xknx"),
            group_address_style="Free",
        )
        top = await _data(
            client,
            "project_create_group_range",
            count=2,
            capacity=100,
            allocation="start_with",
            start_with=5000,
        )
        first, second = top["group_range_ids"]
        inner = (await _data(client, "project_create_group_range", parent_id=first))[
            "group_range_id"
        ]
        moved = await _data(
            client, "project_move_group_range", group_range_id=inner, parent_id=second
        )
        assert moved["parent_id"] == second
        moved = await _data(client, "project_move_group_range", group_range_id=inner)
        assert moved["parent_id"] is None
        await _error(
            client,
            "project_move_group_range",
            "into itself",
            group_range_id=first,
            parent_id=first,
        )


@_needs_fixture
async def test_copies_tell_which_plug_in_data_they_do_not_have(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    mcp, project = build_server(ctx), ctx.api.project
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client)
        assert project._pid is not None
        for name, do_not_copy in (("Store", False), ("Secret", True)):
            project._svc.upsert_device_binary_data(
                project._pid, node_id, name, b"1", do_not_copy=do_not_copy
            )
        project._bump()
        source = project.find_device_by_node_id(node_id)
        assert source is not None
        label = f"{source.individual_address} {source.display_name}"
        lost = [{"device": label, "what": "Plugin data Secret"}]

        copied = await _data(client, "project_copy_device", node_id=node_id, count=2)
        assert copied["not_copied"] == lost
        pasted = await _data(
            client,
            "project_paste_special",
            kind="device",
            ids=[node_id],
            target_kind="segment",
            target_id=project.device_segments()[node_id],
        )
        assert pasted["not_copied"] == lost
        extended = await _data(
            client, "project_extended_copy", node_ids=[node_id], count=1
        )
        assert extended["copied"] == 1
        assert extended["errors"] == [f"Not copied: Plugin data Secret ({label})"]
        for new_id in (*copied["node_ids"], *pasted["created"], *extended["ids"]):
            device = project.find_device_by_node_id(new_id)
            assert device is not None
            assert project.device_binary_data(device, "Store") == b"1"
            assert project.device_binary_data(device, "Secret") is None

        (target, plain) = copied["node_ids"]
        result = await _data(
            client,
            "project_copy_device_configuration",
            source_node_id=node_id,
            target_node_ids=[target],
        )
        assert result["items"][0]["not_copied"] == lost
        result = await _data(
            client,
            "project_copy_device_configuration",
            source_node_id=plain,
            target_node_ids=[target],
        )
        assert result["items"][0]["not_copied"] == []


@_needs_fixture
async def test_a_pasted_configuration_names_deleted_group_addresses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = _build_ctx(tmp_path)
    mcp, project = build_server(ctx), ctx.api.project
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        source_id = await _device(client)
        target_id = (await _data(client, "project_copy_device", node_id=source_id))[
            "node_ids"
        ][0]
        source = project.find_device_by_node_id(source_id)
        assert source is not None
        co = source.get_visible_com_objects()[0]
        assert co.db_id is not None
        light = project.create_group_address("1/1/1", "Light")
        garage = project.create_group_address("5/0/1", "Garage door")
        assert light is not None and garage is not None
        project.link_com_object_to_ga(co.db_id, garage, is_sending=True)
        project.link_com_object_to_ga(co.db_id, light)
        arguments = {"source_node_id": source_id, "target_node_ids": [target_id]}
        name = "project_copy_device_configuration"
        result = await _data(client, name, **arguments)
        assert result["items"][0]["missing_links"] == []

        copy = project.copy_device_config

        def copy_then_delete(node_id: int) -> Any:
            clip = copy(node_id)
            project.remove_group_address(garage)
            return clip

        monkeypatch.setattr(project, "copy_device_config", copy_then_delete)
        result = await _data(client, name, **arguments)
        target = project.find_device_by_node_id(target_id)
        assert target is not None
        assert result["items"][0]["missing_links"] == [
            {
                "group_object": f"{target.individual_address} #{co.number} {co.name}",
                "group_addresses": ["5/0/1 Garage door"],
                "kept": False,
                "sends_on": "1/1/1 Light",
            }
        ]


@_needs_fixture
async def test_a_pasted_line_keeps_its_medium_and_tells_devices_on_no_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = _build_ctx(tmp_path)
    mcp, project = build_server(ctx), ctx.api.project
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client)
        await _data(client, "project_copy_device", node_id=node_id, count=2)
        area = next(a.id for a in project.get_areas() if a.area_number == 1)
        source = next(ln for ln in project.get_lines(area) if ln.line_number == 1)
        paste = {
            "kind": "line",
            "ids": [source.id],
            "target_kind": "area",
            "target_id": area,
        }

        pasted = await _data(client, "project_paste_special", **paste)
        line = project.find_line(pasted["created"][0])
        assert line is not None and line.medium_type == MEDIUM_TP
        assert pasted["not_copied"] == []
        assert {d.individual_address for d in project.devices} == {
            f"1.{number}.{device}" for number in (1, 2) for device in (1, 2, 3)
        }

        # Devices the medium of their line does not suit, as an imported project can have them.
        monkeypatch.setattr(
            project._catalog, "program_media", lambda _program: ({MEDIUM_RF}, False)
        )
        sources = [
            f"{d.individual_address} {d.name or d.product_name}"
            for d in project.devices
            if d.individual_address.startswith("1.1.")
        ]
        pasted = await _data(client, "project_paste_special", **paste)
        assert pasted["not_copied"] == [
            {"device": label, "what": "Line and individual address"}
            for label in sources
        ]

        # The main line is IP: no such line in an area whose main line is TP.
        before = len(project.history())
        main = next(ln for ln in project.get_lines(area) if ln.line_number == 0)
        other = project.create_area(2, "", MEDIUM_TP)
        await _error(
            client,
            "project_paste_special",
            "if an IP main line exists",
            **(paste | {"ids": [main.id], "target_id": other}),
        )
        assert len(project.history()) == before + 1


@_needs_fixture
async def test_copy_a_power_supply(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client)
        first = project._device_row(node_id)
        assert first is not None
        supply = add_supply(project, first, tmp_path / "catalog.xknxcatalog")
        copies = await _data(client, "project_copy_device", node_id=supply, count=2)
        made = [project.find_device_by_node_id(n) for n in copies["node_ids"]]
        assert [(d.name, d.individual_address) for d in made if d is not None] == [
            ("Supply (copy 1)", "1.1.3"),
            ("Supply (copy 2)", "1.1.4"),
        ]
        await _data(client, "project_undo")
        assert len(project.devices) == 2


@_needs_fixture
async def test_a_device_without_product_data_is_not_copied(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client)
        project._svc.set_fields(
            project._pid,
            [
                [
                    "device",
                    node_id,
                    {
                        "hardware2program_ref_id": "M-0001_H-1_HP-1",
                        "application_program_ref_id": None,
                    },
                ]
            ],
        )
        project.refresh_catalog_resolution(rebuild=True)
        for device in ({"node_id": node_id}, {"device_address": "1.1.1"}):
            await _error(
                client, "project_copy_device", "product data of this device", **device
            )
        assert len(project.unloaded_devices) == 1


@_needs_fixture
async def test_a_paste_names_missing_copies_and_those_without_an_address(
    tmp_path: Path,
) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client)
        building = project.create_space(None, "Building", "House")
        room = project.create_space(building, "Room", "Kitchen")
        paste = {"kind": "device", "ids": [node_id], "target_kind": "space"}
        source = project.find_device_by_node_id(node_id)
        assert source is not None
        label = f"{source.individual_address} {source.display_name}"

        what = (
            'Line and individual address: the building part has no "Current Line",'
            ' set it in the "Device" tab'
        )
        pasted = await _data(client, "project_paste_special", target_id=room, **paste)
        assert len(pasted["created"]) == 1
        assert pasted["not_copied"] == [{"device": label, "what": what}]
        pasted = await _data(
            client, "project_paste_special", target_id=room, copies=3, **paste
        )
        assert len(pasted["created"]) == 3
        assert pasted["not_copied"] == [{"device": label, "what": what, "copies": 3}]

        assert project._pid is not None
        program = {
            "hardware2program_ref_id": "M-0001_H-1_HP-1",
            "application_program_ref_id": None,
        }
        project._svc.set_fields(project._pid, [["device", node_id, program]])
        project.refresh_catalog_resolution(rebuild=True)
        steps = len(project.history())
        pasted = await _data(client, "project_paste_special", target_id=room, **paste)
        assert (pasted["created"], pasted["label"]) == ([], "")
        assert [entry["what"] for entry in pasted["not_copied"]] == [
            "Device without product data"
        ]
        assert len(project.history()) == steps


# The function of the first button of the fixture; "5" shows a group object the defaults do not have.
_FUNCTION = "_MD-1_M-100_MI-1_P-149_R-142"


@_needs_fixture
async def test_reset_all_parameters(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client)
        address = project.devices[0].individual_address
        for tool in ("project_preview_reset_parameters", "project_reset_parameters"):
            await _error(client, tool, "already have their default", node_id=node_id)

        # Another function brings a group object the defaults do not have.
        before = {co.id for co in project.devices[0].get_visible_com_objects()}
        app_id = project.devices[0].app.id
        project.set_param(project.devices[0], f"{app_id}{_FUNCTION}", "5")
        co = next(
            co
            for co in project.devices[0].get_visible_com_objects()
            if co.id not in before
        )
        group_address = project.create_group_address("1/2/3", "Lamp")
        project.link_com_object_to_ga(co.db_id, group_address)
        cursor = project.cursor

        preview = await _data(
            client, "project_preview_reset_parameters", device_address=address
        )
        assert project.cursor == cursor
        assert preview["node_id"] == node_id and preview["texts"] == 0
        assert preview["parameters"] > 0
        assert [link["group_address"] for link in preview["removed_links"]] == [
            "1/2/3 Lamp"
        ]
        done = await _data(client, "project_reset_parameters", node_id=node_id)
        assert done == preview
        assert project.cursor == cursor + 1
        assert {co.id for co in project.devices[0].get_visible_com_objects()} == before
        await _data(client, "project_undo")
        again = await _data(client, "project_preview_reset_parameters", node_id=node_id)
        assert again == preview

        project.set_programming_guard(lambda _node: "being programmed", None)
        await _error(
            client, "project_reset_parameters", "being programmed", node_id=node_id
        )


@_needs_fixture
async def test_a_device_that_cannot_be_reset(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _device(client)
        project._svc.upsert_device_binary_data(project.pid, node_id, "Tool", b"data")
        project._bump()
        for tool in ("project_preview_reset_parameters", "project_reset_parameters"):
            await _error(client, tool, "saved data of a manufacturer", node_id=node_id)
