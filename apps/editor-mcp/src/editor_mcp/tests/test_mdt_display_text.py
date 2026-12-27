"""How wide a text is on the display of an MDT push button, over MCP: the function name texts of a
Glass Push Button II Smart or Push Button Smart 55 carry their width in the parameter reads, and
any text can be measured for both displays."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from xknxeditor.app.widgets.tests.mdt_display_text_support import (
    _FULL,
    _GLASS,
    _HALF,
    _HALF_2,
    _SMART_55,
    _nodes,
    _text,
)


def _server(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    app_id: str,
    nodes: Callable[[], list[Any]] = _nodes,
    order_number: str = "BE-GT2TW.01",
) -> Any:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    project.new(tmp_path / "test.xknx")
    device = SimpleNamespace(
        node_id=1,
        individual_address="1.1.15",
        name="Glastaster",
        app=SimpleNamespace(id=app_id),
        order_number=order_number,
        get_ui=nodes,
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
            client, "project_get_parameter", node_id=1, parameter_ref_id=_HALF_2
        )
    assert items[_HALF_2]["display"] == {
        "display": "glass_push_button_ii_smart",
        "field": "half",
        "field_width": 140,
        "width": 136,
        "status": "tight",
        "fits": False,
        "over": 0,
        "margin": 5,
        "unit": "px",
        "unknown": "",
        "chars": 14,
        "max_chars": None,
    }
    assert items[_FULL]["display"]["field"] == "full"
    assert items[_FULL]["display"]["status"] == "fits"
    assert items[_HALF]["display"]["width"] == 52
    # A text labelled "Text" that is no function name, and the button function: nothing.
    assert "display" not in items[f"{_GLASS}_P-1_R-1"]
    assert "display" not in items[f"{_GLASS}_P-558_R-151"]
    assert compact[_FULL]["display"]["width"] == 157
    assert single["display"]["status"] == "tight"


async def test_smart_55_function_names_carry_the_character_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    single = f"{_SMART_55}_MD-2_M-3_MI-1_UP-110_R-442"
    pair = f"{_SMART_55}_MD-1_M-2_MI-1_UP-144_R-506"

    def nodes() -> list[Any]:
        return [_text(single, "Text", "Standard"), _text(pair, "Text", "Licht")]

    async with Client(
        _server(tmp_path, monkeypatch, _SMART_55, nodes, "BE-TAS55T4.01")
    ) as client:
        items = {
            item["ref_id"]: item
            for item in (await _data(client, "project_list_parameters", node_id=1))[
                "items"
            ]
        }
    standard = items[single]["display"]
    assert standard["display"] == "push_button_smart_55"
    assert (standard["field"], standard["chars"], standard["max_chars"]) == (
        "half",
        8,
        7,
    )
    # Narrow enough, but one character too many.
    assert (standard["status"], standard["over"]) == ("too_wide", 0)
    assert items[pair]["display"]["field"] == "line"
    assert items[pair]["display"]["status"] == "fits"


@pytest.mark.parametrize(
    ("app_id", "order_number"),
    [
        ("M-0083_A-0054-14-0D63", "BE-GT2TW.01"),
        # The Push Button Smart 86 runs the Glass Push Button's application.
        (_GLASS, "BE-TAS86T.01"),
    ],
)
async def test_other_devices_have_no_display_widths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, app_id: str, order_number: str
) -> None:
    async with Client(
        _server(tmp_path, monkeypatch, app_id, order_number=order_number)
    ) as client:
        items = (await _data(client, "project_list_parameters", node_id=1))["items"]
        single = await _data(
            client, "project_get_parameter", node_id=1, parameter_ref_id=_HALF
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
        "margin": 5,
        "fields": {
            "half": {
                "field_width": 140,
                "max_chars": None,
                "status": "fits",
                "fits": True,
                "over": 0,
            },
            "full": {
                "field_width": 280,
                "max_chars": None,
                "status": "fits",
                "fits": True,
                "over": 0,
            },
        },
    }
    assert smart["unit"] == "1/10 digit"
    assert smart["width"] == 70
    # 5 "W" were no longer shown, but measured at the edge: tight, not too wide.
    assert smart["fields"]["half"] == {
        "field_width": 69.9,
        "max_chars": 7,
        "status": "tight",
        "fits": False,
        "over": 0.1,
    }
    # Narrow enough, but one character too many: the device shows "Standar".
    assert standard["fields"]["half"] == {
        "field_width": 69.9,
        "max_chars": 7,
        "status": "too_wide",
        "fits": False,
        "over": 0,
    }
    assert standard["fields"]["line"]["fits"]
    assert smart["fields"]["line"]["fits"]
    assert unknown["unknown"] == "§€"
    assert unknown["width"] == 39
