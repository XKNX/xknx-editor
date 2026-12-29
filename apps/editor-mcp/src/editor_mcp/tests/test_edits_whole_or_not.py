"""The tools of ``details``, ``structure`` and ``home_assistant``: each does what its description
says in one undo step, or refuses and changes nothing."""

from __future__ import annotations

import threading
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client, FastMCP

from editor_mcp.context import RegisterTools
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _FIXTURE, _all_tools_ctx, _build_ctx, _data
from editor_mcp.tools import details, home_assistant, structure
from editor_mcp.tools.project import register_project_model
from xknxeditor.app.plugins.project.service import ProjectService

_needs_fixture = pytest.mark.skipif(
    not _FIXTURE.exists(), reason="knxprod fixture missing"
)
_TEXT = "Küche & Flur 日本 💡\nsecond line\n\n\ttab {\\b no RTF} <b>"
_NO_ID = 999_999


@dataclass
class _House:
    """A project with one element of each kind, and the ids of them."""

    client: Client[Any]
    project: ProjectService
    catalog_lock: Any
    ids: dict[str, Any]

    async def call(self, tool: str, /, **args: Any) -> Any:
        return await _data(self.client, tool, **args)

    async def state(self) -> dict[str, Any]:
        """All these tools can change, and the undo history."""
        ids = self.ids
        read: dict[str, Any] = {}
        for tool in (
            "project_info",
            "project_topology",
            "project_spaces",
            "project_trades",
            "project_list_devices",
            "project_list_group_addresses",
            "project_list_links",
            "project_get_backbone",
        ):
            read[tool] = await self.call(tool)
        read["project_info"].pop("last_modified")
        for device in read["project_list_devices"]["items"]:
            node_id = device["node_id"]
            read[f"objects {node_id}"] = await self.call(
                "project_list_com_objects", node_id=node_id
            )
        for kind in ("project", "area", "line", "space", "function", "trade"):
            element_id = ids.get(kind, 0)
            read[f"comment {kind}"] = self.project.comment(kind, element_id)
            read[f"status {kind}"] = self.project.completion_status(kind, element_id)
        for kind in ("segment", "group_range", "group_address", "function", "trade"):
            read[f"details {kind}"] = self.project.element_details(kind, ids[kind])
        read["device comment"] = self.project.comment("device", ids["device"])
        read["device status"] = self.project.completion_status("device", ids["device"])
        read["groups"] = self.project.get_group_range_tree()
        history = [entry.display_text for entry in self.project.history()]
        read["history"] = (history, self.project.cursor)
        return read

    async def refused(self, tool: str, match: str, **args: Any) -> None:
        """The call is refused with a message like ``match`` and changes nothing."""
        before = await self.state()
        with pytest.raises(Exception, match=match):
            await self.client.call_tool(tool, args)
        assert await self.state() == before, (tool, args)

    async def one_step(self, tool: str, **args: Any) -> Any:
        """The result of the call, which has to change the project in one undo step."""
        before = await self.state()
        result = await self.call(tool, **args)
        after = await self.state()
        assert {k: v for k, v in after.items() if k != "history"} != {
            k: v for k, v in before.items() if k != "history"
        }, (tool, args)
        await self.call("project_undo")
        undone = await self.state()
        for part, value in before.items():
            if part != "history":
                assert undone[part] == value, (tool, args, part)
        await self.call("project_redo")
        return result


