"""The automatic add option in the Recover window."""

from __future__ import annotations

import pytest

from editor_gui.plugins.recover import ui
from editor_gui.plugins.recover.ui import RecoverPanel
from xknxeditor.app.plugins.recover.service import RecoverService

from ._panel import draw, recovery

__all__ = ["recovery"]


def test_auto_apply_checkbox_changes_service_setting(
    recovery: tuple[RecoverPanel, RecoverService], monkeypatch: pytest.MonkeyPatch
) -> None:
    panel, service = recovery
    assert not service.auto_apply
    labels: list[str] = []

    def toggle(label: str, value: bool, *, centred: bool) -> tuple[bool, bool]:
        labels.append(label)
        return True, not value

    monkeypatch.setattr(ui, "checkbox", toggle)
    draw(panel)
    assert labels == ["Add to open project when read"]
    assert service.auto_apply
