"""Duplicating a device whose product has no application program, such as a power supply, and what
cannot be duplicated (#1178)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from editor_gui.plugins.project.tests.extended_copy_support import (
    _plugin,
    _project,
    _row,
    _set,
)
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.extended_copy_preview_support import (
    add_supply,
)
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.models import Device


@pytest.fixture
def proj(tmp_path: Path) -> Iterator[ProjectService]:
    service = _project(tmp_path, GroupAddressStyle.THREE_LEVEL)
    yield service
    service.close()


@pytest.fixture
def supply(proj: ProjectService, tmp_path: Path) -> int:
    """A power supply with texts and a status of its own."""
    first = _row(proj, Device, proj.devices[0].node_id)
    node_id = add_supply(proj, first, tmp_path / "c.xknxcatalog")
    _set(
        proj,
        "device",
        node_id,
        {"description": "In the cabinet", "comment": "640 mA", **_STATUS},
    )
    return node_id


_STATUS = {"installation_hints": "Top row", "completion_status": "Accepted"}


def _refusals(proj: ProjectService) -> list[str]:
    told: list[str] = []
    proj.set_programming_guard(lambda _node: None, told.append)
    return told


@pytest.mark.parametrize("include", [True, False])
def test_a_power_supply_is_duplicated(
    proj: ProjectService, supply: int, include: bool
) -> None:
    before = proj.cursor
    known = {d.node_id for d in proj.devices}
    # As the Duplicate dialog of the Topology and the Buildings does.
    _plugin(proj)._on_duplicate_config(supply, include, include, include)
    (copy,) = (d for d in proj.devices if d.node_id not in known)
    source, made = _row(proj, Device, supply), _row(proj, Device, copy.node_id)
    assert copy.name == "Supply (copy)"
    assert copy.app is None
    assert made.segment_id == source.segment_id
    assert copy.individual_address == "1.1.3"
    for field in (
        "description",
        "comment",
        "installation_hints",
        "completion_status",
        "product_ref_id",
        "hardware2program_ref_id",
        "application_program_ref_id",
    ):
        assert getattr(made, field) == getattr(source, field), field
    assert made.comment == "640 mA"

    assert proj.undo()
    assert proj.cursor == before
    assert {d.node_id for d in proj.devices} == known


def test_several_copies_are_one_step(proj: ProjectService, supply: int) -> None:
    before = proj.cursor
    copies = proj.clone_device(supply, 3)
    assert [
        (d.name, d.individual_address) for d in proj.devices if d.node_id in copies
    ] == [
        ("Supply (copy 1)", "1.1.3"),
        ("Supply (copy 2)", "1.1.4"),
        ("Supply (copy 3)", "1.1.5"),
    ]
    assert proj.undo()
    assert proj.cursor == before


def test_a_power_supply_replaces_another_one(proj: ProjectService, supply: int) -> None:
    (template,) = proj.clone_device(supply)
    _set(proj, "device", template, {"comment": "Another one"})
    before = proj.cursor
    address = _row(proj, Device, supply).address
    assert _plugin(proj).tools_replace_device(supply, template) == (0, [])
    (made,) = (
        d
        for d in proj.devices
        if d.individual_address == f"1.1.{address}" and d.node_id != supply
    )
    # It is at the place of the replaced one, with its texts.
    assert (made.name, made.app) == ("Supply", None)
    assert _row(proj, Device, made.node_id).comment == "640 mA"
    assert proj.find_device_by_node_id(supply) is None
    assert proj.undo()
    assert proj.cursor == before


def test_a_device_without_product_data_is_refused_with_the_reason(
    proj: ProjectService,
) -> None:
    node_id = proj.devices[0].node_id
    _set(
        proj,
        "device",
        node_id,
        {
            "hardware2program_ref_id": "M-0001_H-1_HP-1",
            "application_program_ref_id": None,
        },
    )
    proj.refresh_catalog_resolution(rebuild=True)
    told = _refusals(proj)
    before = proj.cursor
    _plugin(proj)._on_duplicate_config(node_id, True, True)
    assert told == [S.DEVICE_PRODUCT_DATA_MISSING]
    assert proj.cursor == before
    assert proj.devices == []
    assert [d.node_id for d in proj.unloaded_devices] == [node_id]
