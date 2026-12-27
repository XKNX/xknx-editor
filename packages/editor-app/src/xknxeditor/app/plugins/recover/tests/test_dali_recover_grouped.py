"""Recovering a gateway that still holds something for an ECG of its own while the ECG belongs to a
group."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from xknxeditor.app.device import Device
from xknxeditor.app.plugins.recover import dali
from xknxeditor.app.plugins.recover.tests.dali_recover_support import (
    _application,
    _recovered,
)
from xknxeditor.app.plugins.recover.tests.test_dali_recover import _Programmer
from xknxeditor.dali.configuration import compile_configuration
from xknxeditor.dali.profiles import profile_for
from xknxeditor.dali.properties import PropertyType as P


@pytest.mark.parametrize("app_id", ["M-006C_A-C030-40-0000", "M-0048_A-DA11-40-0000"])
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
