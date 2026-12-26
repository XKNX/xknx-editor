"""MCP: values made of several fields (a time, a colour, ...) are sent and read as an object of the
fields, and what the windows refuse is refused with the field and what it takes.

Nothing reaches a bus: the way through another program's connection is replaced by a list."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client
from xknx.cemi import CEMIFrame, CEMILData, CEMIMessageCode
from xknx.dpt.dpt import DPTComplex
from xknx.dpt.payload import DPTArray, DPTBinary
from xknx.telegram import GroupAddress, IndividualAddress, Telegram
from xknx.telegram.apci import GroupValueRead, GroupValueWrite

from editor_gui import local_time
from editor_gui.dpt_fields import CompoundField, compound_type
from editor_gui.dpt_formats import DptFormat, SubtypeFormat
from editor_gui.plugins.connection.write_guard import set_protected
from editor_gui.plugins.mcp.context import McpContext, ProjectBusyError
from editor_gui.plugins.mcp.server import build_server
from editor_gui.plugins.mcp.tools import monitor
from editor_gui.plugins.monitor import formatting
from editor_gui.plugins.monitor.records import MonitorRecord, RecordKind
from editor_gui.plugins.monitor.service import LiveValue, MonitorKind
from editor_gui.regional import RegionalFormat
from editor_gui.widgets import dpt_value
from editor_gui.widgets.dpt_value import DptValueInput

from .test_server import _build_ctx, _data

Payload = DPTBinary | DPTArray
ADDRESS = "1/2/3"


class Editor:
    """The MCP server of an editor whose telegrams end in :attr:`sent`."""

    def __init__(self, ctx: McpContext, client: Client) -> None:
        self.ctx = ctx
        self.client = client
        self.sent: list[tuple[str, Payload]] = []
        ctx.monitor.elsewhere_available = lambda: True
        ctx.monitor.send_elsewhere = self._send

    def _send(self, address: str, apci: Any) -> bool:
        self.sent.append((address, getattr(apci, "value", None)))
        return True

    async def send(self, value: Any, dpt: str | None = None) -> Payload:
        self.sent.clear()
        result = await _data(
            self.client, "monitor_send_write", address=ADDRESS, value=value, dpt=dpt
        )
        assert result == {"status": "queued", "address": ADDRESS}
        [(address, payload)] = self.sent
        assert address == ADDRESS
        return payload

    async def refused(self, value: Any, dpt: str | None = None) -> str:
        self.sent.clear()
        with pytest.raises(Exception) as error:
            await _data(
                self.client, "monitor_send_write", address=ADDRESS, value=value, dpt=dpt
            )
        assert self.sent == []
        return str(error.value)

    def seen(self, payload: Payload) -> None:
        """A device wrote ``payload``."""
        self.ctx.monitor._values[ADDRESS] = LiveValue(payload, datetime.now(), "Write")


@pytest.fixture
async def editor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[Editor]:
    german = RegionalFormat(decimal=",", group=".", short_date="dd.MM.yyyy")
    for module in (monitor, formatting, local_time):
        monkeypatch.setattr(module, "regional_format", lambda: german)
    ctx = _build_ctx(tmp_path)
    async with Client(build_server(ctx)) as client:
        yield Editor(ctx, client)


# --- Sending ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("dpt", "value", "payload"),
    [
        ("232.600", {"red": 255, "green": 0, "blue": 18}, DPTArray((255, 0, 18))),
        ("DPST-232-600", {"blue": 1, "green": 2, "red": 3}, DPTArray((3, 2, 1))),
        # A whole number may come as 255.0.
        ("232.600", {"red": 255.0, "green": 0, "blue": 0}, DPTArray((255, 0, 0))),
        ("3.007", {"control": "increase", "step_code": 3}, DPTBinary(0b1011)),
        (
            "10.001",
            {"hour": 23, "minutes": 5, "seconds": 59, "day": "friday"},
            DPTArray((0xB7, 5, 59)),
        ),
        ("11.001", {"year": 1999, "month": 2, "day": 28}, DPTArray((28, 2, 99))),
        ("18.001", {"scene_number": 5, "learn": True}, DPTArray((0x84,))),
    ],
)
async def test_an_object_of_fields_is_sent(
    editor: Editor, dpt: str, value: dict[str, Any], payload: Payload
) -> None:
    assert await editor.send(value, dpt) == payload


@pytest.mark.parametrize(
    ("dpt", "value", "payload"),
    [
        ("1.001", "on", DPTBinary(1)),
        ("1.001", "off", DPTBinary(0)),
        ("1.001", "1", DPTBinary(1)),
        ("5.010", "200", DPTArray((200,))),
        ("9.001", "21.5", DPTArray((0x0C, 0x33))),
        ("16.000", "ab", DPTArray(b"ab".ljust(14, b"\0"))),
        ("16.000", '{"a": 1}', DPTArray(b'{"a": 1}'.ljust(14, b"\0"))),
    ],
)
async def test_a_simple_value_is_sent_as_before(
    editor: Editor, dpt: str, value: str, payload: Payload
) -> None:
    assert await editor.send(value, dpt) == payload


async def test_a_simple_type_takes_no_fields(editor: Editor) -> None:
    message = await editor.refused({"value": 1}, "5.010")
    assert "this type takes a text, not an object" in message
    assert "DPT None" in await editor.refused({"red": 1})
    assert "could not encode value 'warm'" in await editor.refused("warm", "9.001")


# 19.001: octet 7 has a bit for each part that is not valid (day of week 0x04, working day 0x20,
# year 0x10, date 0x08, time 0x02).
@pytest.mark.parametrize("null", [False, True], ids=["left out", "null"])
async def test_a_field_left_out_is_not_valid(editor: Editor, null: bool) -> None:
    red: dict[str, Any] = {"red": None} if null else {}
    assert await editor.send({"green": 9, **red}, "251.600") == DPTArray(
        (0, 9, 0, 0, 0, 0b0100)
    )
    off = {item.name: False for item in _fields("19.001") if item.kind == "boolean"}
    working_day: dict[str, Any] = {"working_day": None} if null else {}
    assert await editor.send({**off, **working_day}, "19.001") == DPTArray(
        (0, 0, 0, 0, 0, 0, 0x3E, 0)
    )
    # No day of the week is a value of its own in 10.001.
    day: dict[str, Any] = {"day": None} if null else {}
    time = {"hour": 1, "minutes": 2, "seconds": 3, **day}
    assert await editor.send(time, "10.001") == DPTArray((1, 2, 3))


@pytest.mark.parametrize(
    ("dpt", "value", "name"),
    [
        ("232.600", {"red": 1, "blue": 2}, "green"),
        ("232.600", {"red": 1, "green": None, "blue": 2}, "green"),
        ("11.001", {"year": 2026, "month": 12}, "day"),
        # Off and 0 are values: they are not sent unless they are given.
        ("18.001", {"scene_number": 5}, "learn"),
        ("229.001", None, "exponent"),
    ],
)
async def test_a_field_that_is_always_valid_has_to_be_given(
    editor: Editor, dpt: str, value: dict[str, Any] | None, name: str
) -> None:
    if value is None:
        value = {
            item.name: _values(item)[0] for item in _fields(dpt) if item.name != name
        }
    assert f"{name} is missing" in await editor.refused(value, dpt)


@pytest.mark.parametrize(
    ("dpt", "change", "message"),
    [
        ("232.600", {"red": 256}, "red takes whole number 0 to 255"),
        ("232.600", {"red": -1}, "red takes whole number 0 to 255"),
        ("232.600", {"red": 1.5}, "red takes whole number 0 to 255"),
        ("232.600", {"red": "255"}, "red takes whole number 0 to 255"),
        ("232.600", {"red": True}, "red takes whole number 0 to 255"),
        ("232.600", {"red": [1]}, "red takes whole number 0 to 255"),
        ("232.600", {"white": 1}, "unknown field 'white'"),
        ("232.600", {"Red": 1}, "unknown field 'Red'"),
        ("3.007", {"control": "up"}, 'control takes one of "decrease", "increase"'),
        ("3.007", {"control": True}, 'control takes one of "decrease", "increase"'),
        ("18.001", {"learn": 1}, "learn takes true or false"),
        ("18.001", {"learn": "on"}, "learn takes true or false"),
        ("225.001", {"time_period": 150}, "time_period would be sent as another"),
        ("251.600", {"red": 1, "green": 256}, "green takes whole number 0 to 255"),
    ],
)
async def test_a_wrong_value_is_refused_with_its_field(
    editor: Editor, dpt: str, change: dict[str, Any], message: str
) -> None:
    good = {item.name: _values(item)[0] for item in _fields(dpt)}
    if dpt == "225.001":
        good["time_period"] = 100
    await editor.send(good, dpt)
    assert message in await editor.refused({**good, **change}, dpt)


async def test_fields_that_do_not_go_together_are_refused(editor: Editor) -> None:
    message = await editor.refused({"x_axis": 0.5}, "242.600")
    assert "Provide both x_axis and y_axis" in message
    flags = {item.name: False for item in _fields("19.001") if item.kind == "boolean"}
    message = await editor.refused({**flags, "month": 5}, "19.001")
    assert "month would be sent as another value" in message


@pytest.mark.parametrize("value", ["on", "255", "", '{"red": 1'])
async def test_the_refusal_tells_every_field(editor: Editor, value: str) -> None:
    message = await editor.refused(value, "10.001")
    assert "takes an object" in message
    for text in (
        "hour: whole number 0 to 23;",
        "seconds: whole number 0 to 59;",
        'day: one of "no_day", "monday"',
        '"sunday" (may be left out: not valid)',
    ):
        assert text in message
    message = await editor.refused(value, "225.001")
    assert "time_period: whole number 100 to 6553500, smallest step 100" in message
    assert "working_day: true or false (may be left out" in await editor.refused(
        value, "19.001"
    )


# --- The same as in the window ---------------------------------------------------------------


def _types() -> list[str]:
    return [
        f"DPT-{t.dpt_main_number}"
        if t.dpt_sub_number is None
        else f"DPST-{t.dpt_main_number}-{t.dpt_sub_number}"
        for t in DPTComplex.dpt_class_tree()
        if issubclass(t, DPTComplex) and t.dpt_main_number is not None
    ]


def _fields(dpt: str) -> list[CompoundField]:
    compound = compound_type(dpt, {})
    assert compound is not None
    return compound.fields


def _values(item: CompoundField) -> list[Any]:
    """Values of ``item``: the smallest, one between and the largest, or each option."""
    if item.kind == "enum":
        return [item.options[0], item.options[len(item.options) // 2], item.options[-1]]
    if item.kind in ("boolean", "switch"):
        return [False, True, True]
    low, high = item.minimum, item.maximum
    assert low is not None and high is not None
    if item.kind == "float":
        return [low, 0.5 if low <= 0.5 <= high else (low + high) / 2, high]
    middle = int((low + high) // 2)
    step = int(item.resolution or 1)
    return [int(low), middle - middle % step, int(high)]


def _entered(dpt: str, values: dict[str, Any]) -> tuple[Payload | None, str]:
    """What the window sends when ``values`` are entered there, and its message."""
    window = DptValueInput("value")
    assert window.can_write(dpt, {})
    editor = window._editor
    assert isinstance(editor, dpt_value._Fields)
    for item in editor.fields:
        value = values.get(item.name)
        if item.kind == "enum":
            item.selected = item.choices.index(value)
        elif item.kind == "switch":
            item.selected = [None, False, True].index(value)
        elif item.kind == "boolean":
            item.checked = value
        else:
            item.text = "" if value is None else str(value)
    return window.payload(), window.error


@pytest.mark.parametrize("dpt", _types())
async def test_every_compound_type_is_sent_as_from_the_window(
    editor: Editor, monkeypatch: pytest.MonkeyPatch, dpt: str
) -> None:
    monkeypatch.setattr(dpt_value, "regional_format", RegionalFormat)
    fields = _fields(dpt)
    cases = [{f.name: _values(f)[place] for f in fields} for place in range(3)]
    # Everything that can be not valid left out, all together and one by one.
    optional = [f.name for f in fields if f.can_be_not_valid and f.default is None]
    for names in ([*optional], *([name] for name in optional)):
        cases.append({**cases[1], **dict.fromkeys(names)})
    sent = 0
    for values in cases:
        expected, _error = _entered(dpt, values)
        given = {name: value for name, value in values.items() if value is not None}
        if expected is None:
            await editor.refused(given, dpt)
            continue
        sent += 1
        assert await editor.send(given, dpt) == expected
        # Read back, it has the same form, and is the same value when it is sent again.
        editor.seen(expected)
        latest = await _data(editor.client, "monitor_latest", address=ADDRESS, dpt=dpt)
        assert set(latest["fields"]) == {f.name for f in fields}
        for item in fields:
            value, read = values[item.name], latest["fields"][item.name]
            if item.kind == "float" and value is not None:
                assert read == pytest.approx(value, rel=1e-2, abs=0.1)
            else:
                assert read == value
        assert await editor.send(latest["fields"], dpt) == expected
    assert sent


def test_a_main_type_is_written_as_its_subtype_in_the_master_data() -> None:
    def options(formats: dict[str, DptFormat]) -> list[str]:
        compound = compound_type("DPT-2", formats)
        assert compound is not None
        return next(item.options for item in compound.fields if item.name == "value")

    assert options({}) == ["false", "true"]
    assert options({"DPT-2": SubtypeFormat("DPST-2-1")}) == ["off", "on"]


# --- Reading ---------------------------------------------------------------------------------


def _write(payload: Payload, address: str = ADDRESS) -> bytes:
    return _frame(GroupValueWrite(payload), address)


def _frame(apci: Any, address: str) -> bytes:
    data = CEMILData.init_from_telegram(
        Telegram(destination_address=GroupAddress(address), payload=apci),
        src_addr=IndividualAddress("1.1.1"),
    )
    return CEMIFrame(code=CEMIMessageCode.L_DATA_IND, data=data).to_knx()


async def test_the_type_comes_from_the_project(editor: Editor, tmp_path: Path) -> None:
    client = editor.client
    await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
    for address, dpt in ((ADDRESS, "DPST-232-600"), ("1/2/4", "DPST-9-1")):
        await _data(
            client,
            "project_create_group_address",
            address=address,
            dpt=dpt,
        )
    red = {"red": 255, "green": 0, "blue": 0}
    payload = DPTArray((255, 0, 0))
    assert await editor.send(red) == payload

    editor.seen(payload)
    latest = await _data(client, "monitor_latest", address=ADDRESS)
    assert (latest["fields"], latest["payload"]) == (red, str(payload))
    assert (latest["text"], latest["unit"]) == ("R 255, G 0, B 0", None)
    # The address in another spelling.
    assert (await _data(client, "monitor_latest", address="2563"))["fields"] == red

    editor.ctx.monitor.channels[MonitorKind.GROUP].log.replace(
        [
            MonitorRecord(RecordKind.TELEGRAM, 100, raw)
            for raw in (
                _write(payload),
                _write(DPTArray((0x0C, 0x33)), "1/2/4"),
                _write(payload, "1/2/5"),
                _frame(GroupValueRead(), ADDRESS),
                # Not a value of the type.
                _write(DPTArray((1,))),
            )
        ]
    )
    items = (await _data(client, "monitor_telegrams"))["items"]
    assert [item["fields"] for item in items] == [red, None, None, None, None]
    # As the window shows them: with the unit, raw without a type or of another length.
    assert [(item["text"], item["unit"]) for item in items] == [
        ("R 255, G 0, B 0", None),
        ("21,50 °C", "°C"),
        ("FF 00 00", None),
        (None, None),
        ("$01", None),
    ]


async def test_a_fresh_value_has_its_fields(editor: Editor) -> None:
    def answer(_address: str, _apci: Any) -> bool:
        editor.seen(DPTArray((28, 2, 99)))
        return True

    editor.ctx.monitor.send_elsewhere = answer
    value = await _data(
        editor.client, "monitor_read_value", address=ADDRESS, dpt="11.001"
    )
    assert value["fields"] == {"year": 1999, "month": 2, "day": 28}
    assert (value["text"], value["unit"]) == ("28.02.1999", None)


async def test_a_value_is_told_as_in_the_group_monitor(editor: Editor) -> None:
    for payload, dpt, text, unit in (
        (DPTArray((0x0C, 0x33)), "9.001", "21,50 °C", "°C"),
        (DPTArray((128,)), "DPST-5-1", "50,2%", "%"),
        (DPTBinary(1), "1.001", "On", None),
        (DPTBinary(0b1011), "3.007", "Increase 25%", None),
        (DPTBinary(1), None, "$01", None),
    ):
        editor.seen(payload)
        latest = await _data(editor.client, "monitor_latest", address=ADDRESS, dpt=dpt)
        assert (latest["text"], latest["unit"]) == (text, unit)
        assert latest["payload"] == str(payload)


async def test_the_monitor_is_read_while_a_project_opens(
    editor: Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    def busy(*_args: Any, **_kwargs: Any) -> Any:
        raise ProjectBusyError("project busy")

    editor.seen(DPTArray((255, 0, 0)))
    monkeypatch.setattr(McpContext, "run_locked", busy)
    latest = await _data(editor.client, "monitor_latest", address=ADDRESS)
    assert latest["fields"] is None


# --- What is never sent ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "dpt"), [({"red": 1, "green": 2, "blue": 3}, "232.600"), ("on", "1.001")]
)
async def test_blocked_and_protected_writes_are_refused(
    editor: Editor, value: Any, dpt: str
) -> None:
    connection = editor.ctx.api.connection
    connection.block_bus_writes = True
    assert "Block Bus Writes is on" in await editor.refused(value, dpt)
    connection.block_bus_writes = False
    set_protected(["1/2/"])
    try:
        assert "protected group 1/2/" in await editor.refused(value, dpt)
    finally:
        set_protected([])
    await editor.send(value, dpt)


async def test_without_a_connection_nothing_is_sent(editor: Editor) -> None:
    editor.ctx.monitor.elsewhere_available = lambda: False
    assert "no KNX connection" in await editor.refused(
        {"red": 1, "green": 2, "blue": 3}, "232.600"
    )