@asynccontextmanager
async def _house(tmp_path: Path) -> AsyncIterator[_House]:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    async with Client(build_server(ctx)) as client:
        house = _House(client, project, ctx.api.catalog.io_lock, {})
        ids, call = house.ids, house.call
        await call("project_new", path=str(tmp_path / "p.xknx"))
        await call("catalog_import_product", path=str(_FIXTURE))
        product = (await call("catalog_list_products"))["items"][0]["product_ref_id"]
        for name in ("device", "other_device"):
            added = await call("project_add_device", product_ref_id=product)
            ids[name] = added["node_id"]
        areas = (await call("project_topology"))["items"]
        area = next(a for a in areas if a["lines"] and a["area_number"] == 1)
        ids["area"], ids["line"] = area["id"], area["lines"][-1]["id"]
        ids["segment"] = (await call("project_add_segment", line_id=ids["line"]))["id"]
        building = (await call("project_spaces"))["items"][0]["id"]
        for name in ("space", "other_space"):
            ids[name] = (
                await call(
                    "project_create_space",
                    space_type="Room",
                    name=name,
                    parent_id=building,
                )
            )["space_id"]
        ids["trade"] = (await call("project_create_trade", name="Electric"))["id"]
        ids["function"] = (
            await call("project_create_function", space_id=ids["space"], name="Lamp")
        )["function_id"]
        ids["main"] = (await call("project_create_group_range", name="Lights"))[
            "group_range_id"
        ]
        ids["group_range"] = (
            await call("project_create_group_range", parent_id=ids["main"])
        )["group_range_id"]
        ids["group_address"] = (
            await call("project_add_group_addresses", group_range_id=ids["group_range"])
        )["group_address_ids"][0]
        objects = (await call("project_list_com_objects", node_id=ids["device"]))[
            "items"
        ]
        ids["object"] = next(o["ref_id"] for o in objects if o["linkable"])
        await call(
            "project_link_com_object",
            node_id=ids["device"],
            com_object_ref_id=ids["object"],
            group_address_id=ids["group_address"],
        )
        ids["link"] = (
            await call(
                "project_add_function_group_address",
                function_id=ids["function"],
                group_address_id=ids["group_address"],
                role="SwitchOnOff",
            )
        )["link_id"]
        try:
            yield house
        finally:
            project.close()


