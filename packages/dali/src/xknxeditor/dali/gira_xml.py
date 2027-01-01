"""Parameter and group-object interchange for parameter-backed Gira gateways."""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from xml.etree import ElementTree as ET

from xknx.exceptions import CouldNotParseAddress
from xknx.telegram import GroupAddress

from xknxeditor.dali.profiles import GIRA_TW, GiraGatewayProfile, gira_gateway_profile
from xknxeditor.namespaces.xml_text import checked_xml
from xknxeditor.prod import Application
from xknxeditor.prod.parser_v2.dynamic import DynamicUI

from .gira_gateway_model import (
    ADDRESSING_MODE,
    CHANNEL_ENABLED,
    COMMISSIONING_PAGE,
    COMMON_PAGE,
    ECG_ADDRESS_BASE,
    ECG_ASSIGNED_BASE,
    ECG_DEVICE_TYPE,
    ECG_GROUPS_BASE,
    EFFECT_BRIGHTNESS_BASE,
    EFFECT_COLOUR_VALUES_BASE,
    EFFECT_ENABLED_BASE,
    EFFECT_NAME_BASE,
    EFFECT_OBJECT_DISABLED,
    EFFECT_START_DATE,
    EFFECT_START_TIME,
    EMERGENCY_ENABLED,
    EMERGENCY_INDIVIDUAL,
    ERROR_FEEDBACK,
    ERROR_FEEDBACK_MODE,
    ERROR_OBJECT,
    GROUP_SETTINGS,
    MANUAL_PAGE,
    MAX_EFFECTS,
    MAX_SCENES,
    SCENE_ENABLED,
    SCENE_OBJECT_DISABLED,
    bounded,
    channel_parameter,
    read_effect,
)

_NUMBERED_SECTION = re.compile(r"(?:Group|Single|Scene|Effect)([1-9][0-9]*)\Z")
_INDIVIDUAL_EMERGENCY_PARAMETERS = frozenset(
    (
        775,
        776,
        777,
        65048,
        *(
            n * 1000 + offset
            for n in range(1, 65)
            for offset in (262, 263, 267, 269, 270, 271, 272, 273, 274)
        ),
    )
)
_INDIVIDUAL_EMERGENCY_OBJECTS = frozenset(
    432 + n * 17 + offset for n in range(64) for offset in (0, 1)
)
_LEGACY_GLOBAL_OBJECTS = {
    208: 1505,
    210: 1543,
    211: 1525,
    212: 1527,
    213: 1528,
    214: 1529,
    215: 1530,
}
_LEGACY_EXTRA_FUNCTION = 118


@dataclass(frozen=True)
class ObjectAssociation:
    number: int
    flags: int
    addresses: tuple[str, ...] = ()
    main_type: int | None = None
    sub_type: int | None = None

    def __post_init__(self) -> None:
        if not 0 <= self.number <= 65535 or not 0 <= self.flags <= 255:
            raise ValueError("Invalid object number or flags")
        for address in self.addresses:
            if not GroupAddress(address).raw:
                raise ValueError("Group address zero cannot be associated")
        if len({GroupAddress(a).raw for a in self.addresses}) != len(self.addresses):
            raise ValueError("Duplicate object association")
        object.__setattr__(
            self, "addresses", tuple(str(GroupAddress(a)) for a in self.addresses)
        )
        if self.sub_type is not None and self.main_type is None:
            raise ValueError("A subtype needs a main type")
        if any(v is not None and v < 0 for v in (self.main_type, self.sub_type)):
            raise ValueError("Invalid datapoint type")


@dataclass(frozen=True)
class GatewayXml:
    application: int
    version: int
    manufacturer: int
    sections: Mapping[str, Mapping[int, str]]
    objects: tuple[ObjectAssociation, ...] = ()

    @property
    def parameters(self) -> dict[int, str]:
        values: dict[int, str] = {}
        for section in self.sections.values():
            for number, value in section.items():
                if number in values and values[number] != value:
                    raise ValueError(f"Conflicting values for parameter {number}")
                values[number] = value
        return values


