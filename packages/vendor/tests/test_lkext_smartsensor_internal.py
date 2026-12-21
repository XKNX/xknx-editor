"""Internal group addresses and the Up/Down actions of the SmartSensor plug-in model.

The synthetic tests follow the plug-in's behaviour; the original data (a project with
SmartSensor devices) is optional local test data.
"""

import zipfile
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import pytest

from xknxeditor.vendor.lkext import (
    DBStream,
    LkExtError,
    Record,
    RecordType,
    read_blob,
    read_stream,
    write_blob,
    write_stream,
)
from xknxeditor.vendor.lkext.smartsensor.catalog import CLASSES, labels
from xknxeditor.vendor.lkext.smartsensor.model import (
    ConfirmationRequired,
    Device,
    InternalGroup,
    ModelError,
    new_device,
)

PROJECT = (
    Path(__file__).resolve().parents[3]
    / ".references"
    / "gira_smartsensor"
    / "smarsensor.knxproj"
)
SMARTSENSORS = (9, 10, 11, 12, 13)

SYSTEM = Record(1, "SmartSensor", RecordType.SYSTEM, 0, 1)
UNIT = Record(2, "Raumbediengerät", RecordType.ROOM_CONTROL_UNIT, 1, 1)
FOLDER = Record(5, "interne Gruppenadressen", RecordType.INTERNAL_ADDRESS_FOLDER, 0, 1)
GROUP = RecordType.INTERNAL_ADDRESS
GATE = RecordType.LOGIC_GATE
INPUT = RecordType.LOGIC_GATE_INPUT
DEFAULT_NAME = "Neue interne Gruppe"

# Without the classes of the system and the unit their records get no objects of their own.
_CLASSES = {
    record_type: cls
    for record_type, cls in CLASSES.items()
    if record_type not in {SYSTEM.record_type, UNIT.record_type}
}


def _params(**values: int) -> tuple[int, ...]:
    params = [0] * 19
    for key, value in values.items():
        params[int(key[1:]) - 1] = value
    return tuple(params)


def _object(
    handle: int, number: int, object_type: int, limit: int = -1, name: str = "Schalten"
) -> Record:
    return Record(
        handle,
        name,
        RecordType.COM_OBJECT,
        UNIT.handle,
        1,
        params=_params(p4=number, p8=object_type, p13=limit),
        strings=("", "Ein/Aus", "", "", ""),
    )


def _device(*records: Record) -> Device:
    return Device.read(
        DBStream(
            version=(("Application", "0x5012"),),
            header=None,
            records=(SYSTEM, UNIT, *records),
        ),
        _CLASSES,
    )


def _groups(device: Device) -> list[tuple[int, str, tuple[int, ...]]]:
    return [
        (group.number, group.name, group.objects) for group in device.internal_groups()
    ]


def _links(device: Device, number: int) -> tuple[tuple[int, ...], bool]:
    item = next(item for item in device.objects() if item.number == number)
    return item.internal_links, item.internal_first


def _reread(device: Device) -> Device:
    return Device.read(read_stream(write_stream(device.stream())), _CLASSES)


def test_internal_groups_of_a_new_device() -> None:
    device = new_device(0x60001, datetime(2026, 12, 20))
    assert _groups(device) == [
        (1, "Ist-Temperatur", (14, 20)),
        (2, "Statusmeldung allgemein", (5, 25)),
        (3, "Meldung Heizen", (3, 26)),
    ]
    assert device.next_internal_number() == 4


def test_create_internal_group() -> None:
    device = _device(FOLDER)
    assert device.internal_groups() == ()
    assert device.next_internal_number() == 1
    handle = device.create_internal_group()
    record = device.record(handle)
    assert (record.name, record.parent, record.system, record.next) == (
        DEFAULT_NAME,
        FOLDER.handle,
        1,
        0,
    )
    assert (record.params[0], record.params[9], record.params[10]) == (1, 0x8001, -1)
    assert device.internal_groups() == (InternalGroup(handle, 1, DEFAULT_NAME, ()),)
    device.create_internal_group("Küche", 10)
    device.create_internal_group(number=0)
    assert device.next_internal_number() == 11
    device.create_internal_group("Flur")
    assert _groups(device) == [
        (0, DEFAULT_NAME, ()),
        (1, DEFAULT_NAME, ()),
        (10, "Küche", ()),
        (11, "Flur", ()),
    ]
    with pytest.raises(ModelError) as error:
        device.create_internal_group(number=10)
    assert error.value.message() == "Internal group already exists."
    assert error.value.message(german=True) == "Die interne Gruppe ist schon vorhanden."
    for number in (-1, 0x8000):
        with pytest.raises(ModelError, match="Invalid input") as error:
            device.create_internal_group(number=number)
        assert error.value.message(german=True).startswith("Ungültige Eingabe.\n")
    with pytest.raises(ModelError, match="cannot be stored"):
        device.create_internal_group("a\nb")
    assert len(device.internal_groups()) == 4
    with pytest.raises(LkExtError, match="no folder"):
        _device().create_internal_group()


