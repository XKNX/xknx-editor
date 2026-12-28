"""MCP: a value without fields (a switch, a number, a text) is sent exactly as given, or refused with
the reason. That the window takes the same values is tested in ``editor_gui`` (``test_mcp_values``).

Nothing reaches a bus: the way through another program's connection is replaced by a list."""

from __future__ import annotations

import struct
from pathlib import Path

import pytest
from xknx.dpt.payload import DPTArray, DPTBinary

from editor_mcp.tests.monitor_compound_values_support import Editor, Payload
from editor_mcp.tests.monitor_compound_values_support import editor as editor
from editor_mcp.tests.server_support import _data


def _text(text: str, length: int = 14) -> DPTArray:
    return DPTArray(text.encode("latin-1").ljust(length, b"\0"))


@pytest.mark.parametrize(
    ("dpt", "values", "payload"),
    [
        ("1.001", ("on", "On", "true", "TRUE", "yes", "1", " on "), DPTBinary(1)),
        ("1.001", ("off", "false", "no", "0"), DPTBinary(0)),
        ("1.008", ("down", "on", "1"), DPTBinary(1)),
        ("1.008", ("up", "UP", "off"), DPTBinary(0)),
        ("DPT-1", ("on",), DPTBinary(1)),
        ("5.001", ("50", "50.0", "50,0", " 50 "), DPTArray((128,))),
        ("5.010", ("7", "007", "+7", "0,7e1"), DPTArray((7,))),
        ("6.010", ("-1",), DPTArray((255,))),
        ("7.003", ("20", "20.0", "2e1"), DPTArray((0, 2))),
        ("8.010", ("1.39", "1,39"), DPTArray((0, 139))),
        ("8.010", ("-0.01",), DPTArray((255, 255))),
        ("9.001", ("21.5", "21,5"), DPTArray((0x0C, 0x33))),
        ("9.001", ("1,234",), DPTArray((0, 123))),
        ("12.001", ("4294967295",), DPTArray((255,) * 4)),
        ("13.013", ("1000",), DPTArray((0, 0, 3, 232))),
        ("14.056", ("1000.5", "1000,5"), DPTArray(struct.pack(">f", 1000.5))),
        ("14.056", ("-0.0",), DPTArray((0x80, 0, 0, 0))),
        ("17.001", ("1",), DPTArray((0,))),
        ("20.102", ("1", "comfort", "Comfort"), DPTArray((1,))),
        ("20.105", ("6",), DPTArray((6,))),
        # Above 2**53 a float has not every whole number.
        (
            "29.010",
            ("9007199254740993", "9007199254740993.0"),
            DPTArray((9007199254740993).to_bytes(8, "big")),
        ),
        ("4.001", ("7",), DPTArray((55,))),
        ("16.000", ("007",), _text("007")),
        ("16.001", ("on",), _text("on")),
        ("16.001", ("1,5",), _text("1,5")),
        ("16.001", (" a ",), _text(" a ")),
        ("16.001", ("Büro",), _text("Büro")),
        ("16.001", ("",), _text("")),
        ("234.001", ("no",), DPTArray(b"no")),
    ],
)
async def test_the_value_given_is_sent(
    editor: Editor, dpt: str, values: tuple[str, ...], payload: Payload
) -> None:
    for value in values:
        assert await editor.send(value, dpt) == payload, value


@pytest.mark.parametrize(
    ("dpt", "values", "reason"),
    [
        ("5.010", ("21,5", "21.5", "1e-1"), "it is not a whole number"),
        ("5.001", ("1.5",), "it is not a whole number"),
        ("7.003", ("1.5",), "it is not a whole number"),
        ("13.013", ("1.5",), "it is not a whole number"),
        ("7.003", ("15",), "it is between two steps"),
        ("8.010", ("1.395",), "it is between two steps"),
        ("5.010", ("256", "-1", "1e999", "9" * 5000), "it is out of range"),
        ("5.001", ("101",), "it is out of range"),
        ("9.001", ("-274", "1e999"), "it is out of range"),
        ("17.001", ("0", "65"), "it is out of range"),
        ("14.056", ("1e999", "-1e999"), "it is out of range"),
        ("14.056", ("1e39",), "the type cannot hold it"),
        (
            "14.056",
            ("inf", "-inf", "nan", "infinity", "1_000", "", " ", "warm", "0x10"),
            "it is not a number",
        ),
        (
            "14.056",
            ("1,000.5", "1.000,5", "1 000", "1'000", "1,000,000", "1.000.000"),
            "it is not a number",
        ),
        ("5.010", ("1_0", "nan"), "it is not a number"),
        ("5.001", ("on", "off", "true", "no"), "on and off are values of 1.x only"),
        ("20.102", ("on", "false"), "on and off are values of 1.x only"),
        # Also a type with a value named so (6), as "off" was sent as 0 before.
        ("20.105", ("off",), "on and off are values of 1.x only"),
        ("1.001", ("2", "-1", "1.0", "0_1", "up", ""), "it is none of the values"),
        ("20.102", ("5", "1_0", "warm"), "it is none of the values"),
        ("16.000", ("Büro",), "'B?ro' would be sent"),
        ("16.001", ("€", "a\0b"), "characters the type does not have"),
        ("16.001", ("x" * 15, " " * 15), "it is too long"),
        ("4.001", ("ab",), "it is too long"),
        ("234.001", ("d", "12"), "the type cannot hold it"),
        ("99.999", ("1",), "the DPT is missing or not supported"),
        (None, ("1",), "the DPT is missing or not supported"),
    ],
)
async def test_a_value_that_would_become_another_is_refused(
    editor: Editor, dpt: str | None, values: tuple[str, ...], reason: str
) -> None:
    for value in values:
        assert reason in await editor.refused(value, dpt), value