@_needs_fixture
async def test_each_edit_is_one_undo_step_and_returns_the_fields_described(
    tmp_path: Path,
) -> None:
    async with _house(tmp_path) as house:
        ids = house.ids
        device = {"node_id": ids["device"]}
        element = {"kind", "element_id", "type", "name", "description"}
        comment = {"kind", "element_id", "field", "text", "paragraphs"}
        group_object = {
            *("ref_id", "db_id", "linkable", "name", "number", "dpt", "dpt_name"),
            *("object_size", "flags", "locked_flags", "description", "priority"),
        }
        copied = {"node_ids", "new_ip_addresses", "not_copied"}
        backbone = {
            *("area_id", "name", "description", "status", "medium", "latency_ms"),
            *("multicast_address", "security", "bus_connection"),
            *("configured_connections", "found_interfaces"),
        }
        cases: list[tuple[str, dict[str, Any], set[str]]] = [
            (
                "project_set_backbone",
                {"latency_ms": 4000, "multicast_address": "224.0.23.50"},
                backbone,
            ),
            (
                "project_set_com_objects_priority",
                {
                    **device,
                    "com_object_ref_ids": [ids["object"]],
                    "priority": "Alert",
                },
                {"node_id", "changed"},
            ),
            (
                "project_set_com_object_properties",
                {
                    **device,
                    "com_object_ref_id": ids["object"],
                    "description": "Hall",
                    "priority": "High",
                    "datapoint_type": "1.001",
                },
                group_object,
            ),
            ("project_set_name", {"name": "House"}, {"name"}),
            ("project_set_code_page", {"code_page": "utf-8"}, {"code_page", "name"}),
            (
                "project_copy_device",
                {**device, "count": 2, "include_links": True},
                copied,
            ),
            (
                "project_copy_device_configuration",
                {
                    "source_node_id": ids["device"],
                    "target_node_ids": [ids["other_device"]],
                },
                {"items", "count"},
            ),
            (
                "project_paste_special",
                {
                    "kind": "function",
                    "target_kind": "space",
                    "target_id": ids["other_space"],
                    "ids": [ids["function"]],
                    "copies": 2,
                },
                {"created", "label", "new_ip_addresses", "not_copied"},
            ),
            (
                "project_create_function",
                {"space_id": ids["space"], "count": 3},
                {"function_id", "function_ids", "space_id", "name", "function_type"},
            ),
            (
                "project_set_function_type",
                {"function_id": ids["function"], "function_type": "FT-7"},
                {"function_id", "function_type"},
            ),
            (
                "project_move_function",
                {"function_id": ids["function"], "space_id": ids["other_space"]},
                {"function_id", "space_id"},
            ),
            (
                "project_create_group_range",
                {"count": 3},
                {"group_range_id", "group_range_ids", "type", "address", "name"},
            ),
            (
                "project_add_group_addresses",
                {
                    "group_range_id": ids["group_range"],
                    "count": 3,
                    "function_id": ids["function"],
                    "role": "MoveUpDown",
                },
                {"group_address_ids", "addresses"},
            ),
            (
                "project_add_function_group_address",
                {"function_id": ids["function"], "group_address": "0/0/1"},
                {"link_id", "function_id", "group_address_id", "role"},
            ),
            (
                "project_set_function_group_address_role",
                {"link_id": ids["link"], "role": "WindAlarm"},
                {
                    "link_id",
                    "function_id",
                    "group_address_id",
                    "role",
                    "effective_role",
                },
            ),
            (
                "project_remove_function_group_address",
                {"link_id": ids["link"]},
                {"status", "link_id"},
            ),
            *(
                (
                    "project_set_comment",
                    {"kind": kind, "element_id": ids.get(kind, 0), "text": "Note"},
                    comment,
                )
                for kind in ("project", "device", "area", "space", "function", "trade")
            ),
            *(
                (
                    "project_set_description",
                    {"kind": kind, "element_id": ids[kind], "description": "Note"},
                    {"kind", "element_id", "description"},
                )
                for kind in (
                    *("area", "line", "segment", "group_range", "group_address"),
                    *("space", "function", "trade"),
                )
            ),
            *(
                (
                    "project_set_status",
                    {"kind": kind, "status": "Tested"}
                    | ({} if kind == "project" else {"element_id": ids[kind]}),
                    {"kind", "element_id", "status"},
                )
                for kind in (
                    *("project", "area", "line", "segment", "device"),
                    *("space", "function", "trade"),
                )
            ),
            (
                "project_set_number",
                {"kind": "space", "element_id": ids["space"], "number": "0.12"},
                {"kind", "element_id", "number"},
            ),
            *(
                (
                    "project_set_number",
                    {"kind": kind, "element_id": ids[kind], "number": number},
                    element | {"address", "number", "number_editable"},
                )
                for kind, number in (
                    ("area", "5"),
                    ("line", "7"),
                    ("group_range", "6"),
                    ("group_address", "0/6/9"),
                )
            ),
            # Last, what removes the elements.
            (
                "project_remove_function",
                {"function_id": ids["function"]},
                {"status", "function_id"},
            ),
            (
                "project_remove_group_range",
                {"group_range_id": ids["main"]},
                {"status", "group_range_id"},
            ),
            ("project_remove_device", device, {"status", "node_id"}),
        ]
        for tool, args, fields in cases:
            result = await house.one_step(tool, **args)
            assert set(result) >= fields, tool
        edits = {
            t.name
            for module in (details, structure)
            for t in await _tools(module.register, tmp_path / module.__name__)
            if not t.annotations.read_only_hint
        }
        # It needs a Powerline device: test_powertool_generic.py.
        edits.remove("project_set_com_object_acknowledgement")
        # It needs an actuator that is linked: test_function_suggestions.py.
        edits.remove("project_accept_suggested_functions")
        # It needs a preview: test_function_preview.py.
        edits.remove("project_apply_function_preview")
        # It needs a changed parameter: test_structure.py.
        edits.remove("project_reset_parameters")
        assert {tool for tool, _args, _fields in cases} == edits


