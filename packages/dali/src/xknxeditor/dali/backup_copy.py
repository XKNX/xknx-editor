"""The saved DALI configuration of a gateway for a copy of it in the project."""

from __future__ import annotations

from xml.etree import ElementTree as ET

from xknxeditor.dali.model import GROUP_MISSING, SHORT_ADDR_UNASSIGNED, slot_empty
from xknxeditor.namespaces.xml_text import readable_utf16

_SCENES_AND_TEMPLATES = {
    "scenes/Scene": "SceneItem",
    "effects/Effect": "EffectStep",
    "templates/Tpl": "Commands/TplCmd",
}
# What a slot of the gc16 table of found control gears holds when it is empty.
_NO_CONTROL_GEAR = {
    "type": "-1",
    "subtype": "0",
    "groupindex": str(GROUP_MISSING),
    "short-address": str(SHORT_ADDR_UNASSIGNED),
    "long-address": "FFFFFF",
    "min-value": "0",
}
_CALIBRATION = ("vmin", "mmin", "bmin", "vmax", "mmax", "bmax")


def for_another_gateway(
    data: bytes, *, individual_address: str, project: str
) -> tuple[bytes, bool]:
    """``data`` (a gc16 or e64pro backup) for another gateway of the same application, and
    whether it named DALI devices, which the copy does not have.

    The names, groups, scenes, effects and templates stay. The control gears and inputs found on
    the DALI line of the first gateway, with their addresses and assignments and the light
    calibration measured there, are left out: programming them into the other gateway, or
    restoring it from them, would address devices that are not on its line. Raises
    ``ValueError`` for data that is no such backup."""
    parser = ET.XMLParser(target=ET.TreeBuilder(insert_comments=True, insert_pis=True))
    try:
        root = ET.fromstring(readable_utf16(data), parser=parser)
    except (ValueError, ET.ParseError) as exc:
        raise ValueError(f"invalid DALI configuration: {exc}") from exc
    if root.tag != "device" or root.get("type") not in ("gc16", "e64pro"):
        raise ValueError("unsupported DALI configuration")
    root.set("CanRestore", "False")
    root.set("IndividualAddress", individual_address)
    root.set("Project", project)
    found = _clear_control_gears(root) | _clear_inputs(root)
    for path, row in _SCENES_AND_TEMPLATES.items():
        for slot in root.findall(path):
            if slot.find(row) is not None:
                # Not programmed into the other gateway yet.
                slot.set("isDirty", "True")
    return ET.tostring(root, encoding="unicode").encode("utf-16-le"), found


def _clear_control_gears(root: ET.Element) -> bool:
    found = False
    for table in root.findall("devecgs"):
        for gear in table.findall("DevECG"):
            found |= not slot_empty(
                int(gear.get("type", "-1")),
                int(gear.get("groupindex", str(GROUP_MISSING))),
            )
            if root.get("type") == "e64pro":
                table.remove(gear)
                continue
            for name in ("min-ctemp", "max-ctemp", "description"):
                gear.attrib.pop(name, None)
            gear.attrib.update(_NO_CONTROL_GEAR)
    for gear in root.findall("ecgs/ECG"):
        found |= gear.get("short-address", "255") != str(SHORT_ADDR_UNASSIGNED)
        gear.set("short-address", str(SHORT_ADDR_UNASSIGNED))
        gear.set("flags", "0")
    return found


def _clear_inputs(root: ET.Element) -> bool:
    found = False
    for table in root.findall("inputs"):
        for device in table.findall("DevInput"):
            found = True
            table.remove(device)
    for section in ("mds", "pbs", "gis"):
        for instance in root.findall(f"{section}/*/Instances/EtsInstance"):
            instance.attrib.update({"origin": "-1", "ref-idx": "-1", "flags": "1"})
    for controller in root.findall("mds/MdInput"):
        for name in _CALIBRATION:
            controller.attrib.pop(name, None)
        if "calibration" in controller.attrib:
            controller.set("calibration", "0")
    return found
