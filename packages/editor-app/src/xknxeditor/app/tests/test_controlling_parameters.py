"""The parameters shown now that control a group object, with their pages and values."""

from __future__ import annotations

from pathlib import Path

import pytest

from xknxeditor.app.controlling_parameters import (
    controlling_parameters,
    label_and_value,
)
from xknxeditor.app.device import Device
from xknxeditor.prod.loader import load

_FIXTURE = (
    Path(__file__).resolve().parents[6]
    / "packages/prod/tests/fixtures/gira_2gang_button_interface.knxprod"
)
_PROGRAM = "M-0008_A-7072-21-5CC3-O000A"
_FIRST, _SECOND = (f"{_PROGRAM}_MD-1_M-{n}_MI-1" for n in (100, 200))


@pytest.fixture
def device() -> Device:
    (app,) = load(_FIXTURE).applications.values()
    return Device(node_id=1, name="Button", app=app, individual_address="1.1.1")


def _listed(device: Device, com_object: str) -> list[tuple[tuple[str, ...], str]]:
    return [
        (pages, label_and_value(device, parameter))
        for parameter, pages in controlling_parameters(device, com_object)
    ]


def test_each_has_its_page_and_value(device: Device) -> None:
    # The selector around the channels is on no page now and not listed.
    for channel, number in ((_FIRST, 1), (_SECOND, 2)):
        page = (f"Channel {number} (...)", f"K {number} - General (...)")
        listed = _listed(device, f"{channel}_O-2-1_R-2")
        assert [pages for pages, _text in listed] == [page] * 3
        assert [text.split(":")[0] for _pages, text in listed] == [
            "Channel function",
            "Function",
            "When pressed",
        ]
        assert listed[1][1] == "Function: Switching"


def test_they_follow_an_edit(device: Device) -> None:
    output = f"{_FIRST}_O-2-0_R-1"
    assert _listed(device, output)
    device.set_param_value(f"{_FIRST}_P-2_R-2", "2")
    assert output not in {co.id for co in device.get_visible_com_objects()}
    assert controlling_parameters(device, output) == []


def test_a_device_without_an_application_has_none() -> None:
    device = Device(node_id=1, name="Supply", app=None, individual_address="1.1.2")
    assert controlling_parameters(device, "O-1") == []
