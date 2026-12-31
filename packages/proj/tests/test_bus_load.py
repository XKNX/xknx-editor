"""The number of devices and the bus current of lines and segments, with the 10 mA estimate for
devices without data."""

from __future__ import annotations

from pathlib import Path

from xknxeditor.proj import ProjectService
from xknxeditor.proj.core.bus_load import (
    BusCurrents,
    BusLoad,
    Hardware,
    device_current,
    needs_estimate,
    shown_current,
    supplied_current,
    total,
)
from xknxeditor.proj.core.medium import MEDIUM_IOT, MEDIUM_IP, MEDIUM_RF, MEDIUM_TP


def test_what_a_device_adds() -> None:
    sensor = Hardware(bus_current=12.5)
    supply = Hardware(bus_current=None, power_supply=True)
    assert device_current(sensor, has_address=True, estimate=True) == (12.5, False)
    assert device_current(supply, has_address=True, estimate=True) == (0.0, False)
    assert device_current(sensor, has_address=False, estimate=True) == (0.0, False)
    assert device_current(None, has_address=True, estimate=True) == (10.0, True)
    assert device_current(Hardware(0.0), has_address=True, estimate=True) == (
        10.0,
        True,
    )
    assert device_current(None, has_address=True, estimate=False) == (0.0, False)
    assert total([(12.5, False), (10.0, True)], 3) == BusLoad(3, 22.5, True, known=12.5)
    assert total([], 0) == BusLoad()


def test_which_devices_are_estimated() -> None:
    coupler = Hardware(coupler=True)
    assert needs_estimate(None, MEDIUM_TP, MEDIUM_TP)
    assert not needs_estimate(None, MEDIUM_IOT, MEDIUM_IP)
    assert not needs_estimate(None, MEDIUM_RF, MEDIUM_RF)
    assert needs_estimate(coupler, MEDIUM_RF, MEDIUM_RF)
    assert not needs_estimate(coupler, MEDIUM_IOT, MEDIUM_IP)


def test_what_a_device_shows() -> None:
    assert shown_current(Hardware(5.0), estimate=False) == (5.0, False)
    assert shown_current(None, estimate=True) == (10.0, True)
    assert shown_current(Hardware(power_supply=True), estimate=True) == (320.0, True)
    assert shown_current(None, estimate=False) == (None, False)


def test_lines_and_segments(tmp_path: Path) -> None:
    svc = ProjectService()
    pid = svc.create(tmp_path / "p.xknx", "P-0C01")
    area = next(a for a in svc.topology(pid, 0).areas if a.address == 1)
    line = next(ln for ln in area.lines if ln.address == 1)
    main = line.segments[0].id
    sub = svc.add_segment(pid, line.id)
    svc.add_device(pid, main, "P-1", address=1, hardware2program_ref_id="H-12")
    svc.add_device(pid, main, "P-2", address=2, hardware2program_ref_id="H-none")
    svc.add_device(pid, main, "P-3", address=3, hardware2program_ref_id="H-power")
    svc.add_device(pid, main, "P-4", hardware2program_ref_id="H-12")
    svc.add_device(pid, sub, "P-1", address=5, hardware2program_ref_id="H-12")
    hardware = {
        "H-12": Hardware(12.0),
        "H-power": Hardware(None, power_supply=True),
    }
    lines, segments = svc.bus_loads(pid, hardware)
    # The main segment: 12 + an estimated 10, the power supply and the device without an
    # address add nothing.
    assert segments[main] == BusLoad(4, 22.0, True, known=12.0, power_supplies=1)
    assert segments[sub] == BusLoad(1, 12.0, False, known=12.0)
    # The line counts the devices of all its segments, its current is its main segment's.
    assert lines[line.id] == BusLoad(5, 22.0, True, known=12.0, power_supplies=1)
    empty = next(ln for ln in area.lines if ln.address == 0)
    assert lines[empty.id] == BusLoad()

    device = svc.add_device(pid, sub, "P-3", address=6, hardware2program_ref_id="H-p")
    assert svc.device_bus_current(pid, device, Hardware(power_supply=True)) == (
        320.0,
        True,
    )
    assert svc.device_bus_current(pid, device, Hardware(8.0)) == (8.0, False)


def _supply(current: float | None) -> Hardware:
    return Hardware(current, power_supply=True)


def test_what_power_supplies_give() -> None:
    assert supplied_current([]) is None
    assert supplied_current([_supply(640.0)]) == 640.0
    assert supplied_current([_supply(640.0), _supply(160.0)]) == 800.0
    assert supplied_current([_supply(100.0)]) == 100.0
    # Without a value, or with one that may be its own need, it is unknown, and so is the sum.
    for unknown in (None, 0.0, 10.0, 99.9):
        assert supplied_current([_supply(unknown)]) is None
        assert supplied_current([_supply(640.0), _supply(unknown)]) is None


def test_what_is_certainly_too_little() -> None:
    supply = [_supply(320.0)]
    assert not total([(320.0, False)], 1, supply).currents.too_little
    assert total([(320.1, False)], 1, supply).currents.too_little
    # Over only with the estimates.
    over = total([(315.0, False), (10.0, True)], 2, supply)
    assert over.currents == BusCurrents(325.0, 315.0, 320.0, 1)
    assert not over.currents.too_little
    assert not total([(900.0, False)], 1).currents.too_little
    assert not total([(900.0, False)], 1, [_supply(None)]).currents.too_little
    # Many small values that make 320 mA exactly, but for the rounding of the numbers.
    assert not total([(0.1, False)] * 3200, 3200, supply).currents.too_little


def test_a_power_supply_feeds_its_own_segment_only(tmp_path: Path) -> None:
    svc = ProjectService()
    pid = svc.create(tmp_path / "p.xknx", "P-0C01")
    area = next(a for a in svc.topology(pid, 0).areas if a.address == 1)
    line = next(ln for ln in area.lines if ln.address == 1)
    main = line.segments[0].id
    sub = svc.add_segment(pid, line.id)
    # One of them without an individual address, as a power supply often is.
    svc.add_device(pid, main, "P-1", hardware2program_ref_id="H-640")
    svc.add_device(pid, main, "P-1", address=1, hardware2program_ref_id="H-160")
    svc.add_device(pid, sub, "P-2", address=2, hardware2program_ref_id="H-12")
    hardware = {
        "H-640": _supply(640.0),
        "H-160": _supply(160.0),
        "H-12": Hardware(12.0),
    }
    lines, segments = svc.bus_loads(pid, hardware)
    assert segments[main].currents == BusCurrents(0.0, 0.0, 800.0, 2)
    assert segments[sub].currents == BusCurrents(12.0, 12.0, None, 0)
    assert lines[line.id].currents == segments[main].currents
