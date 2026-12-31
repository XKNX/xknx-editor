"""Reading and writing the configuration blob and the ``.dali`` device files."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from packages.dali.tests.beg_support import (
    BLOBS,
    DEVICE_FILE,
    empty_project,
    fixture,
    real_devices,
)
from xknxeditor.dali.beg.blob import (
    BOM,
    DEFAULT_SCENE_NAMES,
    DEVICE_KEYS,
    BegBlobError,
    ParameterRow,
    parse_blob,
    parse_device_file,
    parse_rows,
    serialize_blob,
    serialize_device_file,
    serialize_rows,
    table_has_extras,
)
from xknxeditor.dali.beg.editing import add_virtual_devices, set_location
from xknxeditor.dali.beg.parameters import loaded_rows, table_rows

_HAND_BUILT = (
    '{"Project":[{"Id":"0","Name":"Hall "A" C:\\q","Date":"30.12.2026 20:15:00",'
    '"Customer":"","IntegratorCompany":"","IntegratorPerson":"",'
    '"ProgrammingVersion":"","Description":"","Devices":[{"name":"DA64",'
    '"MainEquipType":"2","sub_name":"","IsOnline":"True","IsVirtual":"False",'
    '"version":"","hwVersion":"1.2","Ip":"1.1.1","id":"","isFromBle":"f",'
    '"SavedSceneName":"Scene 0,Scene 1","uuid":"","devices":[]}]}]}'
)


@pytest.mark.parametrize("name", BLOBS)
def test_real_blob_round_trips_byte_for_byte(name: str) -> None:
    data = fixture(name)
    assert serialize_blob(parse_blob(data)) == data


def test_real_device_file_round_trips_byte_for_byte() -> None:
    data = fixture(DEVICE_FILE)
    assert data.startswith(BOM.encode())
    assert serialize_device_file(parse_device_file(data)) == data


def test_real_tables_are_rewritten_as_stored() -> None:
    for name, device in real_devices():
        raw = device.fields.get("parameters")
        if not isinstance(raw, str):
            continue
        rewritten = serialize_rows(table_rows(device, loaded_rows(device)))
        assert rewritten == raw, (name, device.id)


def test_real_devices_keep_the_key_order() -> None:
    for name, device in real_devices():
        assert tuple(device.fields) == DEVICE_KEYS, (name, device.id)


def test_hand_built_blob_with_quotes_and_backslash_is_read() -> None:
    project = parse_blob(BOM + _HAND_BUILT)
    assert project.name == 'Hall "A" C:\\q'
    assert project.date == "30.12.2026 20:15:00"
    gateway = project.gateways[0]
    assert (gateway.name, gateway.hw_version, gateway.address) == (
        "DA64",
        "1.2",
        "1.1.1",
    )
    assert gateway.online and not gateway.virtual and not gateway.from_ble
    assert gateway.scene_names == ("Scene 0", "Scene 1")


def test_written_blob_is_valid_json_in_key_order() -> None:
    project = add_virtual_devices(parse_blob(_HAND_BUILT), 102)
    project = add_virtual_devices(project, 0)
    data = serialize_blob(project)
    assert not data.startswith(BOM.encode())
    root = json.loads(data)
    entry = root["Project"][0]
    assert entry["Name"] == 'Hall "A" C:\\q'
    assert list(entry) == [
        "Id", "Name", "Date", "Customer", "IntegratorCompany", "IntegratorPerson",
        "ProgrammingVersion", "Description", "Devices",
    ]  # fmt: skip
    gateway = entry["Devices"][0]
    assert list(gateway) == [
        "name", "MainEquipType", "sub_name", "IsOnline", "IsVirtual", "version",
        "hwVersion", "Ip", "id", "isFromBle", "SavedSceneName", "uuid", "devices",
    ]  # fmt: skip
    # Control gear is written before control devices.
    assert [device["device_type"] for device in gateway["devices"]] == [0, 102]
    assert parse_blob(data) == parse_blob(serialize_blob(parse_blob(data)))


def test_unknown_device_keys_survive_a_round_trip() -> None:
    project = add_virtual_devices(empty_project(), 0)
    device = project.gateways[0].devices[0]
    fields = {**device.fields, "FutureField": [1, "x"]}
    gateway = replace(project.gateways[0], devices=(replace(device, fields=fields),))
    data = serialize_blob(replace(project, gateways=(gateway,)))
    again = parse_blob(data).gateways[0].devices[0]
    assert again.fields["FutureField"] == [1, "x"]
    assert serialize_blob(parse_blob(data)) == data


def test_typed_attributes_override_the_stored_keys() -> None:
    project = add_virtual_devices(empty_project(), 7)
    device = replace(project.gateways[0].devices[0], location="Hall", short_address=3)
    data = serialize_device_file(device)
    stored = json.loads(data.decode().removeprefix(BOM))
    assert (stored["location"], stored["short_address"]) == ("Hall", 3)


def test_scene_names_default_when_missing() -> None:
    text = _HAND_BUILT.replace('"SavedSceneName":"Scene 0,Scene 1",', "")
    root = json.loads(text.replace('"Hall "A" C:\\q"', '"Hall"'))
    assert parse_blob(json.dumps(root)).gateways[0].scene_names == DEFAULT_SCENE_NAMES


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ('{"DaliInfo":[]}', "older blob"),
        (
            '{"Project":[{"Devices":[{"MainEquipType":"1","devices":[]}]}]}',
            "time switch",
        ),
        ("[1, 2]", "not a JSON object"),
        # An entry that is no object would be lost at the next save.
        ('{"Project":[{"Devices":["gateway"]}]}', "gateway 0 is not an object"),
        (
            '{"Project":[{"Devices":[{"devices":[{"device_type":0},"lamp"]}]}]}',
            "device 1 is not an object",
        ),
    ],
)
def test_unsupported_blobs_are_refused(text: str, message: str) -> None:
    with pytest.raises(BegBlobError, match=message):
        parse_blob(text)


def test_blob_that_is_not_utf8_is_refused() -> None:
    with pytest.raises(BegBlobError, match="UTF-8"):
        parse_blob(b"\xff\xfe{")


def test_device_file_needs_a_device_type() -> None:
    with pytest.raises(BegBlobError, match="not a device file"):
        parse_device_file(BOM + '{"Name":"x"}')
    with pytest.raises(BegBlobError, match="not JSON"):
        parse_device_file("{")


def test_rows_parse_and_serialize() -> None:
    table = (
        '[{"section":"S","name":"N1","value":"5","tcValue":null,"rgbValue":"1",'
        '"wValue":"2","sceneActive":"1","blindValue":"3","slatValue":"4",'
        '"valueStr":"5%"},{"section":"S","name":"N2","value":"x"}]'
    )
    rows = parse_rows(table)
    assert rows == (ParameterRow("S", "N1", 5, None, 1, 2, 1, 3, 4, "5%"),)
    assert serialize_rows(rows) == table.split(',{"section":"S","name":"N2"')[0] + "]"
    assert table_has_extras(table)
    assert not table_has_extras('[{"section":"S","name":"N","value":"1"}]')
    assert parse_rows("[]") is None
    assert parse_rows(None) is None


def test_rows_without_extras_use_the_defaults() -> None:
    rows = parse_rows('[{"section":"S","name":"N","value":"7","valueStr":"7"}]')
    assert rows == (ParameterRow("S", "N", 7, value_text="7", w_value=0),)


def test_broken_tables_are_refused() -> None:
    with pytest.raises(BegBlobError, match="not JSON"):
        parse_rows("[{not json at all")
    with pytest.raises(BegBlobError, match="not a list"):
        parse_rows('{"a": "bcdefghij"}')


@pytest.mark.parametrize("cut", ['"Devices":[', '"devices":[]}', '"devices":[]}]}]'])
def test_truncated_hand_built_blob_is_refused(cut: str) -> None:
    truncated = _HAND_BUILT[: _HAND_BUILT.index(cut) + len(cut)]
    with pytest.raises(BegBlobError):
        parse_blob(truncated)


def test_unknown_keys_are_kept() -> None:
    """What another version of the app stores beside the known keys."""
    stored = json.loads(serialize_blob(add_virtual_devices(empty_project(), 0)))
    first = stored["Project"][0]
    first["Culture"] = {"name": "de"}
    first["Devices"][0] |= {"id": "MAC", "uuid": "UUID", "Firmware": [1, 2]}
    stored["Project"].append({"Name": "Second", "Devices": []})
    stored["Rooms"] = ["Hall"]
    project = parse_blob(json.dumps(stored))
    assert json.loads(serialize_blob(project)) == stored
    changed = json.loads(serialize_blob(set_location(project, 1, "Hall")))
    assert changed["Project"][0]["Devices"][0]["devices"][0]["location"] == "Hall"
    for key in ("Culture", "Name"):
        assert changed["Project"][0][key] == first[key]
    assert changed["Project"][0]["Devices"][0]["Firmware"] == [1, 2]
    assert changed["Project"][0]["Devices"][0]["uuid"] == "UUID"
    assert changed["Project"][1:] == stored["Project"][1:]
    assert changed["Rooms"] == ["Hall"]


def test_the_uuid_follows_the_id_when_they_are_the_same() -> None:
    project = parse_blob(serialize_blob(empty_project()))
    gateway = replace(project.gateways[0], mac="MAC")
    written = json.loads(serialize_blob(replace(project, gateways=(gateway,))))
    assert written["Project"][0]["Devices"][0]["uuid"] == "MAC"


def test_an_unknown_key_among_unescaped_values_is_refused() -> None:
    """It would become part of the address, and be lost when that changes."""
    data = _HAND_BUILT.replace('"id":""', '"Firmware":"3.1","id":""')
    with pytest.raises(BegBlobError, match="unknown key after 'Ip'"):
        parse_blob(data)
