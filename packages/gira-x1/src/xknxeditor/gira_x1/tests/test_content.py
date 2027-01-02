"""What the editor reads of a Gira project beside its logic."""

import io
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import replace

import pytest

from xknxeditor.gira_x1 import content
from xknxeditor.gira_x1.content import Archive, NotFound, compare_names, read
from xknxeditor.gira_x1.edits import EditError, update_tile
from xknxeditor.gira_x1.gira_logic.project import Project
from xknxeditor.gira_x1.tests.gpa_support import (
    HALL_ADDRESS,
    HALL_BRIGHTNESS,
    HALL_LIGHT,
    HALL_ROOM,
    INTERNAL,
    KITCHEN_ROOM,
    LIGHT,
    LIGHT_ADDRESS,
    LIGHTS,
    LINK_LIGHT,
    PROJECT,
    SLOT_ON_OFF,
    SWITCH,
    SWITCH_ADDRESS,
    TILE,
    channel_link,
    gpa,
    internal_datapoint,
    switch_times,
)

ROOT = f"projects/${PROJECT}"
CHANNEL = (
    f"{ROOT}/projectparts/$11111111-0000-4000-8000-000000000002/devices/"
    "$11111111-0000-4000-8000-000000000003/subdevices/$11111111-0000-4000-8000-000000000004"
    "/channels/$11111111-0000-4000-8000-000000000005"
)


def _entry(name: str) -> bytes:
    with zipfile.ZipFile(io.BytesIO(gpa())) as archive:
        return archive.read(name)


def _changed(name: str, old: str, new: str) -> dict[str, bytes | None]:
    return {name: _entry(name).replace(old.encode(), new.encode())}


def test_data_points_and_their_addresses() -> None:
    found = read(gpa(), {}, None)
    assert found.project_name == "Home"
    hall = found.datapoints[HALL_BRIGHTNESS]
    assert (hall.name, hall.read, hall.write, hall.dpt, hall.device) == (
        "Hall Brightness",
        HALL_ADDRESS,
        0,
        "5.001",
        "X1",
    )
    assert found.datapoints[LIGHT].logical_name == "KitchenLight"
    assert [d.name for d in found.datapoints.values()] == [
        "Kitchen Switch",
        "Kitchen Light",
        "Hall Light",
        "Hall Brightness",
    ]


def test_tiles_with_their_rooms_trades_users_and_slots() -> None:
    found = read(gpa(), {}, None)
    tile = found.tiles[TILE]
    assert (tile.name, tile.type, tile.channel_type, tile.icon) == (
        "Kitchen Light",
        "Switch",
        "Switch",
        "light",
    )
    assert tile.locations == (KITCHEN_ROOM,)
    assert found.place_name(KITCHEN_ROOM) == "Ground floor / Kitchen"
    assert tile.trades == (LIGHTS,)
    assert tile.users == ("Owner",)
    assert [(s.name, s.datapoints) for s in tile.slots] == [
        ("OnOff", (LIGHT,)),
        ("Status", ()),
    ]
    assert {p.name: p.value for p in tile.parameters} == {
        "Description": "",
        "ShowStatus": "True",
    }


def test_the_system_user_and_passwords_are_left_out() -> None:
    found = read(gpa(), {}, None)
    assert found.users == ("Owner",)
    archive = Archive(gpa(), {})
    user = archive.record(f"{ROOT}/users/$11111111-0000-4000-8000-000000000070")
    assert user is not None
    shown = content.redacted(user)
    assert "not-to-be-read" not in shown
    assert "***" in shown


def test_places_devices_timers_and_the_change_log() -> None:
    found = read(gpa(), {}, None)
    assert found.places[HALL_ROOM].names == ("Ground floor", "Hall")
    assert found.places[LIGHTS].kind == "Trade"
    (device,) = found.devices
    assert (device.name, device.part, device.system) == ("X1", "Server", "X1")
    (timer,) = found.timers
    assert timer.name == "Morning"
    assert timer.datapoints == (SWITCH,)
    (schedule,) = timer.schedules
    assert (
        schedule.time,
        schedule.weekdays,
        schedule.recurrence,
        schedule.enabled,
    ) == (
        "08:00:00",
        "MTWTF--",
        "weekly",
        True,
    )
    assert [(c.author, c.key) for c in found.changes] == [
        ("Installer", "LogicPageChanged")
    ]


