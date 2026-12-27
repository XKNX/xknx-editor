"""The value input of the windows and the MCP tool ``monitor_send_write`` take the same values and send
the same telegrams for them."""

from __future__ import annotations

import pytest
from editor_mcp.simple_values import encode_simple_value
from fastmcp.exceptions import ToolError
from xknx.dpt.dpt import DPTBase, DPTEnum, DPTNumeric
from xknx.dpt.dpt_16 import DPTString

from editor_gui.widgets import dpt_value
from editor_gui.widgets.dpt_value import DptValueInput
from xknxeditor.app.dpt import transcoder_for
from xknxeditor.app.dpt_values import number_limits, number_step
from xknxeditor.app.regional import RegionalFormat

TYPES = sorted(
    {
        f"{t.dpt_main_number}.{t.dpt_sub_number:03d}"
        if t.dpt_sub_number is not None
        else f"DPT-{t.dpt_main_number}"
        for t in DPTBase.dpt_class_tree()
        if t.has_distinct_dpt_numbers()
    }
)
NUMBERS = [
    *("0", "1", "-1", "7", "007", "15", "20", "64", "65", "100", "101", "255", "256"),
    *("1.5", "1,5", "21,5", "1.39", "1,395", "20.0", "1e2", "-273", "-274", "1000.55"),
    *(
        "4294967295",
        "4294967296",
        "1e38",
        "1e39",
        "1e999",
        "nan",
        "inf",
        "1_0",
        "x",
        "",
    ),
]
TEXTS = [
    "",
    "a",
    "7",
    "007",
    "on",
    "no",
    "de",
    "DE",
    "1,5",
    " a ",
    " ",
    "Büro",
    "€",
    "x" * 15,
]


def _window(dpt: str, text: str) -> object:
    """The payload of ``text`` typed into the window, None when it is refused."""
    entry = DptValueInput("value")
    assert entry.can_write(dpt, {})
    editor = entry._editor
    assert isinstance(editor, (dpt_value._Number, dpt_value._Text))
    editor.text = text
    payload = entry.payload()
    assert (payload is None) == bool(entry.error)
    return payload


def _mcp(dpt: str, text: str) -> object:
    try:
        return encode_simple_value(dpt, text)
    except ToolError:
        return None


@pytest.mark.parametrize("separators", [(",", "."), (".", ","), (".", "\u2019")])
def test_numbers_and_texts(
    monkeypatch: pytest.MonkeyPatch, separators: tuple[str, str]
) -> None:
    decimal, group = separators
    regional = RegionalFormat(decimal=decimal, group=group, short_date="dd.MM.yyyy")
    monkeypatch.setattr(dpt_value, "regional_format", lambda: regional)
    sent = refused = 0
    for dpt in TYPES:
        transcoder = transcoder_for(dpt)
        assert transcoder is not None
        if issubclass(transcoder, DPTNumeric):
            low, high = number_limits(transcoder)
            step = number_step(transcoder)
            edges = [low, high, low - step, high + step]
            values = NUMBERS + [f"{edge:.15g}" for edge in edges]
        elif issubclass(transcoder, DPTString):
            values = TEXTS
        else:
            continue
        for value in values:
            window = _window(dpt, value)
            assert _mcp(dpt, value) == window, (dpt, value)
            sent += window is not None
            refused += window is None
    assert sent > 1000 and refused > 1000


def test_options() -> None:
    """Each option of the window is sent for its number and for its name."""
    count = 0
    for dpt in TYPES:
        transcoder = transcoder_for(dpt)
        if transcoder is None or not issubclass(transcoder, DPTEnum):
            continue
        entry = DptValueInput("value")
        assert entry.can_write(dpt, {})
        editor = entry._editor
        assert isinstance(editor, dpt_value._Choice)
        for index, member in enumerate(transcoder.get_valid_values()):
            editor.selected = index
            payload = entry.payload()
            assert _mcp(dpt, str(int(member.value))) == payload
            # "off" is taken for 1.x only (20.105 has a value of this name).
            if dpt.startswith(("1.", "DPT-1")) or member.name != "OFF":
                assert _mcp(dpt, member.name.lower()) == payload
            count += 1
    assert count > 40
