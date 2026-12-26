"""The MCP tools that suggest building functions from the links of the project, and create them."""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from editor_gui.concurrency import MainThreadExecutor
from editor_gui.device import Device as EditorDevice
from editor_gui.plugins.backups.store import BackupError
from editor_gui.plugins.mcp.context import McpContext
from editor_gui.plugins.mcp.server import build_server
from editor_gui.plugins.project.messages import S as PROJECT_S
from editor_gui.plugins.project.project_model import ProjectModelSnapshot
from editor_gui.plugins.project.service import ProjectService
from editor_gui.plugins.project.space_text import default_function_name
from xknxeditor.proj.core.service import FunctionCandidate
from xknxeditor.proj.models import (
    ComObject,
    ComObjectLink,
    Device,
    GroupAddress,
    Segment,
)

from .test_server import _FIXTURE, _build, _build_ctx, _data

pytestmark = pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")

_SUGGEST = "project_suggest_functions"
_ACCEPT = "project_accept_suggested_functions"


async def _error(client: Client, match: str, *suggestions: dict[str, Any]) -> None:
    with pytest.raises(Exception, match=match):
        await client.call_tool(_ACCEPT, {"suggestions": list(suggestions)})


def _actuator(
    project: ProjectService, space_id: int, channels: dict[str, tuple[int, int]]
) -> int:
    """An imported switching actuator (its product is not in the catalog), each channel with the
    group addresses of its command and its state."""
    session = project._svc._state(project._pid or "").session
    segment = session.query(Segment).first()
    assert segment is not None
    device = Device(
        segment_id=segment.id,
        address=77,
        product_ref_id="x",
        space_id=space_id,
        name="Actuator",
    )
    session.add(device)
    for number, (channel, addresses) in enumerate(channels.items()):
        for index, ga_id in enumerate(addresses):
            row = ComObject(
                ref_id=f"M-1_A-1_O-{number * 10 + index}_R-1",
                channel_id=channel,
                communication_flag=True,
                read_flag=index == 1,
                write_flag=index == 0,
                transmit_flag=index == 1,
                datapoint_type_override="DPST-1-1",
            )
            device.com_objects.append(row)
            session.flush()
            session.add(
                ComObjectLink(
                    com_object_id=row.id, group_address_id=ga_id, is_sending=True
                )
            )
    session.commit()
    project._bump()
    return device.id


_PROGRAM = "M-0008_A-7072-21-5CC3-O000A"


def _ref(channel: int, number: int) -> str:
    """Group object ``number`` of a channel of the button interface: 0 the output, 1 the input
    for the state."""
    return f"{_PROGRAM}_MD-1_M-{channel}00_MI-1_O-2-{number}_R-{number + 1}"


async def _button(client: Client) -> int:
    await _data(client, "catalog_import_product", path=str(_FIXTURE))
    product = (await _data(client, "catalog_list_products"))["items"][0]
    return (
        await _data(
            client, "project_add_device", product_ref_id=product["product_ref_id"]
        )
    )["node_id"]


async def _link(client: Client, ref: str, address: str, name: str) -> None:
    await _data(client, "project_create_group_address", address=address, name=name)
    device = (await _data(client, "project_list_devices"))["items"][0]
    await _data(
        client,
        "project_link_com_object",
        node_id=device["node_id"],
        com_object_ref_id=ref,
        group_address=address,
    )


async def _listen_only(client: Client, node_id: int, ref: str) -> None:
    """Make the output of a channel the switching object of an actuator."""
    for flag, value in (("transmit", False), ("read", False), ("write", True)):
        await _data(
            client,
            "project_set_com_object_flag",
            node_id=node_id,
            com_object_ref_id=ref,
            flag=flag,
            value=value,
        )


async def _import_again(client: Client, path: Path) -> None:
    await _data(client, "project_export_knxproj", dest=str(path / "out.knxproj"))
    await _data(
        client,
        "project_import_knxproj",
        source=str(path / "out.knxproj"),
        dest=str(path / "again.xknx"),
    )


