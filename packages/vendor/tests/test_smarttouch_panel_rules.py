"""The rules the panel families differ in, on small synthetic panels: control sizes, the main
homepage, page layouts, the mounting position and functions that need one another."""

import pytest

from packages.vendor.tests.smarttouch_fixtures import Device
from packages.vendor.tests.smarttouch_memory_fixtures import (
    FTS_DISPLAY,
    ROOMTOUCH,
    SMARTTOUCH_7,
    SMARTTOUCH_10,
    Family,
    panel,
)
from xknxeditor.vendor.smarttouch import ROOT, Control, SmartTouch, SmartTouchError

pytestmark = pytest.mark.usefixtures("own_layouts")


def _device(family: Family) -> Device:
    device = Device(panel(family))
    device.apply(device.touch().add_main_homepage())
    return device


def _control(device: Device, control_id: int) -> Control:
    control = device.touch().item(control_id)
    assert isinstance(control, Control)
    return control


def _ref(device: Device, control_id: int, suffix: str) -> str:
    touch = device.touch()
    channel, n = touch.layout.slots[_control(device, control_id).instance]
    return next(
        r for r in touch.layout.suffixed(channel.slots[n], suffix) if device.active(r)
    )


def _page_ref(device: Device, channel: int, special: str) -> str:
    return device.touch().layout.named(channel, special)[0]


def _refused(error: pytest.ExceptionInfo[SmartTouchError]) -> str:
    return error.value.key


# -- control sizes ---------------------------------------------------------------------------


def test_sizes_that_name_rows_and_columns() -> None:
    device = _device(SMARTTOUCH_10)
    touch = device.touch()
    assert touch.type_sizes(1) == {0: (1, 1), 1: (2, 1), 2: (1, 2), 3: (2, 2)}
    assert touch.type_sizes(9) == {}
    device.apply(touch.add_control(ROOT, 1, 0))
    assert set(device.touch().sizes(1011)) == {(1, 1), (2, 1), (1, 2), (2, 2)}
    device.apply(device.touch().resize_control(1011, 2, 2))
    control = _control(device, 1011)
    assert (control.columns, control.rows) == (2, 2)
    assert device.touch().size_value(1011) == 3
    # Without rows the control keeps its own.
    device.apply(device.touch().resize_control(1011, 1))
    control = _control(device, 1011)
    assert (control.columns, control.rows) == (1, 2)
    assert device.touch().resize_control(1011, 1, 2) == []
    with pytest.raises(SmartTouchError) as refused:
        device.touch().resize_control(1011, 3, 1)
    assert _refused(refused) == "no_size"


def test_sizes_at_the_edge_of_the_page_and_beside_another_control() -> None:
    device = _device(SMARTTOUCH_10)
    # 6 x 3 cells: the last cell, and one with a neighbour below.
    device.apply(device.touch().add_control(ROOT, 1, 17))
    assert device.touch().sizes(1011) == [(1, 1)]
    device.apply(device.touch().add_control(ROOT, 1, 0))
    device.apply(device.touch().add_control(ROOT, 1, 6))
    assert device.touch().sizes(1012) == [(1, 1), (2, 1)]
    size = _ref(device, 1012, "ControlSize")
    device.touch().check_edit(size, "1")
    with pytest.raises(SmartTouchError) as refused:
        device.touch().check_edit(size, "2")
    assert _refused(refused) == "overlaps"


def test_sizes_that_add_columns_leave_the_rows() -> None:
    device = _device(SMARTTOUCH_7)
    device.apply(device.touch().add_control(ROOT, 1, 0))
    touch = device.touch()
    assert touch.type_sizes(1) == {}
    assert touch.sizes(1011) == [(1, 1), (2, 1)]
    with pytest.raises(SmartTouchError) as refused:
        touch.resize_control(1011, 1, 2)
    assert _refused(refused) == "no_size"


