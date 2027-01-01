"""Where the user reads that the symbols of an MDT display are lost: the dialog after an update,
the result of the MCP tool, and the message of Replace Device."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from editor_mcp.context import McpContext
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from fastmcp import Client

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests.application_update_loss_support import (
    SAME,
    made_application,
)
from editor_gui.plugins.project.tests.replace_device_support import _plugin
from editor_gui.plugins.project.ui.update_loss import update_loss_sections
from xknxeditor.app.plugins.project.messages import S as APP_S
from xknxeditor.catalog.core.hardware import ProgramSummary

OLD = "M-0083_A-0098-11-0000"
SAME_SYMBOLS = "M-0083_A-0098-12-0000"
OTHER_SYMBOLS = "M-0083_A-0054-14-0000"


class Buttons:
    """A project with push buttons, each with a symbol of its own."""

    def __init__(self, ctx: McpContext, monkeypatch: pytest.MonkeyPatch) -> None:
        self.ctx, self.project = ctx, ctx.api.project
        self._monkeypatch = monkeypatch
        self._apps = {
            app: made_application(app, version, SAME, {1: 3})
            for version, app in enumerate((OLD, SAME_SYMBOLS, OTHER_SYMBOLS), 1)
        }
        monkeypatch.setattr(self.project._catalog, "get_application", self._apps.get)

    def add(self, name: str) -> int:
        node = self.project.add_device(
            "M-0083_H-1-1_P-1", f"HP-{OLD}", name, self._apps[OLD]
        )
        assert node is not None
        self.project.set_mdt_symbol(node, 7, bytes(4096).hex())
        return node

    def new_version(self, app: str) -> None:
        program = ProgramSummary(
            id=f"HP-{app}",
            hardware_id="M-0083_H-1-1",
            application_id=app,
            application_name="Push button",
            application_number=1,
            application_version=2,
            registration_status="Registered",
        )
        self._monkeypatch.setattr(
            self.project, "local_update_target", lambda _: program
        )


@pytest.fixture
def buttons(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Buttons]:
    ctx = _build_ctx(tmp_path)
    ctx.api.project.new(tmp_path / "p.xknx")
    yield Buttons(ctx, monkeypatch)
    ctx.api.project.close()


@pytest.mark.parametrize(
    ("app", "named"), [(SAME_SYMBOLS, False), (OTHER_SYMBOLS, True)]
)
async def test_the_mcp_result_and_the_dialog_name_lost_symbols(
    buttons: Buttons, app: str, named: bool
) -> None:
    node = buttons.add("Hall")
    buttons.new_version(app)
    lost = [APP_S.MDT_SAVED_SYMBOLS] if named else []

    async with Client(build_server(buttons.ctx)) as client:
        result = await _data(client, "project_update_application", node_id=node)
    assert result["removed"]["plugin_data"] == lost

    assert buttons.project.undo()
    device = buttons.project.find_device_by_node_id(node)
    assert device is not None
    updated = buttons.project.update_application(device)
    assert updated is not None
    assert update_loss_sections(updated.lost) == (
        [(S.EDITOR_TAB_PLUGIN_PARAMS, lost)] if named else []
    )


def test_replace_device_names_the_symbols(buttons: Buttons) -> None:
    old, template = buttons.add("Old"), buttons.add("Template")
    _, errors = _plugin(buttons.project).tools_replace_device(old, template)
    assert errors == [APP_S.MDT_SAVED_SYMBOLS]
    # Undo brings them back.
    assert buttons.project.undo()
    assert [s["slot"] for s in buttons.project.mdt_symbols(old)["symbols"]] == [7]