class _House:
    """A cabinet with an actuator for two lights; the push button of the first one, which also
    shows its state, is in the kitchen."""

    def __init__(self, client: Client, project: ProjectService) -> None:
        self.client = client
        self.project = project

    async def build(self, path: Path) -> None:
        client, project = self.client, self.project
        await _data(client, "project_new", path=str(path / "p.xknx"))
        building = (await _data(client, "project_spaces"))["items"][0]["id"]

        def space(kind: str, name: str, parent: int) -> int:
            created = project.create_space(parent, kind, name)
            assert created is not None
            return created

        self.kitchen = space("Room", "Kitchen", building)
        self.hall = space("Room", "Hall", building)
        self.cabinet = space("DistributionBoard", "Cabinet", self.hall)
        ids: list[int] = []
        for number, name in enumerate(
            ("Kitchen Light", "Kitchen State", "Hall Light", "Hall State"), 1
        ):
            created = await _data(
                client,
                "project_create_group_address",
                address=f"1/0/{number}",
                name=name,
            )
            ids.append(created["group_address_id"])
        self.gas = ids
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product = (await _data(client, "catalog_list_products"))["items"][0]
        self.button = (
            await _data(
                client,
                "project_add_device",
                product_ref_id=product["product_ref_id"],
                space_id=self.kitchen,
            )
        )["node_id"]
        # Per channel an output, and an input for the state.
        for ref, address in (("O-2-0_R-1", "1/0/1"), ("O-2-1_R-2", "1/0/2")):
            await _data(
                client,
                "project_link_com_object",
                node_id=self.button,
                com_object_ref_id=f"M-0008_A-7072-21-5CC3-O000A_MD-1_M-100_MI-1_{ref}",
                group_address=address,
            )
        self.actuator = _actuator(
            project, self.cabinet, {"CH-1": (ids[0], ids[1]), "CH-2": (ids[2], ids[3])}
        )

    async def suggested(self) -> dict[str, Any]:
        return {
            item["suggestion_id"]: item
            for item in (await _data(self.client, _SUGGEST))["items"]
        }


