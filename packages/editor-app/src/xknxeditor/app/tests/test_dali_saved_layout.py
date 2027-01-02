"""What is saved after work on a DALI gateway keeps the layout of the apps: UTF-16LE without an
XML declaration and without a byte order mark."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
from xml.etree import ElementTree as ET

import pytest

from xknxeditor.app.programming_dali import prepare_workspace_operation
from xknxeditor.dali.configuration import compile_configuration

DATA = (
    next(p for p in Path(__file__).parents if (p / "packages/dali").exists())
    / "packages/dali/tests/fixtures/ipas_e64pro_backup.dat"
).read_bytes()
_CONFIG = compile_configuration(DATA)


def _device() -> Any:
    return SimpleNamespace(
        node_id=1,
        individual_address="1.1.1",
        app=SimpleNamespace(id="M-00EF_A-DA11-22-A545"),
        binary_data=[SimpleNamespace(name="Dalie64-Backup-Store", data=DATA)],
    )


def _commissioner() -> Any:
    """A gateway that has what is saved, with other names and another calibration."""
    calibration = {
        f"{limit}_{key}": 7
        for limit in ("minimum", "maximum")
        for key in ("level", "lux", "sensor")
    }
    return SimpleNamespace(
        read_scenes=AsyncMock(return_value=_CONFIG.scenes),
        read_effects=AsyncMock(return_value=list(_CONFIG.effects)),
        read_templates=AsyncMock(return_value=_CONFIG.templates),
        read_inputs=AsyncMock(return_value=()),
        discover_inputs=AsyncMock(return_value=()),
        write_scenes=AsyncMock(),
        write_effects=AsyncMock(),
        write_templates=AsyncMock(),
        write_inputs=AsyncMock(return_value=()),
        maintenance=AsyncMock(
            return_value={**calibration, "names": [f"Küche {i}" for i in range(16)]}
        ),
    )


@pytest.mark.parametrize(
    ("action", "section"),
    [
        *(
            (action, section)
            for action in ("read", "write")
            for section in ("scenes", "effects", "templates", "inputs")
        ),
        ("discover", "inputs"),
        ("read_names", "groups"),
        ("read_calibration", "mds"),
        ("restore", "inputs"),
    ],
)
async def test_a_gateway_operation_saves_the_layout_of_the_app(
    monkeypatch: pytest.MonkeyPatch, action: str, section: str
) -> None:
    monkeypatch.setattr(
        "xknxeditor.dali.restore.prepare_restore", lambda _root: object()
    )
    monkeypatch.setattr("xknxeditor.dali.restore.restore", AsyncMock())
    plan = prepare_workspace_operation(_device(), action, section)
    saved = (await plan.execute(_commissioner()))["configuration"]
    assert saved.startswith("<device ".encode("utf-16-le"))
    root = ET.fromstring(saved)
    if action == "read_names":
        group = root.find("groups/Group[@index='3']")
        assert group is not None and group.get("description") == "Küche 3"
