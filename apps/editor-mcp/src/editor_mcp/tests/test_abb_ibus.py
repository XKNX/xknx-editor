"""The ABB i-bus tools describe, read and run what the ABB i-bus tab does, behind the write
guard."""

import asyncio
from concurrent.futures import Future
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from xknxeditor.app.plugins.project.tests.abb_ibus_support import (
    REPORT,
    REPORT_PAGE,
    FakeDevice,
)
from xknxeditor.app.programming_abb_ibus import report_text

APP = "M-0002_A-A0AB-14-D37B"


def setup(tmp_path, monkeypatch):
    ctx = _build_ctx(tmp_path)
    gateway = SimpleNamespace(
        node_id=7,
        name="Gateway",
        individual_address="1.1.20",
        app=SimpleNamespace(id=APP),
    )
    project = ctx.api.project
    monkeypatch.setattr(project, "find_device_by_node_id", lambda _: gateway)
    monkeypatch.setattr(type(project), "devices", property(lambda _: [gateway]))
    monkeypatch.setattr(ctx.api.connection, "can_reach_bus", lambda: True)
    found = FakeDevice()
    monkeypatch.setattr(
        "xknxeditor.app.programming_abb_ibus.device_for",
        lambda app_id: found if app_id == APP else None,
    )
    calls = []

    def run(target, op, *, writes=False):
        calls.append((target, writes))
        op.validate_device(target)
        future = Future()
        try:
            future.set_result(asyncio.run(op(object())))
        except Exception as exc:
            future.set_exception(exc)
        return future

    monkeypatch.setattr(ctx.api.connection, "run_abb_ibus", run)
    return ctx, gateway, found, calls


async def test_describe_lists_pages_blocks_actions_and_inputs(tmp_path, monkeypatch):
    ctx, _, _, calls = setup(tmp_path, monkeypatch)
    async with Client(build_server(ctx)) as client:
        described = await _data(client, "connection_abb_ibus_describe", node_id=7)
        assert described["product"] == "XY/S 1.1" and described["version"] == "1.4"
        assert described["channels"] == ["A", "B"]
        status, items, detail, _groups = described["pages"]
        assert status["blocks"][0]["fields"][1] == {
            "key": "temp",
            "label": "Temperature",
            "unit": "°C",
        }
        assert status["actions"][0] == {
            "key": "reset",
            "label": "Reset",
            "changes": True,
            "params": [],
            "confirm": "Reset the device?",
        }
        assert status["actions"][1]["params"] == [
            {
                "key": "times",
                "label": "Times",
                "kind": "int",
                "default": 2,
                "minimum": 1,
                "maximum": 5,
            }
        ]
        table = items["blocks"][0]
        assert table["kind"] == "table" and table["apply"]["key"] == "write"
        assert table["columns"][0]["edit"]["maximum"] == 100
        assert table["row_actions"][0]["key"] == "switch"
        assert detail["item"]["choices"] == [
            {"value": 0, "label": "First"},
            {"value": 1, "label": "Second"},
        ]
        tools = {t.name: t for t in await client.list_tools()}
        assert tools["connection_abb_ibus_describe"].annotations.read_only_hint
        assert tools["connection_abb_ibus_read"].annotations.read_only_hint
        assert tools["connection_abb_ibus_run"].annotations.destructive_hint
        assert tools[
            "connection_abb_ibus_load_descriptions"
        ].annotations.destructive_hint
    assert not calls


async def test_read_and_run_use_the_operations_of_the_tab(tmp_path, monkeypatch):
    ctx, gateway, found, calls = setup(tmp_path, monkeypatch)
    async with Client(build_server(ctx)) as client:
        read = await _data(
            client, "connection_abb_ibus_read", page="items", node_id=7, channel=1
        )
        assert read["rows"]["rows"][0] == {
            "key": "0",
            "label": 1,
            "cells": {"level": 40, "on": True, "kind": "Lamp"},
        }
        status = await _data(
            client, "connection_abb_ibus_read", page="status", device_address="1.1.20"
        )
        assert status["values"]["info"] == {"count": 3, "temp": 21.5}
        assert status["notes"] == ["Check the lamps"]
        written = await _data(
            client,
            "connection_abb_ibus_run",
            page="items",
            action="write",
            node_id=7,
            edits={"0": {"level": 50}},
        )
        assert written["action"] == "write"
        assert written["rows"]["rows"][0]["cells"] == {"level": 50}
        switched = await _data(
            client,
            "connection_abb_ibus_run",
            page="items",
            action="switch",
            node_id=7,
            row="1",
        )
        assert switched == {
            "node_id": 7,
            "device_address": "1.1.20",
            "page": "items",
            "channel": 0,
            "action": "switch",
        }
        await _data(
            client,
            "connection_abb_ibus_run",
            page="detail",
            action="set",
            node_id=7,
            item=1,
            args={"level": 1.25},
        )
    # Each operation first checks that the device runs the project's application.
    assert found.calls[::2] == [("identify", 0xA0AB, 0x14)] * 5
    assert found.calls[1::2] == [
        ("read", "items", 1, None),
        ("read", "status", 0, None),
        ("run", "items", "write", 0, {}, None, {"0": {"level": 50}}, None),
        ("run", "items", "switch", 0, {}, "1", {}, None),
        ("run", "detail", "set", 0, {"level": 1.25}, None, {}, 1),
    ]
    # Every request is written into the device, so reads count as writes too.
    assert [c[1] for c in calls] == [True] * 5
    assert all(c[0] is gateway for c in calls)


