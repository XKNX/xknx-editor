from __future__ import annotations

from types import SimpleNamespace

from editor_gui.plugins.project.plugin import ProjectPlugin
from xknxeditor.app.plugins.project.service import ProjectService


def _plugin(proj: ProjectService) -> ProjectPlugin:
    plugin = ProjectPlugin.__new__(ProjectPlugin)
    log = SimpleNamespace(info=lambda *_a, **_k: None, warning=lambda *_a, **_k: None)
    plugin._api = SimpleNamespace(project=proj, log=log, run_short=None)  # type: ignore[assignment]  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]
    return plugin