def test_an_extra_row_that_does_not_fit_is_found() -> None:
    device = _device(SMARTTOUCH_7)
    device.apply(device.touch().add_control(ROOT, 1, 12))
    device.touch().check_grid(ROOT)
    device.apply([(_ref(device, 1011, "ControlSizeRow"), "1")])
    assert _control(device, 1011).rows == 2
    with pytest.raises(SmartTouchError) as refused:
        device.touch().check_grid(ROOT)
    assert _refused(refused) == "does_not_fit"


# -- functions -------------------------------------------------------------------------------


def test_functions_that_need_the_first_one() -> None:
    device = _device(SMARTTOUCH_10)
    for _ in range(3):
        device.apply(device.touch().add_function("rtc_internals"))
    touch = device.touch()
    assert [(f.id, f.name, f.function_code) for f in touch.panel.rtc_internals] == [
        (5020, "RTC 1", 1),
        (5021, "RTC 2 (ext)", 2),
        (5022, "RTC 3 (ext)", 2),
    ]
    assert not touch.copyable(5020) and touch.copyable(5021) and touch.copyable(ROOT)
    assert touch.names_kept(5020) and not touch.names_kept(ROOT)
    with pytest.raises(ValueError, match="no name parameter"):
        touch.rename(5021, "Living")
    with pytest.raises(SmartTouchError) as refused:
        touch.add_function("rtc_internals")
    assert _refused(refused) == "modules"
    with pytest.raises(SmartTouchError) as refused:
        touch.delete(5020)
    assert _refused(refused) == "prerequisite"
    device.delete(5021)
    device.delete(5022)
    device.delete(5020)
    assert device.touch().panel.rtc_internals == ()


def test_names_the_navigation_data_keeps() -> None:
    device = _device(SMARTTOUCH_10)
    device.apply(device.touch().add_function("rtc_internals"))
    touch = SmartTouch(device.program, device.value, device.active, {5020: "Living"})
    assert [f.name for f in touch.panel.rtc_internals] == ["Living"]


def test_a_new_function_takes_the_first_free_name() -> None:
    device = _device(SMARTTOUCH_10)
    device.apply(device.touch().add_function("time_programs", "Time program 1"))
    device.apply(device.touch().add_function("time_programs"))
    assert [f.name for f in device.touch().panel.time_programs] == [
        "Time program 1",
        "Time program 2",
    ]
    assert device.touch().function_channel(4301) == 4300
    with pytest.raises(ValueError, match="is no function"):
        device.touch().function_kind(4302)


def test_a_list_of_functions_the_panel_does_not_have() -> None:
    device = _device(ROOMTOUCH)
    with pytest.raises(ValueError, match="The panel has no time programs"):
        device.touch().add_function("time_programs")
    with pytest.raises(ValueError, match="no rooms and floors"):
        device.touch().add_room()


# -- pages -----------------------------------------------------------------------------------


def test_the_main_homepage_can_be_deleted_and_comes_back_first() -> None:
    device = _device(ROOMTOUCH)
    device.apply(device.touch().add_page(name="Second"))
    device.delete(ROOT)
    touch = device.touch()
    assert touch.main_homepage() is None and touch.is_set_up()
    with pytest.raises(SmartTouchError) as refused:
        touch.add_page(name="x" * 37)
    assert _refused(refused) == "name_too_long"
    device.apply(touch.add_page(name="Start"))
    touch = device.touch()
    main = touch.main_homepage()
    assert main is not None and (main.id, main.name) == (ROOT, "Start")
    assert [(p.id, p.position) for p in touch.panel.homepages] == [(ROOT, 0), (1100, 1)]
    device.delete(ROOT)
    device.apply(device.touch().add_page())
    assert device.touch().panel.homepages[0].name == "Homepage"