@_needs_fixture
async def test_a_refused_call_changes_nothing(tmp_path: Path) -> None:
    async with _house(tmp_path) as house:
        ids = house.ids
        device = {"node_id": ids["device"]}
        refused = house.refused

        # What comes first is valid, what comes after it is not.
        for bad, match in (
            ({"multicast_address": "1.2.3.4"}, "multicast address"),
            ({"bus_connection": "nowhere"}, "bus_connection must be"),
            ({"security": "On"}, "password"),
        ):
            await refused(
                "project_set_backbone",
                match,
                **{"medium": "IP", "latency_ms": 8000, **bad},
            )
        await refused(
            "project_set_com_object_properties",
            "unrecognized datapoint type",
            **device,
            com_object_ref_id=ids["object"],
            priority="High",
            description="Hall",
            datapoint_type="nothing",
        )
        await refused("project_create_group_range", "all numbers are", count=33)
        await house.call("project_add_segment", line_id=ids["line"], count=100)
        await refused(
            "project_add_segment", "maximum number", line_id=ids["line"], count=100
        )
        await refused(
            "project_create_group_range",
            "all numbers are",
            parent_id=ids["main"],
            count=8,
        )
        for _ in range(2):
            await house.call(
                "project_add_group_addresses",
                group_range_id=ids["group_range"],
                count=100,
            )
        await refused(
            "project_add_group_addresses",
            "limit",
            group_range_id=ids["group_range"],
            count=100,
            function_id=ids["function"],
        )
        await refused(
            "project_copy_device_configuration",
            "no device with node_id",
            source_node_id=ids["device"],
            target_node_ids=[ids["other_device"], _NO_ID],
        )
        await refused(
            "project_paste_special",
            "no such element",
            kind="function",
            target_kind="space",
            target_id=ids["space"],
            ids=[ids["function"], _NO_ID],
        )


