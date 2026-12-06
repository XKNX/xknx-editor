"""What the toolbar of the configuration tool does to a SmartTouch's parameters: clear all,
repair, copies of items and favourite controls, on the small synthetic application."""

import pytest

from packages.vendor.tests.smarttouch_fixtures import CONTROL, Device, synthetic
from xknxeditor.vendor.smarttouch import ROOT, Control, SmartTouchError, layout
from xknxeditor.vendor.smarttouch import favourites as fav
from xknxeditor.vendor.smarttouch.blob import Favourite


@pytest.fixture
def device() -> Device:
    found = Device(synthetic())
    found.apply(found.touch().add_main_homepage())
    return found


def _set(device: Device, edits: list[tuple[str, str]]) -> None:
    """Edits set as they are, as the editor sets copies and deletions."""
    device.ui.apply_parameter_values(dict(edits))


def _ref(device: Device, control_id: int, suffix: str) -> str:
    touch = device.touch()
    control = touch.item(control_id)
    assert isinstance(control, Control)
    channel, n = touch.layout.slots[control.instance]
    return next(
        r for r in touch.layout.suffixed(channel.slots[n], suffix) if device.active(r)
    )


def test_clear_all_sets_every_parameter_back(device: Device) -> None:
    device.apply(device.touch().add_control(ROOT, 1, 0, "Light"))
    device.apply(device.touch().add_floor("Ground"))
    edits = device.touch().clear_all()
    assert edits and len({r for r, _ in edits}) == len(edits)
    _set(device, edits)
    found = layout(device.program)
    touch = device.touch()
    assert touch.panel.homepages == () and touch.panel.floors == ()
    assert all(device.value(r) in (None, found.refs[r].default) for r in found.order)
    assert device.touch().clear_all() == []


def test_repair_switches_rooms_on_then_numbers_the_items(device: Device) -> None:
    device.apply(device.touch().add_room(name="Bath"))
    device.apply(device.touch().add_control(ROOT, 9, 1))
    assert device.touch().repair() == []
    found = layout(device.program)
    slot = found.channels[10000].slots[0]
    code = found.suffixed(slot, "FunctionCode")[0]
    control = _ref(device, 1011, "ControlId")
    _set(device, [(code, "0"), (control, "3")])
    assert device.touch().panel.rooms == ()
    first = device.touch().repair()
    assert first == [(code, "1")]
    device.apply(first)
    second = device.touch().repair()
    assert dict(second)[control] == "1011"
    device.apply(second)
    assert device.touch().repair() == []
    assert [r.name for r in device.touch().panel.rooms] == ["Bath"]


def test_copy_values_take_what_a_copy_takes(device: Device) -> None:
    device.apply(device.touch().add_control(ROOT, 1, 0, "Light"))
    device.apply([(_ref(device, 1011, "Val_Min"), "12")])
    device.apply(device.touch().add_control(ROOT, 1, 5))
    edits = dict(device.touch().copy_values(1011, 1012))
    assert edits == {
        _ref(device, 1012, "ControlName"): "Light",
        _ref(device, 1012, "Val_Min"): "12",
    }
    # A page takes the values of its own channel, under its own names.
    device.apply(device.touch().add_page(ROOT, "Second"))
    found = layout(device.program)
    assert device.touch().copy_values(ROOT, 10100) == [
        (found.named(10100, "ControlName")[0], "Homepage")
    ]
    with pytest.raises(ValueError, match="is no copy"):
        device.touch().copy_values(1011, 10100)


def test_a_room_without_its_first_page_and_a_control_of_its_own_size(
    device: Device,
) -> None:
    device.apply(device.touch().add_room(name="Bath", first_page=False))
    (room,) = device.touch().panel.rooms
    assert room.pages == ()
    with pytest.raises(SmartTouchError, match="does not fit"):
        device.touch().add_control(ROOT, 9, 3, size=(2, 1))
    device.apply(device.touch().add_control(ROOT, 9, 2, size=(2, 1)))


def test_favourites(device: Device) -> None:
    device.apply(device.touch().add_control(ROOT, 1, 0, "Light"))
    device.apply([(_ref(device, 1011, "ControlSize"), "1")])
    device.apply([(_ref(device, 1011, "Val_Min"), "13")])
    touch = device.touch()
    kept = fav.favourite(touch, device.value, 1011, "Mine", 1)
    assert (kept.function_code, kept.control_size_column, kept.control_size_row) == (
        1,
        2,
        1,
    )
    assert len(kept.parameters or ()) == len(touch.layout.definitions[CONTROL].refs)
    assert fav.size(touch, kept) == (2, 1)
    assert fav.free_index([Favourite(index=1), Favourite(index=2)]) == 3
    assert fav.free_index([Favourite(index=2)]) == 1
    device.apply(touch.add_control(ROOT, 1, 8, size=fav.size(touch, kept)))
    _set(device, fav.values(device.touch(), device.value, kept, 1012))
    placed = device.touch().item(1012)
    assert isinstance(placed, Control)
    assert (placed.name, placed.columns) == ("Mine", 2)
    assert device.value(_ref(device, 1012, "Val_Min")) == "13"
    assert fav.values(device.touch(), device.value, kept, 1012) == []
