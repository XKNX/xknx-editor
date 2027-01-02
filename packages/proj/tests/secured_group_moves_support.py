from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from xknxeditor.proj import GroupAddressSecurityError, ProjectService
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.core.service import GroupAddressInfo, GroupRangeInfo

_PASSWORD = "Projekt-Passwort-9"
_PROXY = "M-1_H-PROXY_HP-1"


def _ga(main: int, middle: int, sub: int) -> int:
    return (main << 11) | (middle << 8) | sub


class _Project:
    """A device commissioned securely and a plain one, on a line behind a coupler used as Security
    Proxy with ``proxy``."""

    def __init__(
        self,
        path: Path,
        style: GroupAddressStyle = GroupAddressStyle.THREE_LEVEL,
        *,
        proxy: bool = False,
    ) -> None:
        self.svc = ProjectService()
        self.pid = self.svc.create(path / "p.xknx", "P-1", group_address_style=style)
        self.svc.set_project_password(self.pid, _PASSWORD)
        area = self.svc.create_area(self.pid, 0, 2, "A")
        line = self.svc.create_line(self.pid, area, 1, "L")
        self.segment = next(
            ln.segments[0].id
            for a in self.svc.topology(self.pid, 0).areas
            for ln in a.lines
            if ln.id == line
        )
        if proxy:
            self.device(0, secure=True, program=_PROXY)
        self.secure = self.device(5, secure=True)
        self.plain = self.device(6, secure=False)

    def device(
        self, address: int, *, secure: bool, program: str = "M-1_H-1_HP-1"
    ) -> int:
        device = self.svc.add_device(
            self.pid,
            self.segment,
            "M-1_H-1_P-1",
            address=address,
            hardware2program_ref_id=program,
            com_objects=[("M-1_A-1_O-1_R-1", None)],
        )
        if secure:
            self.svc.set_secure_commissioning(self.pid, device, True)
        return device

    def com_object(self, device: int) -> int:
        return next(
            co.id
            for d in self.svc.devices(self.pid)
            if d.id == device
            for co in d.com_objects
        )

    def link(self, ga: int, *devices: int) -> None:
        for device in devices:
            self.svc.link_com_object(self.pid, self.com_object(device), ga)

    def address(self, raw: int, *devices: int) -> int:
        ga = self.svc.create_group_address(self.pid, 0, raw, f"GA {raw}")
        self.link(ga, *devices)
        return ga

    def info(self, ga: int) -> GroupAddressInfo:
        return self.svc.group_address(self.pid, ga)

    def main(self, number: int) -> GroupRangeInfo:
        return next(
            r
            for r in self.svc.group_ranges(self.pid, 0)
            if r.range_start >> 11 == number
        )

    def middle(self, main: int, number: int) -> GroupRangeInfo:
        return next(
            r for r in self.main(main).children if (r.range_start >> 8) & 7 == number
        )

    def force(self, group: int, mode: str) -> None:
        self.svc.set_group_range_security(self.pid, group, mode)

    def move(self, ga: int, group: int, **options: Callable[[int], bool]) -> None:
        self.svc.move_group_address(self.pid, ga, group, **options)

    def renumber(self, ga: int, raw: int, **options: Callable[[int], bool]) -> None:
        self.svc.set_group_address_address(self.pid, ga, raw, **options)

    def move_group(
        self, group: int, parent: int | None, **options: Callable[[int], bool]
    ) -> None:
        self.svc.move_group_range(self.pid, group, parent, **options)

    def state(self) -> tuple[object, ...]:
        """Everything a refused step has to leave as it is."""
        return (
            self.svc.group_ranges(self.pid, 0),
            self.svc.group_addresses(self.pid),
            self.svc.history(self.pid),
            self.svc.can_redo(self.pid),
        )

    def refused(self, step: Callable[[], None], ga: int, device: int) -> None:
        """``step`` is refused because of the device on the group address, and changes nothing."""
        before = self.state()
        with pytest.raises(GroupAddressSecurityError) as error:
            step()
        assert (error.value.group_address_id, error.value.device_id) == (ga, device)
        assert self.state() == before
