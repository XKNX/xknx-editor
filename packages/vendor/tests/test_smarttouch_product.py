"""SmartTouch edits on the real SmartTouch 7 application (an optional local product file),
applied the way the editor applies them."""

import importlib
import zipfile

import pytest

from packages.vendor.tests.smarttouch_fixtures import (
    APP,
    PRODUCT,
    Device,
    fixture_path,
    product,
)
from xknxeditor.prod import parse_application_xml
from xknxeditor.vendor.smarttouch import (
    ROOT,
    Control,
    SmartTouch,
    SmartTouchError,
    layout,
)

# Function table flags (memory offsets in the parameter segment) of the main homepage and of
# its first control slot.
PAGE_FLAG, SLOT_FLAG = 424338, 424344
SEGMENT = f"{APP}_RS-04-00000"


@pytest.fixture
def device() -> Device:
    return Device(product())


def _flags(device: Device) -> tuple[bytes, bytes]:
    image = device.ui.encode_to_memory()[SEGMENT]
    return image[PAGE_FLAG : PAGE_FLAG + 2], image[SLOT_FLAG : SLOT_FLAG + 2]


def test_layout_of_the_application(device: Device) -> None:
    found = layout(device.program)
    pages = [n for n in found.channels if n == ROOT or 10100 <= n <= 21100]
    assert len(pages) == 30
    assert all(len(found.channels[n].slots) == 16 for n in pages)
    counts = {n: len(found.channels[n].slots) for n in (3000, 10000, 5200, 5100, 5300)}
    assert counts == {3000: 10, 10000: 29, 5200: 80, 5100: 30, 5300: 10}
    for channel in found.channels.values():
        for slot in channel.slots:
            assert slot.chain[-1] == (slot.module_exists, "1")
    sizes = {
        fc: (c.min_columns, c.min_rows, c.color_scheme)
        for fc, c in found.controls.items()
    }
    assert sizes == {
        1: (1, 1, 1),
        2: (1, 1, 1),
        3: (1, 1, 1),
        4: (2, 1, 1),
        5: (1, 1, 1),
        6: (2, 1, 0),
        7: (1, 1, 2),
        8: (1, 1, 3),
        9: (1, 2, 4),
        10: (1, 1, 0),
        11: (1, 2, 3),
        12: (1, 1, 0),
        13: (1, 4, 0),
    }
    assert {fc for fc, c in found.controls.items() if c.row_setting} == {5, 10}


def test_defaults(device: Device) -> None:
    panel = device.touch().panel
    assert panel.homepages == panel.rooms == panel.floors == panel.orphans == ()
    assert not panel.alarms_enabled and panel.door_communication
    assert [g.number for g in panel.settings] == [4400, 4300, 4200, 5010, 5020]
    assert all(g.refs for g in panel.settings)
    assert _flags(device) == (b"\xff\xff", b"\xff\xff")


def test_every_control_type(device: Device) -> None:
    device.apply(device.touch().add_main_homepage())
    device.apply(device.touch().add_room())
    room = device.touch().panel.rooms[0]
    device.apply(device.touch().add_page(room.id))
    pages = [ROOT, *(p.id for p in device.touch().panel.rooms[0].pages)]
    # page index and position of each type
    places = {
        1: (0, 0),
        2: (0, 1),
        3: (0, 2),
        4: (0, 4),
        5: (1, 0),
        6: (1, 1),
        7: (1, 3),
    }
    places |= {8: (1, 4), 9: (2, 0), 10: (2, 1), 11: (2, 2), 12: (2, 5), 13: (2, 3)}
    for fc in range(1, 14):
        page, position = places[fc]
        device.apply(device.touch().add_control(pages[page], fc, position))
    expected = layout(device.program).controls
    st = device.touch()
    controls = sorted(
        (c for p in pages for c in st._page_of(p).controls),
        key=lambda c: c.function_code,
    )
    assert [c.function_code for c in controls] == list(range(1, 14))
    assert [(pages.index(c.page), c.position) for c in controls] == [
        places[fc] for fc in range(1, 14)
    ]
    for control in controls:
        kind = expected[control.function_code]
        assert (control.columns, control.rows) == (kind.min_columns, kind.min_rows)
        assert control.color_scheme == kind.color_scheme
        assert control.instance in device.instances()
        assert control.name
    for page in pages:
        st.check_grid(page)
    assert _flags(device) == (b"\xb0\x00", b"\xb0\x00")
    switch = controls[0]
    objects = device.ui.active_parameter_driven_com_object_ref_ids()
    assert any(o.startswith(f"{switch.instance}_O-") for o in objects)


