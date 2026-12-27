"""Exercise the MDT panel without a vendor project or a KNX connection."""

from concurrent.futures import Future
from types import SimpleNamespace
from unittest.mock import Mock

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import mdt_dca
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.vendor.mdt.symbols import (
    encode_symbol,
)

from .mdt_panel import frame as frame
from .mdt_panel import project as project


def test_symbol_export_reports_write_failure(project, frame, tmp_path, monkeypatch):
    project.set_mdt_symbol(project.devices[0].node_id, 0, "00" * 4096)
    path = tmp_path / "missing" / "symbol.png"
    dialog = SimpleNamespace(ready=lambda: True, result=lambda: str(path))
    monkeypatch.setattr(mdt_dca.file_dialogs, "save_file", Mock(return_value=dialog))
    frame(S.MDT_EXPORT_SYMBOL)
    assert any(repr(str(path)) in text for text in frame())


def test_comparison_belongs_to_the_queried_address(project, frame):
    device = project.devices[0]
    node = device.node_id
    target = project.prepare_mdt_symbol_read(node)
    project.apply_mdt_symbol_read(
        target, dict.fromkeys(range(20), encode_symbol(bytes(4096)))
    )
    operation = SimpleNamespace(ended=Future())
    queue = Mock(return_value=operation)
    panel = mdt_dca.MdtDcaPanel(queue)
    frame(M.MDT_COMPARE_SYMBOLS, window=panel)
    operation.ended.set_result(SimpleNamespace(message="", result={0: True}))
    match = (
        f"{project.mdt_symbols(node)['slot_info'][0]['name']}: {S.GENERIC_PLUGIN_MATCH}"
    )
    assert match in frame(window=panel)
    assert project.set_device_individual_address(
        node, device.individual_address, "1.1.99"
    )
    assert match not in frame(window=panel)
