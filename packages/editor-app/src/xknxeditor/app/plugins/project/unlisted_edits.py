"""Edits that can change what a device would be programmed with, but do not mark it as to be
downloaded (see ``ProjectService.pending_downloads``).

"Test Programming" asks for them: without a mark, only the history tells that the device does not
hold the edit yet. Every kind of step not known here counts for every device, so a new one keeps
the test blocked until it is sorted in."""

from collections.abc import Iterator, Mapping
from typing import Any, Literal, NamedTuple, cast

# Which devices an edit concerns, beside being that of the edit:
# - "any": every one
# - "name": an IP device, which gets its name with its IP settings
# - "code_page": one whose application encodes its texts with the project's codepage
# - "plugin": one whose configuration is compiled from the data of its plug-in
# - "powerline": a powerline device, which is told whether its domain has a repeater
Concern = Literal["any", "name", "code_page", "plugin", "powerline"]


class UnlistedEdit(NamedTuple):
    concern: Concern
    # The device or the group object the edit is on; both None: on none in particular.
    device_id: int | None = None
    com_object_id: int | None = None


# These mark every device whose download they change: with its parameters, its group communication
# (also the devices that share a secured group address), its address or its medium configuration.
# The filter table of a coupler is compared with the one it was loaded with.
_LISTED = frozenset(
    {
        "ImportGroupAddresses",
        "LinkComObject",
        "MoveGroupRange",
        "MoveLine",
        "MoveSegment",
        "RebindDeviceComObjects",
        "RemoveGroupAddress",
        "RemoveGroupRange",
        "EditDeviceInstances",
        "ResetDeviceParameters",
        "SetBusInterfaceGroupAddresses",
        "SetComObjectFlag",
        "SetComObjectPriority",
        "SetComObjectSending",
        "SetDeviceAdditionalAddresses",
        # What is loaded, as a download records it or the user sets it.
        "SetDeviceCommissioning",
        "SetDeviceIpConfig",
        "SetDeviceSecureCommissioning",
        "SetGroupAddressAddress",
        "SetGroupAddressSecurity",
        "SetGroupRangeAddress",
        "SetGroupRangeSecurity",
        "SetInstallationAttribute",
        "SetParameter",
        "SetSecureTunnelling",
        "SetTopologyAddress",
        "SyncDeviceComObjects",
        # Only made together with the parameter that decides on the instances.
        "SyncDeviceModuleInstances",
        "UnlinkComObject",
    }
)

# Listed as well, but they can add a powerline repeater to a domain or take it away.
_LISTED_BUT_REPEATERS = frozenset(
    {
        "AddDevice",
        "ChangeDeviceApplication",
        "MoveDevice",
        "RemoveArea",
        "RemoveDevice",
        "RemoveLine",
        "RemoveSegment",
        "SetSegmentDomainAddress",
        "SetSegmentMedium",
        "UpdateDeviceApplication",
    }
)

# Texts, the building structure and what else no device gets.
_IN_NO_DEVICE = frozenset(
    {
        "AddFunctionGroupAddress",
        "AddInstallation",
        "AddTradeDevice",
        "CreateArea",
        "CreateFunction",
        "CreateFunctionWithGroupAddresses",
        "CreateGroupAddress",
        "CreateGroupRange",
        "CreateLine",
        "CreateSegment",
        "CreateSpace",
        "CreateTrade",
        "MoveFunction",
        "MoveSpace",
        "MoveTrade",
        "RemoveFunction",
        "RemoveFunctionGroupAddress",
        "RemoveSpace",
        "RemoveTrade",
        "RemoveTradeDevice",
        "RenameArea",
        "RenameFunction",
        "RenameGroupAddress",
        "RenameGroupRange",
        "RenameLine",
        "RenameSegment",
        "RenameSpace",
        "SetComment",
        "SetCompletionStatus",
        "SetDeviceAddinData",
        "SetDeviceCertificates",
        "SetDeviceDescription",
        "SetDeviceSpace",
        "SetFunctionDescription",
        "SetFunctionGroupAddressRole",
        "SetFunctionType",
        "SetGroupAddressCentral",
        "SetGroupAddressDatapointType",
        "SetGroupAddressWrittenByAnotherProgram",
        "SetGroupDescription",
        "SetGroupRangeWrittenByAnotherProgram",
        "SetProjectName",
        "SetProjectUserFile",
        "SetSegmentBusAccess",
        "SetSpaceDefaultLine",
        "SetSpaceDescription",
        "SetSpaceNumber",
        "SetSpaceType",
        "SetSpaceUsage",
        "SetTopologyDescription",
        "SetTradeField",
    }
)

