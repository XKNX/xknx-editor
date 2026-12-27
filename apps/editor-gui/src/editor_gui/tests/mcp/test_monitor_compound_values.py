from __future__ import annotations

from typing import Any

import pytest
from editor_mcp.tests.monitor_compound_values_support import (
    ADDRESS,
    Editor,
    Payload,
    _fields,
    _values,
)
from editor_mcp.tests.monitor_compound_values_support import editor as editor
from editor_mcp.tests.server_support import _data
from xknx.dpt.dpt import DPTComplex

from editor_gui.widgets import dpt_value
from editor_gui.widgets.dpt_value import DptValueInput
from xknxeditor.app.regional import RegionalFormat


def _types() -> list[str]:
    return [
        f"DPT-{t.dpt_main_number}"
        if t.dpt_sub_number is None
        else f"DPST-{t.dpt_main_number}-{t.dpt_sub_number}"
        for t in DPTComplex.dpt_class_tree()
        if issubclass(t, DPTComplex) and t.dpt_main_number is not None
    ]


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