def for_profile(
    document: GatewayXml,
    profile: GiraGatewayProfile = GIRA_TW,
    *,
    remove_individual_emergency: bool = False,
) -> GatewayXml:
    """Convert a compatible file of the gateway's own manufacturer, explicitly acknowledging
    emergency losses. Files of a sibling application are only known from Gira."""
    if profile.classic:
        if (
            document.manufacturer != profile.manufacturer
            or document.application != 0xC00C
            or not 0 <= document.version <= profile.version
        ):
            raise ValueError("XML application or version does not match this gateway")
        return replace(document, version=profile.version)
    if profile.manufacturer != 8:
        compatible = (profile.application_number,)
    elif profile.tunable_white:
        compatible = (0xC020, 0xC00D, 0xC00C, 0xC017)
    else:
        compatible = (0xC00D, 0xC00C)
    if (
        document.manufacturer != profile.manufacturer
        or document.application not in compatible
    ):
        raise ValueError("XML application does not match this gateway")
    emergency = (
        int(document.parameters.get(EMERGENCY_INDIVIDUAL, "0"))
        if profile.tunable_white
        else 0
    )
    if emergency and not remove_individual_emergency:
        raise ValueError(
            "The XML contains individual battery emergency lights. These will be removed on import; confirm removal to continue"
        )
    sections = {name: dict(values) for name, values in document.sections.items()}
    if emergency:
        for values in sections.values():
            for number in tuple(values):
                if number in _INDIVIDUAL_EMERGENCY_PARAMETERS:
                    del values[number]
                elif (
                    number == EMERGENCY_INDIVIDUAL
                    or (number % 1000 == ECG_DEVICE_TYPE and values[number] == "1")
                    or (number == EMERGENCY_ENABLED and emergency == 1)
                ):
                    values[number] = "0"
    if document.application == 0xC00C:
        common = sections.setdefault("Common", {})
        common.setdefault(ADDRESSING_MODE, "2")
        source = document.parameters
        mode = int(source.get(ERROR_FEEDBACK, "0"))
        common[ERROR_OBJECT] = str(
            (3, 1, 5)[
                bounded(
                    int(source.get(ERROR_FEEDBACK_MODE, "1")),
                    0,
                    2,
                    "Error feedback mode",
                )
            ]
            + (mode == 2)
            if mode
            else 0
        )
        commissioning = sections.setdefault("DaliCommissioning", {})
        for n in range(1, 65):
            configured = int(source.get(ECG_GROUPS_BASE + n, "0")) or int(
                source.get(channel_parameter(32 + n, CHANNEL_ENABLED), "0")
            )
            if configured and int(source.get(ECG_ADDRESS_BASE + n, "0")):
                commissioning[ECG_ASSIGNED_BASE + n] = "1"
    objects = tuple(
        o
        for o in document.objects
        if not emergency or o.number not in _INDIVIDUAL_EMERGENCY_OBJECTS
    )
    if document.application == 0xC00C:
        converted: list[ObjectAssociation] = []
        for entry in objects:
            if entry.number < 208:
                second_bank = entry.number >= 112
                channel, offset = divmod(
                    entry.number - (112 if second_bank else 0), 6 if second_bank else 7
                )
                group = channel + (17 if second_bank else 1)
                if offset == (5 if second_bank else 6):
                    offset = 11 + (
                        document.parameters.get(
                            channel_parameter(group, _LEGACY_EXTRA_FUNCTION)
                        )
                        == "2"
                    )
                number = (group - 1) * 13 + offset + 1
            else:
                number = _LEGACY_GLOBAL_OBJECTS.get(entry.number)
                if number is None:
                    continue
            converted.append(replace(entry, number=number))
        objects = tuple(converted)
    return GatewayXml(
        profile.application_number,
        profile.version,
        profile.manufacturer,
        sections,
        objects,
    )


def _integer(node: ET.Element, attribute: str | None = None) -> int:
    value = node.get(attribute) if attribute is not None else node.text
    label = f"{node.tag} {attribute}" if attribute is not None else node.tag
    try:
        if value is None:
            raise ValueError("missing")
        return int(value)
    except ValueError as exc:
        raise ValueError(f"Invalid or missing integer in {label}: {value!r}") from exc


def parse(data: bytes) -> GatewayXml:
    """Read the manufacturer layout, keeping association order (sender first)."""
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise ValueError(f"Invalid gateway XML: {exc}") from exc
    if root.tag != "KnxDaliGateway":
        raise ValueError("Expected KnxDaliGateway")
    infos = root.findall("DeviceInfo")
    if len(infos) != 1:
        raise ValueError("Expected one DeviceInfo section")
    identity: list[int] = []
    for name in ("Application", "Version", "Manufacturer"):
        nodes = infos[0].findall(name)
        if len(nodes) != 1 or nodes[0].text is None:
            raise ValueError(f"Missing device {name}")
        identity.append(_integer(nodes[0]))
    sections: dict[str, dict[int, str]] = {}
    objects: list[ObjectAssociation] = []
    for section in root:
        if section.tag == "DeviceInfo":
            continue
        if section.tag == "Objects":
            for node in section:
                if node.tag != "Object":
                    raise ValueError("Unexpected object element")
                try:
                    objects.append(
                        ObjectAssociation(
                            _integer(node, "ObjectNr"),
                            _integer(node, "Flags"),
                            tuple(
                                a.strip()
                                for a in (node.text or "").split(",")
                                if a.strip()
                            ),
                            _integer(node, "MainType")
                            if "MainType" in node.attrib
                            else None,
                            _integer(node, "SubType")
                            if "SubType" in node.attrib
                            else None,
                        )
                    )
                except (ValueError, CouldNotParseAddress) as exc:
                    raise ValueError(f"Invalid Object element: {exc}") from exc
            continue
        if section.tag not in (
            "Common",
            "ManualOperation",
            "Groups",
            "Effects",
            "DaliCommissioning",
        ) and not _NUMBERED_SECTION.fullmatch(section.tag):
            raise ValueError(f"Unknown gateway section {section.tag}")
        if section.tag in sections:
            raise ValueError(f"Duplicate gateway section {section.tag}")
        values: dict[int, str] = {}
        for node in section:
            if node.tag != "Parameter":
                raise ValueError("Unexpected parameter element")
            number = _integer(node, "UniqueNr")
            if number in values or number < 0:
                raise ValueError(f"Invalid or repeated parameter {number}")
            values[number] = node.text or ""
        sections[section.tag] = values
    if len({o.number for o in objects}) != len(objects):
        raise ValueError("Duplicate object number")
    result = GatewayXml(identity[0], identity[1], identity[2], sections, tuple(objects))
    _ = result.parameters
    return result