def test_limits(device: Device) -> None:
    device.apply(device.touch().add_main_homepage())
    for _ in range(9):
        device.apply(device.touch().add_page())
    assert len(device.touch().panel.homepages) == 10
    with pytest.raises(ValueError, match="at most 10 homepages"):
        device.touch().add_page()
    device.apply(device.touch().add_floor())
    floor = device.touch().panel.floors[0]
    for _ in range(15):
        device.apply(device.touch().add_room(floor.id))
    rooms = device.touch().panel.floors[0].rooms
    assert [r.name for r in rooms] == [f"Room {n}" for n in range(1, 16)]
    assert [r.position for r in rooms] == list(range(15))
    with pytest.raises(ValueError, match="at most 15 rooms"):
        device.touch().add_room(floor.id)
    first = rooms[0]
    device.apply(device.touch().add_page(first.id))
    device.apply(device.touch().add_page(first.id))
    assert [p.name for p in device.touch().panel.floors[0].rooms[0].pages] == [
        "Page 1",
        "Page 2",
        "Page 3",
    ]
    with pytest.raises(ValueError, match="at most 3 pages"):
        device.touch().add_page(first.id)
    for _ in range(3):
        device.apply(device.touch().add_room())
    device.apply(device.touch().add_room())
    st = device.touch()
    assert st.panel.rooms[-1].pages == ()
    with pytest.raises(ValueError, match="All page channels are in use"):
        st.add_page(st.panel.rooms[-1].id)
    for position in range(16):
        device.apply(device.touch().add_control(ROOT, 1, position))
    with pytest.raises(ValueError, match="at most 16 controls"):
        device.touch().add_control(ROOT, 1, 0)


def test_delete_floor_restores_the_defaults(device: Device) -> None:
    device.apply(device.touch().add_main_homepage())
    defaults = dict.fromkeys(layout(device.program).order)
    defaults = {ref: device.value(ref) for ref in defaults}
    device.apply(device.touch().add_floor("Ground"))
    floor = device.touch().panel.floors[0]
    changed = set[str]()
    for name in ("Living", None):
        changed |= set(device.apply(device.touch().add_room(floor.id, name)))
    room = device.touch().panel.floors[0].rooms[0]
    page = room.pages[0]
    changed |= set(device.apply(device.touch().add_control(page.id, 4, 0, "Dim")))
    changed |= set(device.apply(device.touch().add_control(page.id, 9, 3)))
    instances = {i for i in device.instances() if "_MD-6_" in i or "_MD-5_" in i}
    assert len(instances) == 4
    device.delete(floor.id)
    st = device.touch()
    assert st.panel.floors == st.panel.rooms == ()
    assert not any(
        "_MD-4_" in i or "_MD-5_" in i or "_MD-6_" in i for i in device.instances()
    )
    for ref in changed:
        if ref in defaults:
            assert device.value(ref) == defaults[ref], ref


def test_rgbw_extra_row(device: Device) -> None:
    device.apply(device.touch().add_main_homepage())
    device.apply(device.touch().add_control(ROOT, 5, 0))
    device.apply(device.touch().add_control(ROOT, 1, 4))
    rgbw = device.touch().item(1011)
    assert isinstance(rgbw, Control) and rgbw.rows == 1
    # "Switching On/Off via" appears with the first option and adds the row.
    device.apply([(f"{rgbw.instance}_UP-235_R-279", "1")])
    device.apply([(f"{rgbw.instance}_UP-238_R-283", "1")])
    st = device.touch()
    rgbw = st.item(1011)
    assert isinstance(rgbw, Control) and rgbw.rows == 2
    with pytest.raises(ValueError, match="overlaps"):
        st.check_grid(ROOT)


