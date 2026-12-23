"""The saved DALI configuration for a copy of its gateway, on real backups."""

from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

from xknxeditor.dali.backup_copy import for_another_gateway
from xknxeditor.dali.backup_store import dump_backup_store, load_backup_store
from xknxeditor.dali.configuration import compile_configuration
from xknxeditor.dali.connection import DaliCommissioningError
from xknxeditor.dali.restore import prepare_restore

FIXTURES = Path(__file__).parent / "fixtures"
PLANNED = ("groups", "scenes", "effects", "templates", "ecgs")


def _copy(data: bytes) -> tuple[ET.Element, bool]:
    copy, found = for_another_gateway(data, individual_address="1.1.9", project="House")
    return ET.fromstring(copy.decode("utf-16-le")), found


def _shown(root: ET.Element, section: str) -> list[str]:
    """What the section holds, without the assignment to the control gears found."""
    element = root.find(section)
    if element is None:
        return []
    for row in element.iter():
        for name in ("short-address", "flags", "isDirty"):
            row.attrib.pop(name, None)
    return [ET.tostring(row, encoding="unicode") for row in element]


@pytest.mark.parametrize("path", sorted(FIXTURES.glob("*.dat")), ids=lambda p: p.stem)
def test_the_plan_of_a_real_backup_stays(path: Path) -> None:
    data = path.read_bytes()
    copy, _found = _copy(data)
    header = {
        "CanRestore": "False",
        "IndividualAddress": "1.1.9",
        "Project": "House",
    }
    source = ET.fromstring(data.decode("utf-16-le"))
    assert copy.attrib == {**source.attrib, **header}
    assert [child.tag for child in copy] == [child.tag for child in source]
    for section in PLANNED:
        assert _shown(copy, section) == _shown(source, section)


def test_the_control_gears_found_are_left_out() -> None:
    store = load_backup_store((FIXTURES / "mdt_dali_backup_store.dat").read_bytes())
    blank = ET.fromstring(dump_backup_store(store).decode("utf-16-le"))
    gear, planned = store.devecgs[2], store.ecgs[7]
    gear.type, gear.subtype, gear.long_address = 8, 2, 0x123456
    gear.short_address, gear.groupindex, gear.min_value = 7, 4, 85
    gear.min_ctemp, gear.max_ctemp, gear.description = 153, 370, "found"
    planned.short_address, planned.flags, planned.groupindex = 2, 4, 4
    data = dump_backup_store(store)
    assert len(compile_configuration(data.decode("utf-16-le").encode()).assignments)

    copy, found = _copy(data)

    assert found
    assert not compile_configuration(copy).assignments
    empty = copy.findall("devecgs/DevECG")
    assert len(empty) == 64
    # As ETS stores a slot without a control gear.
    assert [e.attrib for e in empty] == [
        e.attrib for e in blank.findall("devecgs/DevECG")
    ]
    lamp = copy.findall("ecgs/ECG")[7].attrib
    assert (lamp["short-address"], lamp["flags"], lamp["groupindex"]) == (
        "255",
        "0",
        "4",
    )
    assert not _copy(ET.tostring(copy, encoding="unicode").encode("utf-16-le"))[1]


def test_an_e64_copy_has_no_inputs_and_no_calibration() -> None:
    root = ET.fromstring(
        (FIXTURES / "ipas_e64pro_backup.dat").read_bytes().decode("utf-16-le")
    )
    root.set("CanRestore", "True")
    inputs = root.find("inputs")
    gears = root.find("devecgs")
    assert inputs is not None and gears is not None
    device = ET.SubElement(
        inputs,
        "DevInput",
        {"index": "0", "long-address": "00ABCD", "start-index": "0", "noi": "1"},
    )
    ET.SubElement(
        ET.SubElement(device, "Instances"),
        "DevInputInstance",
        {"index": "0", "type": "3", "number": "0", "resolution": "8"},
    )
    ET.SubElement(
        gears, "DevECG", {"index": "0", "type": "6", "long-address": "00BEEF"}
    )
    instance = root.find("mds/MdInput/Instances/EtsInstance")
    sensor = root.find("mds/MdInput")
    assert instance is not None and sensor is not None
    instance.attrib.update({"origin": "0", "ref-idx": "0", "flags": "4"})
    sensor.attrib.update({"calibration": "1", "vmin": "10", "mmin": "5", "mmax": "900"})

    copy, found = _copy(ET.tostring(root, encoding="unicode").encode("utf-16-le"))

    assert found
    assert not copy.findall("inputs/DevInput") and not copy.findall("devecgs/DevECG")
    assert copy.find("inputs") is not None
    assert all(
        (i.get("origin"), i.get("ref-idx"), i.get("flags")) == ("-1", "-1", "1")
        for i in copy.findall("mds/*/Instances/EtsInstance")
    )
    calibrated = copy.find("mds/MdInput")
    assert calibrated is not None and calibrated.get("calibration") == "0"
    assert not {"vmin", "mmin", "mmax"} & calibrated.attrib.keys()
    configuration = compile_configuration(copy)
    assert not configuration.assignments and not configuration.input_inventory
    # Nothing to write the devices of the first line back from.
    with pytest.raises(DaliCommissioningError, match="no restorable"):
        prepare_restore(copy)


def test_scenes_with_values_are_to_be_programmed() -> None:
    store = load_backup_store(
        (FIXTURES / "mdt_dali_backup_ch0_colour.dat").read_bytes()
    )
    for slot in (*store.scenes, *store.templates):
        slot.is_dirty = False
    copy, _found = _copy(dump_backup_store(store))
    dirty = [
        slot.get("isDirty") == "True"
        for path in ("scenes/Scene", "templates/Tpl")
        for slot in copy.findall(path)
    ]
    assert dirty == [
        *(bool(scene.items) for scene in store.scenes),
        *(bool(template.commands) for template in store.templates),
    ]
    assert any(dirty)


@pytest.mark.parametrize("text", ["no XML", "<device type='other' />", "<other />"])
def test_other_data_is_refused(text: str) -> None:
    with pytest.raises(ValueError, match="DALI configuration"):
        for_another_gateway(text.encode("utf-16-le"), individual_address="", project="")
