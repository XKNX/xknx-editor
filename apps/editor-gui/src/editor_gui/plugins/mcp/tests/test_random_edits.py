"""Random edits of a project through the MCP tools, always the same for a seed: a refused edit
changes nothing, an accepted one is undone and redone exactly, and the project opened again shows
what the edited one shows."""

from __future__ import annotations

import random
import shutil
import sqlite3
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_gui.plugins.mcp.server import build_server

from . import _versions_product as versions
from .test_server import _FIXTURE, _build_ctx, _build_project_plugin, _data

pytestmark = pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")

_STEPS = 30
# Beside the project's content: its history and what the editor derives from the content.
_NOT_CONTENT = {
    "events",
    "device_snapshots",
    "device_export_inputs",
    "product_data",
    "project_times",
}
# Undo leaves these as they are on purpose (see SetDeviceCommissioning), or counts them on.
_NOT_UNDONE = {
    "individual_address_loaded",
    "application_program_loaded",
    "parameters_loaded",
    "communication_part_loaded",
    "medium_config_loaded",
    "loaded_revision",
    "last_modified",
}
# What a column without a value holds, before and after it was set once.
_NO_VALUE = (None, "null", "", "Undefined")

# No reasons to refuse an edit: an exception no tool raises on purpose, and a call that does not
# fit the tools any more (these edits then have to follow).
_NO_REFUSALS = (
    "Error calling tool",
    "Unknown tool",
    "validation error",
    "unknown op",
    "missing params",
)
# The seeds are chosen so that each of them makes these edits.
_NEW_APPLICATION_TOOLS = {
    "project_change_application",
    "project_update_application",
    "project_replace_device",
}
# The security of the backbone is no undo step.
_NO_UNDO_STEP = {"project_set_backbone"}

_Edit = tuple[str, dict[str, Any]]


class _Project:
    """The open project's file, read beside the editor, and random elements of it."""

    def __init__(self, path: Path, rng: random.Random, product: str = "") -> None:
        self.path = path
        self.rng = rng
        self.product = product

    def _query(self, sql: str) -> list[sqlite3.Row]:
        with closing(
            sqlite3.connect(f"{self.path.as_uri()}?mode=ro", uri=True)
        ) as connection:
            connection.row_factory = sqlite3.Row
            return connection.execute(sql).fetchall()

    def content(self) -> dict[tuple[str, int], dict[str, Any]]:
        """Every row by its table and number."""
        tables = [
            row["name"]
            for row in self._query("SELECT name FROM sqlite_master WHERE type='table'")
            if row["name"] not in _NOT_CONTENT and not row["name"].startswith("sqlite_")
        ]
        return {
            (table, row["row_number"]): {
                key: None if row[key] in _NO_VALUE else row[key]
                for key in row.keys()  # noqa: SIM118 (a sqlite3.Row iterates over its values)
                if key not in _NOT_UNDONE and key != "row_number"
            }
            for table in tables
            for row in self._query(f'SELECT rowid AS row_number, * FROM "{table}"')
        }

    def steps(self) -> int:
        (row,) = self._query("SELECT count(*) AS n FROM events WHERE NOT reverted")
        return row["n"]

    def ids(self, table: str) -> list[int]:
        return [row["id"] for row in self._query(f"SELECT id FROM {table} ORDER BY id")]

    def one(self, table: str) -> int:
        """An element of ``table``; one that does not exist when there is none."""
        ids = self.ids(table)
        return self.rng.choice(ids) if ids else 987654

    def one_or_top(self, table: str) -> int | None:
        return self.rng.choice([None, self.one(table)])

    def group_object(self) -> dict[str, Any]:
        rows = self._query("SELECT device_id, ref_id FROM com_objects ORDER BY id")
        node_id, ref_id = self.rng.choice(rows) if rows else (987654, "none")
        return {"node_id": node_id, "com_object_ref_id": ref_id}

    def versioned_devices(self) -> dict[int, str]:
        """The devices of the product with several application programs, each with its
        application."""
        rows = self._query(
            "SELECT id, application_program_ref_id FROM devices"
            f" WHERE product_ref_id = '{versions.PRODUCT}' ORDER BY id"
        )
        return {row["id"]: row["application_program_ref_id"] for row in rows}

    def versioned(self) -> int:
        return self.rng.choice([*self.versioned_devices()] or [987654])

    def versioned_object(self) -> dict[str, Any]:
        """A group object of such a device, also one of a module."""
        node_id = self.versioned()
        rows = self._query(
            "SELECT ref_id, instance_ref_id FROM com_objects"
            f" WHERE device_id = {node_id} ORDER BY id"
        )
        ref_id, instance = self.rng.choice(rows) if rows else ("none", "")
        # Of a module only the instance's id says which one.
        ref = instance if (instance or "").startswith("M-") else ref_id
        return {"node_id": node_id, "com_object_ref_id": ref}

    def parameter(self) -> dict[str, Any]:
        """A parameter of such a device, also one of a module, and a value for it."""
        node_id = self.versioned()
        app = self.versioned_devices().get(node_id, "none")
        refs = {f"{app}_P-{n}_R-{n}": v for n, v in versions.VALUES.items()} | {
            f"{app}_MD-1_M-{module}_MI-1_P-{n}_R-{n}": v
            for (module, n), v in versions.MODULE_VALUES.items()
        }
        ref = self.rng.choice(list(refs))
        return {
            "node_id": node_id,
            "parameter_ref_id": ref,
            "value": self.rng.choice(refs[ref]),
        }


