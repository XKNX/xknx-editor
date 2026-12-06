"""The touch panel families besides the SmartTouch 7, read from their real applications (optional
local files in ``fixtures/smarttouch/apps``): their grids, limits, functions and the rules of
their main homepage and pages."""

from dataclasses import replace
from functools import cache

import pytest

from packages.vendor.tests.smarttouch_fixtures import Device, fixture_path
from xknxeditor.prod import Application, parse_application_xml
from xknxeditor.vendor.smarttouch import SmartTouchError, family_of, model
from xknxeditor.vendor.smarttouch import favourites as favourite_controls
from xknxeditor.vendor.smarttouch.blob import ProjectData, SpecialApplication
from xknxeditor.vendor.smarttouch.profile import (
    FTS_DISPLAY,
    IP_TOUCH_7,
    ROOMTOUCH,
    SMARTTOUCH_7,
    SMARTTOUCH_10,
    profile_of,
)
from xknxeditor.vendor.smarttouch.project_data import kept_names, project_data
from xknxeditor.vendor.smarttouch.stpl import build_export, plan_import

ST10 = "M-0007_A-6136-70-758A"
IP_TOUCH_7_APP = "M-0007_A-8236-20-B61E-O0225"
IP_TOUCH_7_RENUMBERED = "M-0007_A-8236-30-E05B-O0225"
IP_TOUCH_10_APP = "M-0007_A-8237-10-3BEF-O0225"
ROOMTOUCH_APP = "M-0007_A-4110-11-BE56-O0225"
FTS_APP = "M-0007_A-4352-10-3524"


@cache
def _application(name: str) -> Application | None:
    path = fixture_path(f"apps/{name}.xml")
    if not path.is_file():
        return None
    return parse_application_xml(path.read_bytes(), name[:6])[0]


def _device(name: str, set_up: bool = True) -> Device:
    application = _application(name)
    if application is None:
        pytest.skip(f"Local application unavailable: {name}")
    device = Device(application)
    if set_up:
        device.apply(device.touch().add_main_homepage())
    return device


def _page_value(device: Device, page_id: int, special: str) -> str | None:
    touch = device.touch()
    ref = touch._page_ref(page_id, special)  # pyright: ignore[reportPrivateUsage]
    return None if ref is None else device.value(ref)


# -- families by application ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("application_id", "key"),
    [
        ("M-0007_A-6136-32-8B05", "smarttouch_7"),
        ("M-0002_A-6136-32-DB80-O0007", "smarttouch_7"),
        ("M-0007_A-6136-60-4EA3", "smarttouch_10"),
        ("M-0002_A-6136-72-5366-O0007", "smarttouch_10"),
        ("M-0007_A-8236-20-B61E-O0225", "ip_touch_7"),
        ("M-0007_A-8236-30-E05B-O0225", "ip_touch_7"),
        ("M-0007_A-8237-10-3BEF-O0225", "ip_touch_10"),
        ("M-0002_A-8237-20-2175-O0225", "ip_touch_10"),
        ("M-0007_A-4110-11-BE56-O0225", "roomtouch"),
        ("M-0002_A-4352-10-86B0-O0007", "fts_display"),
    ],
)
def test_family_by_application(application_id: str, key: str) -> None:
    family = family_of(application_id)
    assert family is not None and family.key == key


@pytest.mark.parametrize(
    "application_id",
    [
        "M-0007_A-6136-34-0000",
        "M-0007_A-6136-78-0000",
        "M-0007_A-8236-50-0000",
        "M-0083_A-6136-32-0000",
        "M-00FA_A-6136-99-0000",
        "not an id",
    ],
)
def test_other_applications_have_no_family(application_id: str) -> None:
    assert family_of(application_id) is None
    assert profile_of(application_id) is SMARTTOUCH_7


def test_smarttouch_10_takes_files_of_its_own_version_by_their_tags() -> None:
    old = family_of("M-0007_A-6136-60-4EA3")
    new = family_of("M-0007_A-6136-70-758A")
    assert old is not None and not old.force_tag
    assert new is not None and new.force_tag
    renumbered = family_of(IP_TOUCH_7_RENUMBERED)
    assert renumbered is not None and renumbered.labels
    assert not IP_TOUCH_7.labels


def test_page_grids() -> None:
    assert ROOMTOUCH.page_grid_of(0) == (1, 1)
    assert ROOMTOUCH.page_grid_of(2) == (3, 1)
    assert ROOMTOUCH.page_grid_of(9) == (3, 1)
    assert FTS_DISPLAY.page_grid_of(1) == (1, 2)
    assert FTS_DISPLAY.page_grid_of(2) == (2, 2)
    assert FTS_DISPLAY.page_grid_of(3) == (2, 1)
    assert SMARTTOUCH_10.page_grid_of(None) == (6, 3)
    assert ROOMTOUCH.vertical is not None
    assert ROOMTOUCH.vertical.page_channel(1100) == 2100
    assert ROOMTOUCH.vertical.page_id(2100) == 1100