def test_references_of_tiles_timers_and_logic() -> None:
    data = gpa()
    found = read(data, {}, Project(data, "home.gpa"))
    light = found.references[LIGHT]
    assert [(u.tile, u.slot, u.rooms, u.users) for u in light.tiles] == [
        ("Kitchen Light", "OnOff", ("Ground floor / Kitchen",), ("Owner",))
    ]
    assert [(u.page, u.role) for u in light.logic] == [("Kitchen", "sends")]
    switch = found.references[SWITCH]
    assert switch.timers == ("Morning",)
    assert [(u.page, u.role) for u in switch.logic] == [("Kitchen", "triggered")]
    assert not found.references[HALL_LIGHT].used


def test_a_link_stored_only_under_the_data_point_counts() -> None:
    slot_side = f"{ROOT}/channelviews/${TILE}/datapointviews/${SLOT_ON_OFF}/knxdatapoints/${LINK_LIGHT}.assoc"
    found = read(gpa(), {slot_side: None}, None)
    assert found.tiles[TILE].slots[0].datapoints == (LIGHT,)


def test_project_check() -> None:
    check = read(gpa(), {}, None).check
    assert [(c.address, c.datapoints) for c in check.type_clashes] == [
        (HALL_ADDRESS, (HALL_LIGHT, HALL_BRIGHTNESS))
    ]
    assert check.unused == (HALL_LIGHT, HALL_BRIGHTNESS)
    assert check.empty_slots == ((TILE, "Status"),)
    assert check.shared_writes == ()
    assert check.without_address == ()


def test_a_dimmer_reading_its_brightness_is_no_clash() -> None:
    name = f"{CHANNEL}/knxdatapoints/${HALL_LIGHT}.xml"
    check = read(gpa(), _changed(name, "1.001", "3.007"), None).check
    assert check.type_clashes == ()


def test_two_data_points_sending_on_one_address() -> None:
    name = f"{CHANNEL}/knxdatapoints/${HALL_LIGHT}.xml"
    changes = _changed(name, f">{HALL_ADDRESS}<", f">{LIGHT_ADDRESS}<")
    check = read(gpa(), changes, None).check
    assert [(c.address, c.datapoints) for c in check.shared_writes] == [
        (LIGHT_ADDRESS, (LIGHT, HALL_LIGHT))
    ]


def test_names_beside_the_project() -> None:
    found = read(gpa(), {}, None)
    rows = compare_names(
        found,
        {
            SWITCH_ADDRESS: ["Kitchen Switch"],
            LIGHT_ADDRESS: ["Kitchen Switch"],
            HALL_ADDRESS: ["Hall", "Corridor"],
        },
    )
    assert [(r.name, r.status, r.new_name) for r in rows] == [
        ("Kitchen Switch", "same", ""),
        ("Kitchen Light", "different", "Kitchen Switch (2)"),
        ("Hall Light", "ambiguous", ""),
        ("Hall Brightness", "ambiguous", ""),
    ]


def test_names_that_differ_in_spaces_or_are_not_in_the_project() -> None:
    found = read(gpa(), {}, None)
    rows = {
        r.name: r for r in compare_names(found, {SWITCH_ADDRESS: ["Kitchen  Switch"]})
    }
    assert rows["Kitchen Switch"].status == "spacing"
    assert rows["Kitchen Switch"].via == "write"
    assert rows["Kitchen Light"].status == "not_in_project"


def test_a_read_address_gives_the_name_when_there_is_no_write_address() -> None:
    found = read(gpa(), {}, None)
    rows = {r.name: r for r in compare_names(found, {HALL_ADDRESS: ["Hall"]})}
    assert (rows["Hall Light"].via, rows["Hall Light"].new_name) == ("write", "Hall")
    brightness = rows["Hall Brightness"]
    assert (brightness.status, brightness.via, brightness.new_name) == (
        "different",
        "read",
        "Hall (2)",
    )