@_needs_fixture
async def test_unknown_ids_both_ids_and_none_are_refused(tmp_path: Path) -> None:
    async with _house(tmp_path) as house:
        ids, refused = house.ids, house.refused
        address = next(
            d.individual_address
            for d in house.project.devices
            if d.node_id == ids["device"]
        )
        by_device: dict[str, dict[str, Any]] = {
            "project_remove_device": {},
            "project_copy_device": {},
            "coupler_filter_table": {},
            "project_set_com_object_properties": {
                "com_object_ref_id": ids["object"],
                "priority": "High",
            },
            "project_set_com_object_acknowledgement": {
                "com_object_ref_id": ids["object"],
                "enabled": True,
                "group_address_id": ids["group_address"],
            },
        }
        for tool, args in by_device.items():
            await refused(tool, "no device with node_id", node_id=_NO_ID, **args)
            await refused(tool, "no device with ind", device_address="9.9.9", **args)
            await refused(tool, "exactly one", **args)
            await refused(
                tool,
                "exactly one",
                node_id=ids["device"],
                device_address=address,
                **args,
            )
        for tool in ("project_list_links", "project_link_graph"):
            await refused(tool, "no device", node_id=_NO_ID)
            await refused(tool, "no group address", group_address_id=_NO_ID)
            await refused(
                tool,
                "exactly one",
                group_address_id=ids["group_address"],
                group_address="0/0/1",
            )
        function = {"function_id": ids["function"]}
        added = "project_add_function_group_address"
        await refused(added, "exactly one", **function)
        await refused(
            added,
            "exactly one",
            **function,
            group_address_id=ids["group_address"],
            group_address="0/0/1",
        )
        await refused(added, "no group address", **function, group_address="9/7/1")
        await refused(added, "no group address", **function, group_address_id=_NO_ID)

        nowhere: list[tuple[str, dict[str, Any]]] = [
            ("project_create_function", {"space_id": _NO_ID}),
            ("project_remove_function", {"function_id": _NO_ID}),
            (
                "project_move_function",
                {"function_id": _NO_ID, "space_id": ids["space"]},
            ),
            ("project_move_function", {**function, "space_id": _NO_ID}),
            (
                "project_set_function_type",
                {"function_id": _NO_ID, "function_type": "FT-0"},
            ),
            (added, {"function_id": _NO_ID, "group_address": "0/0/1"}),
            ("project_set_function_group_address_role", {"link_id": _NO_ID}),
            ("project_remove_function_group_address", {"link_id": _NO_ID}),
            ("project_create_group_range", {"parent_id": _NO_ID}),
            # A middle group holds no groups, a main group no group addresses.
            ("project_create_group_range", {"parent_id": ids["group_range"]}),
            ("project_add_group_addresses", {"group_range_id": ids["main"]}),
            ("project_add_group_addresses", {"group_range_id": _NO_ID}),
            (
                "project_add_group_addresses",
                {"group_range_id": ids["group_range"], "function_id": _NO_ID},
            ),
            ("project_remove_group_range", {"group_range_id": _NO_ID}),
            ("project_link_graph", {"space_id": _NO_ID}),
            *(
                ("project_get_element", {"kind": kind, "element_id": _NO_ID})
                for kind in ("area", "line", "segment", "group_range", "function")
            ),
            *(
                ("project_set_number", {"kind": k, "element_id": _NO_ID, "number": "1"})
                for k in ("area", "line", "group_range", "group_address", "space")
            ),
            *(
                (
                    "project_set_description",
                    {"kind": kind, "element_id": _NO_ID, "description": "x"},
                )
                for kind in ("area", "segment", "group_address", "space", "trade")
            ),
            *(
                (tool, {"kind": kind, "element_id": _NO_ID, **more})
                for kind in ("area", "line", "segment", "space", "function", "trade")
                for tool, more in (
                    ("project_get_comment", {}),
                    ("project_set_comment", {"text": "x"}),
                    ("project_get_status", {}),
                    ("project_set_status", {"status": "Tested"}),
                )
            ),
        ]
        for tool, args in nowhere:
            await refused(tool, "(?i)no .*(id|added)|limit", **args)

        await refused("project_get_status", "pass the element_id", kind="line")
        await refused(
            "project_get_status",
            "only for kind device",
            kind="line",
            device_address="1.1.1",
        )
        await refused(
            "project_set_com_object_properties",
            "no com-object",
            node_id=ids["device"],
            com_object_ref_id="O-0",
            priority="High",
        )
        for tool, args in (
            ("project_create_function", {"space_id": ids["space"]}),
            ("project_create_group_range", {}),
            ("project_add_group_addresses", {"group_range_id": ids["group_range"]}),
            ("project_copy_device", {"node_id": ids["device"]}),
        ):
            for count in (0, 101):
                await refused(tool, "count must be 1 to 100", count=count, **args)
        await refused(
            "project_create_group_range", "only with count 1", number=3, count=2
        )
        await refused("project_create_group_range", "Free style only", capacity=10)
        sources = "project_copy_device_configuration"
        await refused(sources, "at least one target", source_node_id=ids["device"])
        await refused(sources, "exactly one", target_node_ids=[ids["other_device"]])
        paste = {"kind": "device", "target_kind": "space", "target_id": ids["space"]}
        await refused("project_paste_special", "pass ids", **paste)
        await refused("project_paste_special", "copies must", copies=0, **paste)
        await refused("project_paste_special", "start_with must", offset=-1, **paste)


@_needs_fixture
async def test_an_element_deleted_meanwhile_is_refused(tmp_path: Path) -> None:
    async with _house(tmp_path) as house:
        ids, call, refused = house.ids, house.call, house.refused
        await call("project_remove_device", node_id=ids["device"])
        await refused(
            "project_copy_device_configuration",
            "no device",
            source_node_id=ids["device"],
            target_node_ids=[ids["other_device"]],
        )
        comment = {"kind": "device", "element_id": ids["device"], "text": "x"}
        await refused("project_set_comment", "no device", **comment)
        await call("project_remove_group_range", group_range_id=ids["main"])
        await refused(
            "project_add_group_addresses",
            "no group with id",
            group_range_id=ids["group_range"],
        )
        await call("project_remove_space", space_id=ids["space"])
        # The function was in the space.
        await refused(
            "project_set_function_type",
            "no function",
            function_id=ids["function"],
            function_type="FT-0",
        )


