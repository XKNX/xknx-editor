from __future__ import annotations

from types import SimpleNamespace

from editor_gui.plugins.project.plugin import ProjectPlugin
from xknxeditor.app.plugins.project.service import ProjectService


def _group(proj: ProjectService, address: str) -> int:
    main = next(
        r for r in proj.get_group_range_tree() if r.address == address.split("/")[0]
    )
    return next((r.id for r in main.children if r.address == address), main.id)


def _shift(proj: ProjectService, *ids: int) -> str | None:
    plugin = ProjectPlugin.__new__(ProjectPlugin)
    log = SimpleNamespace(info=lambda *_a, **_k: None, warning=lambda *_a, **_k: None)
    plugin._api = SimpleNamespace(project=proj, log=log)  # type: ignore[attr-defined]  # pyright: ignore[reportPrivateUsage, reportAttributeAccessIssue]
    changed, errors = plugin.tools_shift_group_addresses([*ids], 2048)
    assert changed == (0 if errors else len(ids))
    return errors[0] if errors else None
