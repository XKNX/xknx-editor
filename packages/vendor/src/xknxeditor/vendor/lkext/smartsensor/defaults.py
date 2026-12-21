"""The data of a new SmartSensor device as the plug-in creates it.

``new_stream`` gives the data stream without records: the ``Version`` and ``Header`` lines and
the ``Image``, ``CompData`` and ``CharSet`` sections. ``build_tree`` adds the element tree to an
empty device in the plug-in's order: the system, the room control unit with its memory records
and areas (display, built-in rockers, room temperature measurement, light scenes, call system),
the folder 'Software-Module' with the controller (its memory records come before its
setpoints, functionality and output elements) and the logic gates, and the internal group
addresses that link the room temperature, the controller and the display. The elements of
other modules are created through their classes in the device's registry.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime

from xknxeditor.vendor.lkext import (
    BOOL_COUNT,
    PARAM_COUNT,
    DBStream,
    RecordType,
    Section,
)
from xknxeditor.vendor.lkext.smartsensor.model import NAME, Device, Element, param

__all__ = ["SYSTEM_NAME", "build_tree", "new_stream", "with_device_id"]

SYSTEM_NAME = "SmartSensor 501201"
_SOFTWARE_VERSION = "3.0.1.1"
_SOFTWARE_NAME = r"C:\Program Files (x86)\Ets3PlugIn\Ets3LkExt\8\LkExt\x008_rbg.exe"
_DATE_FORMAT = "%d/%m/%Y %H:%M:%S"

# Memory records: Param4 the number, Param8 the size in bytes, Param10 the memory area,
# Param11 the position in it, Param14 always 3, Param15 the time base, Param16 the target
# system; a register has Bool4 set.
_RAM = 0
_DEFAULT_TIME_BASE = 4
_TIMER_SIZE = 2
_NO_BOOLS: tuple[bool, ...] = (False,) * BOOL_COUNT
# Number, name and the idents of the two objects an internal group address links.
_INTERNAL_ADDRESSES = (
    (1, "Ist-Temperatur", 0x48, 0x8F),
    (2, "Statusmeldung allgemein", 0x58, 0x3D),
    (3, "Meldung Heizen", 0x5A, 0x37),
)
_INTERNAL_ADDRESS_BASE = 0x8000


def new_stream(device_id: int, created: datetime, charset: bytes = b"") -> DBStream:
    """The data stream of a new device without records. ``charset`` is the content of the
    plug-in's character set file (``CharsetSmartSensor.ezs``), which the plug-in copies into
    every device."""
    return DBStream(
        version=(
            ("Application", "0x5012"),
            ("Version", "SX Version: 1. 6 Typ:ECON/Smartsensor"),
            ("SW-Created-Version", _SOFTWARE_VERSION),
            ("SW-Created-Date", created.strftime(_DATE_FORMAT)),
            ("SW-Name", _SOFTWARE_NAME),
            ("SW-Version", _SOFTWARE_VERSION),
        ),
        header=(
            ("fCompilerDataExtern", "0"),
            ("CompilerFile", _compiler_file(device_id)),
        ),
        records=(),
        sections=(
            Section.raw("Image", b""),
            Section.raw("CompData", b""),
            Section.raw("CharSet", charset),
        ),
    )


def with_device_id(stream: DBStream, device_id: int) -> DBStream:
    """``stream`` with ``device_id`` in its system record and its compiler file, as a new
    configuration of that device has them."""
    return replace(
        stream,
        header=None
        if stream.header is None
        else tuple(
            (key, _compiler_file(device_id) if key == "CompilerFile" else value)
            for key, value in stream.header
        ),
        records=tuple(
            replace(r, params=(*r.params[:3], device_id, *r.params[4:]))
            if r.record_type == RecordType.SYSTEM
            else r
            for r in stream.records
        ),
    )


def _compiler_file(device_id: int) -> str:
    return f"SmartSensor{device_id}.cmp"


def build_tree(device: Device, device_id: int) -> None:
    """Creates the element tree of a new device in an empty device. The objects get the ids of
    the product data from the device's ``object_refs`` and ``object_parameter_ids``."""
    system = device.element(device.create(0, RecordType.SYSTEM))
    system.put(NAME, SYSTEM_NAME)
    system.put(param(4), device_id)
    unit = system.create(RecordType.ROOM_CONTROL_UNIT)
    _variables(unit, _UNIT_VARIABLES)
    _registers(unit, _UNIT_REGISTERS)
    _timers(unit, _UNIT_TIMERS)
    for record_type in (
        RecordType.DISPLAY,
        RecordType.DEVICE_ROCKERS,
        RecordType.ROOM_TEMPERATURE,
        RecordType.SCENE_FUNCTION,
        RecordType.CALL_SYSTEM,
    ):
        unit.create(record_type)
    software = system.create(RecordType.SOFTWARE_MODULE_FOLDER)
    controller = software.create(RecordType.CONTROLLER_FUNCTION)
    _variables(controller, _CONTROLLER_VARIABLES)
    _timers(controller, _CONTROLLER_TIMERS)
    for record_type in (
        RecordType.CONTROLLER_SETPOINTS,
        RecordType.CONTROLLER_FUNCTIONALITY,
        RecordType.CONTROLLER_OUTPUT_STATUS,
    ):
        controller.create(record_type)
    logic = software.create(RecordType.LOGIC_FOLDER)
    _variables(logic, _LOGIC_VARIABLES)
    folder = device.element(device.create(0, RecordType.INTERNAL_ADDRESS_FOLDER))
    _link_internal_addresses(folder)