@_needs_fixture
async def test_texts_come_back_as_they_were_set(tmp_path: Path) -> None:
    async with _house(tmp_path) as house:
        ids, call = house.ids, house.call
        for kind in ("project", "device", "area", "space", "function", "group_address"):
            element = {"kind": kind, "element_id": ids.get(kind, 0)}
            for text in (_TEXT, "{\\rtf1 not RTF}", "{\\rtf", "ends empty\n", "\n", ""):
                await call("project_set_comment", **element, text=text)
                read = await call("project_get_comment", **element)
                assert read["text"] == text, kind
        element = {"kind": "device", "element_id": ids["device"]}
        await call("project_set_comment", **element, text="a\r\nb\rc")
        assert (await call("project_get_comment", **element))["text"] == "a\nb\nc"

        paragraphs = [
            [{"text": "Fett 💡", "bold": True}, {"text": " {\\i} ü"}],
            [],
            [{"text": "both", "italic": True, "underline": True}],
        ]
        await call("project_set_comment", **element, paragraphs=paragraphs)
        assert (await call("project_get_comment", **element))[
            "paragraphs"
        ] == paragraphs
        await house.refused(
            "project_set_comment",
            "true or false",
            **element,
            paragraphs=[[{"text": "x", "bold": "no"}]],
        )

        for kind in ("area", "line", "segment", "group_range", "function", "trade"):
            element = {"kind": kind, "element_id": ids[kind]}
            await call("project_set_description", **element, description=_TEXT)
            read = await call("project_get_element", **element)
            assert read["description"] == _TEXT, kind
        await call(
            "project_set_description",
            kind="space",
            element_id=ids["space"],
            description=_TEXT,
        )
        space = house.project.find_space(ids["space"])
        assert space is not None and space.description == _TEXT
        changed = await call(
            "project_set_com_object_properties",
            node_id=ids["device"],
            com_object_ref_id=ids["object"],
            description=_TEXT,
        )
        assert changed["description"] == _TEXT
        objects = await call("project_list_com_objects", node_id=ids["device"])
        assert _TEXT in [o["description"] for o in objects["items"]]


@_needs_fixture
async def test_setting_what_is_set_already_is_no_undo_step(tmp_path: Path) -> None:
    async with _house(tmp_path) as house:
        ids, call = house.ids, house.call
        formatted = [[{"text": "a", "bold": True}, {"text": "b", "bold": True}]]
        cases: list[tuple[str, dict[str, Any]]] = [
            *(
                (
                    "project_set_description",
                    {"kind": kind, "element_id": ids[kind], "description": "x"},
                )
                for kind in ("space", "area", "function", "group_range")
            ),
            (
                "project_set_number",
                {"kind": "space", "element_id": ids["space"], "number": "1"},
            ),
            (
                "project_set_function_type",
                {"function_id": ids["function"], "function_type": "FT-6"},
            ),
            ("project_set_comment", {"kind": "project", "paragraphs": formatted}),
            ("project_set_status", {"kind": "project", "status": "Tested"}),
            ("project_set_name", {"name": "House"}),
            ("project_set_backbone", {"latency_ms": 1000}),
            (
                "project_rename_group_address",
                {"group_address_id": ids["group_address"], "name": "Hall"},
            ),
            (
                "project_rename_group_range",
                {"group_range_id": ids["group_range"], "name": "Spots"},
            ),
            (
                "project_rename_function",
                {"function_id": ids["function"], "name": "Spot"},
            ),
            ("project_rename_space", {"space_id": ids["space"], "name": "Hall"}),
            (
                "project_set_device_space",
                {"node_id": ids["device"], "space_id": ids["space"]},
            ),
            (
                "project_set_device_space",
                {"node_id": ids["device"], "space_id": None},
            ),
        ]
        # Stored without formatting, as older files have it.
        house.project.set_comment("area", ids["area"], "Old")
        before = await house.state()
        await call(
            "project_set_comment", kind="area", element_id=ids["area"], text="Old"
        )
        assert await house.state() == before
        for tool, args in cases:
            await call(tool, **args)
            before = await house.state()
            await call(tool, **args)
            assert await house.state() == before, (tool, args)


