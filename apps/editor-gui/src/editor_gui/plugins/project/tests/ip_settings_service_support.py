from __future__ import annotations

from pathlib import Path

import pytest

from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.prod import Application


def _fixture() -> Path:
    for parent in Path(__file__).resolve().parents:
        cand = parent / "packages/prod/tests/fixtures/calculations_application.xml"
        if cand.exists():
            return cand
    raise FileNotFoundError("calculations_application.xml not found")


def _ip_device(
    proj: ProjectService,
    app: Application,
    monkeypatch: pytest.MonkeyPatch,
    ip_config: str = "Tool",
) -> int:
    monkeypatch.setattr(proj._catalog, "hardware_is_ip_enabled", lambda _ref: True)
    monkeypatch.setattr(proj._catalog, "ip_config", lambda _ref: ip_config)
    node_id = proj.add_device("P-1", "HP-1", "Router", app)
    assert node_id is not None
    return node_id