def _variables(owner: Element, entries: tuple[tuple[str, int, int, int], ...]) -> None:
    for name, number, size, area in entries:
        _memory(owner, RecordType.VARIABLE, name, number, size, area, target=1)


def _registers(
    owner: Element, entries: tuple[tuple[str, int, int, int, int, int], ...]
) -> None:
    for name, number, size, area, bool6, bool7 in entries:
        bools: list[bool] = list(_NO_BOOLS)
        bools[3], bools[5], bools[6] = True, bool(bool6), bool(bool7)
        _memory(
            owner,
            RecordType.REGISTER,
            name,
            number,
            size,
            area,
            target=3,
            bools=tuple(bools),
        )


def _timers(owner: Element, entries: tuple[tuple[str, int, int], ...]) -> None:
    for name, number, time_base in entries:
        _memory(
            owner,
            RecordType.MEMORY_TIMER,
            name,
            number,
            _TIMER_SIZE,
            _RAM,
            target=1,
            time_base=time_base,
        )


def _memory(
    owner: Element,
    record_type: int,
    name: str,
    number: int,
    size: int,
    area: int,
    *,
    target: int,
    time_base: int = _DEFAULT_TIME_BASE,
    bools: tuple[bool, ...] = _NO_BOOLS,
) -> None:
    """A memory record at the first free position of its area."""
    device = owner.device
    record = owner.create(record_type).record
    params = [0] * PARAM_COUNT
    params[3], params[7], params[9] = number, size, area
    params[10] = device.allocate_memory(area, size)
    params[13], params[14], params[15] = 3, time_base, target
    device.put(replace(record, name=name, params=tuple(params), bools=bools))


def _link_internal_addresses(folder: Element) -> None:
    """Creates each internal group address whose two objects exist and links them to it."""
    device = folder.device
    objects: dict[int, int] = {}
    for record in device.records().values():
        if record.record_type == RecordType.COM_OBJECT:
            objects.setdefault(record.params[8], record.handle)
    for number, name, *idents in _INTERNAL_ADDRESSES:
        if not all(ident in objects for ident in idents):
            continue
        linked = [device.record(objects[ident]) for ident in idents]
        address = folder.create(RecordType.INTERNAL_ADDRESS)
        params = [0] * PARAM_COUNT
        params[0] = number
        params[9] = _INTERNAL_ADDRESS_BASE + number
        params[10] = linked[0].params[7] - 1
        device.put(replace(address.record, name=name, params=tuple(params)))
        for record in linked:
            device.set_internal_links(record.params[3], [address.handle])


# The memory records of the room control unit, the controller and the logic gates.
# Variables: name, number, size, area. Registers: name, number, size, area, Bool6, Bool7.
# Timers: name, number, time base.

_UNIT_VARIABLES = (
    ("externe Temperatur", 0, 2, 0),
    ("interne Temperatur", 1, 2, 0),
    ("Temperaturmittelwert", 2, 2, 0),
    ("Abweichung bis zum Senden", 3, 2, 0),
    ("Zähler für Mittelwertbildung", 4, 1, 0),
    ("Zwischenspeicher freier Ruftext Zeile 1", 5, 22, 0),
    ("Zwischenspeicher freier Ruftext Zeile 2", 6, 22, 0),
    ("Zwischenspeicher freier Ruftext Zeile 3", 7, 22, 0),
    ("Zwischenspeicher freier Ruftext Zeile 4", 8, 22, 0),
    ("Lichtszenenstatus", 9, 2, 0),
    ("Schreibposition freier Text", 10, 2, 0),
    ("Merker RTR-Status", 11, 2, 0),
    ("Variable Taste 1", 256, 2, 0),
    ("Variable Taste 2", 257, 2, 0),
    ("Variable Taste 3", 258, 2, 0),
    ("Variable Taste 4", 259, 2, 0),
    ("Variable Taste 5", 260, 2, 0),
    ("Variable Taste 6", 261, 2, 0),
    ("Variable Taste 7", 262, 2, 0),
    ("Variable Taste 8", 263, 2, 0),
    ("Variable alter Tastenzustand", 264, 6, 0),
)

