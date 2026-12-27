from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

import xknxeditor.app.settings as app_settings
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.gira_smartsensor_support import (
    _ref,
    application_xml,
    current,
    model,
)
from xknxeditor.prod import parse_application_xml


@pytest.fixture(scope="module")
def app() -> Any:
    return parse_application_xml(application_xml(), "M-0008")[0]


@pytest.fixture
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "config"
    folder.mkdir()
    monkeypatch.setattr(app_settings, "config_dir", lambda: folder)
    return folder


def _link(proj: ProjectService, node_id: int, number: int, address: str) -> int:
    """Links the group object of object ``number`` to ``address`` in the project."""
    obj = next(o for o in model(proj, node_id).objects() if o.number == number)
    ga = proj.create_group_address(address, address)
    assert ga is not None
    reference = _ref(obj.number, obj.object_type)
    co = next(c for c in current(proj, node_id).com_objects if c.id == reference)
    assert co.db_id is not None
    proj.link_com_object_to_ga(co.db_id, ga, is_sending=True)
    return ga