def serialize(document: GatewayXml) -> bytes:
    """Write the native section names, parameter IDs and ordered object addresses."""
    root = ET.Element("KnxDaliGateway")
    info = ET.SubElement(root, "DeviceInfo")
    for name, value in zip(
        ("Application", "Version", "Manufacturer"),
        (document.application, document.version, document.manufacturer),
        strict=True,
    ):
        ET.SubElement(info, name).text = str(value)
    for name, values in document.sections.items():
        section = ET.SubElement(root, name)
        for number, value in sorted(values.items()):
            ET.SubElement(section, "Parameter", UniqueNr=str(number)).text = value
    objects = ET.SubElement(root, "Objects")
    for entry in document.objects:
        attributes = {"ObjectNr": str(entry.number), "Flags": str(entry.flags)}
        if entry.main_type is not None:
            attributes["MainType"] = str(entry.main_type)
        if entry.sub_type is not None:
            attributes["SubType"] = str(entry.sub_type)
        ET.SubElement(objects, "Object", attributes).text = ",".join(
            str(GroupAddress(a).raw) for a in entry.addresses
        )
    ET.indent(root, space="  ")
    checked_xml(ET.tostring(root, encoding="unicode"))
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _walk(elements: Sequence[object]) -> Iterator[object]:
    for element in elements:
        yield element
        yield from _walk(getattr(element, "choice", ()) or ())
        yield from _walk(getattr(element, "when", ()) or ())


def parameter_sections(
    application: Application, values: Mapping[int, str]
) -> dict[str, dict[int, str]]:
    """Collect each native page's dependent values from the application's own tree."""
    profile = gira_gateway_profile(application.id)
    if profile is None:
        raise ValueError("Unsupported Gira application")
    ui = DynamicUI(application.program)
    refs = {
        r: int(p.ref_id.rsplit("_P-", 1)[1])
        for r, p in ui.indexer.parameter_refs.items()
    }
    dependencies: dict[int, set[int]] = {}
    for node in _walk(
        application.program.dynamic.choice if application.program.dynamic else ()
    ):
        selector = refs.get(getattr(node, "param_ref_id", ""))
        if selector is None:
            continue
        children = list(_walk(getattr(node, "choice", ()) or ()))
        children.extend(_walk(getattr(node, "when", ()) or ()))
        dependencies.setdefault(selector, {selector}).update(
            refs[ref]
            for child in children
            if (ref := getattr(child, "ref_id", None)) in refs
        )

    def selected(numbers: Sequence[int] | set[int]) -> dict[int, str]:
        return {n: values[n] for n in sorted(numbers) if n in values}

    result = {
        "Common": selected(
            dependencies.get(COMMON_PAGE, set())
            | {SCENE_OBJECT_DISABLED, EFFECT_OBJECT_DISABLED}
        ),
        "ManualOperation": selected(dependencies.get(MANUAL_PAGE, set())),
        "Groups": selected(GROUP_SETTINGS),
    }
    for channel in range(1, 97):
        gate = channel_parameter(channel, CHANNEL_ENABLED)
        if values.get(gate) == "1":
            label = f"Group{channel}" if channel <= 32 else f"Single{channel - 32}"
            result[label] = selected(dependencies.get(gate, {gate}))
    for scene in range(1, MAX_SCENES + 1):
        gate = scene * 1000 + SCENE_ENABLED
        if values.get(gate) == "1":
            result[f"Scene{scene}"] = selected(dependencies.get(gate, {gate}))
    count = sum(
        len(step.values)
        for e in range(1, MAX_EFFECTS + 1)
        for step in read_effect(values, e, profile=profile)
    )
    result["Effects"] = selected(
        {EFFECT_START_DATE, EFFECT_START_TIME}
        | set(range(EFFECT_BRIGHTNESS_BASE, EFFECT_BRIGHTNESS_BASE + (count + 3) // 4))
        | set(
            range(
                EFFECT_COLOUR_VALUES_BASE, EFFECT_COLOUR_VALUES_BASE + (count + 1) // 2
            )
        )
    )
    for effect in range(1, MAX_EFFECTS + 1):
        gate = EFFECT_ENABLED_BASE + effect
        if values.get(gate) == "1":
            result[f"Effect{effect}"] = selected(
                dependencies.get(gate, {gate}) | {EFFECT_NAME_BASE + effect}
            )
    result["DaliCommissioning"] = selected(dependencies.get(COMMISSIONING_PAGE, set()))
    if profile.classic:
        result.pop("Effects", None)
    return result