@pytest.mark.parametrize(
    ("dpt", "takes"),
    [
        ("1.008", 'one of "on", "off", 0 (up), 1 (down), by number or by name'),
        ("5.001", "a whole number 0 to 100, with a point or a comma"),
        ("7.003", "a whole number 0 to 655350 in steps of 10, with"),
        ("8.010", "a finite number -327.68 to 327.67 in steps of 0.01, with"),
        ("14.056", "a finite number, with"),
        ("16.000", "a text of at most 14 characters"),
    ],
)
async def test_the_refusal_says_what_the_type_takes(
    editor: Editor, dpt: str, takes: str
) -> None:
    message = await editor.refused("not a value of the type", dpt)
    assert f"This type takes {takes}" in message


async def test_the_refusal_says_that_an_option_named_off_goes_by_its_number(
    editor: Editor,
) -> None:
    message = await editor.refused("off", "20.105")
    assert message.endswith("by number or by name (off only by its number, 6)")
    assert "only by its number" not in await editor.refused("warm", "20.102")


async def test_the_answer_names_the_value_that_is_sent(editor: Editor) -> None:
    await editor.send("21.5", "9.001")
    assert editor.answer["text"] == "21,50 °C"
    assert editor.answer["unit"] == "°C"
    assert editor.answer["fields"] is None
    # The type has steps of 0.64 there.
    await editor.send("1000.55", "9.001")
    assert editor.answer["text"] == "1000,32 °C"
    await editor.send("007", "16.001")
    assert editor.answer["text"] == "007"
    colour = {"red": 255, "green": 0, "blue": 18}
    await editor.send(colour, "232.600")
    assert editor.answer["fields"] == colour


async def test_blocked_writes_are_told_before_a_wrong_value(editor: Editor) -> None:
    editor.ctx.api.connection.block_bus_writes = True
    for value, dpt in (("warm", "9.001"), ({"red": 1}, "232.600"), ("1", None)):
        assert "Block Bus Writes is on" in await editor.refused(value, dpt)


@pytest.mark.parametrize(
    ("style", "project_address"),
    [
        ("ThreeLevel", "1/2/5"),
        ("TwoLevel", "1/517"),
        ("Free", "2565"),
    ],
)
async def test_the_projects_dpt_is_found_in_every_address_spelling(
    editor: Editor, tmp_path: Path, style: str, project_address: str
) -> None:
    await _data(
        editor.client,
        "project_new",
        path=str(tmp_path / "p.xknx"),
        group_address_style=style,
    )
    await _data(
        editor.client,
        "project_create_group_address",
        address=project_address,
        dpt="1.001",
    )
    for address in ("1/2/5", "1/517", "2565"):
        editor.sent.clear()
        result = await _data(
            editor.client, "monitor_send_write", address=address, value="1"
        )
        assert editor.sent == [(address, DPTBinary(1))]
        assert result["address"] == address
        assert result["text"] == "On"


async def test_a_given_dpt_wins_over_the_projects_dpt(
    editor: Editor, tmp_path: Path
) -> None:
    await _data(
        editor.client,
        "project_new",
        path=str(tmp_path / "p.xknx"),
        group_address_style="TwoLevel",
    )
    await _data(
        editor.client,
        "project_create_group_address",
        address="1/517",
        dpt="1.001",
    )
    result = await _data(
        editor.client,
        "monitor_send_write",
        address="2565",
        value="7",
        dpt="5.010",
    )
    assert editor.sent == [("2565", DPTArray((7,)))]
    assert result["address"] == "2565"


async def test_an_address_missing_in_the_project_has_no_dpt(
    editor: Editor, tmp_path: Path
) -> None:
    await _data(
        editor.client,
        "project_new",
        path=str(tmp_path / "p.xknx"),
    )
    await _data(
        editor.client,
        "project_create_group_address",
        address="1/2/5",
        dpt="1.001",
    )
    for address in ("1/2/6", "not an address"):
        editor.sent.clear()
        with pytest.raises(Exception, match="the DPT is missing or not supported"):
            await _data(editor.client, "monitor_send_write", address=address, value="1")
        assert editor.sent == []