def _text(rng: random.Random) -> str:
    return rng.choice(["", "Kitchen", "Küche 💡", "<b>&\"'", "two\nlines", "x" * 300])


def _address(rng: random.Random) -> str:
    """A group address, sometimes one that does not exist."""
    main, middle = rng.choice([0, 1, 1, 2, 31, 32]), rng.choice([0, 1, 7, 8])
    return f"{main}/{middle}/{rng.choice([0, 1, 2, 3, 255])}"


def _paste(p: _Project) -> _Edit:
    kind, table, target, places = p.rng.choice(
        [
            ("device", "devices", "trade", "trades"),
            ("device", "devices", "space", "spaces"),
            ("space", "spaces", "space", "spaces"),
            ("trade", "trades", "trade", "trades"),
            ("function", "functions", "space", "spaces"),
            ("group_address", "group_addresses", "group_range", "group_ranges"),
            ("group_range", "group_ranges", "group_range", "group_ranges"),
        ]
    )
    ids = sorted({p.one(table), p.one(table)})
    # Only what goes below its own kind also goes to the top; into itself it does not.
    place = p.one(places)
    if kind == target:
        place = p.rng.choice([place, ids[0], None])
    return "project_paste_special", {
        "kind": kind,
        "ids": ids,
        "target_kind": target,
        "target_id": place,
        "links": p.rng.choice(["dont_copy", "keep", "create_new"]),
        "new_group": "9/1",
    }


def _batch(p: _Project) -> _Edit:
    """Edits of which one is often refused: the whole batch is taken back then."""
    edits = [p.rng.choice(_BATCHED)(p) for _ in range(p.rng.randint(2, 4))]
    return "project_batch", {
        "operations": [
            {"op": tool.removeprefix("project_"), "params": arguments}
            for tool, arguments in edits
        ]
    }


