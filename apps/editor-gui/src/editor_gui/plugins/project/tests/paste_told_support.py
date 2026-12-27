from __future__ import annotations

from typing import Any

from editor_gui.plugins.project.tests.extended_copy_support import _plugin
from xknxeditor.app.plugins.project.paste import PasteKind, PasteTarget
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj.core.paste import PasteOptions

_NO_CURRENT_LINE = (
    'Line and individual address: the building part has no "Current Line",'
    ' set it in the "Device" tab'
)
_NO_FREE_ADDRESS = "Individual address: the line has no free one"


def _space(
    proj: ProjectService, kind: str, name: str, parent: int | None = None
) -> int:
    space = proj.create_space(parent, kind, name)
    assert space is not None
    return space


def _paste(
    proj: ProjectService,
    kind: PasteKind,
    ids: list[int],
    target: PasteTarget,
    count: int = 1,
) -> list[str]:
    """Paste as the dialog and a drop with Ctrl held do: the messages shown."""
    plugin: Any = _plugin(proj)
    told: list[str] = []
    plugin._report = lambda text: told.append(text) if text else None
    plugin._start_paste(kind, ids, target, PasteOptions(count=count))
    return told