def test_sending_twice_on_one_project_address_is_shared() -> None:
    name = f"{CHANNEL}/knxdatapoints/${HALL_LIGHT}.xml"
    changes = _changed(name, f">{HALL_ADDRESS}<", f">{LIGHT_ADDRESS}<")
    found = read(gpa(), changes, None)
    rows = {r.name: r.status for r in compare_names(found, {LIGHT_ADDRESS: ["Light"]})}
    assert rows["Kitchen Light"] == rows["Hall Light"] == "shared"


def test_records_are_found_by_id_name_or_part_of_the_name() -> None:
    found = read(gpa(), {}, None)
    assert content.find_datapoint(found, LIGHT.upper()).name == "Kitchen Light"
    assert content.find_datapoint(found, "hall light").id == HALL_LIGHT
    assert content.find_tile(found, "kitchen").id == TILE
    assert content.find_place(found, "Hall", "Location").id == HALL_ROOM
    with pytest.raises(NotFound, match="2 KNX data points match 'kitchen'"):
        content.find_datapoint(found, "kitchen")
    with pytest.raises(NotFound, match="no tile matches 'garage'"):
        content.find_tile(found, "garage")


def test_an_exact_room_name_is_found_beside_a_longer_one() -> None:
    found = read(gpa(), {}, None)
    hall = found.places[HALL_ROOM]
    pantry = replace(
        hall, name="Kitchen Pantry", names=(hall.names[0], "Kitchen Pantry")
    )
    beside = replace(found, places={**found.places, HALL_ROOM: pantry})
    for ref in ("Kitchen", " kitchen ", "Ground floor / Kitchen", KITCHEN_ROOM):
        assert content.find_place(beside, ref, "Location").id == KITCHEN_ROOM
    assert content.find_place(beside, "pantry", "Location").id == HALL_ROOM
    with pytest.raises(NotFound, match="2 places match 'kitch'"):
        content.find_place(beside, "kitch", "Location")


def test_the_end_of_a_path_names_a_room() -> None:
    found = read(gpa(), {}, None)
    kitchen, hall = found.places[KITCHEN_ROOM], found.places[HALL_ROOM]
    places = {
        KITCHEN_ROOM: replace(kitchen, names=("House", "Ground floor", "Kitchen")),
        HALL_ROOM: replace(hall, names=("House", "Ground floor", "Kitchen Pantry")),
    }
    below = replace(found, places=places)
    assert content.find_place(below, "ground floor / kitchen").id == KITCHEN_ROOM


def test_two_rooms_of_one_name_are_refused_with_both_paths() -> None:
    found = read(gpa(), {}, None)
    upstairs = replace(
        found.places[HALL_ROOM], name="Kitchen", names=("First floor", "Kitchen")
    )
    twice = replace(found, places={**found.places, HALL_ROOM: upstairs})
    with pytest.raises(NotFound, match="2 places match 'Kitchen'") as refused:
        content.find_place(twice, "Kitchen", "Location")
    assert "First floor / Kitchen [" in str(refused.value)
    assert "Ground floor / Kitchen [" in str(refused.value)
    assert content.find_place(twice, "First floor / Kitchen").id == HALL_ROOM


def test_a_tab_or_line_break_in_a_project_name_is_one_space() -> None:
    found = read(gpa(), {}, None)
    rows = {
        r.name: r
        for r in compare_names(
            found,
            {
                SWITCH_ADDRESS: ["Kitchen\tSwitch\n"],
                LIGHT_ADDRESS: [
                    "Ceiling \r\n\t Lamp  \U0001f4a1",
                    "Ceiling Lamp  \U0001f4a1",
                ],
                HALL_ADDRESS: ["\t"],
            },
        )
    }
    assert rows["Kitchen Switch"].status == "same"
    light = rows["Kitchen Light"]
    # Two names that are one once shown, and other spaces stay as they are.
    assert light.status == "different"
    assert light.project_name == light.new_name == "Ceiling Lamp  \U0001f4a1"
    assert rows["Hall Light"].status == "not_in_project"


