"""Gira DALI groups sync tests."""

from __future__ import annotations

from editor_gui.plugins.project.strings import S
from xknxeditor.app.gira_dali import read_project_line
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.dali.gira import encode_ibn_b64
from xknxeditor.dali.gira_codecs import encode_group_assignments

from .gira_dali_window import GiraWindow
from .gira_dali_window import gira_window as gira_window


async def test_sync_refreshes_selected_ecg_groups(window: GiraWindow) -> None:
    window.values["R_0_3"] = encode_ibn_b64(encode_group_assignments({}))
    window.frame(M.SIEMENS_DALI_SCAN_BUS)
    await window.execute(writes=False)
    assert not window.edits
    window.frame(S.GIRA_DALI_SYNC_TO_PROJECT)
    assert S.GIRA_DALI_DIFFERS in window.messages
    assert len(window.edits) == 1
    window.frame(f"{S.E64_APPLY}##edit_groups")
    assert S.GIRA_DALI_IN_SYNC in window.messages
    assert S.GIRA_DALI_DOWNLOAD_NEEDED in window.messages
    line = read_project_line(window.device, 0)
    assert line is not None and line.ecgs[0].groups == (1,)
    assert len(window.edits) == 1
