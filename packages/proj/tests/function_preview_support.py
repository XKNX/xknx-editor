from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

from xknxeditor.proj import ProjectService
from xknxeditor.proj.core.addressing import GroupAddressStyle, parse_ga
from xknxeditor.proj.core.function_detect import LinkedObject
from xknxeditor.proj.core.function_preview import (
    ChosenObject,
    FunctionPreview,
    FunctionRequest,
    KnownAddress,
)
from xknxeditor.proj.core.service import GroupObjectFacts
from xknxeditor.proj.models import ComObject, Device, Segment

SWITCH, STATE, PERCENT = "DPST-1-1", "DPST-1-11", "DPST-5-1"
COMMAND, TELLS = "CW", "CRT"
BUTTON, TOGGLE = "CT", "CWT"
ON_OFF, INFO = "SwitchOnOff", "InfoOnOff"

ACTUATOR, PUSH_BUTTON = 1, 2


def _object(
    dpt: str | None,
    flags: str | None,
    *gas: int,
    device: int = ACTUATOR,
    channel: str | None = "CH-1",
    order: int = 0,
) -> LinkedObject:
    """A group object linked with ``gas``, sending on the first."""
    known = [None if flags is None else flag in flags for flag in "CRWT"]
    return LinkedObject(
        device,
        channel,
        (order,),
        dpt,
        *known,
        links=tuple((ga, None, i == 0) for i, ga in enumerate(gas)),
    )


def _known(
    ga: int,
    dpt: str | None = SWITCH,
    *,
    central: bool = False,
    listeners: int = 1,
    function_id: int | None = None,
) -> KnownAddress:
    return KnownAddress(ga, f"GA {ga}", dpt, central, listeners, function_id)


def _roles(preview: FunctionPreview) -> dict[int, str | None]:
    return {o.com_object_id: o.role for o in preview.objects}


def _codes(preview: FunctionPreview) -> dict[str, bool]:
    """The points, and whether each stands in the way."""
    return {p.code: p.blocking for p in preview.points}


def _light(*command: int, state: tuple[int, ...] = ()) -> dict[int, LinkedObject]:
    """An actuator's channel: the command (1) and the state (2)."""
    return {
        1: _object(SWITCH, COMMAND, *command),
        2: _object(SWITCH, TELLS, *state, order=1),
    }


_STYLE = GroupAddressStyle.THREE_LEVEL


class _Project:
    """A room, an actuator (objects 0 and 1) and a push button (2), nothing linked."""

    def __init__(self, path: Path, style: GroupAddressStyle = _STYLE) -> None:
        self.style = style
        self.svc = ProjectService()
        self.pid = self.svc.create(path / "p.xknx", "P-PV", group_address_style=style)
        building = self.svc.space_tree(self.pid, 0)[0].id
        self.room = self.svc.create_space(
            self.pid, 0, "Room", "Kitchen", parent_id=building
        )
        self.objects = [
            *self.device((SWITCH, COMMAND), (SWITCH, TELLS)),
            *self.device((SWITCH, BUTTON)),
        ]
        first = self.ga(
            {
                GroupAddressStyle.THREE_LEVEL: "1/2/0",
                GroupAddressStyle.TWO_LEVEL: "1/0",
                GroupAddressStyle.FREE: "1",
            }[style],
            "Other",
        )
        self.group = self.svc.group_address(self.pid, first)
        self.range_id = self._leaf()

    def _leaf(self) -> int:
        node = self.svc.group_ranges(self.pid, 0)[0]
        while node.children:
            node = node.children[0]
        return node.id

    def ga(self, address: str, name: str) -> int:
        return self.svc.create_group_address(
            self.pid, 0, parse_ga(address, self.style), name
        )

    def device(self, *objects: tuple[str | None, str | None]) -> list[int]:
        session = self.svc._state(self.pid).session
        segment = session.query(Segment).first()
        assert segment is not None
        device = Device(segment_id=segment.id, product_ref_id="test")
        session.add(device)
        for number, (dpt, flags) in enumerate(objects):
            known = [None if flags is None else flag in flags for flag in "CRWT"]
            device.com_objects.append(
                ComObject(
                    ref_id=f"M-1_A-1_O-{number}_R-1",
                    channel_id="CH-1" if flags is not None else None,
                    datapoint_type_override=dpt if flags is not None else None,
                    communication_flag=known[0],
                    read_flag=known[1],
                    write_flag=known[2],
                    transmit_flag=known[3],
                )
            )
        session.commit()
        return [row.id for row in device.com_objects]

    def preview(
        self,
        *numbers: int | ChosenObject,
        read_facts: Callable[[int], dict[int, GroupObjectFacts]] | None = None,
        read_channels: Callable[[int], dict[int, str]] | None = None,
        **changed: Any,
    ) -> FunctionPreview:
        chosen = tuple(
            n if isinstance(n, ChosenObject) else ChosenObject(n)
            for n in numbers or self.objects
        )
        request = FunctionRequest("FT-1", "Lamp", chosen, self.room, self.range_id)
        return self.svc.preview_function(
            self.pid,
            0,
            replace(request, **changed),
            read_facts=read_facts,
            read_channels=read_channels,
        )