async def test_a_report_is_returned_as_english_text(tmp_path, monkeypatch):
    ctx, _, found, _ = setup(tmp_path, monkeypatch)
    monkeypatch.setattr(found, "pages", lambda: (REPORT_PAGE,))
    async with Client(build_server(ctx)) as client:
        answer = await _data(
            client,
            "connection_abb_ibus_run",
            page="report",
            action="save_report",
            node_id=7,
        )
    assert answer == {
        "node_id": 7,
        "device_address": "1.1.20",
        "page": "report",
        "channel": 0,
        "action": "save_report",
        "report": {
            "name": "Report_1",
            "text": report_text(REPORT, str, "Gateway", "1.1.20"),
        },
    }
    assert answer["report"]["text"].startswith("Gateway\nIndividual Address: 1.1.20\n")


async def test_invalid_input_fails_before_the_bus(tmp_path, monkeypatch):
    ctx, gateway, _, calls = setup(tmp_path, monkeypatch)
    async with Client(build_server(ctx)) as client:
        for tool, args in (
            ("read", {"page": "nothing"}),
            ("read", {"page": "status", "channel": 2}),
            ("read", {"page": "detail", "item": 5}),
            ("run", {"page": "status", "action": "nothing"}),
            ("run", {"page": "status", "action": "blink", "args": {"times": 9}}),
            ("run", {"page": "items", "action": "switch"}),
            ("run", {"page": "items", "action": "write"}),
            ("run", {"page": "items", "action": "write", "edits": {"0": {"kind": 1}}}),
            ("run", {"page": "status", "action": "blink", "row": "1"}),
            ("run", {"page": "status", "action": "blink", "item": 1}),
        ):
            with pytest.raises(ToolError):
                await _data(client, "connection_abb_ibus_" + tool, node_id=7, **args)
        gateway.app.id = "M-0002_A-1234-14-0000"
        with pytest.raises(ToolError, match="i-bus"):
            await _data(client, "connection_abb_ibus_describe", node_id=7)
        with pytest.raises(ToolError, match="i-bus"):
            await _data(client, "connection_abb_ibus_read", node_id=7, page="status")
    assert not calls


async def test_a_device_changed_meanwhile_is_refused(tmp_path, monkeypatch):
    ctx, gateway, found, _ = setup(tmp_path, monkeypatch)
    project = ctx.api.project
    changed = SimpleNamespace(
        node_id=7, individual_address="1.1.21", app=SimpleNamespace(id=APP)
    )
    devices = iter([gateway, changed])
    monkeypatch.setattr(project, "find_device_by_node_id", lambda _: next(devices))
    async with Client(build_server(ctx)) as client:
        with pytest.raises(ToolError, match="changed"):
            await _data(client, "connection_abb_ibus_read", node_id=7, page="status")
    assert not found.calls


async def test_describe_the_real_dali_gateway(tmp_path, monkeypatch):
    ctx = _build_ctx(tmp_path)
    gateway = SimpleNamespace(
        node_id=7, individual_address="1.1.20", app=SimpleNamespace(id=APP)
    )
    monkeypatch.setattr(ctx.api.project, "find_device_by_node_id", lambda _: gateway)
    async with Client(build_server(ctx)) as client:
        described = await _data(client, "connection_abb_ibus_describe", node_id=7)
    assert described["product"] == "DG/S 2.64.1.1"
    assert next(p["key"] for p in described["pages"]) == "dali"


def test_every_device_is_described_as_json():
    import json

    from editor_mcp.tools.abb_ibus import describe
    from xknxeditor.vendor.ibus import families

    for family in families():
        for example in family.examples():
            described = describe(example)
            assert described["pages"], example.product.name
            json.dumps(described, allow_nan=False)


async def test_descriptions_are_loaded_and_kept(tmp_path, monkeypatch):
    from packages.vendor.tests.ibus_epos_support import Fn, description_files
    from xknxeditor.vendor.ibus import _epos, sahs

    ctx, _, _, calls = setup(tmp_path, monkeypatch)
    example = sahs.examples()[0]
    monkeypatch.setattr(
        "xknxeditor.app.programming_abb_ibus.device_for", lambda _: example
    )
    monkeypatch.setattr("xknxeditor.app.settings.config_dir", lambda: tmp_path)
    files = description_files(
        sahs.FAMILY, example.definition, (Fn(0xE001),), {1: (0xE001,)}
    )

    def read(path):
        if path != str(Path("i-bus Tool.msi").absolute()):
            raise ValueError("No device descriptions of ABB's i-bus Tool found")
        return files

    monkeypatch.setattr("xknxeditor.vendor.ibus.read_descriptions", read)
    _epos.clear_descriptions()
    try:
        async with Client(build_server(ctx)) as client:
            described = await _data(client, "connection_abb_ibus_describe", node_id=7)
            assert described["descriptions_needed"] == sahs.DESCRIPTIONS_NEEDED.text
            loaded = await _data(
                client, "connection_abb_ibus_load_descriptions", path="i-bus Tool.msi"
            )
            assert loaded == {"families": [sahs.FAMILY]}
            described = await _data(client, "connection_abb_ibus_describe", node_id=7)
            assert "descriptions_needed" not in described
            with pytest.raises(ToolError, match="could not be loaded"):
                await client.call_tool(
                    "connection_abb_ibus_load_descriptions", {"path": "other.dll"}
                )
    finally:
        _epos.clear_descriptions()
    assert (tmp_path / "ibus_descriptions.zip").is_file()
    assert not calls