def test_page_link_and_size_edits(device: Device) -> None:
    device.apply(device.touch().add_main_homepage())
    device.apply(device.touch().add_page())
    device.apply(device.touch().add_control(ROOT, 12, 0))
    st = device.touch()
    link = st.item(1011)
    assert isinstance(link, Control)
    target = f"{link.instance}_UP-655_R-828"
    assert device.active(target)
    assert st.page_link_targets() == [ROOT, 10100, 4400, 4300, 4200]
    st.check_edit(target, "10100")
    with pytest.raises(ValueError, match="No page 10200"):
        st.check_edit(target, "10200")
    device.apply(st.resize_control(link.id, 2))
    assert device.touch().item(1011) == Control(
        1011, ROOT, 1, 12, link.name, 0, 2, 1, 0, link.instance
    )


def test_functions(device: Device) -> None:
    device.apply([(layout(device.program).named(5200, "UseAlarmmessages")[0], "1")])
    for add in ("add_alarm", "add_logic_function", "add_scene_actuator"):
        device.apply(getattr(device.touch(), add)())
    st = device.touch()
    assert [(f.id, f.name) for f in st.panel.alarms] == [(5201, "Message 1")]
    assert [(f.id, f.name) for f in st.panel.logic_functions] == [(5100, "Channel 1")]
    assert [(f.id, f.name) for f in st.panel.scene_actuators] == [(5300, "Actuator 1")]
    device.apply(st.rename(5201, "Fire"))
    device.apply(device.touch().rename(5100, "Gate"))
    st = device.touch()
    assert (st.panel.alarms[0].name, st.panel.logic_functions[0].name) == (
        "Fire",
        "Gate",
    )
    for item in (5201, 5100, 5300):
        device.delete(item)
    st = device.touch()
    assert st.panel.alarms == st.panel.logic_functions == st.panel.scene_actuators == ()
    assert not any(f"_MD-{n}_" in i for n in (1, 2, 3) for i in device.instances())


def test_deleted_logic_function_comes_back_with_its_defaults(device: Device) -> None:
    device.apply(device.touch().add_logic_function())
    instance = device.touch().panel.logic_functions[0].instance
    fc, operation = f"{instance}_P-2_R-2", f"{instance}_UP-7_R-7"
    device.apply([(operation, "1")])  # OR
    device.apply([(fc, "2")])  # Multiplexer: the operation is hidden
    assert not device.active(operation)
    device.delete(5100)
    device.apply(device.touch().add_logic_function())
    assert device.touch().panel.logic_functions[0].instance == instance
    assert device.value(operation) == "0"  # AND


def test_value_slider_ranges(device: Device) -> None:
    device.apply(device.touch().add_main_homepage())
    device.apply(device.touch().add_control(ROOT, 6, 0))
    slot = layout(device.program).channels[ROOT].slots[0]
    shown_min, shown_max = (f"{slot.instance}_UP-{n}_R-{n + 62}" for n in (284, 285))
    device.apply([(shown_max, "10")])
    st = device.touch()
    with pytest.raises(SmartTouchError, match="Minimum displayed value"):
        st.check_edit(shown_min, "50")
    st.check_edit(f"{slot.instance}_UP-282_R-344", "50")


@pytest.mark.parametrize("languages", [("de-DE", "en-US"), ("en-US", "de-DE")])
def test_capabilities_and_texts_in_every_language(
    monkeypatch: pytest.MonkeyPatch, languages: tuple[str, str]
) -> None:
    product()
    layouts = importlib.import_module("xknxeditor.vendor.smarttouch.layout")
    monkeypatch.setattr(layouts, "_LAYOUTS", {})
    xml = zipfile.ZipFile(fixture_path(PRODUCT)).read(f"M-0007/{APP}.xml")
    texts: dict[str, tuple[str, str, str]] = {}
    for language in languages:
        (application,) = parse_application_xml(xml, "M-0007", language)
        st = SmartTouch(application.program, lambda _ref: None, lambda _ref: False)
        rows = {fc for fc, c in st.layout.controls.items() if c.row_setting}
        assert rows == {5, 10}
        texts[language] = (
            st.texts.controls[5],
            st.texts.controls[10],
            st.texts.channels[4400],
        )
    assert texts == {
        "en-US": ("RGBW Control", "Display", "System settings"),
        "de-DE": ("RGBW Bedienung", "anzeigen", "Systemeinstellungen"),
    }