_UNIT_REGISTERS = (
    ("Modultypregister RBG", 0, 8, 4, 0, 1),
    ("Slave-Adresse", 1, 1, 0, 1, 1),
    ("Statusregister", 2, 2, 0, 1, 1),
    ("Errorflagregister", 3, 1, 0, 0, 1),
    ("Projektnummernregister", 4, 4, 0, 1, 1),
    ("Tastsensor Tasten-Ereignis", 5, 4, 0, 0, 1),
    ("Tastsensor LEDs", 6, 2, 0, 1, 0),
    ("Tastsensor AM Zustand", 7, 2, 0, 0, 1),
    ("Tastsensor Kennung", 8, 1, 0, 0, 1),
    ("Tastsensor AM-Kennung", 9, 1, 0, 1, 0),
    ("Tastsensor Parameter Timer 1 Faktor", 10, 8, 3, 1, 0),
    ("Tastsensor Parameter Timer 2 Faktor", 11, 8, 3, 1, 0),
    ("Tastsensor Timer 1 Basis (0xC)", 12, 2, 3, 1, 0),
    ("Tastsensor Timer 1 Basis (0xD)", 13, 2, 3, 1, 0),
    ("Tastsensor Parameter Ereignis Wert (0xE)", 14, 8, 3, 1, 0),
    ("Tastsensor Parameter Ereignis Wert (0xF)", 15, 8, 3, 1, 0),
    ("Tastsensor Parameter Ereignis Wert (0x10)", 16, 8, 3, 1, 0),
    ("Tastsensor Parameter Einschalttimer Faktor", 17, 8, 3, 1, 0),
    ("Tastsensor Parameter Ausschalttimer Faktor", 18, 8, 3, 1, 0),
    ("Tastsensor Parameter Ausschalttimer Basis", 19, 1, 3, 1, 1),
    ("Raumtemperatur", 20, 2, 0, 0, 1),
    ("Status Display", 21, 2, 0, 1, 0),
    ("Kontraststufe Display", 22, 1, 0, 1, 0),
    ("Helligkeitsstufe Hgr.-Beleuchtung", 23, 1, 0, 1, 0),
    ("Symbole Oben 1", 24, 2, 0, 1, 0),
    ("Symbole Oben 2", 25, 2, 0, 1, 0),
    ("Symbole Oben 3", 26, 2, 0, 1, 0),
    ("Symbole Oben 4", 27, 2, 0, 1, 0),
    ("Symbole Unten 1", 28, 2, 0, 1, 0),
    ("Symbole Unten 2", 29, 2, 0, 1, 0),
    ("7-Segment Anzeige", 30, 1, 0, 1, 0),
    ("Bargraph Wert", 31, 1, 0, 1, 0),
    ("Bargraph Funktion", 32, 1, 0, 1, 0),
    ("Uhrzeit", 33, 3, 0, 1, 0),
    ("Datum", 34, 3, 0, 1, 0),
    ("Wochentagausgabe", 35, 1, 0, 1, 0),
    ("Rufsystem Abruf", 36, 1, 0, 1, 0),
    ("Freigabe Heizungsuhr", 37, 1, 0, 1, 0),
    ("Schaltkanal Heizungsuhr", 38, 1, 0, 1, 0),
    ("Revisionsstand UPC", 39, 4, 0, 1, 0),
    ("Revisionsstand RBG", 40, 4, 0, 0, 1),
    ("Navigationsregister", 41, 3, 0, 0, 1),
    ("Passwortregister", 42, 2, 0, 1, 0),
    ("Passwort-Statusregister", 43, 2, 0, 1, 0),
    ("Datenpunkt-Reset Register", 44, 1, 0, 1, 0),
    ("Funktion | Szenennummer", 45, 1, 0, 1, 1),
    ("Wert Kanal 1", 46, 1, 0, 1, 1),
    ("Wert Kanal 2", 47, 1, 0, 1, 1),
    ("Wert Kanal 3", 48, 1, 0, 1, 1),
    ("Wert Kanal 4", 49, 1, 0, 1, 1),
    ("Wert Kanal 5", 50, 1, 0, 1, 1),
    ("Wert Kanal 6", 51, 1, 0, 1, 1),
    ("Wert Kanal 7", 52, 1, 0, 1, 1),
    ("Wert Kanal 8", 53, 1, 0, 1, 1),
    ("Wert Kanal 9", 54, 1, 0, 1, 1),
    ("Wert Kanal 10", 55, 1, 0, 1, 1),
    ("Wert Kanal 11", 56, 1, 0, 1, 1),
    ("Wert Kanal 12", 57, 1, 0, 1, 1),
    ("Applikationsregister Download", 254, 24, 0, 1, 1),
    ("Register Freier Ruftext A", -3, 23, 0, 1, 1),
    ("Register Freier Ruftext B", -3, 23, 0, 1, 1),
    ("Register Freier Ruftext C", -3, 23, 0, 1, 1),
    ("Register Freier Ruftext D", -3, 23, 0, 1, 1),
)

