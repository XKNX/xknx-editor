"""All devices read together are what each of them read on its own is."""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import event

from xknxeditor.proj import ProjectService


def _segments(svc: ProjectService, pid: str) -> list[int]:
    return [
        line.segments[0].id
        for area in svc.topology(pid, 0).areas
        for line in area.lines
    ]


def test_every_device_as_read_on_its_own(tmp_path: Path) -> None:
    svc = ProjectService()
    pid = svc.create(tmp_path / "p.xknx", "P-INFO")
    first, second = _segments(svc, pid)[:2]
    product = "M-1_H-1_P-1"
    plain = svc.add_device(pid, first, product, address=1, name="Plain")
    tunnels = svc.add_device(
        pid,
        second,
        product,
        address=2,
        name="Tunnels",
        additional_addresses=3,
        order_number="IP 1",
        product_name="IP interface",
    )
    no_address = svc.add_device(pid, first, product, name="No address")
    no_line = svc.add_device(pid, None, product, name="No line", additional_addresses=1)

    infos = svc.device_infos(pid)
    assert list(infos) == [plain, tunnels, no_address, no_line]
    assert infos == {i: svc.device(pid, i) for i in infos}
    entries = infos[tunnels].additional_addresses
    assert [e.octet for e in entries] == [255, 254, 253]
    assert all(e.address for e in entries)
    assert infos[no_address].individual_address is None
    assert infos[no_line].individual_address is None
    assert [e.address for e in infos[no_line].additional_addresses] == [None]


def test_the_devices_after_edits_and_undo(tmp_path: Path) -> None:
    svc = ProjectService()
    pid = svc.create(tmp_path / "p.xknx", "P-INFO")
    first, second = _segments(svc, pid)[:2]
    device = svc.add_device(
        pid, first, "M-1_H-1_P-1", address=1, additional_addresses=1
    )
    before = svc.device_infos(pid)
    svc.move_device(pid, device, second, 9)
    after = svc.device_infos(pid)
    assert after[device].individual_address != before[device].individual_address
    assert after == {device: svc.device(pid, device)}
    svc.undo(pid)
    assert svc.device_infos(pid) == before


def test_the_statements_do_not_grow_with_the_devices(tmp_path: Path) -> None:
    svc = ProjectService()
    pid = svc.create(tmp_path / "p.xknx", "P-INFO")
    segments = _segments(svc, pid)
    statements: list[str] = []

    def record(*args: object) -> None:
        statements.append(str(args[2]))

    def count(devices: int) -> int:
        for i in range(devices):
            svc.add_device(
                pid, segments[i % len(segments)], "M-1_H-1_P-1", additional_addresses=1
            )
        svc.close(pid)
        svc.open(tmp_path / "p.xknx")
        engine = svc._state(pid).engine  # pyright: ignore[reportPrivateUsage]
        statements.clear()
        event.listen(engine, "before_cursor_execute", record)
        svc.device_infos(pid)
        event.remove(engine, "before_cursor_execute", record)
        return len(statements)

    assert count(2) == count(600)
