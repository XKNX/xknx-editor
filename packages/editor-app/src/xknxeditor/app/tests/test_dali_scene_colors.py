"""The scenes of a gateway without saved DALI data keep their colours in the new data, which gets
the kind of each colour from the parameters of the project's device."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
from xml.etree import ElementTree as ET

import pytest

from xknxeditor.app.device import Device
from xknxeditor.app.plugins.recover.dali import color_types
from xknxeditor.app.plugins.recover.tests.dali_recover_support import _application
from xknxeditor.app.programming_dali import (
    prepare_dali_configuration,
    prepare_dali_replacement,
)
from xknxeditor.dali.model import DaliBusState, Scene, SceneValue
from xknxeditor.dali.profiles import backup_blob_name, profile_for

_MDT = "M-0083_A-0154-40-0000"
_EELECTRON = "M-006C_A-C030-40-0000"
_KELVIN = (3000).to_bytes(4, "little")
_RGBW = bytes((1, 2, 3, 4))


def _device(app_id: str, group_type: str = "1", count: int = 2) -> Device:
    """Group 1 has the colour control ``group_type`` on the last channel, else the colour
    temperature; ECG 13 has RGBW."""
    device = Device(
        node_id=1,
        name="DALI",
        app=_application(app_id, count),
        individual_address="1.1.50",
    )
    ui = device.dynamic_ui
    assert ui is not None
    instance = [i for i, ref in ui.get_module_instances() if _is_group(device, ref)][-1]
    ref = ui.find_parameter_ref("name", "DCA1-CC-ColourControlType", instance)
    assert ref is not None
    ui.apply_parameter_values({ref: group_type})
    return device


def _is_group(device: Device, ref: str) -> bool:
    assert device.app is not None
    definition = device.app.tree_builder().idx.module_defs[ref]
    return (definition.name or "").startswith("ModuleGRP")


def _scenes(color: bytes) -> list[Scene]:
    """All 16 scenes, as they are read from a gateway."""
    scenes = [Scene(index, knx_scene=index + 1) for index in range(16)]
    scenes[2].values = [
        SceneValue(2, 0, 255, color),
        SceneValue(2, 16 + 12, 128, _RGBW),
    ]
    return scenes


def _saved_scenes(device: Device, blob: bytes, channel: int) -> list[Scene]:
    """The scenes that programming the saved data writes to the gateway."""
    profile = profile_for(device.app.id if device.app is not None else None)
    assert profile is not None
    name = backup_blob_name(profile.backup_blob_base, channel)
    device.binary_data = [SimpleNamespace(name=name, data=blob)]
    return list(prepare_dali_configuration(device, channel).configuration.scenes)


async def _replace(device: Device, scenes: list[Scene], channel: int) -> bytes:
    plan = prepare_dali_replacement(device, channel)
    commissioner: Any = SimpleNamespace(
        connection=SimpleNamespace(
            profile=profile_for(device.app.id if device.app is not None else None),
            channel=channel,
        ),
        replace_ecg=AsyncMock(return_value=DaliBusState(channel=channel)),
        read_scenes=AsyncMock(return_value=scenes),
        read_templates=AsyncMock(return_value=[]),
    )
    _, blob = await plan.execute(commissioner)
    return blob


@pytest.mark.parametrize("app_id", [_MDT, _EELECTRON])
@pytest.mark.parametrize(
    ("group_type", "kind", "color"),
    [
        ("1", "2", _KELVIN),
        ("2", "4", bytes((255, 128, 7, 0))),
        ("3", "8", _RGBW),
        ("4", "1", bytes((0, 128, 0, 64))),
        ("0", "8", _KELVIN),  # no colour in the project, but in the gateway
    ],
)
async def test_after_replacing_an_ecg_the_scenes_can_be_programmed_as_read(
    app_id: str, group_type: str, kind: str, color: bytes
) -> None:
    device, scenes = _device(app_id, group_type), _scenes(color)
    blob = await _replace(device, scenes, 1)
    items = ET.fromstring(blob.decode("utf-16-le")).findall("scenes/Scene/SceneItem")
    assert [item.get("color-type") for item in items] == [kind, "8"]
    assert _saved_scenes(device, blob, 1) == scenes


def test_each_channel_has_its_own_colour_types() -> None:
    device = _device(_MDT, "3")
    assert color_types(device, 0) == {0: 4, 28: 6}
    assert color_types(device, 1) == {0: 6, 28: 6}


def test_a_device_without_parameters_has_no_colour_types() -> None:
    device = Device(node_id=1, name="DALI", app=None, individual_address="1.1.50")
    assert color_types(device, 0) == {}
