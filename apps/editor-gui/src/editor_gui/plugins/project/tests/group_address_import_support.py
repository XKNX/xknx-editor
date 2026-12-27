from pathlib import Path
from types import SimpleNamespace
from typing import Any

from editor_gui.plugins.project.ui.group_addresses import GroupAddressesPanel
from xknxeditor.app.plugins.project.service import ProjectService


def _import(project: ProjectService, path: Path) -> str:
    """The text of the result dialog after ``path`` was chosen."""
    dialog = SimpleNamespace(ready=lambda: True, result=lambda: [str(path)])
    panel: Any = SimpleNamespace(
        _import_dialog=dialog,
        _on_import=project.import_group_addresses,
        _import_message="",
        _open_import_result=False,
    )
    GroupAddressesPanel._poll_import(panel)  # pyright: ignore[reportPrivateUsage]
    assert panel._open_import_result
    return panel._import_message