# -- IP-Touch ------------------------------------------------------------------------------


def test_ip_touch_grid_types_and_names() -> None:
    touch = _device(IP_TOUCH_7_APP).touch()
    assert touch.profile.key == "ip_touch_7" and touch.grid(1000) == (4, 4)
    assert sorted(touch.layout.controls) == list(range(1, 14))
    assert not touch.profile.rooms
    renumbered = _device(IP_TOUCH_7_RENUMBERED).touch()
    names = {fc: touch.texts.controls[fc] for fc in touch.layout.controls}
    assert {fc: renumbered.texts.controls[fc] for fc in renumbered.layout.controls} == (
        names
    )
    ip_10 = _device(IP_TOUCH_10_APP).touch()
    assert ip_10.profile.key == "ip_touch_10" and ip_10.grid(1000) == (5, 5)


def test_ip_touch_has_no_rooms() -> None:
    touch = _device(IP_TOUCH_7_APP).touch()
    with pytest.raises(ValueError, match="no rooms"):
        touch.add_room()
    with pytest.raises(ValueError, match="no rooms"):
        touch.add_floor()


def test_controls_of_all_pages_are_limited(monkeypatch: pytest.MonkeyPatch) -> None:
    device = _device(IP_TOUCH_7_APP)
    device.apply(device.touch().add_control(1000, 1, 0))
    monkeypatch.setattr(
        model, "profile_of", lambda _id: replace(IP_TOUCH_7, max_controls=1)
    )
    touch = device.touch()
    assert touch.control_count() == 1
    with pytest.raises(SmartTouchError) as refused:
        touch.add_control(1000, 1, 1)
    assert refused.value.key == "controls"


def test_ip_touch_rtcs_are_named_in_the_navigation_data() -> None:
    device = _device(IP_TOUCH_7_APP)
    device.apply(device.touch().add_function("rtc_internals"))
    touch = device.touch()
    (rtc,) = touch.panel.rtc_internals
    assert rtc.name == "Internal RTC 1" and touch.names_kept(rtc.id)
    with pytest.raises(ValueError, match="no name parameter"):
        touch.rename(rtc.id, "Living")


# -- SmartTouch 10 -------------------------------------------------------------------------


def test_smarttouch_10_sizes_name_rows_and_columns() -> None:
    device = _device(ST10)
    touch = device.touch()
    assert touch.grid(1000) == (6, 3)
    assert sorted(touch.type_sizes(18).values()) == [(2, 1), (2, 2)]
    device.apply(touch.add_control(1000, 18, 0))
    touch = device.touch()
    control = touch.item(1011)
    assert isinstance(control, model.Control)
    assert (control.columns, control.rows) == (2, 2)
    device.apply(touch.add_control(1000, 1, 4))
    touch = device.touch()
    assert (2, 2) in touch.sizes(1012)
    device.apply(touch.resize_control(1012, 2, 2))
    control = device.touch().item(1012)
    assert isinstance(control, model.Control)
    assert (control.columns, control.rows) == (2, 2)
    with pytest.raises(SmartTouchError) as refused:
        device.touch().resize_control(1012, 3, 1)
    assert refused.value.key == "no_size"


def test_smarttouch_10_rtcs() -> None:
    device = _device(ST10)
    for _ in range(3):
        device.apply(device.touch().add_function("rtc_internals"))
    touch = device.touch()
    assert [(f.id, f.name, f.function_code) for f in touch.panel.rtc_internals] == [
        (5020, "RTC 1", 1),
        (5021, "RTC 2 (ext)", 2),
        (5022, "RTC 3 (ext)", 2),
    ]
    assert not touch.copyable(5020) and touch.copyable(5021)
    with pytest.raises(SmartTouchError) as refused:
        touch.delete(5020)
    assert refused.value.key == "prerequisite"
    with pytest.raises(SmartTouchError):
        touch.add_function("rtc_internals")
    device.delete(5022)
    device.delete(5021)
    device.delete(5020)
    assert device.touch().panel.rtc_internals == ()


def test_smarttouch_10_time_programs_and_dashboard() -> None:
    device = _device(ST10)
    device.apply(device.touch().add_function("time_programs"))
    touch = device.touch()
    (program,) = touch.panel.time_programs
    assert (program.id, program.name) == (4300, "Time program 1")
    assert not touch.names_kept(program.id)
    assert 4300 not in [g.number for g in touch.panel.settings]
    targets = touch.page_link_targets()
    assert touch.dashboard_name and targets.index(100) == targets.index(4400) + 1


