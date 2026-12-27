from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.orm import Session

from xknxeditor.proj import ProjectService
from xknxeditor.proj.core.ga_security import SecurityContext
from xknxeditor.proj.models import ComObject, Device


@pytest.fixture(autouse=True)
def _closed(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:  # pyright: ignore[reportUnusedFunction]
    """Close the projects a test leaves open: their connections would be reported in whatever
    test runs when they are collected."""
    made: list[ProjectService] = []
    init = ProjectService.__init__

    def tracked(self: ProjectService) -> None:
        init(self)
        made.append(self)

    monkeypatch.setattr(ProjectService, "__init__", tracked)
    yield
    for svc in made:
        for pid in list(svc._projects):  # pyright: ignore[reportPrivateUsage]
            svc.close(pid)


class _Flags(SecurityContext):
    """The flags the project sets (an object without them only receives), and couplers by
    their name."""

    def coupler(self, device: Device) -> tuple[bool, bool]:
        return device.name.startswith("Coupler"), False

    def can_send(self, com_object: ComObject) -> bool:
        return bool(com_object.communication_flag is not False) and bool(
            com_object.transmit_flag
            or com_object.read_flag
            or com_object.read_on_init_flag
        )


@dataclass
class _Site:
    svc: ProjectService
    pid: str
    segment: int
    line: int
    area: int
    devices: dict[str, int] = field(default_factory=dict[str, int])
    objects: dict[str, int] = field(default_factory=dict[str, int])
    gas: dict[str, int] = field(default_factory=dict[str, int])

    def add(self, name: str, address: int, *, secure: bool = True) -> int:
        device = self.svc.add_device(
            self.pid,
            self.segment,
            "M-1_H-1_P-1",
            address=address,
            name=name,
            com_objects=[("O-1_R-1", None)],
            secure_commissioning=secure,
        )
        self.devices[name] = device
        self.objects[name] = next(
            co.id
            for d in self.svc.devices(self.pid)
            if d.id == device
            for co in d.com_objects
        )
        return device

    def link(self, name: str, ga: str) -> int:
        return self.svc.link_com_object(self.pid, self.objects[name], self.gas[ga])

    def loaded(self, *names: str) -> None:
        """A download of the devices (all of them by default)."""
        for name in names or self.devices:
            self.svc.set_device_commissioning(
                self.pid,
                self.devices[name],
                individual_address_loaded=True,
                application_program_loaded=True,
                parameters_loaded=True,
                communication_part_loaded=True,
                medium_config_loaded=True,
                download=True,
            )

    def marked(self) -> set[str]:
        """The devices whose group communication is not loaded."""
        session = self.svc._state(self.pid).session  # type: ignore[attr-defined]
        return {
            name
            for name, ident in self.devices.items()
            if (row := session.get(Device, ident)) is not None
            and not row.communication_part_loaded
        }

    def check(self, step: Callable[[], object], expected: set[str]) -> None:
        """``step`` marks ``expected``; undo and redo follow, and an undo after a download of
        them all leaves them marked."""
        self.loaded()
        start = self.svc.cursor(self.pid)
        step()
        assert self.marked() == expected & set(self.devices)
        assert self.svc.undo(self.pid)
        assert self.svc.cursor(self.pid) == start  # one step
        assert self.marked() == set()
        assert self.svc.redo(self.pid)
        assert self.marked() == expected
        session = self.svc._state(self.pid).session  # type: ignore[attr-defined]
        there = [n for n, i in self.devices.items() if session.get(Device, i)]
        self.loaded(*there)
        while self.svc.cursor(self.pid) > start:
            assert self.svc.undo(self.pid)
        assert self.marked() >= expected & set(there)


@pytest.fixture
def site(tmp_path: Path) -> _Site:
    svc = ProjectService()
    pid = svc.create(tmp_path / "p.xknx", "P-SEC")
    svc.set_project_password(pid, "test-only")
    area = next(a for a in svc.topology(pid, 0).areas if a.address == 1)
    line = next(ln for ln in area.lines if ln.address == 1)
    result = _Site(svc, pid, line.segments[0].id, line.id, area.id)
    for index, name in enumerate(("G1", "G2", "G3"), start=1):
        result.gas[name] = svc.create_group_address(pid, 0, 0x0800 + index, name)
    return result


def _chain(site: _Site) -> None:
    """A links G1 and G2 with one object, B is on G2 only, C (in the clear) on none yet."""
    site.add("A", 1)
    site.add("B", 2)
    site.add("C", 3, secure=False)
    site.link("A", "G1")
    site.link("A", "G2")
    site.link("B", "G2")


def _counted(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Counts how often the security tables are computed."""
    from xknxeditor.proj.core import event_store

    calls: list[int] = []
    compute = event_store.device_security_tables

    def counting(session: Session) -> Any:
        calls.append(1)
        return compute(session)

    monkeypatch.setattr(event_store, "device_security_tables", counting)
    return calls