# Edits that are also operations of a batch.
_BATCHED: list[Callable[[_Project], _Edit]] = [
    lambda p: (
        "project_create_group_address",
        {"address": _address(p.rng), "name": _text(p.rng)},
    ),
    lambda p: (
        "project_remove_group_address",
        {"group_address_id": p.one("group_addresses")},
    ),
    lambda p: (
        "project_set_group_address_dpt",
        {
            "group_address_id": p.one("group_addresses"),
            "dpt": p.rng.choice(["1.001", "9.001", None]),
        },
    ),
    lambda p: (
        "project_link_com_object",
        {**p.group_object(), "group_address_id": p.one("group_addresses")},
    ),
    lambda p: (
        "project_set_com_object_flag",
        {
            **p.group_object(),
            "flag": p.rng.choice(["read", "write", "transmit"]),
            "value": p.rng.random() < 0.5,
        },
    ),
    lambda p: (
        "project_rename_device",
        {"node_id": p.one("devices"), "name": _text(p.rng)},
    ),
    lambda p: (
        "project_set_individual_address",
        {"node_id": p.one("devices"), "address": f"1.1.{p.rng.choice([1, 2, 3, 256])}"},
    ),
    lambda p: (
        "project_set_status",
        {
            "kind": "device",
            "element_id": p.one("devices"),
            "status": p.rng.choice(["Editing", "Tested", "Undefined"]),
        },
    ),
]
_OTHERS: list[Callable[[_Project], _Edit]] = [
    _batch,
    _batch,
    _paste,
    _paste,
    _paste,
    _paste,
    lambda p: (
        "project_create_group_range",
        {"name": _text(p.rng), "parent_id": p.one_or_top("group_ranges")},
    ),
    lambda p: (
        "project_move_group_address",
        {
            "group_address_id": p.one("group_addresses"),
            "group_range_id": p.one("group_ranges"),
        },
    ),
    lambda p: (
        "project_shift_group_addresses",
        {
            "group_address_ids": [p.one("group_addresses")],
            "offset": p.rng.choice([1, -1, 256, 2048]),
        },
    ),
    lambda p: (
        "project_remove_group_range",
        {"group_range_id": p.one("group_ranges")},
    ),
    lambda p: (
        "project_set_group_address_security",
        {
            "group_address_id": p.one("group_addresses"),
            "mode": p.rng.choice(["Auto", "On", "Off"]),
        },
    ),
    lambda p: (
        "project_create_space",
        {
            "space_type": p.rng.choice(["Building", "BuildingPart", "Room", "Floor"]),
            "name": _text(p.rng),
            "parent_id": p.one_or_top("spaces"),
        },
    ),
    lambda p: (
        "project_move_space",
        {"space_id": p.one("spaces"), "new_parent_id": p.one_or_top("spaces")},
    ),
    lambda p: ("project_remove_space", {"space_id": p.one("spaces")}),
    lambda p: (
        "project_set_device_space",
        {"node_id": p.one("devices"), "space_id": p.one_or_top("spaces")},
    ),
    lambda p: (
        "project_create_function",
        {"space_id": p.one("spaces"), "name": _text(p.rng)},
    ),
    lambda p: (
        "project_create_trade",
        {"name": _text(p.rng), "parent_id": p.one_or_top("trades")},
    ),
    lambda p: (
        "project_move_trade",
        {"trade_id": p.one("trades"), "parent_id": p.one_or_top("trades")},
    ),
    lambda p: (
        "project_set_trade_device",
        {"trade_id": p.one("trades"), "node_id": p.one("devices")},
    ),
    lambda p: (
        "project_add_device",
        {"product_ref_id": p.product, "space_id": p.one_or_top("spaces")},
    ),
    lambda p: ("project_copy_device", {"node_id": p.one("devices")}),
    lambda p: ("project_remove_device", {"node_id": p.one("devices")}),
    lambda p: ("project_park_device", {"node_id": p.one("devices")}),
    lambda p: (
        "project_set_secure_commissioning",
        {"node_id": p.one("devices"), "activated": p.rng.random() < 0.7},
    ),
    lambda p: (
        "project_set_backbone",
        {"security": p.rng.choice(["Auto", "On", "Off"])},
    ),
]