async def test_suggestions_for_the_lights_of_an_actuator(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        house = _House(client, project)
        await house.build(tmp_path)
        before = project.revision
        result = await _data(client, _SUGGEST)
        assert project.revision == before
        assert (result["count"], result["without_space"]) == (2, 1)
        # The push button, added in the editor, is none, though it listens to the state as well.
        kitchen, hall = result["items"]
        assert kitchen == {
            "suggestion_id": f"{house.actuator}:CH-1",
            "name": "Kitchen Light",
            "function_type": "FT-1",
            "space_id": house.kitchen,
            "space_name": "Kitchen",
            "possible_spaces": [{"id": house.kitchen, "name": "Kitchen"}],
            "node_id": house.actuator,
            "device_address": "0.0.77",
            "device_name": "Actuator",
            "channel_id": "CH-1",
            "group_addresses": [
                {
                    "group_address_id": house.gas[0],
                    "text": "Kitchen Light (1/0/1)",
                    "role": "SwitchOnOff",
                },
                {
                    "group_address_id": house.gas[1],
                    "text": "Kitchen State (1/0/2)",
                    "role": "InfoOnOff",
                },
            ],
        }
        # Nothing but the cabinet is known of the second one.
        assert (hall["space_id"], hall["space_name"]) == (None, "")
        assert hall["possible_spaces"] == []


async def test_several_are_accepted_in_one_undo_step(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        house = _House(client, project)
        await house.build(tmp_path)
        kitchen, hall = await house.suggested()
        steps = len(project.history())
        result = await _data(
            client,
            _ACCEPT,
            suggestions=[
                {"suggestion_id": kitchen},
                {
                    "suggestion_id": hall,
                    "name": " Socket ",
                    "function_type": "FT-10",
                    "space_id": house.hall,
                },
            ],
        )
        assert result["count"] == 2
        first, second = result["items"]
        assert (first["name"], first["function_type"]) == ("Kitchen Light", "FT-1")
        assert (second["name"], second["function_type"]) == ("Socket", "FT-10")
        assert [first["space_id"], second["space_id"]] == [house.kitchen, house.hall]
        assert second["suggestion_id"] == hall

        function = project.find_function(second["function_id"])
        assert function is not None
        assert [(g.group_address_id, g.role) for g in function.group_addresses] == [
            (house.gas[2], "SwitchOnOff"),
            (house.gas[3], "InfoOnOff"),
        ]
        assert len(project.history()) == steps + 1
        assert project.history()[
            0
        ].display_text == PROJECT_S.HISTORY_EV_ADDED_FUNCTIONS(2).format(
            count=2, target=PROJECT_S.PANEL_BUILDINGS
        )
        assert await house.suggested() == {}

        await _data(client, "project_undo")
        assert project.find_function(first["function_id"]) is None
        assert project.find_function(second["function_id"]) is None
        assert list(await house.suggested()) == [kitchen, hall]


async def test_functions_of_one_room_name_it_in_the_history(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        house = _House(client, project)
        await house.build(tmp_path)
        await _data(
            client,
            _ACCEPT,
            suggestions=[
                {"suggestion_id": key, "space_id": house.hall}
                for key in await house.suggested()
            ],
        )
        assert "'Hall'" in project.history()[0].display_text


async def test_nothing_is_created_when_one_cannot_be(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        house = _House(client, project)
        await house.build(tmp_path)
        kitchen, hall = await house.suggested()
        steps = len(project.history())
        fine = {"suggestion_id": kitchen}
        await _error(client, "at least one")
        await _error(client, "more than once", fine, fine)
        await _error(client, "not clear", fine, {"suggestion_id": hall})
        await _error(
            client, "no space", fine, {"suggestion_id": hall, "space_id": 9999}
        )
        await _error(client, "no suggestion", fine, {"suggestion_id": "9999:CH-1"})
        await _error(client, "function_type", {**fine, "function_type": "FT-99"})
        await _error(client, "room", {**fine, "room": house.hall})
        assert len(project.history()) == steps
        assert len(await house.suggested()) == 2

        # The service itself makes all or none too.
        first, second = project.function_candidates()
        with pytest.raises(ValueError, match="room"):
            project.accept_function_candidates([first, second])
        assert len(project.history()) == steps


async def test_without_a_project(tmp_path: Path) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        with pytest.raises(Exception, match="no project"):
            await client.call_tool(_SUGGEST, {})
        await _error(client, "no project", {"suggestion_id": "1:CH-1"})
    assert project.function_candidates() == []
    assert project.accept_function_candidates([]) == []


async def test_devices_not_for_a_din_rail_are_told_from_the_catalog(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The project finds the room of a built-in actuator with it. The actuator here has no
    product in the catalog: nothing is known of it."""
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        house = _House(client, project)
        await house.build(tmp_path)
        seen: list[set[int]] = []
        original = project._svc.function_candidates

        def spy(
            pid: str, installation: int, facts: Any, not_rail: set[int], read: Any
        ) -> Any:
            seen.append(not_rail)
            return original(pid, installation, facts, not_rail, read)

        monkeypatch.setattr(project._svc, "function_candidates", spy)
        project.function_candidates()
        assert seen == [{house.button}]


async def test_an_actuator_added_in_the_editor(tmp_path: Path) -> None:
    """The project stores no channel for it, the application has it."""
    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        node_id = await _button(client)
        await _listen_only(client, node_id, _ref(1, 0))
        await _link(client, _ref(1, 0), "1/0/8", "Lamp")
        (item,) = (await _data(client, _SUGGEST))["items"]
        assert item["name"] == "Lamp"
        assert item["channel_id"] == "MD-1_M-100_MI-1_CH-1"

        await _import_again(client, tmp_path)
        assert [i["name"] for i in (await _data(client, _SUGGEST))["items"]] == ["Lamp"]
        # An object of the other channel, linked after the import, shows a state only.
        await _link(client, _ref(2, 1), "1/0/9", "Scene LED")
        assert [i["name"] for i in (await _data(client, _SUGGEST))["items"]] == ["Lamp"]


def _never(_node_id: int) -> dict[int, str]:
    raise AssertionError("the channels are stored")


async def test_an_imported_push_button_linked_with_the_state_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Its channels are stored with it: its application is not needed for them, which would take
    long in a big project."""
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _button(client)
        await _link(client, _ref(1, 1), "1/0/9", "Scene LED")
        assert project.function_candidates() == []
        await _import_again(client, tmp_path)
        with monkeypatch.context() as patch:
            patch.setattr(project, "_read_channels", _never)
            assert project.function_candidates() == []


async def test_a_device_whose_channels_cannot_be_read_does_not_hide_the_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(_device: EditorDevice) -> list[Any]:
        raise LookupError("product data missing")

    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        house = _House(client, project)
        await house.build(tmp_path)
        monkeypatch.setattr(EditorDevice, "get_ui", broken)
        assert project._read_channels(house.button) == {}
        assert project._read_channels(9999) == {}
        assert len(await house.suggested()) == 2


async def test_a_function_without_any_name_is_named_after_its_type(
    tmp_path: Path,
) -> None:
    mcp, project = _build(tmp_path)
    async with Client(mcp) as client:
        house = _House(client, project)
        await house.build(tmp_path)
        session = project._svc._state(project._pid or "").session
        for ga_id in house.gas:
            ga = session.get(GroupAddress, ga_id)
            assert ga is not None
            ga.name = ""
        actuator = session.get(Device, house.actuator)
        assert actuator is not None
        actuator.name = ""
        session.commit()
        project._bump()
        key, item = next(iter((await house.suggested()).items()))
        assert item["name"] == default_function_name("FT-1")
        created = await _data(
            client,
            _ACCEPT,
            suggestions=[{"suggestion_id": key, "function_type": "FT-10"}],
        )
        assert created["items"][0]["name"] == default_function_name("FT-10")


class _Window:
    """The thread of the window: it draws frames, and tells whether the project was searched on
    it."""

    def __init__(self, ctx: McpContext, monkeypatch: pytest.MonkeyPatch) -> None:
        self.executor = MainThreadExecutor()
        ctx.run_on_ui = self.executor.run
        self.project = ctx.api.project
        self.searches = 0
        self.searched = threading.Event()
        self.go = threading.Event()
        self.go.set()
        self.fail: Exception | None = None
        window = threading.current_thread()
        real = ProjectModelSnapshot.function_candidates

        def function_candidates(
            snapshot: ProjectModelSnapshot, cancel: threading.Event
        ) -> list[FunctionCandidate]:
            assert threading.current_thread() is not window
            self.searches += 1
            self.searched.set()
            assert self.go.wait(20)
            if self.fail is not None:
                raise self.fail
            return real(snapshot, cancel)

        monkeypatch.setattr(
            ProjectModelSnapshot, "function_candidates", function_candidates
        )

    async def frames(self) -> None:
        while True:
            self.executor.drain()
            await asyncio.sleep(0.005)


async def test_the_window_goes_on_while_the_project_is_searched(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    async with Client(build_server(ctx)) as client:
        house = _House(client, project)
        await house.build(tmp_path)
        window = _Window(ctx, monkeypatch)
        frames = asyncio.create_task(window.frames())
        try:
            # The project changes during the search: the answer is that of the project now.
            window.go.clear()
            asked = asyncio.create_task(_data(client, _SUGGEST))
            assert await asyncio.to_thread(window.searched.wait, 20)
            assert not asked.done()
            project.rename_space(house.kitchen, "Galley")
            window.go.set()
            assert (await asked)["items"][0]["space_name"] == "Galley"
            assert window.searches == 2

            # Accepting them needs no search of its own.
            kitchen = f"{house.actuator}:CH-1"
            accepted = [{"suggestion_id": kitchen}]
            await _data(client, _ACCEPT, suggestions=accepted)
            assert window.searches == 2
            assert list(await house.suggested()) == [f"{house.actuator}:CH-2"]

            # One that changes all the time, or cannot be copied, is told.
            take = ProjectService.take_function_candidates
            monkeypatch.setattr(
                ProjectService, "take_function_candidates", lambda *_args: False
            )
            await _data(client, "project_undo")
            await _error(client, "changed while it was searched", accepted[0])
            monkeypatch.setattr(ProjectService, "take_function_candidates", take)
            window.fail = BackupError("disk full")
            await _error(client, "could not be copied: disk full", accepted[0])
        finally:
            window.go.set()
            frames.cancel()
    project.close()
