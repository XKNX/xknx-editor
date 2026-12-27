from __future__ import annotations

import random
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from loaded_secure_peers_support import _Site
from sqlalchemy.orm import Session

from xknxeditor.proj import ProjectService
from xknxeditor.proj.core.events import (
    AddDevice,
    CreateLine,
    CreateSegment,
    Event,
    LinkComObject,
    RemoveGroupAddress,
    SetComObjectFlag,
    SetComObjectSending,
    SetFields,
    SetSegmentMedium,
    UnlinkComObject,
)
from xknxeditor.proj.core.ga_security import SecurityContext
from xknxeditor.proj.core.medium import MEDIUM_IP, MEDIUM_TP
from xknxeditor.proj.models import (
    ComObject,
    ComObjectLink,
    Device,
    GroupAddress,
    GroupRange,
    Line,
    Segment,
)


def _session(site: _Site) -> Session:
    return site.svc._state(site.pid).session  # type: ignore[attr-defined]


def _random_project(
    svc: ProjectService,
    pid: str,
    rng: random.Random,
    *,
    secure: float = 0.6,
    forced: float = 0.33,
) -> list[int]:
    """Two areas with lines, couplers, Security Proxies (missing ones too), devices secure and in
    the clear, a tunnel, forced modes and links. The areas."""
    areas = [svc.create_area(pid, 0, 2, "Area 2"), svc.create_area(pid, 0, 3, "Area 3")]
    session: Session = svc._state(pid).session  # type: ignore[attr-defined]
    for area in areas:
        for number in rng.sample(range(5), 3):
            medium = MEDIUM_IP if number == 0 and rng.random() < 0.5 else None
            line = svc.create_line(pid, area, number, "", medium_type=medium)
            segment = session.get_one(Line, line).segments[0].id
            if rng.random() < 0.8:
                svc.add_device(
                    pid,
                    segment,
                    "P",
                    address=0,
                    name=rng.choice(["Coupler", "Proxy"]),
                    com_objects=[("O-1_R-1", None)],
                    secure_commissioning=rng.random() < 0.8,
                )
            for address in range(1, rng.randint(2, 4)):
                svc.add_device(
                    pid,
                    segment if rng.random() < 0.9 else None,
                    "P",
                    address=address,
                    name="Device",
                    com_objects=[("O-1_R-1", None), ("O-2_R-1", None)],
                    secure_commissioning=rng.random() < secure,
                )
    for number in range(8):
        svc.create_group_address(pid, 0, 0x0800 + number * 200, "")
    for ga in session.query(GroupAddress):
        ga.security_mode = rng.choice(["On", "Off"]) if rng.random() < forced else None
        ga.source_id = f"P-1_GA-{ga.id}"
    tunnel = rng.choice(session.query(Device).order_by(Device.id).all())
    tunnel.extra_subtrees = {
        **(tunnel.extra_subtrees or {}),
        "BusInterfaces": '<BusInterfaces><BusInterface RefId="BI-1"><Connectors>'
        '<Connector GroupAddressRefId="GA-1" /></Connectors></BusInterface>'
        "</BusInterfaces>",
    }
    for com_object in session.query(ComObject).order_by(ComObject.id):
        for number, ga_id in enumerate(rng.sample(range(1, 9), rng.randint(0, 2))):
            link = ComObjectLink(
                com_object_id=com_object.id,
                group_address_id=ga_id,
                is_sending=not number,
            )
            session.add(link)
    session.commit()
    return areas


class _Products(SecurityContext):
    def coupler(self, device: Device) -> tuple[bool, bool]:
        return device.name in ("Coupler", "Proxy"), device.name == "Proxy"

    def interface_index(self, device: Device, ref_id: str) -> int:
        return 0

    def can_send(self, com_object: ComObject) -> bool:
        return com_object.transmit_flag is not False


def _random_event(session: Session, rng: random.Random, areas: list[int]) -> Event:
    def some(model: Any) -> int:
        ids = [ident for (ident,) in session.query(model.id).order_by(model.id)]
        return rng.choice(ids or [0])

    def fields() -> SetFields:
        rows: dict[str, tuple[Any, dict[str, list[Any]]]] = {
            "device": (Device, {"comment": ["a", "b"], "address": [None, 9, 0]}),
            "group_address": (
                GroupAddress,
                {"central": [True, False], "security_mode": [None, "On", "Off"]},
            ),
            "group_range": (
                GroupRange,
                {"comment": ["a", "b"], "security_mode": [None, "On", "Off"]},
            ),
            "com_object": (
                ComObject,
                {"priority": ["Low", None], "transmit_flag": [None, True, False]},
            ),
        }
        kind, (model, names) = rng.choice(list(rows.items()))
        name = rng.choice(list(names))
        return SetFields([[kind, some(model), {name: rng.choice(names[name])}]])

    def medium() -> SetSegmentMedium:
        return SetSegmentMedium(some(Segment), rng.choice([MEDIUM_TP, MEDIUM_IP]))

    def line() -> CreateLine:
        media = [MEDIUM_TP, MEDIUM_IP]
        return CreateLine(rng.choice(areas), rng.randrange(6), "", rng.choice(media))

    def link() -> LinkComObject:
        return LinkComObject(some(ComObject), some(GroupAddress), rng.random() < 0.6)

    def device() -> AddDevice:
        name = rng.choice(["Coupler", "Proxy", "Device"])
        key = rng.choice([None, "enc1:key"])
        return AddDevice(
            some(Segment), rng.choice([None, 0, 7]), name, "P", None, tool_key=key
        )

    kinds: list[Callable[[], Event]] = [
        fields,
        medium,
        line,
        link,
        device,
        lambda: CreateSegment(some(Line), 5, rng.choice([MEDIUM_TP, MEDIUM_IP]), ""),
        lambda: UnlinkComObject(some(ComObjectLink)),
        lambda: RemoveGroupAddress(some(GroupAddress)),
        lambda: SetComObjectSending(some(ComObjectLink)),
        lambda: SetComObjectFlag(
            some(ComObject), "transmit_flag", rng.choice([None, True, False])
        ),
    ]
    return rng.choice(kinds)()


@pytest.fixture
def project(tmp_path: Path) -> Iterator[tuple[ProjectService, str]]:
    svc = ProjectService()
    pid = svc.create(tmp_path / "random.xknx", "P-RND")
    svc.set_project_password(pid, "test-only")
    yield svc, pid
    svc.close(pid)


@pytest.fixture
def proxied(site: _Site) -> _Site:
    """The Security Proxy P feeds the line with A and B; E is on another line. All are secure."""
    svc, pid = site.svc, site.pid
    svc.set_security_context(pid, _Products())
    proxy = site.add("Proxy", 0)
    site.add("A", 1)
    site.add("B", 2)
    line = svc.create_line(pid, site.area, 9, "Other")
    site.segment = _session(site).get_one(Line, line).segments[0].id
    site.add("E", 1)
    site.loaded()
    assert site.devices["Proxy"] == proxy
    return site
