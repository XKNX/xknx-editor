"""How wide a text is on the display of an MDT push button, over MCP: the function name texts of a
Glass Push Button II Smart carry their width in the parameter reads, and any text can be measured
for both displays."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastmcp import Client

from editor_gui.plugins.mcp.server import build_server
from editor_gui.widgets.tests.test_mdt_display_text import _GLASS, _nodes

from .test_server import _build_ctx, _data


def _server(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app_id: str) -> Any:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "test.xknx")
    device = SimpleNamespace(
        node_id=1,
        individual_address="1.1.15",
        name="Glastaster",
        app=SimpleNamespace(id=app_id),
        get_ui=_nodes,
    )
    monkeypatch.setattr(
        project, "find_device_by_node_id", lambda node: device if node == 1 else None
    )
    monkeypatch.setattr(type(project), "devices", property(lambda _: [device]))
    return build_server(ctx)


async def test_function_name_texts_carry_their_width(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with Client(_server(tmp_path, monkeypatch, _GLASS)) as client:
        items = {
            item["ref_id"]: item
            for item in (
                await _data(client, "project_list_parameters", device_address="1.1.15")
            )["items"]
        }
        compact = {
            item["ref_id"]: item
            for item in (
                await _data(client, "project_list_parameters", node_id=1, compact=True)
            )["items"]
        }
        single = await _data(
            client, "project_get_parameter", node_id=1, parameter_ref_id="P-8"
        )
    assert items["P-8"]["display"] == {
        "display": "glass_push_button_ii_smart",
        "field": "half",
        "field_width": 140,
        "width": 157,
        "fits": False,
        "over": 17,
        "unit": "px",
        "unknown": "",
        "chars": 19,
        "max_chars": None,
    }
    assert items["P-6"]["display"]["field"] == "full"
    assert items["P-6"]["display"]["fits"]
    assert items["P-4"]["display"]["width"] == 52
    # The object description and the button functions are no display texts.
    assert "display" not in items["P-1"]
    assert "display" not in items["P-2"]
    assert compact["P-8"]["display"]["width"] == 157
    assert single["display"]["over"] == 17


async def test_other_devices_have_no_display_widths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with Client(
        _server(tmp_path, monkeypatch, "M-0083_A-0054-14-0D63")
    ) as client:
        items = (await _data(client, "project_list_parameters", node_id=1))["items"]
        single = await _data(
            client, "project_get_parameter", node_id=1, parameter_ref_id="P-8"
        )
    assert all("display" not in item for item in items)
    assert "display" not in single


async def test_any_text_is_measured_for_both_displays(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with Client(_server(tmp_path, monkeypatch, _GLASS)) as client:
        tools = {t.name: t for t in await client.list_tools()}
        assert tools["mdt_display_text_width"].annotations.read_only_hint
        glass = await _data(client, "mdt_display_text_width", text="Gedimmt 20.4°C")
        smart = await _data(
            client,
            "mdt_display_text_width",
            text="WWWWW",
            display="push_button_smart_55",
        )
        unknown = await _data(client, "mdt_display_text_width", text="a§€")
        standard = await _data(
            client,
            "mdt_display_text_width",
            text="Standard",
            display="push_button_smart_55",
        )
        with pytest.raises(Exception, match="glass_push_button_ii_smart"):
            await client.call_tool(
                "mdt_display_text_width", {"text": "x", "display": "other"}
            )
    assert glass == {
        "display": "glass_push_button_ii_smart",
        "unit": "px",
        "width": 127,
        "chars": 14,
        "unknown": "",
        "fields": {
            "half": {"field_width": 140, "max_chars": None, "fits": True, "over": 0},
            "full": {"field_width": 280, "max_chars": None, "fits": True, "over": 0},
        },
    }
    assert smart["unit"] == "1/10 digit"
    assert smart["width"] == 70
    assert smart["fields"]["half"] == {
        "field_width": 69.9,
        "max_chars": 7,
        "fits": False,
        "over": 0.1,
    }
    # Narrow enough, but one character too many: the device shows "Standar".
    assert standard["fields"]["half"] == {
        "field_width": 69.9,
        "max_chars": 7,
        "fits": False,
        "over": 0,
    }
    assert standard["fields"]["line"]["fits"]
    assert smart["fields"]["line"]["fits"]
    assert unknown["unknown"] == "§€"
    assert unknown["width"] == 39