def test_internal_group_numbers_compare_in_12_bits() -> None:
    device = _device(FOLDER)
    device.create_internal_group(number=0x1001)
    assert device.next_internal_number() == 2
    with pytest.raises(ModelError, match="already exists"):
        device.create_internal_group(number=1)
    device.create_internal_group(number=0x2001)
    assert [group.number for group in device.internal_groups()] == [0x1001, 0x2001]


def test_rename_internal_group() -> None:
    device = _device(FOLDER)
    handle = device.create_internal_group()
    device.rename_internal_group(handle, "Ist-Temperatur Bad")
    assert device.record(handle).name == "Ist-Temperatur Bad"
    device.rename_internal_group(handle, "")
    assert device.internal_groups()[0].name == ""
    # The data stream writes an empty name as two quotes, and reads them back as such.
    assert _reread(device).record(handle).name == '""'
    with pytest.raises(ModelError, match="cannot be stored"):
        device.rename_internal_group(handle, "\u20ac\u2603")
    with pytest.raises(LkExtError, match="no internal group address"):
        device.rename_internal_group(FOLDER.handle, "x")


def test_link_internal_group_orders_the_links() -> None:
    device = _device(FOLDER, _object(10, 0, 1), _object(12, 1, 1))
    first, second, third = (device.create_internal_group() for _ in range(3))
    # An object with group addresses keeps sending on them.
    device.set_links(0, [0x0901])
    device.link_internal_group(0, third)
    device.link_internal_group(0, first)
    assert _links(device, 0) == ((first, third), False)
    assert device.objects()[0].links == ((0x0901, True),)
    # The first link of an object without links sends and stays first.
    device.link_internal_group(1, third)
    assert _links(device, 1) == ((third,), True)
    device.link_internal_group(1, first)
    device.link_internal_group(1, second)
    assert _links(device, 1) == ((third, first, second), True)
    assert [group.objects for group in device.internal_groups()] == [
        (0, 1),
        (1,),
        (0, 1),
    ]
    assert [device.record(handle).params[10] for handle in (first, second, third)] == [
        0,
        0,
        0,
    ]
    reread = _reread(device)
    assert reread.records() == device.records()
    assert _links(reread, 1) == ((third, first, second), True)


def test_link_internal_group_refusals() -> None:
    device = _device(
        FOLDER,
        _object(10, 0, 1),
        _object(12, 1, 9, name="Ist-Temperatur"),
        _object(14, 2, 1, limit=2),
    )
    group = device.create_internal_group("Licht")
    device.link_internal_group(0, group)
    with pytest.raises(ModelError) as error:
        device.link_internal_group(0, group)
    assert error.value.message() == "Object is already connected with group address."
    with pytest.raises(ModelError) as error:
        device.link_internal_group(1, group)
    assert error.value.message() == (
        "Connection not possible.\nObject has wrong type.\n\n"
        "Object: Ist-Temperatur [Ein/Aus]\nGroup addresses: [1] Licht"
    )
    assert error.value.message(german=True) == (
        "Herstellen der Verbindung nicht möglich.\n Objekt hat den falschen Typ.\n\n"
        "Objekt: Ist-Temperatur [Ein/Aus]\nGruppenadressen: [1] Licht"
    )
    assert _links(device, 1) == ((), False)
    # Param13 limits the group addresses and internal groups together.
    device.set_links(2, [0x0901])
    device.link_internal_group(2, group)
    other = device.create_internal_group()
    with pytest.raises(ModelError) as error:
        device.link_internal_group(2, other)
    assert error.value.message() == "The maximum number of associations is reached."
    assert error.value.message(german=True) == (
        "Die maximale Anzahl an zuweisbaren\nGruppenadressen ist erreicht!"
    )
    assert device.record(other).params[10] == -1
    with pytest.raises(LkExtError, match="no internal group address"):
        device.link_internal_group(0, FOLDER.handle)
    with pytest.raises(LkExtError, match="No object with number 7"):
        device.link_internal_group(7, group)