# They mark the whole application of their device as not loaded, and so what comes with them.
_WHOLE_APPLICATION = frozenset(
    {"ChangeDeviceApplication", "RebindDeviceComObjects", "UpdateDeviceApplication"}
)

_TEXTS = frozenset({"comment", "completion_status", "description"})
_DEVICE_TEXTS = _TEXTS | {"installation_hints"}
_OBJECT_TEXTS = frozenset(
    {
        "datapoint_type_override",
        "description_override",
        "function_text_override",
        "text_override",
    }
)
_PARAMETER_TEXTS = frozenset({"customized_text", "grant_use_by_customer"})
_LOADED = "communication_part_loaded"


def unlisted_edits(kind: str, data: Mapping[str, Any]) -> tuple[UnlistedEdit, ...]:
    """What the step ``kind`` of the history, stored with ``data``, changes without marking it."""
    return tuple(dict.fromkeys(_unlisted(kind, data)))


def _unlisted(kind: str, data: Mapping[str, Any]) -> Iterator[UnlistedEdit]:
    if kind in _LISTED or kind in _IN_NO_DEVICE:
        return
    if kind in _LISTED_BUT_REPEATERS:
        yield UnlistedEdit("powerline")
        return
    match kind:
        case "Composite":
            inner = [(e["type"], e["data"]) for e in data["events"]]
            marked = {d["device_id"] for k, d in inner if k in _WHOLE_APPLICATION}
            for inner_kind, inner_data in inner:
                for edit in _unlisted(inner_kind, inner_data):
                    if edit.concern != "plugin" or edit.device_id not in marked:
                        yield edit
        case "SetDeviceName":
            yield UnlistedEdit("name", data["device_id"])
        case "SetProjectCodePage":
            yield UnlistedEdit("code_page")
        case "UpsertDeviceBinaryData" | "RemoveDeviceBinaryData":
            # What a download wrote is in the device.
            if not data.get("download"):
                yield UnlistedEdit("plugin", data["device_id"])
        case "SetComObjectDatapointType" | "SetComObjectDescription":
            yield UnlistedEdit("plugin", com_object_id=data["com_object_id"])
        case "SetFields":
            yield from _of_fields(data["rows"])
        case _:
            yield UnlistedEdit("any")


def _of_fields(rows: list[list[Any]]) -> Iterator[UnlistedEdit]:
    """Of a ``SetFields`` step, which marks a device only by a "loaded" field of its own."""
    marked = any(
        row == "device" and values.get(_LOADED) is False for row, _id, values in rows
    )
    for row, row_id, values in rows:
        names = set(cast("dict[str, Any]", values))
        match row:
            case "device":
                if "name" in names:
                    yield UnlistedEdit("name", row_id)
                if names - _DEVICE_TEXTS - {"name", _LOADED}:
                    yield UnlistedEdit("any", row_id)
            case "com_object":
                if names & _OBJECT_TEXTS:
                    yield UnlistedEdit("plugin", com_object_id=row_id)
                # Acknowledging a group address marks the device in the same step.
                if names - _OBJECT_TEXTS - ({"acknowledges"} if marked else set()):
                    yield UnlistedEdit("any", com_object_id=row_id)
            case "area" | "line" | "segment":
                if names - _TEXTS - {"name"}:
                    yield UnlistedEdit("any")
            case "parameter":
                if names - _PARAMETER_TEXTS:
                    yield UnlistedEdit("any")
            case (
                "function"
                | "function_group_address"
                | "group_address"
                | "group_range"
                | "space"
                | "trade"
            ):
                # Texts, or the Security, which marks the devices whose tables it changes.
                pass
            case _:
                yield UnlistedEdit("any")


def loaded_devices(kind: str, data: Mapping[str, Any]) -> frozenset[int]:
    """The devices the step records a download of the whole application of: they hold every edit
    made before it."""
    if kind == "Composite":
        return frozenset(
            node_id
            for event in data["events"]
            for node_id in loaded_devices(event["type"], event["data"])
        )
    if (
        kind == "SetDeviceCommissioning"
        and data.get("download")
        and data.get("application_program_loaded")
    ):
        return frozenset({data["device_id"]})
    return frozenset()
