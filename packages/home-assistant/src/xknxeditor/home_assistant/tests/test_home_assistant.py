"""The Home Assistant menu over MCP: the state, sending the project, automatic updates (the
integration replaced by a link that answers like it)."""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from editor_mcp.context import ProjectBusyError
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from fastmcp import Client

from xknxeditor.app.plugins.project.project_model import BuiltProjectModel
from xknxeditor.app.plugins.project.tests._replaced_file import (
    HOW,
    not_on_windows,
    take_file,
)
from xknxeditor.app.plugins.project.tests.filter_table_unloaded_devices_support import (
    _as_coupler,
    _two_lines,
    _with_filter_table,
)
from xknxeditor.app.plugins.project.tests.tunnel_group_addresses_support import (
    with_tunnels,
)
from xknxeditor.home_assistant import mcp_tools as tools
from xknxeditor.home_assistant.service import (
    CREATED_BY,
    GroupAddressUsage,
    HomeAssistantService,
)
from xknxeditor.home_assistant.tests.service_support import _Areas  # pyright: ignore[reportPrivateUsage]


class _Link:
    """The integration: it takes every project, or refuses it with ``refuse``."""

    def __init__(self) -> None:
        self.connected = True
        self.generation = 1
        self.inbox: list[dict[str, Any]] = [
            {"type": "knx", "loaded": True, "project": None}
        ]
        self.refuse: str | None = None
        self.projects: list[dict[str, Any]] = []

    def receive(self, generation: int) -> list[dict[str, Any]]:
        assert generation == self.generation
        messages, self.inbox = self.inbox, []
        return messages

    def send(self, message: dict[str, Any]) -> bool:
        if message["type"] == "set_project":
            if self.refuse is None:
                self.projects.append(message["project"])
                held = {
                    "guid": message["project"]["info"]["guid"],
                    "created_by": CREATED_BY,
                }
                self.inbox.append({"type": "knx", "loaded": True, "project": held})
            self.inbox.append(
                {"type": "result", "id": message["id"], "error": self.refuse}
            )
        elif message["type"] == "telegram_history":
            self.inbox.append(
                {
                    "type": "result",
                    "id": message["id"],
                    "error": self.refuse,
                    "telegrams": [{"destination": "1/2/3"}, {"destination": "1/2/4"}],
                }
            )
        return True


def _server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[Any, HomeAssistantService, _Link]:
    ctx = _build_ctx(tmp_path)
    link = _Link()

    def build(project: Any) -> dict[str, Any]:
        meta = project.get_project_metadata()
        return {"info": {"guid": meta.guid or meta.id}, "group_addresses": {}}

    service = HomeAssistantService(
        ctx.api.project,
        lambda: link,
        capture=lambda project: lambda _: BuiltProjectModel(build(project), {}),
        start_worker=lambda run: run(),
        persist=False,
    )
    ctx.integrations = (service,)
    ctx.integration_tools = (tools.register,)
    # The GUI thread polls the service each frame; here while a tool waits.
    monkeypatch.setattr(
        tools.time, "sleep", lambda _seconds: ctx.run_locked(service.poll)
    )
    service.poll()
    return build_server(ctx), service, link