def test_unlink_internal_group() -> None:
    device = _device(FOLDER, _object(10, 0, 1), _object(12, 1, 1))
    first, second = device.create_internal_group(), device.create_internal_group()
    for number in (0, 1):
        device.link_internal_group(number, second)
    device.link_internal_group(0, first)
    assert _links(device, 0) == ((second, first), True)
    # The object keeps the sending order of its internal groups.
    device.unlink_internal_group(0, second)
    assert _links(device, 0) == ((first,), True)
    assert device.record(second).params[10] == 0
    device.unlink_internal_group(1, second)
    assert _links(device, 1) == ((), True)
    assert device.record(second).params[10] == -1
    device.unlink_internal_group(1, second)
    device.link_internal_group(1, second)
    assert _links(device, 1) == ((second,), True)


def test_delete_internal_group() -> None:
    device = _device(FOLDER, _object(10, 0, 1), _object(12, 1, 1))
    first, second = device.create_internal_group(), device.create_internal_group("Bad")
    device.link_internal_group(0, second)
    device.link_internal_group(0, first)
    device.link_internal_group(1, second)
    with pytest.raises(ConfirmationRequired) as question:
        device.delete_internal_group(first)
    assert question.value.message() == (
        "Really delete internal group?\n[1] Neue interne Gruppe\n"
        "This process will delete associations.\nContinue?"
    )
    with pytest.raises(ConfirmationRequired) as question:
        device.delete_internal_group(second)
    assert question.value.message(german=True).startswith(
        "Interne Gruppe wirklich löschen?\n[2] Bad\n"
    )
    assert first in device.records()
    device.delete_internal_group(second, confirm=True)
    assert second not in device.records()
    assert _links(device, 0) == ((first,), True)
    assert _links(device, 1) == ((), True)
    device.unlink_internal_group(0, first)
    with pytest.raises(ConfirmationRequired) as question:
        device.delete_internal_group(first)
    assert question.value.message() == (
        "Really delete internal group?\n[1] Neue interne Gruppe"
    )
    device.delete_internal_group(first, confirm=True)
    assert device.internal_groups() == ()
    assert _reread(device).records() == device.records()


def test_delete_internal_group_keeps_the_group_addresses() -> None:
    # An internal object whose sub-group id the device did not learn from its objects.
    internal_object = Record(
        10,
        "Sperren",
        RecordType.INTERNAL_OBJECT,
        UNIT.handle,
        1,
        11,
        _params(p4=1, p8=1, p14=42, p15=0x0901, p19=6),
    )
    group = Record(
        6, "Sperren", GROUP, FOLDER.handle, 1, params=_params(p1=1, p10=0x8001, p11=0)
    )
    device = _device(
        FOLDER,
        group,
        internal_object,
        Record(11, "Next from Sperren 10", RecordType.CONTINUATION, 10, 1),
    )
    device.delete_internal_group(6, confirm=True)
    record = device.record(10)
    assert (record.params[13], record.params[14], record.params[18]) == (42, 0x0901, 0)
    assert 6 not in device.records()


def test_logic_gates_move() -> None:
    device = _device(FOLDER)
    folder = device.create(UNIT.handle, RecordType.LOGIC_FOLDER)
    gates = [device.add(folder, GATE) for _ in range(3)]
    assert [device.record(gate).params[0] for gate in gates] == [1, 2, 3]
    assert [device.movable(gate) for gate in gates] == [
        (False, True),
        (True, True),
        (True, False),
    ]
    device.move(gates[1], up=True)
    assert [device.record(gate).params[0] for gate in gates] == [2, 1, 3]
    assert device.movable(gates[1]) == (False, True)
    device.move(gates[1], up=False)
    device.move(gates[1], up=False)
    assert [device.record(gate).params[0] for gate in gates] == [1, 3, 2]
    with pytest.raises(LkExtError, match="cannot move down"):
        device.move(gates[1], up=False)
    with pytest.raises(LkExtError, match="cannot move up"):
        device.move(gates[0], up=True)
    # Inputs move among the inputs of their gate only.
    inputs = [
        handle
        for handle in device.records()
        if device.record(handle).record_type == INPUT
        and device.record(handle).parent == gates[0]
    ]
    assert [device.movable(handle) for handle in inputs] == [
        (False, True),
        (True, False),
    ]
    device.move(inputs[0], up=False)
    assert [device.record(handle).params[0] for handle in inputs] == [2, 1]
    assert device.movable(folder) == (False, False)
    assert device.movable(device.create_internal_group()) == (False, False)