@_needs_fixture
async def test_an_element_named_twice_is_taken_once(tmp_path: Path) -> None:
    async with _house(tmp_path) as house:
        ids, call = house.ids, house.call
        target = house.project.find_device_by_node_id(ids["other_device"])
        assert target is not None
        pasted = await call(
            "project_copy_device_configuration",
            source_node_id=ids["device"],
            target_node_ids=[ids["other_device"]],
            target_device_addresses=[target.individual_address],
        )
        assert [item["node_id"] for item in pasted["items"]] == [ids["other_device"]]
        created = await call(
            "project_paste_special",
            kind="device",
            target_kind="space",
            target_id=ids["space"],
            ids=[ids["other_device"]],
            device_addresses=[target.individual_address],
        )
        assert len(created["created"]) == 1


async def test_group_ranges_of_the_free_style(tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    async with Client(build_server(ctx)) as client:
        await _data(
            client,
            "project_new",
            path=str(tmp_path / "p.xknx"),
            group_address_style="Free",
        )
        made = await _data(
            client, "project_create_group_range", capacity=100, count=2, name="Ü 💡"
        )
        assert made["type"] == "group_range"
        assert made["spans"] == ["1-100", "101-200"]
        assert (made["address"], made["name"]) == ("1-100", "Ü 💡")
        parent = made["group_range_id"]
        inner = await _data(client, "project_create_group_range", parent_id=parent)
        assert inner["address"] == "1-24"

        async def refused(match: str, **args: Any) -> None:
            before = project.history(), project.get_group_range_tree()
            with pytest.raises(Exception, match=match):
                await client.call_tool("project_create_group_range", args)
            assert (project.history(), project.get_group_range_tree()) == before

        for capacity in (0, -1, 65536):
            await refused("capacity must be 1 to 65535", capacity=capacity)
        await refused("have no number", number=1)
        await refused("no group range with id", parent_id=_NO_ID)
        # The first one fits, the second one does not.
        await refused("limit", parent_id=parent, capacity=50, count=2)
        added = await _data(
            client,
            "project_add_group_addresses",
            group_range_id=parent,
            allocation="start_with",
            start_with=30,
            count=2,
        )
        assert added["addresses"] == ["30", "31"]
    project.close()


# --- every tool -------------------------------------------------------------------------------


async def _tools(register: RegisterTools, path: Path) -> list[Any]:
    path.mkdir(parents=True, exist_ok=True)
    mcp: FastMCP[Any] = FastMCP("tools")
    register(mcp, _build_ctx(path))
    async with Client(mcp) as client:
        return await client.list_tools()


def _arguments(schema: dict[str, Any]) -> dict[str, Any]:
    """Arguments of the right types for what a tool requires."""
    values = {"integer": 1, "string": "1", "boolean": True, "array": []}
    properties = schema.get("properties", {})
    return {
        name: properties[name]["enum"][0]
        if "enum" in properties[name]
        else values[properties[name]["type"]]
        for name in schema.get("required", ())
    }


# The time server and the telegrams are Home Assistant's own, whatever project is open.
_WITHOUT_PROJECT = {
    "home_assistant_status",
    "home_assistant_load_telegrams",
    "home_assistant_time_server",
    "home_assistant_set_time_server",
}


@contextmanager
def _busy(lock: Any) -> Iterator[None]:
    """Another thread holds the lock of the project, as an import does."""
    held, release = threading.Event(), threading.Event()

    def hold() -> None:
        with lock:
            held.set()
            release.wait(30)

    thread = threading.Thread(target=hold)
    thread.start()
    held.wait(30)
    try:
        yield
    finally:
        release.set()
        thread.join()


@pytest.mark.parametrize(
    "register",
    [
        details.register,
        structure.register,
        home_assistant.register,
        register_project_model,
    ],
    ids=["details", "structure", "home_assistant", "project_model"],
)
async def test_every_tool_without_a_project_and_with_a_busy_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, register: RegisterTools
) -> None:
    ctx = _all_tools_ctx(tmp_path)
    arguments: dict[str, Callable[[], dict[str, Any]]] = {
        "project_set_comment": lambda: {"kind": "project", "text": "x"},
        "project_set_com_object_properties": lambda: {
            "com_object_ref_id": "x",
            "priority": "Low",
        },
        "project_set_com_objects_priority": lambda: {
            "com_object_ref_ids": ["x"],
            "priority": "Low",
        },
        "project_copy_device_configuration": lambda: {"target_node_ids": [1]},
        "project_accept_suggested_functions": lambda: {
            "suggestions": [{"suggestion_id": "1:x"}]
        },
    }
    async with Client(build_server(ctx)) as client:
        tools = await _tools(register, tmp_path / "tools")
        assert tools
        calls = {
            t.name: arguments.get(t.name, lambda t=t: _arguments(t.input_schema))()
            for t in tools
        }
        for name, args in calls.items():
            if name not in _WITHOUT_PROJECT:
                with pytest.raises(Exception, match="no project is open"):
                    await client.call_tool(name, args)
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        before = ctx.api.project.history()
        with _busy(ctx.api.catalog.io_lock):
            for name, args in calls.items():
                with pytest.raises(Exception, match="project busy"):
                    await client.call_tool(name, args)
        assert ctx.api.project.history() == before
    ctx.api.project.close()


