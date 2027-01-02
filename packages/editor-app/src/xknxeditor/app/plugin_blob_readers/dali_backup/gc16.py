"""Parameter copies of a gc16 backup's fields (Eelectron DALI Control Gateway 2CH).

The gateway's application keeps a copy of some of the fields its DCA stores in the
``DaliGC16-Backup-Store`` blobs, one blob per channel: the description of a group
(``DCA1-Description``), the description, group and type of an ECG (``DCE1-Description``,
``DCE1-GroupAssign``, ``DCE1-ECGType``) in the module instance of that group or ECG, and the mode
of a template (``<channel>PROP-TEMPLATE_MODE.<n>``, see :func:`template_mode_refs`). The description is also the text of the ECG's
group objects, the type and the template mode are part of the device's memory, and the group is
read-only in the parameter dialog, so only the DCA sets it.

In the projects the DCA wrote the two agree (twelve channels of real gateways: every ECG
description, type and assigned group, every template mode). So a change of one is made to the
other in the same undo step. The modules are found by the names the application gives them
(``ModuleGRP_CH1``, ``ModuleECG_CH2``); an application without them has no copies here.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Mapping
from typing import TYPE_CHECKING
from xml.etree import ElementTree as ET

from xknxeditor.app.plugin_blob_readers.dali_backup import parse_device
from xknxeditor.dali.backup_store import (
    BACKUP_STORE_BASE_NAME,
    BackupStore,
    backup_store_element,
)
from xknxeditor.dali.model import GROUP_SINGLE, SHORT_ADDR_UNASSIGNED

if TYPE_CHECKING:
    from xknxeditor.app.device import Device
    from xknxeditor.prod.parser_v2.dynamic import DynamicUI
    from xknxeditor.proj.core.service import BinaryDataEntry

type Field = tuple[str, str, str]  # container, index of the row, attribute

_MODULE = re.compile(r"Module(GRP|ECG)_CH([0-9]+)")
# Kind of module -> the blob's container and its (attribute, parameter name) pairs.
_MODULE_FIELDS: dict[str, tuple[str, tuple[tuple[str, str], ...]]] = {
    "GRP": ("groups", (("description", "DCA1-Description"),)),
    "ECG": (
        "ecgs",
        (
            ("description", "DCE1-Description"),
            ("groupindex", "DCE1-GroupAssign"),
            ("type", "DCE1-ECGType"),
        ),
    ),
}
_TEMPLATE_MODES = {"Disabled": "0", "Enabled": "1", "Controlled": "2"}
_TEMPLATE_MODE_NAMES = {value: name for name, value in _TEMPLATE_MODES.items()}
_TEMPLATES = 16
# The module instances in a reference, e.g. "_M-2_MI-1" of "..._MD-1_M-2_MI-1_P-1_R-1".
_MODULE_INSTANCE = re.compile(r"_M-[^_]+_MI-[^_]+")


def channel_of(name: str) -> int | None:
    """Channel (0-based) of the gc16 blob called ``name``, or ``None`` for another entry."""
    if name == BACKUP_STORE_BASE_NAME:
        return 0
    base, _, tail = name.rpartition(".")
    if base == BACKUP_STORE_BASE_NAME and tail.isascii() and tail.isdecimal():
        return int(tail)
    return None


def template_mode_refs(ui: DynamicUI, channel: int) -> dict[int, str]:
    """The parameter of the mode of each template of ``channel``, by the template's index; one
    without such a parameter is left out.

    Each channel has its own names (``1PROP-…``, ``2PROP-…``). Versions 1.0 and 1.1 of the
    application of a gateway with two channels give both the names of the first one: every name is
    there twice then, first for channel 1 and then for channel 2.
    """
    found: dict[int, str] = {}
    for index in range(_TEMPLATES):
        ref = ui.find_parameter_ref("name", _mode_name(channel, index))
        if ref is not None:
            found[index] = ref
    if found or channel != 1:
        return found
    # The parameters of each name of channel 1 in the order of the application, each with its first
    # ref: further refs of a parameter are no parameters of another channel.
    names = {_mode_name(0, index): index for index in range(_TEMPLATES)}
    parameters: dict[int, dict[str, str]] = {}
    idx = ui.indexer
    for ref_id, ref in idx.parameter_refs.items():
        index = names.get(idx.parameter_name(ref_id) or "")
        if index is not None and idx.ref_owner.get(ref_id) is None:
            parameters.setdefault(index, {}).setdefault(ref.ref_id, ref_id)
    if any(len(refs) != 2 for refs in parameters.values()):
        return {}
    return {index: list(refs.values())[1] for index, refs in parameters.items()}


def _mode_name(channel: int, index: int) -> str:
    return f"{channel + 1}PROP-TEMPLATE_MODE.{index + 1}"


def bindings(device: Device, channel: int) -> dict[Field, str]:
    """The parameter that holds a copy of each field of the blob of ``channel``."""
    dynamic = device.dynamic_ui
    if dynamic is None or device.app is None:
        return {}
    definitions = device.app.tree_builder().idx.module_defs
    arguments = device.get_module_instance_arguments()
    found: dict[Field, str] = {}
    for instance, ref in device.get_module_instances():
        definition = definitions.get(ref)
        match = _MODULE.fullmatch(definition.name or "") if definition else None
        # The last argument of a module is the number of its group or ECG, counted from 1.
        args = arguments.get(instance, [])
        if match is None or int(match[2]) != channel + 1 or not args:
            continue
        container, fields = _MODULE_FIELDS[match[1]]
        index = str(int(args[-1][1]) - 1)
        for attribute, name in fields:
            param = dynamic.find_parameter_ref("name", name, instance)
            if param is not None:
                found[container, index, attribute] = param
    for index, param in template_mode_refs(dynamic, channel).items():
        found["templates", str(index), "mode"] = param
    return found


def channels_with_lamps(entries: Iterable[BinaryDataEntry]) -> frozenset[int]:
    """The channels (from 0) whose saved data among ``entries`` names lamps found on their DALI
    line. Data that cannot be read counts: it may name some."""
    return frozenset(
        channel
        for entry in entries
        if (channel := channel_of(entry.name)) is not None
        and entry.data
        and _names_lamps(entry.data)
    )


def _names_lamps(data: bytes) -> bool:
    root = parse_device(data)
    if root is None:
        return True
    return any(
        gear.get("type", "-1") != "-1" for gear in root.findall("devecgs/DevECG")
    ) or any(
        ecg.get("short-address", "") not in ("", str(SHORT_ADDR_UNASSIGNED))
        for ecg in root.findall("ecgs/ECG")
    )


def lamp_parameters(
    device: Device, params: Iterable[tuple[str, str]], channels: Collection[int]
) -> dict[str, str]:
    """Those of the parameter values ``params`` of a gateway with the application of ``device``
    that are the name, group or type of an ECG of ``channels``, by reference. They need not be
    shown on ``device``."""
    if not channels or device.app is None:
        return {}
    idx = device.app.tree_builder().idx
    names = {name for _, name in _MODULE_FIELDS["ECG"][1]}
    found: dict[str, str] = {}
    for ref, value in params:
        local = _MODULE_INSTANCE.sub("", ref)
        definition = idx.module_defs.get(idx.ref_owner.get(local) or "")
        match = _MODULE.fullmatch(definition.name or "") if definition else None
        if (
            match is not None
            and match[1] == "ECG"
            and int(match[2]) - 1 in channels
            and idx.parameter_name(local) in names
        ):
            found[ref] = value
    return found


def names_lamps(device: Device, values: Mapping[str, str]) -> bool:
    """Whether the :func:`lamp_parameters` ``values`` of a gateway with the application of
    ``device`` say anything about an ECG: one is not at its default."""
    if device.app is None:
        return False
    idx = device.app.tree_builder().idx
    return any(
        value != (idx.default_value(_MODULE_INSTANCE.sub("", ref)) or "")
        for ref, value in values.items()
    )


def planned_modes(device: Device, channel: int) -> dict[int, int]:
    """The mode the parameters give each template of ``channel`` that has such a parameter."""
    modes: dict[int, int] = {}
    for (container, index, _), ref in bindings(device, channel).items():
        value = device.get_param_value(ref) if container == "templates" else None
        if value in _TEMPLATE_MODE_NAMES:
            modes[int(index)] = int(value)
    return modes


def new_backup(device: Device, channel: int, project: str, version: str) -> bytes:
    """The data the planning of ``channel`` starts with while the project has none: no scenes, no
    time control and no lamps found, with the names, groups, types and template modes that the
    parameters of ``device`` hold, and each scene on the KNX scene of its number. A template
    without a parameter for its mode is enabled."""
    store = BackupStore.defaults(
        individual_address=device.individual_address, project=project, version=version
    )
    for scene in store.scenes:
        scene.knx_scene = scene.index + 1
    for template in store.templates:
        template.mode = (
            "Enabled"  # as the apps save an empty one, so what is added runs
        )
    root = backup_store_element(store)
    for (container, index, attribute), ref in bindings(device, channel).items():
        value = device.get_param_value(ref) or ""
        if attribute == "mode":
            value = _TEMPLATE_MODE_NAMES.get(value, "")
        elif attribute == "groupindex" and not (
            value.isascii() and value.isdecimal() and int(value) <= GROUP_SINGLE
        ):
            value = ""  # in no group, which a new row says already
        row = root.find(f"{container}/*[@index='{index}']")
        if row is not None and value:
            row.set(attribute, value)
    return ET.tostring(root, encoding="unicode").encode("utf-16-le")


def _fields(root: ET.Element) -> dict[Field, str]:
    """Every copied field of a blob, as the value its parameter takes."""
    values: dict[Field, str] = {}
    for container, fields in (*_MODULE_FIELDS.values(), ("templates", (("mode", ""),))):
        for row in root.findall(container + "/*"):
            for attribute, _ in fields:
                value = row.get(attribute, "")
                if attribute == "mode":
                    value = _TEMPLATE_MODES.get(value, "")
                if value or attribute == "description":
                    values[container, row.get("index", ""), attribute] = value
    return values


def parameter_edits(
    device: Device,
    name: str,
    before: bytes | ET.Element | None,
    after: bytes | ET.Element,
) -> list[tuple[str, str]]:
    """The parameters to set when the blob ``name`` of ``device`` changes to ``after``.

    Only a field that differs from ``before`` is followed, so a parameter that already disagreed
    with the blob stays as it is. A first blob is compared with an empty one, and its template
    modes are not followed: they are the gateway's, and a parameter planned otherwise shows or
    hides the group object of its template with the links.
    """
    channel = channel_of(name)
    if channel is None:
        return []
    new_root = parse_device(after) if isinstance(after, bytes) else after
    if new_root is None or new_root.get("type") != "gc16":
        return []
    old_root = parse_device(before) if isinstance(before, bytes) else before
    if old_root is None:
        old_root = backup_store_element(BackupStore.defaults(individual_address=""))
    old, new = _fields(old_root), _fields(new_root)
    changed = {key: value for key, value in new.items() if old.get(key) != value}
    if before is None:
        changed = {key: value for key, value in changed.items() if key[2] != "mode"}
    if not changed:
        return []
    return [
        (ref, changed[key])
        for key, ref in bindings(device, channel).items()
        if key in changed and device.get_param_value(ref) != changed[key]
    ]


def sync_parameters(
    device: Device, values: Mapping[str, str], *, supplied: Collection[str] = ()
) -> dict[str, bytes]:
    """The gc16 blobs of ``device`` after a change of its parameters to ``values``, by name;
    only those that change. Blobs supplied by the same edit already hold the intended values.
    An assignment sets the group of an ECG and binds it to a device on the DALI line.
    Read-only gateways keep their saved blobs untouched."""
    from xknxeditor.app.plugin_params import is_blob_read_only

    blobs: dict[str, bytes] = {}
    if not values or device.dynamic_ui is None or is_blob_read_only(device):
        return blobs
    for entry in device.binary_data:
        if entry.name in supplied:
            continue
        channel = channel_of(entry.name or "")
        if channel is None:
            continue
        updates = {
            field: values[ref]
            for field, ref in bindings(device, channel).items()
            if ref in values and field[2] != "groupindex"
        }
        if not updates:
            continue
        root = parse_device(bytes(entry.data))
        if root is None or root.get("type") != "gc16":
            continue
        changed = False
        for (container, index, attribute), value in updates.items():
            if attribute == "mode":
                value = _TEMPLATE_MODE_NAMES.get(value, "")
                if not value:
                    continue
            row = root.find(f"{container}/*[@index='{index}']")
            if row is None or row.get(attribute, "") == value:
                continue
            if container == "groups" and not value:
                # The DCA leaves the attribute out of a group without a description.
                del row.attrib[attribute]
            else:
                row.set(attribute, value)
            changed = True
        if changed:
            blobs[entry.name or ""] = ET.tostring(
                root, encoding="unicode", short_empty_elements=True
            ).encode("utf-16-le")
    return blobs


__all__ = [
    "bindings",
    "channel_of",
    "channels_with_lamps",
    "lamp_parameters",
    "names_lamps",
    "new_backup",
    "parameter_edits",
    "planned_modes",
    "sync_parameters",
    "template_mode_refs",
]