def test_move_with_equal_positions() -> None:
    gates = [
        Record(handle, "Gatter", GATE, 3, 1, params=_params(p1=position))
        for handle, position in ((20, 1), (21, 1), (22, 2))
    ]
    device = _device(
        Record(3, "Verknüpfungs-Kontroller", RecordType.LOGIC_FOLDER, 2, 1), *gates
    )
    # Of siblings with the same position only the first counts.
    assert [device.movable(gate.handle) for gate in gates] == [
        (False, True),
        (False, True),
        (True, False),
    ]
    device.move(21, up=False)
    assert [device.record(gate.handle).params[0] for gate in gates] == [1, 2, 1]


def test_modules_move_with_their_registers() -> None:
    def module(handle: int, position: int) -> Record:
        return Record(
            handle,
            "Modul Bedienwippen",
            RecordType.MODULE_ROCKERS,
            UNIT.handle,
            1,
            params=_params(p1=position),
        )

    def register(handle: int, parent: int, kind: int, position: int) -> Record:
        return Record(
            handle,
            "Register",
            RecordType.REGISTER,
            parent,
            1,
            params=_params(p4=kind, p8=1, p11=position, p12=position % 8),
        )

    device = _device(
        module(30, 1),
        register(31, 30, 1, 40),
        register(32, 30, 0, 41),
        module(33, 2),
        register(34, 33, 0, 53),
    )
    assert device.movable(30) == (False, True)
    device.move(30, up=False)
    params = {handle: device.record(handle).params for handle in (30, 31, 32, 33, 34)}
    assert (params[30][0], params[33][0]) == (2, 1)
    assert (params[32][10], params[32][11], params[34][10], params[34][11]) == (
        53,
        5,
        41,
        1,
    )
    assert params[31][10] == 40
    # Without a register only the positions change.
    device = _device(module(30, 1), register(32, 30, 0, 41), module(33, 2))
    device.move(33, up=True)
    assert (device.record(30).params[0], device.record(33).params[0]) == (2, 1)
    assert device.record(32).params[10] == 41
    # New modules all take position 2, so they cannot move.
    device = _device(module(30, 2), module(33, 2))
    assert [device.movable(handle) for handle in (30, 33)] == [(False, False)] * 2


def test_messages_are_labels() -> None:
    texts = labels()
    assert texts["Really delete internal group?"] == "Interne Gruppe wirklich löschen?"
    assert texts["Object: {name}"] == "Objekt: {name}"
    assert texts["Group addresses: {name}"] == "Gruppenadressen: {name}"
    assert texts["Internal group already exists."] == (
        "Die interne Gruppe ist schon vorhanden."
    )


def _original_project() -> zipfile.ZipFile:
    if not PROJECT.is_file():
        pytest.skip("Optional original LkExt project is not installed")
    return zipfile.ZipFile(PROJECT)


def _blob_name(device: int) -> str:
    return f"P-044D/BinaryData/P-044D-0_DI-{device}_244.5FInfo.dat"


def test_original_internal_groups() -> None:
    with _original_project() as project:
        for number in SMARTSENSORS:
            blob = read_blob(project.read(_blob_name(number)))
            assert blob.stream is not None
            device = Device.read(blob.stream)
            expected = [
                (1, "Ist-Temperatur", (14, 20)),
                (2, "Statusmeldung allgemein", (5, 15, 25) if number == 9 else (5, 25)),
                (3, "Meldung Heizen", (3, 26)),
            ]
            assert _groups(device) == expected
            assert device.next_internal_number() == 4
            handle = device.create_internal_group("Licht")
            device.link_internal_group(14, handle)
            assert _links(device, 14) == ((316, handle), True)
            data = write_blob(replace(blob, stream=device.stream()))
            stream = read_blob(data).stream
            assert stream is not None
            reread = Device.read(stream)
            assert _groups(reread)[-1] == (4, "Licht", (14,))
            assert reread.records() == device.records()
