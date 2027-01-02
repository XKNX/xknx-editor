"""Recovering a gateway that still holds something for an ECG of its own while the ECG belongs to a
group."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from xknxeditor.app.device import Device
from xknxeditor.app.plugin_blob_readers.dali_backup import e64pro
from xknxeditor.app.plugins.recover import dali
from xknxeditor.app.plugins.recover.tests.dali_recover_support import (
    _application,
    _Programmer,
    _recovered,
)
from xknxeditor.dali.configuration import compile_configuration
from xknxeditor.dali.model import EcgAssignment, SceneValue
from xknxeditor.dali.profiles import profile_for
from xknxeditor.dali.properties import PropertyType as P
from xknxeditor.dali.structs import EcgProp


@pytest.mark.parametrize("app_id", ["M-006C_A-C030-40-0000", "M-0048_A-DA11-21-0000"])
async def test_a_grouped_ecg_in_the_time_control_does_not_stop_the_recovery(
    app_id: str,
) -> None:
    profile, app = profile_for(app_id), _application(app_id)
    assert profile is not None
    programmer: Any = _Programmer(profile)
    # ECG 3 is in group 1, ECG 13 on its own. Both are members of the first template.
    members = bytes((1, 0)) + (1 << 2 | 1 << 12).to_bytes(8, "little")
    programmer.tables[profile.object_index_base, P.COLOUR_C_ASSIGN] = (
        10,
        members + bytes(10 * 15),
    )
    reader = dali.addin_reader(app)
    assert reader is not None
    saved: list[bytes] = []
    project: Any = SimpleNamespace(
        persist_dali_backup=lambda *args: saved.append(args[2])
    )
    device = Device(node_id=1, name="DALI", app=app, individual_address="1.1.50")
    dali.apply_recovered(project, device, _recovered(app, await reader(programmer)))
    template = compile_configuration(saved[0]).templates[0]
    assert (template.groups, template.ecgs) == ((0,), (12,))
    assert len(template.commands) == 1


@pytest.mark.parametrize(
    "app_id",
    ["M-0083_A-0153-21-0000", "M-006C_A-C030-40-0000", "M-0048_A-DA11-21-0000"],
)
async def test_a_group_with_bit_6_and_a_colour_of_an_unknown_type_are_recovered(
    app_id: str,
) -> None:
    """The project has no colour type for the second group, and the lamp is in the first one."""
    profile, app = profile_for(app_id), _application(app_id)
    assert profile is not None
    programmer: Any = _Programmer(profile)
    base = profile.object_index_base
    props = EcgProp(0xFF, 0, 255, 255).encode()
    lamp = EcgProp(6, 0, 64, 12).encode()
    programmer.tables[base, P.EVG_PROP] = (4, props * 3 + lamp + props * 60)
    programmer.tables[base, P.SCENE_GROUP_VALUE] = (
        8,
        bytes((0, 1, 255, 1, 2, 3, 4, 0)) + b"\xff" * 8,
    )
    reader = dali.addin_reader(app)
    assert reader is not None
    saved: list[bytes] = []
    project: Any = SimpleNamespace(
        persist_dali_backup=lambda *args: saved.append(args[2])
    )
    device = Device(node_id=1, name="DALI", app=app, individual_address="1.1.50")
    dali.apply_recovered(project, device, _recovered(app, await reader(programmer)))
    configuration = compile_configuration(saved[0])
    assert configuration.assignments == (EcgAssignment(3, 12, 64),)
    assert configuration.scenes[0].values == [
        SceneValue(0, 1, 255, bytes((1, 2, 3, 4)))
    ]
    if profile.supports_extended_templates:
        e64pro.import_configuration(e64pro.export_configuration(saved[0]), "1.1.50", "")