# The steps that give a device another application, or put another device in its place.
_NEW_APPLICATION: list[Callable[[_Project], _Edit]] = [
    lambda p: (
        "project_change_application",
        {
            "node_id": p.versioned(),
            "hardware2program_ref_id": p.rng.choice(versions.PROGRAMS),
        },
    ),
    lambda p: ("project_update_application", {"node_id": p.versioned()}),
    lambda p: (
        "project_replace_device",
        {
            "node_id": p.versioned(),
            "template_node_id": p.rng.choice([p.versioned(), p.one("devices")]),
        },
    ),
]
# What such a device can lose by them: parameters, links, settings, KNX Secure.
_TO_LOSE: list[Callable[[_Project], _Edit]] = [
    lambda p: ("project_set_parameter", p.parameter()),
    lambda p: ("project_set_parameter", p.parameter()),
    lambda p: (
        "project_link_com_object",
        {
            **p.versioned_object(),
            "group_address_id": p.one("group_addresses"),
            "is_sending": p.rng.random() < 0.5,
        },
    ),
    lambda p: (
        "project_link_com_object",
        {**p.versioned_object(), "group_address_id": p.one("group_addresses")},
    ),
    lambda p: (
        "project_set_com_object_properties",
        {
            **p.versioned_object(),
            "priority": p.rng.choice(["Alert", "Low", ""]),
            "description": _text(p.rng),
        },
    ),
    lambda p: (
        "project_set_secure_commissioning",
        {"node_id": p.versioned(), "activated": p.rng.random() < 0.7},
    ),
    lambda p: (
        "project_add_device",
        {
            "product_ref_id": versions.PRODUCT,
            "hardware2program_ref_id": p.rng.choice(versions.PROGRAMS),
            "space_id": p.one_or_top("spaces"),
        },
    ),
]


def _in_use(p: _Project, *, secure: bool) -> list[_Edit]:
    """What makes the devices with several application programs have something to lose: links
    of both, also with each other, and parameters of the second one, which show its modules."""
    first, second = p.versioned_devices()
    app = versions.FIRST_APPLICATION
    addresses = p.ids("group_addresses")
    edits: list[_Edit] = [
        (
            "project_set_parameter",
            {
                "node_id": second,
                "parameter_ref_id": f"{app}_P-{number}_R-{number}",
                "value": value,
            },
        )
        for number, value in ((1, "3"), (2, "2"), (3, "Hall"))
    ]
    edits += [
        (
            "project_link_com_object",
            {
                "node_id": node_id,
                "com_object_ref_id": f"{app}_{ref}",
                "group_address_id": address,
            },
        )
        for node_id, ref, address in (
            (first, "O-1_R-1", addresses[0]),
            (first, "O-2_R-2", addresses[1]),
            (second, "O-1_R-1", addresses[0]),
            (second, "O-1_R-1", addresses[2]),
            (second, "MD-1_M-2_MI-1_O-1_R-1", addresses[0]),
        )
    ]
    if secure:
        edits += [
            ("project_set_secure_commissioning", {"node_id": node, "activated": True})
            for node in (first, second)
        ]
    return edits


_KINDS = [_BATCHED, _OTHERS, _OTHERS, _NEW_APPLICATION, _TO_LOSE]


def _differences(
    before: dict[tuple[str, int], dict[str, Any]],
    after: dict[tuple[str, int], dict[str, Any]],
) -> list[str]:
    return [
        f"{table} {number}: {before.get((table, number))} -> {after.get((table, number))}"
        for table, number in sorted(before.keys() | after.keys())
        if before.get((table, number)) != after.get((table, number))
    ]


async def _refusal(client: Client, tool: str, arguments: dict[str, Any]) -> str | None:
    """Make the edit; why it was refused, or None."""
    try:
        result = await _data(client, tool, **arguments)
    except ToolError as error:
        return str(error)
    # A replacement that is refused is no error of the tool.
    if result.get("replaced") is False:
        return " ".join(result["errors"])
    # A batch tells what stopped it.
    return next(
        (one["error"] for one in result.get("results", ()) if one["status"] == "error"),
        None,
    )


async def _listed(client: Client) -> dict[str, Any]:
    """What the tools list of the open project; not which downloads are pending, which undo does
    not always take back."""
    listed = {
        tool: await _data(client, tool)
        for tool in (
            "project_list_devices",
            "project_list_group_addresses",
            "project_list_group_ranges",
            "project_topology",
            "project_spaces",
            "project_trades",
            "project_list_links",
        )
    }
    for device in listed["project_list_devices"]["items"]:
        del device["pending_download_parts"]
    return listed


