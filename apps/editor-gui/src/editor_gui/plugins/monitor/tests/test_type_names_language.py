"""The datapoint types of the monitors in the language of the user interface."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.monitor.tests.saved_with_project_support import Editor
from xknxeditor.app import i18n, settings
from xknxeditor.app.plugins.monitor import persistence
from xknxeditor.app.plugins.monitor.formatting import dpt_text
from xknxeditor.prod import parse_master_xml

_MASTER = b"""<KNX xmlns="http://knx.org/xml/project/23">
<MasterData Id="MD-1" Version="308" Signature=""><DatapointTypes>
<DatapointType Id="DPT-1" Number="1" Name="1.xxx" Text="1-bit" SizeInBit="1">
<DatapointSubtypes><DatapointSubtype Id="DPST-1-1" Number="1" Name="A" Text="switch"/>
</DatapointSubtypes></DatapointType></DatapointTypes>
<Languages><Language Identifier="de-DE"><TranslationUnit RefId="MD-1">
<TranslationElement RefId="DPST-1-1"><Translation AttributeName="Text" Text="Schalten"/>
</TranslationElement></TranslationUnit></Language></Languages></MasterData></KNX>"""


@pytest.fixture(autouse=True)
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    for module in (settings, persistence):
        monkeypatch.setattr(module, "config_dir", lambda: tmp_path)
    ctx = imgui.create_context()
    yield
    imgui.destroy_context(ctx)


def test_the_type_names_follow_the_language(monkeypatch: pytest.MonkeyPatch) -> None:
    plugin: Any = Editor(monkeypatch, persist=False).plugin
    # Its turn has not come: a change of the language does not wait for it.
    plugin._api.late_view = lambda _name: False
    plugin._api.connection.master = parse_master_xml(_MASTER)
    english = plugin._project_index(late=True)
    assert dpt_text("DPST-1-1", english.type_names) == "1.001 Switch"
    monkeypatch.setattr(i18n, "_current_locale", "de")
    german = plugin._project_index(late=True)
    assert dpt_text("DPST-1-1", german.type_names) == "1.001 Schalten"
    assert plugin._project_index(late=True) is german