def test_kept_rtc_names_survive_the_navigation_data() -> None:
    device = _device(ST10)
    device.apply(device.touch().add_function("rtc_internals"))
    touch = device.touch()
    renamed = ProjectData(None, rtc_internals=(SpecialApplication(5020, "Living"),))
    data = project_data(touch, device.value, touch.layout.app_id, renamed)
    assert [(s.id, s.name) for s in data.rtc_internals or ()] == [(5020, "Living")]
    names = kept_names(data)
    assert names == {5020: "Living"}
    named = model.SmartTouch(
        device.program,
        device.value,
        device.ui.active_parameter_ref_ids().__contains__,
        names,
    )
    assert [f.name for f in named.panel.rtc_internals] == ["Living"]


def test_smarttouch_10_favourite_keeps_its_size() -> None:
    device = _device(ST10)
    device.apply(device.touch().add_control(1000, 18, 0))
    touch = device.touch()
    kept = favourite_controls.favourite(touch, device.value, 1011, "Fav", 1)
    assert favourite_controls.size(touch, kept) == (2, 2)


def test_smarttouch_10_file_of_its_own_version_imports() -> None:
    device = _device(ST10)
    device.apply(device.touch().add_page(name="Second"))
    active = device.ui.active_parameter_ref_ids().__contains__
    exported = build_export(device.program, device.value, active)
    imported = plan_import(exported, device.program)
    assert imported.set_up
    assert "Second" in imported.parameters.values()


# -- FTS-Display ---------------------------------------------------------------------------


def test_fts_first_page_is_the_main_homepage() -> None:
    device = _device(FTS_APP)
    for _ in range(2):
        device.apply(device.touch().add_page())
    touch = device.touch()
    assert [p.id for p in touch.panel.homepages] == [1000, 1100, 1200]
    assert _page_value(device, 1000, "IsFirstOpen") == "1"
    device.apply(touch.move(1200, 0))
    touch = device.touch()
    main = touch.main_homepage()
    assert main is not None and main.id == 1200
    assert [_page_value(device, p, "ControlType") for p in (1200, 1000, 1100)] == [
        "10",
        "50",
        "50",
    ]
    with pytest.raises(ValueError):
        touch.delete(1200)
    device.delete(1000)
    assert [p.id for p in device.touch().panel.homepages] == [1200, 1100]


def test_fts_page_layout() -> None:
    device = _device(FTS_APP)
    touch = device.touch()
    ref = touch._page_ref(1000, "PanelControlNumber")  # pyright: ignore[reportPrivateUsage]
    assert ref is not None
    device.apply([(ref, "2")])
    touch = device.touch()
    assert touch.grid(1000) == (2, 2)
    device.apply(touch.add_control(1000, 1, 3))
    with pytest.raises(SmartTouchError) as refused:
        device.touch().check_edit(ref, "0")
    assert refused.value.key == "layout_locked"


# -- RoomTouch -----------------------------------------------------------------------------


def test_roomtouch_landscape_pages() -> None:
    device = _device(ROOMTOUCH_APP)
    touch = device.touch()
    assert not touch.vertical and touch.family.vertical is not None
    ref = touch._page_ref(1000, "PanelControlNumber")  # pyright: ignore[reportPrivateUsage]
    assert ref is not None
    device.apply([(ref, "2")])
    touch = device.touch()
    assert touch.grid(1000) == (3, 1)
    with pytest.raises(SmartTouchError) as refused:
        touch.add_control(1000, 9, 0)
    assert refused.value.key == "page_columns"
    device.apply(touch.add_control(1000, 1, 2))


def test_roomtouch_main_homepage_can_be_deleted() -> None:
    device = _device(ROOMTOUCH_APP)
    device.apply(device.touch().add_page())
    device.delete(1000)
    touch = device.touch()
    assert touch.main_homepage() is None and touch.is_set_up()
    device.apply(touch.add_page())
    touch = device.touch()
    main = touch.main_homepage()
    assert main is not None and main.id == 1000 and main.position == 0


def test_roomtouch_mounted_upright() -> None:
    device = _device(ROOMTOUCH_APP, set_up=False)
    touch = device.touch()
    ref = touch.orientation_ref
    assert ref is not None
    with pytest.raises(ValueError, match="kept by the configuration"):
        touch.check_edit(ref, "1")
    device.apply([(ref, "1")])
    touch = device.touch()
    assert touch.vertical and touch.profile.key == "roomtouch_vertical"
    device.apply(touch.add_main_homepage())
    device.apply(device.touch().add_page())
    touch = device.touch()
    assert [p.id for p in touch.panel.homepages] == [1000, 1100]
    assert touch.grid(1100) == (1, 10)
    device.apply(touch.add_control(1100, 9, 3))
    control = device.touch().item(1111)
    assert isinstance(control, model.Control) and control.position == 3
    assert device.value(next(iter(touch.layout.named(2100, "ControlId")))) == "1100"
    # Clear all keeps the mounting; a project file sets its own.
    assert ref not in dict(device.touch().clear_all())
    assert ref in dict(device.touch().clear_all(keep_mounting=False))