def test_an_archive_without_a_project_is_refused() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("other.xml", "<a/>")
    with pytest.raises(ValueError, match="not a Gira project"):
        Archive(buffer.getvalue(), {})


def test_a_name_that_stays_is_not_given_to_another() -> None:
    found = read(gpa(), {}, None)
    # Kitchen Switch wants the name Kitchen Light keeps.
    rows = {
        r.name: r
        for r in compare_names(
            found, {SWITCH_ADDRESS: ["Kitchen Light"], LIGHT_ADDRESS: ["Kitchen Light"]}
        )
    }
    assert rows["Kitchen Light"].status == "same"
    assert rows["Kitchen Switch"].new_name == "Kitchen Light (2)"


def test_addresses_with_one_name_and_addresses_without_one() -> None:
    found = read(gpa(), {}, None)
    brightness = found.datapoints[HALL_BRIGHTNESS]
    listening = replace(brightness, listeners=(SWITCH_ADDRESS,))
    changed = replace(
        found, datapoints={**found.datapoints, HALL_BRIGHTNESS: listening}
    )
    rows = {
        r.name: r
        for r in compare_names(
            changed, {HALL_ADDRESS: ["Hall"], SWITCH_ADDRESS: ["Hall"]}
        )
    }
    assert (rows["Hall Brightness"].status, rows["Hall Brightness"].via) == (
        "different",
        "read",
    )
    # A group address without a name gives none.
    unnamed = {r.name: r for r in compare_names(found, {LIGHT_ADDRESS: ["", " "]})}
    assert unnamed["Kitchen Light"].status == "not_in_project"


def test_secret_attributes_and_parameters_are_masked() -> None:
    element = ET.fromstring(
        '<a xmlns:c="x"><c:Url password="pw1">host</c:Url>'
        "<c:CameraPassword>pw2</c:CameraPassword></a>"
    )
    shown = content.redacted(element)
    assert "pw1" not in shown and "pw2" not in shown and "host" in shown
    tile = f"{ROOT}/channelviews/${TILE}.xml"
    secret = (
        '<CameraPassword type="password" defaultValue="d" xmlns="">pw3</CameraPassword>'
    )
    changes = _changed(
        tile, "</conf:FunctionParameters>", secret + "</conf:FunctionParameters>"
    )
    parameters = {p.name: p for p in read(gpa(), changes, None).tiles[TILE].parameters}
    assert (
        parameters["CameraPassword"].value,
        parameters["CameraPassword"].default,
    ) == (
        "***",
        "***",
    )
    parameter = ET.fromstring(
        '<p><CameraPassword defaultValue="sample1" /><Door type="password" '
        'defaultValue="sample2">sample3</Door></p>'
    )
    shown = content.redacted(parameter)
    assert not any(f"sample{i}" in shown for i in (1, 2, 3))


def test_a_login_inside_the_address_of_a_tile_is_masked() -> None:
    tile = f"{ROOT}/channelviews/${TILE}.xml"
    address = '<Camera defaultValue="http://a:pw1@cam" xmlns="">http://b:pw2@cam/live</Camera>'
    changes = _changed(
        tile, "</conf:FunctionParameters>", address + "</conf:FunctionParameters>"
    )
    found = read(gpa(), changes, None).tiles[TILE]
    camera = next(p for p in found.parameters if p.name == "Camera")
    assert camera.value == "http://***@cam/live"
    assert camera.default == "http://***@cam"
    archive = Archive(gpa(), changes)
    record = archive.record(found.path)
    assert record is not None
    shown = content.redacted(record)
    assert "pw1" not in shown and "pw2" not in shown and "@cam/live" in shown
    # What was shown never replaces the secret in the file.
    assert not update_tile(archive, found, parameters={"Camera": camera.value}).entries
    with pytest.raises(EditError, match="give the whole value"):
        update_tile(archive, found, parameters={"Camera": "http://***@cam/other"})
    edit = update_tile(archive, found, parameters={"Camera": "http://b:pw3@cam"})
    assert b"http://b:pw3@cam" in (edit.entries[f"{found.path}.xml"] or b"")


