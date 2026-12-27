from __future__ import annotations

from concurrent.futures import Future
from pathlib import Path

from editor_mcp.tests.buttons_support import ONLINE, _queue, _setup
from editor_mcp.tests.buttons_support import (
    _offline_handlers_end_in_start as _offline_handlers_end_in_start,
)

from editor_gui.plugins.project.plugin import ProjectPlugin
from xknxeditor.app.plugins.project.program_queue import QueueItem
from xknxeditor.prod.parser_v2.ui import UiButton


def test_a_click_queues_an_online_button_without_an_origin(tmp_path: Path) -> None:
    ctx, operations, node_id = _setup(tmp_path)
    started: list[QueueItem] = []
    _queue(operations, lambda item: started.append(item) or Future())
    device = ctx.api.project.find_device_by_node_id(node_id)
    button = UiButton(id=ONLINE, text="Online", online="ConnectionOriented")
    ProjectPlugin(ctx.api)._handle_button(device, button)  # pyright: ignore[reportPrivateUsage]
    assert [(i.origin, i.ended) for i in started] == [(None, None)]