async def _shown(client: Client, listed: dict[str, Any]) -> dict[str, Any]:
    """What the tools tell about the project, with each of its devices."""
    shown = {**listed, "backbone": await _data(client, "project_get_backbone")}
    for device in listed["project_list_devices"]["items"]:
        for tool in ("project_get_device", "project_list_com_objects"):
            node_id = device["node_id"]
            shown[f"{tool} {node_id}"] = await _data(client, tool, node_id=node_id)
    return shown


@pytest.mark.parametrize("seed", [1014, 1065, 1095])
async def test_random_edits_keep_the_project_consistent(
    tmp_path: Path, seed: int
) -> None:
    rng = random.Random(seed)
    path = tmp_path / "p.xknx"
    ctx = _build_ctx(tmp_path)
    ctx.project_plugin = _build_project_plugin(ctx.api)
    async with Client(build_server(ctx)) as client:
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        products = (await _data(client, "catalog_list_products"))["items"]
        product = versions.write_product(tmp_path / "versions.knxprod")
        await _data(client, "catalog_import_product", path=str(product))
        await _data(client, "project_new", path=str(path))
        if seed % 2:
            ctx.api.project.set_project_password("secret")
        project = _Project(path, rng, products[0]["product_ref_id"])
        building = project.one("spaces")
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
        for room in rooms:
            await _data(
                client,
                "project_add_device",
                product_ref_id=project.product,
                space_id=room,
            )
            # Of the first version, so that it can be updated.
            await _data(
                client,
                "project_add_device",
                product_ref_id=versions.PRODUCT,
                hardware2program_ref_id=versions.PROGRAMS[0],
                space_id=room,
            )
        await _data(client, "project_create_trade", name="Light")
        for number in range(4):
            await _data(client, "project_create_group_address", name=f"GA {number}")
        for tool, arguments in _in_use(project, secure=bool(seed % 2)):
            await _data(client, tool, **arguments)

        accepted: set[str] = set()
        for number in range(_STEPS):
            tool, arguments = rng.choice(rng.choice(_KINDS))(project)
            what = f"step {number}: {tool} {arguments}"
            # pytest shows it when anything fails.
            print(what)
            before, steps = project.content(), project.steps()
            listed = await _listed(client)
            refusal = await _refusal(client, tool, arguments)
            after = project.content()
            made = project.steps() - steps
            if refusal is not None:
                assert not any(text in refusal for text in _NO_REFUSALS), refusal
                assert not _differences(before, after), f"refused, {what}"
                assert made == 0, f"refused, {what}"
                continue
            accepted.add(tool)
            if made == 0 and tool not in _NO_UNDO_STEP:
                assert not _differences(before, after), f"no undo step, {what}"
            if made == 0:
                continue
            for _ in range(made):
                await _data(client, "project_undo")
            assert not _differences(before, project.content()), f"undo, {what}"
            assert await _listed(client) == listed, f"shown after undo, {what}"
            for _ in range(made):
                await _data(client, "project_redo")
            assert not _differences(after, project.content()), f"redo, {what}"

        # Else the edits do not fit the project, and the test checks next to nothing.
        assert len(accepted) >= 10, accepted
        assert accepted >= _NEW_APPLICATION_TOOLS, accepted
        shown = await _shown(client, await _listed(client))
        ctx.api.project.close()

    again = tmp_path / "again"
    again.mkdir()
    for name in (path.name, "catalog.xknxcatalog"):
        shutil.copy2(tmp_path / name, again / name)
    ctx = _build_ctx(again)
    async with Client(build_server(ctx)) as client:
        await _data(
            client, "project_open", path=str(again / path.name), password="secret"
        )
        reopened = await _shown(client, await _listed(client))
        assert [key for key in shown if reopened.get(key) != shown[key]] == []
        assert reopened.keys() == shown.keys()
        ctx.api.project.close()