def test_names_with_spaces_around_them_and_names_that_differ_in_spaces() -> None:
    found = read(gpa(), {}, None)
    rows = {
        r.name: r for r in compare_names(found, {HALL_ADDRESS: [" Kitchen Light "]})
    }
    hall = rows["Hall Light"]
    assert (hall.project_name, hall.status, hall.new_name) == (
        "Kitchen Light",
        "different",
        "Kitchen Light (2)",
    )
    spaced = {
        HALL_LIGHT: replace(found.datapoints[HALL_LIGHT], name="Hall  Lamp"),
        HALL_BRIGHTNESS: replace(found.datapoints[HALL_BRIGHTNESS], name="Hall   Lamp"),
    }
    changed = replace(found, datapoints={**found.datapoints, **spaced})
    rows = {r.name: r for r in compare_names(changed, {HALL_ADDRESS: ["Hall Lamp"]})}
    # Both differ only in spaces, though only one can be named Hall Lamp.
    assert rows["Hall  Lamp"].status == rows["Hall   Lamp"].status == "spacing"
    assert rows["Hall   Lamp"].new_name == "Hall Lamp (2)"


def test_a_name_given_already_is_no_new_name() -> None:
    found = read(gpa(), {}, None)
    brightness = replace(found.datapoints[HALL_BRIGHTNESS], name="Hall (2)")
    changed = replace(
        found, datapoints={**found.datapoints, HALL_BRIGHTNESS: brightness}
    )
    rows = {r.name: r for r in compare_names(changed, {HALL_ADDRESS: ["Hall"]})}
    assert (rows["Hall (2)"].status, rows["Hall (2)"].new_name) == ("different", "")


def test_a_deleted_entry_cannot_be_read() -> None:
    name = f"{CHANNEL}/knxdatapoints/${HALL_LIGHT}.xml"
    archive = Archive(gpa(), {name: None})
    assert name not in archive.names
    with pytest.raises(KeyError):
        archive.read(name)


def test_the_switch_times_of_the_x1_are_timers() -> None:
    found = read(gpa(), {**internal_datapoint(), **switch_times()}, None)
    # The timer the X1 keeps ready without times or data points is none.
    assert [t.name for t in found.timers] == ["Morning", "Evening"]
    evening = found.timers[1]
    assert evening.datapoints == (LIGHT, INTERNAL)
    assert found.datapoint_name(INTERNAL) == "Door State"
    assert found.datapoint_name(LIGHT) == "Kitchen Light"
    (schedule,) = evening.schedules
    assert (schedule.time, schedule.kind, schedule.recurrence) == ("", "dusk", "daily")
    assert (schedule.offset, schedule.direction) == ("00:10:00", "after")
    assert schedule.earliest == "18:00:00"
    assert found.references[LIGHT].timers == ("Evening",)


def test_a_slot_linked_to_an_internal_data_point_is_not_empty() -> None:
    found = read(gpa(), internal_datapoint(), None)
    slot = found.tiles[TILE].slots[1]
    assert (slot.name, slot.datapoints, slot.others) == ("Status", (), (INTERNAL,))
    assert found.datapoint_name(INTERNAL) == "Door State"
    assert found.check.empty_slots == ()


def test_an_internal_link_stored_below_the_data_point_only_is_read() -> None:
    entries = internal_datapoint()
    entries.pop(
        next(n for n in entries if "/datapointviews/" in n and INTERNAL not in n)
    )
    assert read(gpa(), entries, None).tiles[TILE].slots[1].others == (INTERNAL,)


def test_a_tile_of_a_channel_needs_no_data_points() -> None:
    assert read(gpa(), {}, None).check.empty_slots == ((TILE, "Status"),)
    assert read(gpa(), channel_link(), None).check.empty_slots == ()