_UNIT_TIMERS = (
    ("Timer Taste 1", 0, 4),
    ("Timer Taste 2", 1, 4),
    ("Timer Taste 3", 2, 4),
    ("Timer Taste 4", 3, 4),
    ("Timer Taste 5", 4, 4),
    ("Timer Taste 6", 5, 4),
    ("Timer Taste 7", 6, 4),
    ("Timer Taste 8", 7, 4),
    ("Timer allgemeine Tastenfunktion", 8, 4),
    ("zyklisches Senden Raumtemperatur", 16, 19),
    ("zyklisches Abfragen ext. Temperaturfühler", 17, 19),
    ("Verzögerung Lichtszenen", 18, 4),
)

_CONTROLLER_VARIABLES = (
    ("Aktuelle Regler Betriebsart", 0, 1, 0),
    ("Alte Regler Betriebsart", 1, 1, 0),
    ("Regler Token", 2, 1, 0),
    ("Regler Modus", 3, 1, 0),
    ("Basis-Sollwert RK1", 4, 2, 3),
    ("Basis-Sollwert RK2", 5, 1, 3),
    ("Regler-Werte Heizen", 6, 33, 0),
    ("Regler-Werte Kühlen", 7, 33, 0),
    ("Regler-Werte Zusatzheizen", 8, 33, 0),
    ("Regler-Werte Zusatzkühlen", 9, 33, 0),
    ("Regler-Werte Heizen RK2", 10, 1, 3),
    ("Regler-Werte Kühlen RK2", 11, 1, 3),
    ("Regler-Werte Zusatzheizen RK2", 12, 1, 3),
    ("Regler-Werte Zusatzkühlen RK2", 13, 1, 3),
    ("Temperatursturzerkennung", 14, 4, 0),
    ("Externe Temperatur", 15, 4, 0),
    ("Sollwert Verschiebung", 16, 4, 0),
    ("Versendeter Sollwert", 17, 4, 0),
    ("temporaerer Basis-Sollwert für Berechnung", 18, 4, 0),
    ("Regler-Flags", 19, 1, 0),
    ("Flags 1", 20, 1, 0),
    ("Flags 2", 21, 1, 0),
    ("Allgemeine Parameter", 22, 8, 0),
    ("temporäre Raumtemperatur für Berechnung", 23, 4, 0),
    ("Heizen Kühlen nach Reset", 24, 1, 3),
    ("Regler-Betriebsart nach Reset", 25, 1, 3),
)

_CONTROLLER_TIMERS = (
    ("Abtast-Timer", 0, 12),
    ("zyklisches Senden IST-Temperatur", 1, 19),
    ("Komfort-Verlängerung", 2, 19),
    ("zyklisches Senden Stellgrößen", 3, 19),
    ("zyklisches Senden Soll-Temperatur", 4, 19),
    ("Verzögerung Fensterstatus", 5, 19),
    ("Abfragezeit externer Fühler", 6, 19),
    ("Temperatursturzdauer", 7, 12),
    ("zyklisches Senden Heizen/ Kühlen Umschaltung", 8, 19),
    ("Ventilschutz", 9, 19),
    ("freier Timer", 10, 4),
    ("PWM-Timer", 11, 12),
)

_LOGIC_VARIABLES = (
    ("Gatter1", 256, 1, 0),
    ("Gatter2", 512, 1, 0),
    ("Gatter3", 768, 1, 0),
    ("Gatter4", 1024, 1, 0),
)