def test_the_first_page_is_the_main_homepage() -> None:
    device = _device(FTS_DISPLAY)
    for _ in range(2):
        device.apply(device.touch().add_page())
    device.apply(device.touch().move(1200, 0))
    touch = device.touch()
    main = touch.main_homepage()
    assert main is not None and main.id == 1200
    assert [p.id for p in touch.panel.homepages] == [1200, ROOT, 1100]
    types = [device.value(_page_ref(device, p, "ControlType")) for p in (1200, 1000)]
    assert types == ["10", "50"]
    with pytest.raises(ValueError, match="cannot be deleted"):
        touch.delete(1200)
    # The page 1000 is a page like the others now; its channel is the first free one.
    device.delete(ROOT)
    device.apply(device.touch().add_page(name="Last"))
    homepages = device.touch().panel.homepages
    assert [(p.id, p.name) for p in homepages][-1] == (ROOT, "Last")
    assert device.value(_page_ref(device, ROOT, "ControlType")) == "50"


def test_a_page_without_any_is_not_set_up() -> None:
    touch = Device(panel(FTS_DISPLAY)).touch()
    assert touch.main_homepage() is None and not touch.is_set_up()


def test_a_page_layout_is_locked_by_its_controls() -> None:
    device = _device(FTS_DISPLAY)
    ref = _page_ref(device, ROOT, "PanelControlNumber")
    assert device.value(_page_ref(device, ROOT, "IsFirstOpen")) == "1"
    device.touch().check_edit(ref, "2")
    device.apply([(ref, "2")])
    assert device.touch().grid(ROOT) == (2, 2)
    device.apply(device.touch().add_control(ROOT, 1, 3))
    with pytest.raises(SmartTouchError) as refused:
        device.touch().check_edit(ref, "0")
    assert _refused(refused) == "layout_locked"
    with pytest.raises(ValueError, match="has a fixed size"):
        device.touch().resize_control(1011, 2)


def test_a_control_that_needs_a_narrow_page() -> None:
    device = _device(ROOMTOUCH)
    device.apply([(_page_ref(device, ROOT, "PanelControlNumber"), "2")])
    with pytest.raises(SmartTouchError) as refused:
        device.touch().add_control(ROOT, 9, 0)
    assert _refused(refused) == "page_columns"
    device.apply([(_page_ref(device, ROOT, "PanelControlNumber"), "1")])
    device.apply(device.touch().add_control(ROOT, 9, 1))


def test_a_panel_mounted_upright() -> None:
    device = Device(panel(ROOMTOUCH))
    ref = device.touch().orientation_ref
    assert ref is not None and not device.touch().vertical
    with pytest.raises(ValueError, match="kept by the configuration"):
        device.touch().check_edit(ref, "1")
    device.apply([(ref, "1")])
    device.apply(device.touch().add_main_homepage())
    device.apply(device.touch().add_page())
    touch = device.touch()
    assert touch.vertical and touch.grid(1100) == (1, 10)
    device.apply(touch.add_control(1100, 9, 9))
    assert device.value(_page_ref(device, 2100, "ControlId")) == "1100"
    assert _control(device, 1111).position == 9
    # Clear all keeps the mounting position unless it is told not to.
    assert ref not in dict(device.touch().clear_all())
    assert (ref, "0") in device.touch().clear_all(keep_mounting=False)


# -- page links ------------------------------------------------------------------------------


def test_a_page_link_leads_to_a_page_that_exists() -> None:
    device = _device(SMARTTOUCH_10)
    device.apply(device.touch().add_control(ROOT, 1, 0))
    link = _ref(device, 1011, "LinkedPage")
    # 100 is the dashboard, 4400 the system settings, 4300 the time programs.
    assert device.touch().page_link_targets() == [ROOT, 4400, 100, 4300]
    device.touch().check_edit(link, "100")
    for page in ("10100", "no page"):
        with pytest.raises(SmartTouchError) as refused:
            device.touch().check_edit(link, page)
        assert refused.value.values == {"page": page}
    device.apply(device.touch().add_page())
    device.touch().check_edit(link, "10100")
