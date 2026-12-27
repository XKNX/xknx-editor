"""Gira DALI scene tests."""

from __future__ import annotations

from editor_gui.plugins.project.strings import S
from xknxeditor.app.plugins.project.messages import S as M

from .gira_dali_window import GiraWindow
from .gira_dali_window import gira_window as gira_window


async def test_select_first_configured_scene_after_manual_number(
    window: GiraWindow,
) -> None:
    window.tab = "scenes"
    window.inputs[f"{S.DALI_SCENE} (1..64)"] = 64
    window.frame(M.E64_CALL_SCENE)
    await window.execute(writes=True)
    window.inputs[f"{S.E64_SCENES}##configured_scene"] = 0
    window.frame(M.GIRA_DALI_LEARN_SCENE)
    await window.execute(writes=True)
    assert window.gateway.funcs == [bytes([40, 64]), bytes([41, 1])]
