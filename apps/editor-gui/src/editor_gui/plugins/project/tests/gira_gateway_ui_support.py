import pytest

from editor_gui.plugins.project.ui import gira_gateway as ui


def open_section(monkeypatch: pytest.MonkeyPatch, section: str) -> None:
    monkeypatch.setattr(
        ui,
        "collapsing_header",
        lambda label, **kw: label.endswith("###gira-gateway-" + section),
    )
