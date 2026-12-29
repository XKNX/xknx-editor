"""An MCP client reads values in English, whatever the language of the window."""

from __future__ import annotations

from typing import Any

import pytest
from xknx.cemi import CEMIFrame, CEMILData, CEMIMessageCode
from xknx.dpt.payload import DPTArray, DPTBinary
from xknx.telegram import GroupAddress, IndividualAddress, Telegram
from xknx.telegram.apci import GroupValueWrite

from editor_mcp.tests.monitor_compound_values_support import Editor
from editor_mcp.tests.monitor_compound_values_support import editor as editor
from editor_mcp.tests.server_support import _data
from xknxeditor.app import i18n
from xknxeditor.app.plugins.monitor.formatting import group_value_text


async def test_values_are_the_same_in_two_languages(
    editor: Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    values = (
        ("1/1/1", "1.001", DPTBinary(0), "Off"),
        ("1/1/2", "20.102", DPTArray((1,)), "Comfort"),
        ("1/1/3", "2.001", DPTBinary(3), "Forced: On"),
        ("1/1/4", "3.007", DPTBinary(0b1011), "Increase 25%"),
    )
    for address, _dpt, payload, _text in values:
        data = CEMILData.init_from_telegram(
            Telegram(
                destination_address=GroupAddress(address),
                payload=GroupValueWrite(payload),
            ),
            src_addr=IndividualAddress("1.1.1"),
        )
        frame = CEMIFrame(code=CEMIMessageCode.L_DATA_IND, data=data)
        editor.ctx.monitor.on_raw_cemi(frame.to_knx())
    answers: list[list[Any]] = []
    for locale in ("en", "de"):
        monkeypatch.setattr(i18n, "_current_locale", locale)
        answers.append(
            [
                await _data(editor.client, "monitor_latest", address=address, dpt=dpt)
                for address, dpt, _payload, _text in values
            ]
        )
    # The window is in German by now.
    assert group_value_text(DPTBinary(0), "1.001") == "Aus"
    assert [answer["text"] for answer in answers[0]] == [text for *_, text in values]
    assert answers[0] == answers[1]