async def test_status_reports_project_data_building(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mcp, service, _link = _server(tmp_path, monkeypatch)
    callbacks: list[Callable[[], None]] = []
    monkeypatch.setattr(service, "_start_worker", callbacks.append)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        assert service.send_now()
        assert (await _data(client, "home_assistant_status"))["state"] == "building"
        callbacks[0]()
        service.poll()
        assert (await _data(client, "home_assistant_status"))["state"] == "sending"


async def test_the_state_and_sending_the_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, _service, link = _server(tmp_path, monkeypatch)
    async with Client(mcp) as client:
        status = await _data(client, "home_assistant_status")
        assert status["state"] == "no_project"
        assert status["knx_loaded"] is True
        with pytest.raises(Exception, match="no project is open"):
            await client.call_tool("home_assistant_use_project", {})

        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        status = await _data(client, "home_assistant_status")
        assert status["state"] == "not_linked"
        assert status["project_in_home_assistant"] is None

        status = await _data(client, "home_assistant_use_project")
        assert status["state"] == "up_to_date"
        assert status["linked"] is True
        assert len(link.projects) == 1

        link.refuse = "disk full"
        with pytest.raises(Exception, match="disk full"):
            await client.call_tool("home_assistant_use_project", {})
        assert (await _data(client, "home_assistant_status"))["state"] == "failed"


async def test_the_question_about_an_older_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, service, link = _server(tmp_path, monkeypatch)

    def hold(last_modified: str) -> None:
        held = {
            "guid": service.project_guid(),
            "created_by": CREATED_BY,
            "last_modified": last_modified,
        }
        link.inbox.append({"type": "knx", "loaded": True, "project": held})
        service.poll()

    async with Client(mcp) as client:
        with pytest.raises(Exception, match="no project is open"):
            await client.call_tool("home_assistant_decline_project", {})
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        status = await _data(client, "home_assistant_status")
        assert status["decision_waiting"] is True and status["state"] == "not_linked"
        # A version changed after this project, which was never changed.
        hold("2026-05-01T10:00:00Z")
        status = await _data(client, "home_assistant_status")
        assert (status["state"], status["decision_waiting"]) == ("older_copy", True)
        assert status["opened_last_modified"] == ""
        assert status["project_in_home_assistant"]["last_modified"] == (
            "2026-05-01T10:00:00Z"
        )

        status = await _data(client, "home_assistant_decline_project")
        assert (status["state"], status["decision_waiting"]) == ("older_copy", False)
        with pytest.raises(Exception, match="nothing to decide now"):
            await client.call_tool("home_assistant_decline_project", {})
        assert link.projects == []

        # Another version there is another question, which can be answered with yes.
        hold("2026-05-02T10:00:00Z")
        status = await _data(client, "home_assistant_status")
        assert (status["state"], status["decision_waiting"]) == ("older_copy", True)
        status = await _data(client, "home_assistant_use_project")
        assert (status["state"], status["decision_waiting"]) == ("up_to_date", False)
        assert len(link.projects) == 1


async def test_an_untitled_project_over_mcp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.app.plugins.project.service_mixins import project_file

    monkeypatch.setattr(project_file, "config_dir", lambda: tmp_path)
    mcp, service, link = _server(tmp_path, monkeypatch)
    project = service._project  # pyright: ignore[reportPrivateUsage]
    async with Client(mcp) as client:
        project.new_untitled()
        assert project.is_untitled
        status = await _data(client, "home_assistant_status")
        assert (status["state"], status["decision_waiting"]) == ("not_linked", False)

        # Editing it keeps decision_waiting false.
        await _data(client, "project_create_group_address", address="1/2/3", name="G1")
        status = await _data(client, "home_assistant_status")
        assert (status["state"], status["decision_waiting"]) == ("not_linked", False)
        with pytest.raises(Exception, match="nothing to decide now"):
            await client.call_tool("home_assistant_decline_project", {})

        # home_assistant_use_project still sends an untitled project on request.
        status = await _data(client, "home_assistant_use_project")
        assert (status["state"], status["linked"]) == ("up_to_date", True)
        assert len(link.projects) == 1

        # Another untitled project asks once saved under a name with Save As.
        project.new_untitled()
        status = await _data(client, "home_assistant_status")
        assert (status["state"], status["decision_waiting"]) == ("not_linked", False)
        project.save_as(tmp_path / "named.xknx")
        assert not project.is_untitled
        status = await _data(client, "home_assistant_status")
        assert (status["state"], status["decision_waiting"]) == ("not_linked", True)


async def test_nothing_is_sent_without_the_knx_integration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, service, link = _server(tmp_path, monkeypatch)
    link.inbox.append({"type": "knx", "loaded": False, "project": None})
    service.poll()
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        with pytest.raises(Exception, match="knx_missing"):
            await client.call_tool("home_assistant_use_project", {})
    assert link.projects == []


async def test_home_assistants_xknxproject_and_the_formats_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, service, link = _server(tmp_path, monkeypatch)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        # An older integration: the editor's own format.
        status = await _data(client, "home_assistant_status")
        assert status["xknxproject"] is None
        assert status["xknxproject_supported"] is True
        assert status["xknxproject_format"] == "3.12"
        assert status["xknxproject_versions"] == ["3.9", "3.10", "3.11", "3.12"]
        assert status["unsupported"] is None

        link.inbox.append({"type": "hello", "protocol": 1, "xknxproject": "3.10.0"})
        service.poll()
        status = await _data(client, "home_assistant_status")
        assert status["xknxproject"] == "3.10.0"
        assert status["xknxproject_format"] == "3.10"
        model = await _data(client, "home_assistant_project_model")
        assert model["info"]["xknxproject_version"] == "3.10.0"
        assert "trades" not in model["counts"]
        await _data(client, "home_assistant_use_project")
        assert link.projects[-1]["info"]["xknxproject_version"] == "3.10.0"

        link.inbox.append({"type": "hello", "protocol": 1, "xknxproject": "3.13.0"})
        service.poll()
        status = await _data(client, "home_assistant_status")
        assert status["state"] == "unsupported"
        assert status["xknxproject_supported"] is False
        assert status["xknxproject_format"] is None
        assert "3.13.0" in status["unsupported"]
        with pytest.raises(Exception, match=r"xknxproject 3\.13\.0"):
            await client.call_tool("home_assistant_use_project", {})
        # The editor's own format then.
        model = await _data(client, "home_assistant_project_model")
        assert model["info"]["xknxproject_version"].startswith("3.12.")
    assert len(link.projects) == 1


async def test_project_model_outside_home_assistant(tmp_path: Path) -> None:
    from xknxeditor.proj.core.xknxproject_formats import INSTALLED_VERSION

    async with Client(build_server(_build_ctx(tmp_path))) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        model = await _data(client, "home_assistant_project_model")
        assert model["info"]["xknxproject_version"] == INSTALLED_VERSION


async def test_what_home_assistant_does_with_a_group_address(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, service, _link = _server(tmp_path, monkeypatch)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        created = await _data(
            client, "project_create_group_address", name="Kitchen", address="1/2/3"
        )
        light = {"kind": "entity", "entity_id": "light.kitchen", "state": "on"}
        service.usage = {0x0A03: GroupAddressUsage(users=(light,), sends=True)}
        usage = await _data(
            client, "home_assistant_group_address_usage", group_address="1/2/3"
        )
        assert usage == {
            "group_address_id": created["group_address_id"],
            "address": "1/2/3",
            "known": True,
            "sends": True,
            "users": [light],
        }
        service.usage = {}
        usage = await _data(
            client,
            "home_assistant_group_address_usage",
            group_address_id=created["group_address_id"],
        )
        assert (usage["sends"], usage["users"]) == (False, [])


async def test_home_assistants_telegrams_are_loaded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, service, link = _server(tmp_path, monkeypatch)
    histories: list[int] = []
    service.on_history = lambda telegrams: histories.append(len(telegrams))
    async with Client(mcp) as client:
        assert await _data(client, "home_assistant_load_telegrams", hours=2) == {
            "loaded": 2
        }
        # The Group Monitor's own way of taking them stays.
        assert histories == [2]
        link.refuse = "store busy"
        with pytest.raises(Exception, match="store busy"):
            await client.call_tool("home_assistant_load_telegrams", {})
        with pytest.raises(Exception, match="at least 1"):
            await client.call_tool("home_assistant_load_telegrams", {"hours": 0})


async def test_the_buildings_become_floors_and_areas(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, service, link = _server(tmp_path, monkeypatch)
    applied: list[dict[str, Any]] = []
    home = _Areas()

    def send(message: dict[str, Any]) -> bool:
        if message["type"] != "apply_areas":
            return _Link.send(link, message)
        applied.append(message)
        changed = home.apply(message)
        link.inbox += [
            {"type": "areas", **home.report()},
            {"type": "result", "id": message["id"], "error": None, "changed": changed},
        ]
        return True

    monkeypatch.setattr(link, "send", send)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        # A new project has its building.
        (house,) = (await _data(client, "project_spaces"))["items"]
        floor = await _data(
            client,
            "project_create_space",
            space_type="Floor",
            name="Ground Floor",
            parent_id=house["id"],
        )
        kitchen = await _data(
            client,
            "project_create_space",
            space_type="Room",
            name="Kitchen",
            parent_id=floor["space_id"],
        )
        areas = await _data(client, "home_assistant_areas")
        assert [(r["kind"], r["name"], r["state"]) for r in areas["items"]] == [
            ("floor", "Ground Floor", "new"),
            ("area", "Kitchen", "new"),
        ]
        assert areas["items"][1]["floor_space_id"] == floor["space_id"]

        # Only the kitchen: its floor is not sent.
        result = await _data(
            client, "home_assistant_apply_areas", space_ids=[kitchen["space_id"]]
        )
        assert [a["name"] for a in applied[0]["areas"]] == ["Kitchen"]
        assert applied[0]["floors"] == []
        assert result["changed"] == 1

        result = await _data(client, "home_assistant_apply_areas")
        # The kitchen is linked: only its floor is left.
        assert result["changed"] == 1
        assert [f["name"] for f in applied[1]["floors"]] == ["Ground Floor"]
        assert applied[1]["areas"] == []
        assert {r["state"] for r in result["items"]} == {"linked"}
        with pytest.raises(Exception, match="nothing to apply"):
            await client.call_tool("home_assistant_apply_areas", {})

        # The floor and a new room on it, with a link of an earlier version of the editor to the
        # floor: only done when asked for.
        ((key, floor_id),) = (
            link for link in home.links.items() if link[1] in home.floors
        )
        del home.links[key]
        home.links[f"{key.rpartition(':')[0]}:{floor['space_id']}"] = floor_id
        link.inbox.append({"type": "areas", **home.report()})
        service.poll()
        await _data(
            client, "project_rename_space", space_id=floor["space_id"], name="Attic"
        )
        bath = await _data(
            client,
            "project_create_space",
            space_type="Room",
            name="Bath",
            parent_id=floor["space_id"],
        )
        areas = await _data(client, "home_assistant_areas")
        assert {r["name"]: (r["state"], r["unclear"]) for r in areas["items"]} == {
            "Attic": ("renamed", "link"),
            "Kitchen": ("linked", None),
            "Bath": ("new", "floor"),
        }
        with pytest.raises(Exception, match="nothing certain to apply"):
            await client.call_tool("home_assistant_apply_areas", {})
        assert len(applied) == 2
        chosen = [floor["space_id"], bath["space_id"]]
        result = await _data(client, "home_assistant_apply_areas", space_ids=chosen)
        assert result["changed"] == 2
        assert {r["state"] for r in result["items"]} == {"linked"}
        assert home.names() == {"Kitchen": None, "Bath": "Attic"}

        # By its lasting link a renamed one is certain.
        await _data(
            client, "project_rename_space", space_id=bath["space_id"], name="Sauna"
        )
        areas = await _data(client, "home_assistant_areas")
        assert [
            (r["name_in_home_assistant"], r["unclear"])
            for r in areas["items"]
            if r["state"] == "renamed"
        ] == [("Bath", None)]
        result = await _data(client, "home_assistant_apply_areas")
        assert result["changed"] == 1
        assert home.names() == {"Kitchen": None, "Sauna": "Attic"}
    assert service.home_assistant_areas is not None


async def test_an_area_is_applied_to_one_room(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, _service, link = _server(tmp_path, monkeypatch)
    applied: list[dict[str, Any]] = []
    home = _Areas()

    def send(message: dict[str, Any]) -> bool:
        if message["type"] != "apply_areas":
            return _Link.send(link, message)
        applied.append(message)
        changed = home.apply(message)
        link.inbox += [
            {"type": "areas", **home.report()},
            {"type": "result", "id": message["id"], "error": None, "changed": changed},
        ]
        return True

    monkeypatch.setattr(link, "send", send)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        (house,) = (await _data(client, "project_spaces"))["items"]
        for _ in range(2):
            kitchen = await _data(
                client,
                "project_create_space",
                space_type="Room",
                name="Kitchen",
                parent_id=house["id"],
            )
        result = await _data(client, "home_assistant_apply_areas")
        assert [len(message["areas"]) for message in applied] == [1]
        assert [(r["state"], r["unclear"]) for r in result["items"]] == [
            ("linked", None),
            ("match", "name"),
        ]
        with pytest.raises(Exception, match="nothing certain to apply"):
            await client.call_tool("home_assistant_apply_areas", {})
        assert len(applied) == 1

        # With a name of its own it gets an area of its own.
        await _data(
            client,
            "project_rename_space",
            space_id=kitchen["space_id"],
            name="Kitchenette",
        )
        result = await _data(client, "home_assistant_apply_areas")
        assert {r["state"] for r in result["items"]} == {"linked"}
        assert set(home.names()) == {"Kitchen", "Kitchenette"}
        assert len(set(home.links.values())) == 2


def _takes_areas(
    link: _Link, monkeypatch: pytest.MonkeyPatch, **answer: Any
) -> list[dict[str, Any]]:
    """The integration answers ``apply_areas`` with ``answer`` (none: it linked them); the
    requests it got."""
    applied: list[dict[str, Any]] = []
    send = link.send

    def take(message: dict[str, Any]) -> bool:
        if message["type"] != "apply_areas":
            return send(message)
        applied.append(message)
        link.inbox.append(
            {"type": "result", "id": message["id"], **(answer or {"changed": 1})}
        )
        return True

    monkeypatch.setattr(link, "send", take)
    return applied


async def test_home_assistants_floors_and_areas_become_spaces(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, service, link = _server(tmp_path, monkeypatch)
    applied: list[dict[str, Any]] = []

    def send(message: dict[str, Any]) -> bool:
        if message["type"] != "apply_areas":
            return _Link.send(link, message)
        applied.append(message)
        link.inbox.append(
            {"type": "result", "id": message["id"], "error": None, "changed": 3}
        )
        return True

    monkeypatch.setattr(link, "send", send)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        (house,) = (await _data(client, "project_spaces"))["items"]
        await _data(
            client,
            "project_create_space",
            space_type="Floor",
            name="EG",
            parent_id=house["id"],
        )
        link.inbox.append(
            {
                "type": "areas",
                "location_name": "Home",
                "floors": [
                    {"floor_id": "eg", "name": "EG", "level": 0},
                    {"floor_id": "og", "name": "OG", "level": 1},
                ],
                "areas": [
                    {"area_id": "kitchen", "name": "Küche", "floor_id": "eg"},
                    {"area_id": "bath", "name": "Bad", "floor_id": "og"},
                    {"area_id": "garden", "name": "Garten", "floor_id": None},
                ],
                # Linked to a space of another project: not offered.
                "links": {"other:7": "garden"},
            }
        )
        service.poll()
        offered = await _data(client, "home_assistant_spaces_to_add")
        # The project has a floor named EG.
        assert [(s["kind"], s["name"], s["floor_name"]) for s in offered["items"]] == [
            ("floor", "OG", ""),
            ("area", "Küche", "EG"),
            ("area", "Bad", "OG"),
        ]
        assert offered["buildings"] == [
            {"space_id": house["id"], "name": house["name"]}
        ]
        with pytest.raises(Exception, match="no building with space_id 999"):
            await client.call_tool(
                "home_assistant_add_spaces", {"building_space_id": 999}
            )

        result = await _data(client, "home_assistant_add_spaces")
        assert result["added"] == 3
        assert (result["linked"], result["link_error"]) == (True, None)
        (house,) = (await _data(client, "project_spaces"))["items"]
        floors = {f["name"]: f for f in house["children"]}
        assert set(floors) == {"EG", "OG"}
        # The kitchen on the floor of the same name, the bath on the floor made with it.
        assert [r["name"] for r in floors["EG"]["children"]] == ["Küche"]
        assert [r["name"] for r in floors["OG"]["children"]] == ["Bad"]
        assert floors["OG"].get("number") == "1"
        # Linked to what they were made from, as they are named there.
        (message,) = applied
        assert [(f["name"], f["floor_id"]) for f in message["floors"]] == [("OG", "og")]
        assert {(a["name"], a["area_id"]) for a in message["areas"]} == {
            ("Küche", "kitchen"),
            ("Bad", "bath"),
        }
        # One undo step takes them all away.
        await _data(client, "project_undo")
        (house,) = (await _data(client, "project_spaces"))["items"]
        assert [f["name"] for f in house["children"]] == ["EG"]


async def test_without_a_building_one_is_made_like_home_assistants_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, service, link = _server(tmp_path, monkeypatch)
    _takes_areas(link, monkeypatch)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        (house,) = (await _data(client, "project_spaces"))["items"]
        await _data(client, "project_remove_space", space_id=house["id"])
        link.inbox.append(
            {
                "type": "areas",
                "location_name": "Lake House",
                "floors": [],
                "areas": [{"area_id": "garden", "name": "Garten", "floor_id": None}],
                "links": {},
            }
        )
        service.poll()
        assert (await _data(client, "home_assistant_spaces_to_add"))["buildings"] == []
        assert (await _data(client, "home_assistant_add_spaces"))["added"] == 1
        (building,) = (await _data(client, "project_spaces"))["items"]
        # An area on no floor goes into the building itself.
        assert building["name"] == "Lake House"
        assert [r["name"] for r in building["children"]] == ["Garten"]


async def test_group_addresses_home_assistant_uses_become_the_projects(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, service, _link = _server(tmp_path, monkeypatch)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(
            client, "project_create_group_address", name="Known", address="1/2/3"
        )
        light = {"kind": "entity", "entity_id": "light.kitchen", "name": "Kitchen"}
        service.usage = {
            0x0A03: GroupAddressUsage(users=(light,), dpt="1.001"),
            0x0A04: GroupAddressUsage(users=(light,), dpt="1.001"),
            0x0A05: GroupAddressUsage(
                users=({"kind": "expose", "name": "sensor.outside"},), dpt="9.001"
            ),
        }
        offered = await _data(client, "home_assistant_group_addresses_to_add")
        assert offered["items"] == [
            {
                "group_address": "1/2/4",
                "name": "Kitchen",
                "dpt": "1.001",
                "used_by": ["light.kitchen"],
            },
            {
                "group_address": "1/2/5",
                "name": "sensor.outside",
                "dpt": "9.001",
                "used_by": ["sensor.outside"],
            },
        ]
        result = await _data(
            client, "home_assistant_add_group_addresses", group_addresses=["1/2/5"]
        )
        assert result["added"] == 1
        assert [a["group_address"] for a in result["items"]] == ["1/2/4"]
        added = await _data(client, "project_get_group_address", group_address="1/2/5")
        assert (added["name"], added["datapoint_type"]) == (
            "sensor.outside",
            "DPST-9-1",
        )
        await _data(client, "home_assistant_add_group_addresses")
        with pytest.raises(Exception, match="nothing to add"):
            await client.call_tool("home_assistant_add_group_addresses", {})


async def test_the_building_functions_become_entities(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, service, link = _server(tmp_path, monkeypatch)
    created: list[dict[str, Any]] = []
    links: dict[str, str] = {}

    def send(message: dict[str, Any]) -> bool:
        if message["type"] == "check_entities":
            # Home Assistant does not take a switch named "Broken".
            checks = {
                e["key"]: ("invalid" if e["name"] == "Broken" else None)
                for e in message["entities"]
            }
            link.inbox.append(
                {"type": "result", "id": message["id"], "error": None, "checks": checks}
            )
            return True
        if message["type"] == "create_entities":
            created.extend(message["entities"])
            for entity in message["entities"]:
                links[entity["key"]] = f"{entity['platform']}.{entity['name'].lower()}"
            link.inbox += [
                {"type": "entity_links", "links": dict(links)},
                {
                    "type": "result",
                    "id": message["id"],
                    "error": None,
                    "created": {e["key"]: links[e["key"]] for e in message["entities"]},
                    "errors": {},
                },
            ]
            return True
        return _Link.send(link, message)

    monkeypatch.setattr(link, "send", send)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        (house,) = (await _data(client, "project_spaces"))["items"]
        room = await _data(
            client,
            "project_create_space",
            space_type="Room",
            name="Kitchen",
            parent_id=house["id"],
        )
        addresses = {}
        for address, dpt in (
            ("1/1/1", "1.001"),
            ("1/1/2", "5.001"),
            ("1/1/3", "1.001"),
        ):
            ga = await _data(
                client,
                "project_create_group_address",
                address=address,
                name=address,
                dpt=dpt,
            )
            addresses[address] = ga["group_address_id"]

        async def function(name: str, kind: str, *links_: tuple[str, str]) -> int:
            made = await _data(
                client,
                "project_create_function",
                space_id=room["space_id"],
                name=name,
                function_type=kind,
            )
            for address, role in links_:
                await _data(
                    client,
                    "project_add_function_group_address",
                    function_id=made["function_id"],
                    group_address_id=addresses[address],
                    role=role,
                )
            return made["function_id"]

        ceiling = await function(
            "Ceiling", "FT-6", ("1/1/1", "SwitchOnOff"), ("1/1/2", "DimmingValue")
        )
        await function("Broken", "FT-10", ("1/1/3", "SwitchOnOff"))
        # Sun protection without its up/down address: no entity.
        await function("Blind", "FT-7")

        entities = (await _data(client, "home_assistant_entities"))["items"]
        assert [(e["name"], e["platform"], e["state"]) for e in entities] == [
            ("Ceiling", "light", "new"),
            ("Broken", "switch", "not_possible"),
        ]
        assert entities[0]["knx"] == {
            "ga_switch": {"write": "1/1/1", "state": None, "passive": []},
            "ga_brightness": {"write": "1/1/2", "state": None, "passive": []},
        }
        assert entities[1]["reason"] == "invalid"

        result = await _data(client, "home_assistant_create_entities")
        assert result["created"] == 1
        assert [e["name"] for e in created] == ["Ceiling"]
        assert result["items"][0]["state"] == "created"
        assert result["items"][0]["entity_id"] == "light.ceiling"
        with pytest.raises(Exception, match="nothing to create"):
            await client.call_tool(
                "home_assistant_create_entities", {"function_ids": [ceiling]}
            )

        # Only the order of linking tells which address switches: a guess, not created by default.
        lamp = await function("Lamp", "FT-1", ("1/1/3", ""), ("1/1/1", ""))
        listed = await _data(client, "home_assistant_entities")
        (unclear,) = (e for e in listed["items"] if e["function_id"] == lamp)
        assert (unclear["unclear"], unclear["unclear_roles"]) == (None, True)
        assert unclear["addresses"] == [
            {"address": "1/1/3", "role": "SwitchOnOff", "certain": False},
            {"address": "1/1/1", "role": "InfoOnOff", "certain": False},
        ]
        assert not entities[0]["unclear_roles"]
        assert entities[0]["addresses"][1] == {
            "address": "1/1/2",
            "role": "DimmingValue",
            "certain": True,
        }
        (blind,) = listed["without_entity"]
        assert blind.pop("path").endswith("Kitchen / Blind")
        assert blind.pop("function_id") > ceiling
        assert blind == {
            "function_type": "FT-7",
            "reason": "missing_roles",
            "missing_roles": ["MoveUpDown"],
            "addresses": [],
            "entity_id": None,
        }
        with pytest.raises(
            Exception, match="pass the function_ids of the unclear ones"
        ):
            await client.call_tool("home_assistant_create_entities", {})
        result = await _data(
            client, "home_assistant_create_entities", function_ids=[lamp]
        )
        assert result["created"] == 1
        assert created[-1]["name"] == "Lamp"
    assert service.entity_links


async def test_the_knx_integration_s_suggestions_become_the_entities(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, _service, link = _server(tmp_path, monkeypatch)
    asked: list[dict[str, Any]] = []

    def send(message: dict[str, Any]) -> bool:
        if message["type"] == "check_entities":
            checks = {e["key"]: None for e in message["entities"]}
            link.inbox.append(
                {"type": "result", "id": message["id"], "error": None, "checks": checks}
            )
            return True
        if message["type"] == "function_suggestions":
            asked.append(message)
            link.inbox.append(
                {
                    "type": "result",
                    "id": message["id"],
                    "error": None,
                    "suggestions": [
                        {
                            "id": f"fn_F-x{function_id}",
                            "source": "fn",
                            "suggested_name": "Kitchen Ceiling",
                            "platform_options": ["light"],
                            "suggestions": {
                                "light": {
                                    "knx": {
                                        "ga_switch": {
                                            "write": "1/1/1",
                                            "state": None,
                                            "passive": [],
                                        }
                                    },
                                    "matched_group_addresses": [
                                        {"address": "1/1/1", "name": "Ceiling"}
                                    ],
                                    "unmatched": ["InfoOnOff"],
                                }
                            },
                        }
                    ],
                    "hints": {"state": "ok"},
                }
            )
            return True
        sent = _Link.send(link, message)
        if message["type"] == "set_project":
            # A KNX integration with suggestions for building functions.
            for reply in link.inbox:
                if reply["type"] == "knx":
                    reply["function_suggestions"] = True
        return sent

    monkeypatch.setattr(link, "send", send)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        (house,) = (await _data(client, "project_spaces"))["items"]
        room = await _data(
            client,
            "project_create_space",
            space_type="Room",
            name="Kitchen",
            parent_id=house["id"],
        )
        ga = await _data(
            client,
            "project_create_group_address",
            address="1/1/1",
            name="Ceiling",
            dpt="1.001",
        )
        made = await _data(
            client,
            "project_create_function",
            space_id=room["space_id"],
            name="Ceiling",
            function_type="FT-1",
        )
        function_id = made["function_id"]
        await _data(
            client,
            "project_add_function_group_address",
            function_id=function_id,
            group_address_id=ga["group_address_id"],
            role="SwitchOnOff",
        )
        before = await _data(client, "home_assistant_entities")
        await _data(client, "home_assistant_use_project")
        after = await _data(client, "home_assistant_entities")

    # Not linked yet: the editor's own.
    assert before["suggestions"]["source"] == "editor"
    assert [e["source"] for e in before["items"]] == ["editor"]
    assert len(asked) == 1
    assert after["suggestions"] == {
        "source": "home_assistant",
        "supported": True,
        "hints": {"state": "ok"},
        "error": None,
    }
    (entity,) = after["items"]
    assert (entity["name"], entity["source"], entity["unmatched"]) == (
        "Kitchen Ceiling",
        "home_assistant",
        ["InfoOnOff"],
    )
    assert entity["function_id"] == function_id


async def test_entities_follow_their_functions_time_server_and_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, service, link = _server(tmp_path, monkeypatch)
    # Home Assistant's entities (the knx part of their configuration) by entity id.
    configs: dict[str, dict[str, Any]] = {}
    links: dict[str, str] = {}
    asked: list[dict[str, Any]] = []
    served: dict[str, Any] = {"time": None, "date": None, "datetime": None}

    def state() -> list[dict[str, Any]]:
        return [
            {"type": "entity_links", "links": dict(links), "configs": dict(configs)},
            {
                "type": "knx",
                "loaded": True,
                "project": service.knx_project,
                "time_server": dict(served),
                "keyring_refused": None,
            },
        ]

    def send(message: dict[str, Any]) -> bool:
        kind = message["type"]
        asked.append(message)
        answer: dict[str, Any] = {
            "type": "result",
            "id": message.get("id"),
            "error": None,
        }
        if kind == "check_entities":
            answer["checks"] = {e["key"]: None for e in message["entities"]}
        elif kind == "create_entities":
            for entity in message["entities"]:
                entity_id = f"{entity['platform']}.{entity['name'].lower()}"
                links[entity["key"]] = entity_id
                configs[entity_id] = entity["knx"]
            answer["created"] = {e["key"]: links[e["key"]] for e in message["entities"]}
        elif kind == "update_entities":
            for entity in message["entities"]:
                configs[links[entity["key"]]] = entity["knx"]
            answer["updated"] = [e["key"] for e in message["entities"]]
        elif kind == "delete_entities":
            for key in message["keys"]:
                configs.pop(links.pop(key))
            answer["removed"] = message["keys"]
        elif kind == "set_time_server":
            served.update(message["addresses"])
        elif kind == "set_keyring":
            assert message["keyring"] and message["password"]
        else:
            return _Link.send(link, message)
        link.inbox += [*state(), answer]
        return True

    monkeypatch.setattr(link, "send", send)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        (house,) = (await _data(client, "project_spaces"))["items"]
        room = await _data(
            client,
            "project_create_space",
            space_type="Room",
            name="Hall",
            parent_id=house["id"],
        )
        ids = {}
        for address, dpt in (
            ("1/1/1", "1.001"),
            ("1/1/2", "1.001"),
            ("0/0/1", "10.001"),
        ):
            ga = await _data(
                client,
                "project_create_group_address",
                address=address,
                name=address,
                dpt=dpt,
            )
            ids[address] = ga["group_address_id"]
        function = await _data(
            client,
            "project_create_function",
            space_id=room["space_id"],
            name="Socket",
            function_type="FT-10",
        )
        added = await _data(
            client,
            "project_add_function_group_address",
            function_id=function["function_id"],
            group_address_id=ids["1/1/1"],
            role="SwitchOnOff",
        )
        await _data(client, "home_assistant_create_entities")

        # The function gets another switching address: its entity follows.
        await _data(
            client, "project_remove_function_group_address", link_id=added["link_id"]
        )
        await _data(
            client,
            "project_add_function_group_address",
            function_id=function["function_id"],
            group_address_id=ids["1/1/2"],
            role="SwitchOnOff",
        )
        rows = (await _data(client, "home_assistant_entities"))["items"]
        assert [(r["state"], r["unclear"]) for r in rows] == [("changed", "link")]
        # Its main address changed: it could be another function's entity.
        with pytest.raises(Exception, match="pass the function_ids of the unclear"):
            await client.call_tool("home_assistant_update_entities", {})
        assert configs["switch.socket"]["ga_switch"]["write"] == "1/1/1"
        # It exists already: creating it is not what helps, with its id or without.
        for chosen in ({}, {"function_ids": [function["function_id"]]}):
            with pytest.raises(Exception, match="nothing to create") as refused:
                await client.call_tool("home_assistant_create_entities", chosen)
            assert "home_assistant_update_entities" in str(refused.value)
            assert "pass the function_ids" not in str(refused.value)
        rows = (
            await _data(
                client,
                "home_assistant_update_entities",
                function_ids=[function["function_id"]],
            )
        )["items"]
        assert [r["state"] for r in rows] == ["created"]
        assert configs["switch.socket"]["ga_switch"]["write"] == "1/1/2"

        # The function is removed: its entity can go.
        await _data(
            client, "project_remove_function", function_id=function["function_id"]
        )
        orphans = await _data(client, "home_assistant_orphan_entities")
        assert orphans["items"] == [{"entity_id": "switch.socket", "functions": []}]
        left = await _data(
            client, "home_assistant_remove_entities", entity_ids=["switch.socket"]
        )
        assert left["count"] == 0
        assert configs == {}

        result = await _data(
            client, "home_assistant_set_time_server", time_address="0/0/1"
        )
        assert result == {"time": "0/0/1", "date": None, "datetime": None}
        assert await _data(client, "home_assistant_send_keys") == {"sent": True}
        assert asked[-1]["type"] == "set_keyring"


async def test_the_project_model_holds_a_comment_with_an_emoji(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, _service, _link = _server(tmp_path, monkeypatch)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        lamp = await _data(
            client, "project_create_group_address", address="1/1/1", name="Lamp"
        )
        await _data(
            client,
            "project_set_comment",
            kind="group_address",
            element_id=lamp["group_address_id"],
            text="Lamp \U0001f600",
        )

        addresses = await _data(
            client, "home_assistant_project_model", section="group_addresses"
        )

        comment = addresses["group_addresses"]["1/1/1"]["comment"]
        assert comment.strip() == "Lamp \U0001f600"


async def test_the_project_model_holds_the_trades(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, _service, _link = _server(tmp_path, monkeypatch)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        top = await _data(client, "project_create_trade", name="Lighting")
        await _data(client, "project_create_trade", name="Indoor", parent_id=top["id"])

        overview = await _data(client, "home_assistant_project_model")
        trades = await _data(client, "home_assistant_project_model", section="trades")
        with pytest.raises(Exception, match="unknown section"):
            await client.call_tool("home_assistant_project_model", {"section": "x"})

    assert overview["counts"]["trades"] == 1
    assert overview["info"]["xknxproject_version"].startswith("3.12.")
    (lighting,) = trades["trades"]
    assert lighting["name"] == "Lighting"
    assert [t["name"] for t in lighting["trades"]] == ["Indoor"]


async def test_the_project_model_has_the_format_home_assistant_takes_after_the_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.app.plugins.project.project_model import ProjectModelSnapshot

    mcp, service, _link = _server(tmp_path, monkeypatch)
    service.xknxproject_version = "3.12.0"
    build = ProjectModelSnapshot.build

    def reconnect_during_build(
        snapshot: ProjectModelSnapshot, cancel: threading.Event
    ) -> Any:
        built = build(snapshot, cancel)
        service.xknxproject_version = "3.9.0"
        return built

    monkeypatch.setattr(ProjectModelSnapshot, "build", reconnect_during_build)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        model = await _data(client, "home_assistant_project_model", section="info")

    assert model["info"]["xknxproject_version"] == "3.9.0"


@not_on_windows
@pytest.mark.parametrize("how", HOW)
async def test_the_project_model_is_that_of_the_open_project_without_its_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, how: str
) -> None:
    mcp, _service, _link = _server(tmp_path, monkeypatch)
    path = tmp_path / "p.xknx"
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(path))
        before = await _data(client, "home_assistant_project_model", section="info")
        take_file(path, how)
        after = await _data(client, "home_assistant_project_model", section="info")

    assert after["info"] == before["info"]


@pytest.mark.parametrize(("edits", "builds"), [(1, 2), (2, 2)])
async def test_the_project_model_is_built_once_more_after_an_edit_during_the_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, edits: int, builds: int
) -> None:
    from xknxeditor.app.plugins.project.project_model import ProjectModelSnapshot

    mcp, service, _link = _server(tmp_path, monkeypatch)
    project = service._project  # pyright: ignore[reportPrivateUsage]
    build = ProjectModelSnapshot.build
    calls: list[int] = []

    def edited_during_build(
        snapshot: ProjectModelSnapshot, cancel: threading.Event
    ) -> Any:
        calls.append(1)
        built = build(snapshot, cancel)
        if len(calls) <= edits:
            project._version += 1  # pyright: ignore[reportPrivateUsage]
        return built

    monkeypatch.setattr(ProjectModelSnapshot, "build", edited_during_build)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        if edits < builds:
            model = await _data(client, "home_assistant_project_model", section="info")
            assert "xknxproject_version" in model["info"]
        else:
            with pytest.raises(
                Exception, match="changed while its data was being built"
            ):
                await client.call_tool(
                    "home_assistant_project_model", {"section": "info"}
                )

    assert len(calls) == builds


async def test_the_group_addresses_a_tunnel_lacks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with_tunnels(monkeypatch)
    _with_filter_table(monkeypatch)
    lines = _two_lines(tmp_path)
    mcp, service, link = _server(tmp_path, monkeypatch)
    project = service._project
    _as_coupler(project._catalog)
    project.open(lines.path)
    project.set_additional_address(lines.inside, 1, "1.1.251")
    tool = "home_assistant_suggest_tunnel_group_addresses"
    tunnel = {"device_address": "1.1.5", "interface": "1.1.251"}
    async with Client(mcp) as client:
        with pytest.raises(Exception, match="not reported any group address"):
            await client.call_tool(tool, tunnel)

        users = [{"kind": "entity", "entity_id": "light.garden"}]
        service.usage = {
            0x0801: GroupAddressUsage(),
            0x0803: GroupAddressUsage(users=tuple(users)),
            0x0A01: GroupAddressUsage(),
        }
        cursor = project.cursor
        found = await _data(client, tool, **tunnel)
        ids = {g.address: g.id for g in project.group_addresses}
        assert found["items"] == [
            {
                "group_address_id": ids["1/0/1"],
                "group_address": "1/0/1",
                "name": "Shared",
                "used_by": [],
            },
            {
                "group_address_id": ids["1/0/3"],
                "group_address": "1/0/3",
                "name": "Outside",
                "used_by": ["light.garden"],
            },
        ]
        assert (found["count"], found["not_in_project"]) == (2, 1)
        assert [(c["address"], c["before"], c["after"]) for c in found["couplers"]] == [
            ("1.1.0", 1, 2)
        ]
        assert project.cursor == cursor

        await _data(
            client,
            "project_change_bus_interface_group_addresses",
            **tunnel,
            action="add",
            group_address_ids=[i["group_address_id"] for i in found["items"]],
        )
        assert (await _data(client, tool, **tunnel))["items"] == []

        with pytest.raises(Exception, match="no tunnel but USB"):
            await client.call_tool(tool, {**tunnel, "interface": "BI-0"})
        link.connected = False
        with pytest.raises(Exception, match="not connected"):
            await client.call_tool(tool, tunnel)
    project.close()


def _reconnects(link: _Link, kind: str) -> Callable[[dict[str, Any]], bool]:
    """The integration connects again when it gets a ``kind`` request, which is lost."""

    def send(message: dict[str, Any]) -> bool:
        if message["type"] != kind:
            return _Link.send(link, message)
        link.generation += 1
        link.inbox = [{"type": "knx", "loaded": True, "project": None}]
        return True

    return send


async def _room_with_a_socket(client: Client) -> dict[str, int]:
    """A room with a socket, which becomes a switch."""
    (house,) = (await _data(client, "project_spaces"))["items"]
    room = await _data(
        client,
        "project_create_space",
        space_type="Room",
        name="Hall",
        parent_id=house["id"],
    )
    ga = await _data(
        client, "project_create_group_address", address="1/1/1", name="S", dpt="1.001"
    )
    function = await _data(
        client,
        "project_create_function",
        space_id=room["space_id"],
        name="Socket",
        function_type="FT-10",
    )
    await _data(
        client,
        "project_add_function_group_address",
        function_id=function["function_id"],
        group_address_id=ga["group_address_id"],
        role="SwitchOnOff",
    )
    return {"space_id": room["space_id"], "function_id": function["function_id"]}


@pytest.mark.parametrize(
    ("tool", "kind"),
    [
        ("home_assistant_use_project", "set_project"),
        ("home_assistant_load_telegrams", "telegram_history"),
        ("home_assistant_apply_areas", "apply_areas"),
        ("home_assistant_entities", "check_entities"),
        ("home_assistant_create_entities", "create_entities"),
        ("home_assistant_set_time_server", "set_time_server"),
        ("home_assistant_send_keys", "set_keyring"),
    ],
)
async def test_a_request_lost_with_the_connection_is_no_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, tool: str, kind: str
) -> None:
    mcp, service, link = _server(tmp_path, monkeypatch)
    lose = _reconnects(link, kind)

    def send(message: dict[str, Any]) -> bool:
        if message["type"] == "check_entities" and kind != "check_entities":
            checks = {e["key"]: None for e in message["entities"]}
            link.inbox.append({"type": "result", "id": message["id"], "checks": checks})
            return True
        return lose(message)

    monkeypatch.setattr(link, "send", send)

    def window(_value: object) -> None:
        pass

    service.on_history = service.on_areas_applied = window
    service.on_entities_created = window
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _room_with_a_socket(client)
        with pytest.raises(Exception, match="connection to Home Assistant was lost"):
            await client.call_tool(tool, {})
    # The window listens again.
    assert service.on_history is window
    assert service.on_areas_applied is window
    assert service.on_entities_created is window


async def test_a_busy_project_only_delays_the_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx_holder: list[Any] = []
    build = _build_ctx

    def kept(path: Path) -> Any:
        ctx_holder.append(build(path))
        return ctx_holder[-1]

    monkeypatch.setattr(f"{__name__}._build_ctx", kept)
    mcp, service, link = _server(tmp_path, monkeypatch)
    (ctx,) = ctx_holder
    run_locked, asked = ctx.run_locked, 0

    def busy_once(fn: Callable[[], Any], **options: Any) -> Any:
        nonlocal asked
        asked += 1
        # The request is the first call, the first look for its answer the second one.
        if asked == 2:
            raise ProjectBusyError("project busy")
        return run_locked(fn, **options)

    monkeypatch.setattr(tools.time, "sleep", lambda _s: run_locked(service.poll))
    async with Client(mcp) as client:
        monkeypatch.setattr(ctx, "run_locked", busy_once)
        assert await _data(client, "home_assistant_load_telegrams") == {"loaded": 2}
    assert asked == 3
    assert link.inbox == []


async def test_home_assistant_that_does_not_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, service, link = _server(tmp_path, monkeypatch)
    monkeypatch.setattr(link, "send", lambda _message: True)
    now = iter(range(0, 10_000, 50))
    clock = SimpleNamespace(
        monotonic=lambda: float(next(now)), sleep=lambda _seconds: service.poll()
    )
    monkeypatch.setattr(tools, "time", clock)
    async with Client(mcp) as client:
        with pytest.raises(Exception, match="did not answer in time"):
            await client.call_tool("home_assistant_load_telegrams", {})
        # The first request is open still.
        with pytest.raises(Exception, match="cannot be asked now"):
            await client.call_tool("home_assistant_load_telegrams", {})
    assert service.on_history is None


async def test_what_home_assistant_refuses_is_told(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, service, link = _server(tmp_path, monkeypatch)
    refused: dict[str, Any] = {}

    def send(message: dict[str, Any]) -> bool:
        answer = {"type": "result", "id": message["id"], "error": None}
        if message["type"] == "check_entities":
            answer["checks"] = {e["key"]: None for e in message["entities"]}
        elif message["type"] == "create_entities" and "errors" in refused:
            answer["errors"] = {e["key"]: "taken" for e in message["entities"]}
        else:
            answer["error"] = "not allowed"
        link.inbox.append(answer)
        return True

    monkeypatch.setattr(link, "send", send)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _room_with_a_socket(client)
        for tool in (
            "home_assistant_apply_areas",
            "home_assistant_create_entities",
            "home_assistant_set_time_server",
            "home_assistant_send_keys",
        ):
            with pytest.raises(Exception, match="not allowed"):
                await client.call_tool(tool, {})
        refused["errors"] = True
        result = await _data(client, "home_assistant_create_entities")
        assert result["created"] == 0
        assert [(i["state"], i["reason"]) for i in result["items"]] == [
            ("new", "taken")
        ]
        # Not connected: not the error of the request before.
        link.connected = False
        link.generation += 1
        service.poll()
        for tool in ("home_assistant_set_time_server", "home_assistant_send_keys"):
            with pytest.raises(Exception, match="cannot be asked now"):
                await client.call_tool(tool, {})
        with pytest.raises(Exception, match="is not connected"):
            await client.call_tool("home_assistant_entities", {})
        with pytest.raises(Exception, match="not set up or not connected"):
            await client.call_tool("home_assistant_time_server", {})
    assert service.request_error is None


async def test_what_is_not_offered_is_refused_and_nothing_is_done(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, service, link = _server(tmp_path, monkeypatch)
    sent: list[str] = []

    def send(message: dict[str, Any]) -> bool:
        if message["type"] == "check_entities":
            checks = {e["key"]: None for e in message["entities"]}
            link.inbox.append({"type": "result", "id": message["id"], "checks": checks})
        else:
            sent.append(message["type"])
        return True

    monkeypatch.setattr(link, "send", send)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        ids = await _room_with_a_socket(client)
        guid = service.project_guid()
        link.inbox += [
            {
                "type": "areas",
                "floors": [],
                "areas": [{"area_id": "bath", "name": "Bad", "floor_id": None}],
                "links": {},
            },
            {
                "type": "entity_links",
                "links": {f"{guid}:function:999": "light.gone"},
                "configs": {},
            },
        ]
        service.poll()
        service.usage = {0x0A03: GroupAddressUsage(sends=True)}
        project = service._project  # pyright: ignore[reportPrivateUsage]
        before = project.history()
        for tool, args, match in (
            ("apply_areas", {"space_ids": [ids["space_id"], 999]}, "space_id: 999"),
            ("add_spaces", {"ha_ids": ["bath", "attic"]}, "attic"),
            ("add_group_addresses", {"group_addresses": ["1/2/3", "9/9/9"]}, "9/9/9"),
            (
                "create_entities",
                {"function_ids": [ids["function_id"], 999]},
                "function_id: 999",
            ),
            ("update_entities", {"function_ids": [999]}, "function_id: 999"),
            ("update_entities", {}, "nothing to update"),
            (
                "remove_entities",
                {"entity_ids": ["light.gone", "light.mine"]},
                "removed function: light.mine$",
            ),
            ("remove_entities", {"entity_ids": []}, "at least one"),
        ):
            with pytest.raises(Exception, match=match):
                await client.call_tool(f"home_assistant_{tool}", args)
        assert sent == []
        assert project.history() == before
        # What is offered is taken, in one undo step.
        added = await _data(
            client, "home_assistant_add_group_addresses", group_addresses=["1/2/3"]
        )
        assert (added["added"], added["items"]) == (1, [])
        assert len(project.history()) == len(before) + 1


async def test_a_check_home_assistant_refuses_ends_at_once_and_is_repeated(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, _service, link = _server(tmp_path, monkeypatch)
    answers: list[dict[str, Any]] = [{"error": "KNX not loaded"}, {"error": None}]
    asked: list[dict[str, Any]] = []

    def send(message: dict[str, Any]) -> bool:
        asked.append(message)
        answer = answers.pop(0) if answers else {}
        if not answer:
            answer["checks"] = {e["key"]: None for e in message["entities"]}
        link.inbox.append({"type": "result", "id": message["id"], **answer})
        return True

    monkeypatch.setattr(link, "send", send)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _room_with_a_socket(client)
        for tool, reason in (
            ("home_assistant_entities", "KNX not loaded"),
            ("home_assistant_create_entities", "no verdict"),
        ):
            with pytest.raises(
                Exception, match=f"did not check the entities: {reason}"
            ):
                await client.call_tool(tool, {})
        result = await _data(client, "home_assistant_entities")
        assert [item["state"] for item in result["items"]] == ["new"]
    assert len(asked) == 3


def _floors(*names: str) -> dict[str, Any]:
    floors = [{"floor_id": n.lower(), "name": n, "level": None} for n in names]
    return {"type": "areas", "floors": floors, "areas": [], "links": {}}


async def test_floors_added_one_after_the_other_are_all_linked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, service, link = _server(tmp_path, monkeypatch)
    applied = _takes_areas(link, monkeypatch)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        # With two buildings, a floor is named with its building's in front.
        await _data(client, "project_create_space", space_type="Building", name="B")
        link.inbox.append(_floors("EG", "OG"))
        service.poll()
        revision = (await _data(client, "project_status"))["project_revision"]
        first = await _data(
            client,
            "home_assistant_add_spaces",
            ha_ids=["eg"],
            expected_project_revision=revision,
        )
        assert (first["added"], first["linked"]) == (1, True)
        assert [item["ha_id"] for item in first["items"]] == ["og"]
        second = await _data(client, "home_assistant_add_spaces", ha_ids=["og"])
        assert (second["added"], second["linked"]) == (1, True)
    assert [f["floor_id"] for m in applied for f in m["floors"]] == ["eg", "og"]


async def test_floors_are_not_added_while_earlier_ones_are_being_linked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, service, link = _server(tmp_path, monkeypatch)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        link.inbox.append(_floors("EG", "OG"))
        service.poll()
        # The window's button; the integration has not answered yet.
        eg, og = service.spaces_to_add()
        assert service.add_spaces([eg]) == 1
        assert service.areas_applying
        with pytest.raises(Exception, match="nothing added"):
            await client.call_tool("home_assistant_add_spaces", {})
        assert service.add_spaces([og]) == 0
        (house,) = (await _data(client, "project_spaces"))["items"]
        assert [f["name"] for f in house["children"]] == ["EG"]


async def test_floors_that_were_added_but_not_linked_say_why(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mcp, service, link = _server(tmp_path, monkeypatch)
    async with Client(mcp) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))

        async def add(floor: str) -> tuple[int, bool, str]:
            link.inbox.append(_floors("EG", "OG", "DG"))
            service.poll()
            result = await _data(
                client, "home_assistant_add_spaces", ha_ids=[floor.lower()]
            )
            return result["added"], result["linked"], result["link_error"]

        _takes_areas(link, monkeypatch, error="registry is read-only")
        assert await add("EG") == (1, False, "registry is read-only")
        # The connection is lost before the answer, or already when it is asked.
        monkeypatch.setattr(link, "send", _reconnects(link, "apply_areas"))
        added, linked, reason = await add("OG")
        assert (added, linked) == (1, False) and "connection" in reason
        monkeypatch.setattr(link, "send", lambda _message: False)
        added, linked, reason = await add("DG")
        assert (added, linked) == (1, False) and "not connected" in reason

        link.connected = False
        link.generation += 1
        service.poll()
        with pytest.raises(Exception, match="not connected"):
            await client.call_tool("home_assistant_add_spaces", {})
        status = await _data(client, "home_assistant_status")
        assert (status["knx_loaded"], status["project_in_home_assistant"]) == (
            False,
            None,
        )