@_needs_fixture
async def test_reading_changes_nothing(tmp_path: Path) -> None:
    async with _house(tmp_path) as house:
        ids = house.ids
        listed = {"items", "count"}
        element = {"kind", "element_id", "type", "name", "description"}
        numbered = element | {"address", "number", "number_editable"}
        secured = numbered | {"security", "security_forced_by"}
        reads: list[tuple[str, dict[str, Any], set[str]]] = [
            (
                "project_get_comment",
                {"kind": "project"},
                {"kind", "element_id", "field", "text", "paragraphs"},
            ),
            *(
                ("project_get_element", {"kind": kind, "element_id": ids[kind]}, fields)
                for kind, fields in (
                    ("area", numbered | {"status", "device_count", "bus_current"}),
                    (
                        "line",
                        numbered | {"status", "medium", "device_count", "bus_current"},
                    ),
                    ("segment", element | {"status", "medium", "device_count"}),
                    ("group_range", secured),
                    ("group_address", secured | {"central", "functions"}),
                    ("function", element | {"status"}),
                    ("trade", element | {"status"}),
                )
            ),
            (
                "project_get_status",
                {"kind": "project"},
                {"kind", "element_id", "status"},
            ),
            (
                "project_get_backbone",
                {},
                {"area_id", "medium", "latency_ms", "multicast_address", "security"},
            ),
            ("project_list_links", {"node_id": ids["device"]}, listed),
            ("project_link_graph", {"with_group_objects": True}, listed),
        ]
        before, revision = await house.state(), house.project.revision
        for tool, args, fields in reads:
            assert set(await house.call(tool, **args)) >= fields, (tool, args)
        (link,) = (await house.call("project_list_links"))["items"]
        assert set(link) == {
            "node_id",
            "com_object_ref_id",
            "com_object_number",
            "group_address_id",
            "is_sending",
            "flags",
            "locked_flags",
        }
        await house.refused("coupler_filter_table", "no coupler", node_id=ids["device"])
        assert house.project.revision == revision
        assert await house.state() == before
        assert {tool for tool, _args, _fields in reads} | {"coupler_filter_table"} == {
            t.name
            for t in await _tools(details.register, tmp_path / "tools")
            if t.annotations.read_only_hint
        }


@_needs_fixture
async def test_a_new_group_for_pasted_links_is_an_undo_step_of_its_own(
    tmp_path: Path,
) -> None:
    async with _house(tmp_path) as house:
        ids = house.ids
        before = await house.state()
        await house.call(
            "project_paste_special",
            kind="device",
            target_kind="space",
            target_id=ids["space"],
            ids=[ids["device"]],
            links="create_new",
            new_group="2/1",
        )
        # As in the window: the group first, then the copies in it.
        assert len(house.project.history()) == len(before["history"][0]) + 2
        await house.call("project_undo")
        undone = await house.state()
        assert undone["project_list_devices"] == before["project_list_devices"]
        assert len(undone["groups"]) == len(before["groups"]) + 1
        await house.call("project_undo")
        assert (await house.state())["groups"] == before["groups"]
