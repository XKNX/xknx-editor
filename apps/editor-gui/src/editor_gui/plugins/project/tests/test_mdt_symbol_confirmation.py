"""Exercise the MDT panel without a vendor project or a KNX connection."""

from unittest.mock import Mock

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import mdt_dca
from xknxeditor.app.plugins.project.messages import S as M

from .mdt_panel import frame as frame
from .mdt_panel import project as project


def test_program_confirmation_does_not_send_replaced_symbols(
    project, frame, monkeypatch
):
    node = project.devices[0].node_id
    project.set_mdt_symbol(node, 0, "00" * 4096)
    queue = Mock()
    panel = mdt_dca.MdtDcaPanel(queue)
    monkeypatch.setattr(mdt_dca, "wrapped_checkbox", lambda *_: (True, False))
    monkeypatch.setattr(mdt_dca, "dialog_buttons", lambda *_: None)
    assert S.MDT_PROGRAM_CONFIRM in frame(M.MDT_PROGRAM_SYMBOLS, window=panel)
    project.set_mdt_symbol(node, 0, "ff" * 4096)
    monkeypatch.setattr(mdt_dca, "dialog_buttons", lambda *_: 0)
    frame(window=panel)
    queue.assert_not_called()
