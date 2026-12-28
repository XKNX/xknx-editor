"""What is set on a device, compared with what was set at another time."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from xknxeditor.proj import ProjectService
from xknxeditor.proj.models import Device

_PARAMETER = "M-1_A-1_P-1_R-1"
_OBJECT = "M-1_A-1_O-1_R-1"


@pytest.fixture
def opened(tmp_path: Path) -> tuple[ProjectService, str, int]:
    svc = ProjectService()
    pid = svc.create(tmp_path / "p.xknx", "P-SET")
    line = svc.topology(pid, 0).areas[0].lines[0]
    device = svc.add_device(
        pid,
        line.segments[0].id,
        "M-1_H-1_P-1",
        address=1,
        parameters=[(_PARAMETER, "1")],
        com_objects=[(_OBJECT, None)],
    )
    return svc, pid, device


def _row(svc: ProjectService, pid: str, device: int) -> Device:
    row = svc.row(pid, Device, device)
    assert row is not None
    return row


def _with_subtree(name: str, xml: str) -> Callable[[Device], None]:
    def change(row: Device) -> None:
        row.extra_subtrees = {name: xml}

    return change


def test_where_a_device_is_and_its_texts_are_no_settings(
    opened: tuple[ProjectService, str, int],
) -> None:
    svc, pid, device = opened
    before = svc.device_settings(pid, device)
    svc.set_device_name(pid, device, "Hall")
    svc.set_device_description(pid, device, "Left")
    svc.set_comment(pid, "device", device, "Text")
    svc.set_completion_status(pid, "device", device, "Tested")
    assert svc.device_settings(pid, device) == before


def test_links_are_compared_by_their_address(
    opened: tuple[ProjectService, str, int],
) -> None:
    svc, pid, device = opened
    before = svc.device_settings(pid, device)
    (com_object,) = _row(svc, pid, device).com_objects
    ga_id = svc.create_group_address(pid, 0, 0x0B00, "Light")
    svc.link_com_object(pid, com_object.id, ga_id, sending=True)
    linked = svc.device_settings(pid, device)
    assert linked != before
    assert [links for *_other, links in linked.com_objects] == [((0x0B00, True),)]
    svc.undo(pid)
    assert svc.device_settings(pid, device) == before
    svc.redo(pid)
    assert svc.device_settings(pid, device) == linked


@pytest.mark.parametrize(
    "change",
    [
        _with_subtree(
            "ChannelInstances",
            '<ChannelInstances><ChannelInstance RefId="CH-1" Name="Hall"/></ChannelInstances>',
        ),
        _with_subtree(
            "BusInterfaces",
            '<BusInterfaces><BusInterface RefId="BI-1" Name="Tablet"/></BusInterfaces>',
        ),
        _with_subtree("RfFastAckSlots", "<RfFastAckSlots><Slot/></RfFastAckSlots>"),
        _with_subtree("ChannelInstances", "<damaged"),
    ],
    ids=["channel", "tunnel", "fast acknowledge", "damaged"],
)
def test_names_of_the_parts_count(
    opened: tuple[ProjectService, str, int], change: Callable[[Device], None]
) -> None:
    svc, pid, device = opened
    before = svc.device_settings(pid, device)
    change(_row(svc, pid, device))
    assert svc.device_settings(pid, device) != before


@pytest.mark.parametrize(
    "change",
    [
        _with_subtree(
            "ChannelInstances",
            '<ChannelInstances><ChannelInstance RefId="CH-1" IsActive="true"/></ChannelInstances>',
        ),
        _with_subtree(
            "BusInterfaces",
            '<BusInterfaces><BusInterface RefId="BI-1" Password="x"/></BusInterfaces>',
        ),
    ],
    ids=["active channel", "password"],
)
def test_what_follows_from_others_does_not_count(
    opened: tuple[ProjectService, str, int], change: Callable[[Device], None]
) -> None:
    svc, pid, device = opened
    before = svc.device_settings(pid, device)
    change(_row(svc, pid, device))
    assert svc.device_settings(pid, device) == before


def test_an_unknown_device(opened: tuple[ProjectService, str, int]) -> None:
    svc, pid, device = opened
    with pytest.raises(KeyError):
        svc.device_settings(pid, device + 1)
