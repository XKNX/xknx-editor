from collections.abc import (
    Callable,
    Iterator,
)
from typing import Any, NamedTuple, cast

from xknxeditor.app.device import (
    FLAG_LABELS,
    Device,
    flag_letter,
    priority_text,
)
from xknxeditor.app.dpt import dpt_from_token
from xknxeditor.app.plugins.project.code_page import code_page_text
from xknxeditor.app.plugins.project.element_status import status_label
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.unlisted_edits import (
    UnlistedEdit,
)
from xknxeditor.proj.core.addressing import (
    GroupAddressStyle,
    format_ga,
)
from xknxeditor.proj.core.medium import (
    medium_name,
)

__all__ = [
    "_DEVICES_KEPT_EVENTS",
    "_HISTORY_LABELS",
    "_NOT_IN_DEVICES_EVENTS",
    "_STRUCTURAL_EVENTS",
    "_History",
    "_StepKey",
    "_changed_devices",
    "_changes_application",
    "_dpt_label",
    "_dpt_text",
    "_flag_label",
    "_history_label",
    "_move_device_label",
    "_named",
    "_parameter_devices",
    "_priority_label",
    "_quoted",
    "_renamed",
    "_single_events",
    "_uses_project_code_page",
]


# Events on one device that still need a full rebuild: they add it, change its address or its
# application.
_STRUCTURAL_EVENTS = frozenset(
    ("AddDevice", "ChangeDeviceApplication", "MoveDevice", "UpdateDeviceApplication")
)


# Events that leave every device as it was built, as the edits that make them do: links, group
# addresses and the names of areas, lines and segments are read from the project on every revision,
# and a device's name or description is set on the device (see ProjectService._devices_kept).
_DEVICES_KEPT_EVENTS = frozenset(
    (
        "LinkComObject",
        "UnlinkComObject",
        "SetComObjectSending",
        "CreateGroupAddress",
        "RenameGroupAddress",
        "RemoveGroupAddress",
        "SetGroupAddressDatapointType",
        "CreateGroupRange",
        "RenameGroupRange",
        "RemoveGroupRange",
        "RenameArea",
        "RenameLine",
        "RenameSegment",
        "SetDeviceName",
        "SetDeviceDescription",
    )
)


# Events that change nothing a device is built from (see _device_source_key), nor its name,
# description or address: what they set is read from the project on every revision.
_NOT_IN_DEVICES_EVENTS = _DEVICES_KEPT_EVENTS - {
    "SetDeviceName",
    "SetDeviceDescription",
} | {
    "SetBusInterfaceGroupAddresses",
    "SetSecureTunnelling",
    "SetDeviceAdditionalAddresses",
    "SetDeviceCommissioning",
    "SetDeviceIpConfig",
    "SetDeviceSpace",
    "AddTradeDevice",
    "RemoveTradeDevice",
    "SetComment",
    "SetCompletionStatus",
    "SetTopologyDescription",
    "SetGroupDescription",
    "SetGroupAddressAddress",
    "SetGroupRangeAddress",
    "MoveGroupRange",
    "SetGroupAddressSecurity",
}


def _single_events(
    event_type: str, data: dict[str, Any]
) -> Iterator[tuple[str, dict[str, Any]]]:
    """The event itself, or for a composite the events in it, in the order they were made."""
    if event_type != "Composite":
        yield event_type, data
        return
    for sub in data.get("events", []):
        yield from _single_events(str(sub.get("type", "")), sub.get("data", {}))


def _changes_application(event_type: str, data: dict[str, Any]) -> bool:
    """Whether an event gives a device another application program."""
    return any(
        kind == "ChangeDeviceApplication"
        for kind, _event in _single_events(event_type, data)
    )


def _parameter_devices(event_type: str, data: dict[str, Any]) -> set[int]:
    """The ids of the devices whose parameter values (or the module instances they make) an
    undone/redone event sets: also those whose application it updates or changes."""
    if event_type in (
        "SetParameter",
        "EditDeviceInstances",
        "ResetDeviceParameters",
        "SyncDeviceModuleInstances",
        "UpdateDeviceApplication",
        "ChangeDeviceApplication",
    ):
        try:
            return {int(data["device_id"])}
        except (KeyError, TypeError, ValueError):
            return set()
    devices: set[int] = set()
    for sub in data.get("events", []):
        devices |= _parameter_devices(str(sub.get("type", "")), sub.get("data", {}))
    return devices


def _changed_devices(event_type: str, data: dict[str, Any]) -> set[int] | None:
    """The ids of the devices to build again after an undone/redone event, when its events name
    all of them; None when they do not (a line's new address is that of all its devices) or a
    device needs the full rebuild."""
    devices: set[int] = set()
    for kind, event in _single_events(event_type, data):
        if kind in _NOT_IN_DEVICES_EVENTS:
            continue
        if kind in _STRUCTURAL_EVENTS:
            return None
        try:
            devices.add(int(event["device_id"]))
        except (KeyError, TypeError, ValueError):
            return None
    return devices


def _quoted(data: dict[str, Any], key: str) -> str:
    return repr(data.get(key, ""))


# The history entries that name what they changed. The event holds the target (and the second
# element of a link) as recorded with the edit; an event stored before, or one with nothing to
# name, keeps the text without it.


def _named(
    plain: str, named: str, *, second: bool = False
) -> Callable[[dict[str, Any]], str]:
    """The label of an event naming its target with the text ``named`` (both are names of
    strings, looked up when shown, so in the current language); ``second``: it names the second
    element too."""

    def label(data: dict[str, Any]) -> str:
        target, detail = data.get("target"), data.get("detail")
        if not target or (second and not detail):
            return str(getattr(S, plain))
        return str(getattr(S, named)).format(target=target, address=detail or "")

    return label


def _renamed(
    plain: str, named: str, key: str = "name"
) -> Callable[[dict[str, Any]], str]:
    """The label of a rename: with the element it renamed when the event names it (``plain`` and
    ``named`` are names of strings, looked up when shown); the new name ``key`` is quoted."""

    def label(data: dict[str, Any]) -> str:
        target = data.get("target")
        name = _quoted(data, key)
        if not target:
            return str(getattr(S, plain)).format(name=name)
        return str(getattr(S, named)).format(target=target, name=name)

    return label


def _dpt_text(token: str) -> str:
    """A datapoint type as the history shows it: ``5.001``, a main type alone as ``5``."""
    code = dpt_from_token(token).code
    return code.removesuffix(".000") if code else token


def _flag_label(data: dict[str, Any]) -> str:
    target, flag = data.get("target"), str(data.get("flag", "")).removesuffix("_flag")
    if not target or flag not in {attr for attr, _letter, _name in FLAG_LABELS}:
        return S.HISTORY_EV_SET_FLAG
    value = data.get("value")
    text = (
        S.HISTORY_EV_FLAG_RESET_OF
        if value is None
        else S.HISTORY_EV_FLAG_ON_OF
        if value
        else S.HISTORY_EV_FLAG_OFF_OF
    )
    return text.format(flag=flag_letter(flag), target=target)


def _dpt_label(data: dict[str, Any]) -> str:
    target, token = data.get("target"), data.get("datapoint_type")
    if not target:
        return S.HISTORY_EV_SET_DPT
    if not token:
        return S.HISTORY_EV_RESET_DPT_OF.format(target=target)
    return S.HISTORY_EV_SET_DPT_OF.format(target=target, value=_dpt_text(str(token)))


def _priority_label(data: dict[str, Any]) -> str:
    target, priority = data.get("target"), data.get("priority")
    if not target:
        return S.HISTORY_EV_SET_PRIORITY
    if not priority:
        return S.HISTORY_EV_RESET_PRIORITY_OF.format(target=target)
    return S.HISTORY_EV_SET_PRIORITY_OF.format(
        target=target, value=priority_text(str(priority))
    )


def _move_device_label(data: dict[str, Any]) -> str:
    if data.get("segment_id") is None:
        return _named("HISTORY_EV_UNLINK_DEVICE", "HISTORY_EV_UNLINK_DEVICE_OF")(data)
    if data.get("address") is None:
        return _named("HISTORY_EV_PARK_DEVICE", "HISTORY_EV_PARK_DEVICE_OF")(data)
    return _named("HISTORY_EV_MOVE_DEVICE", "HISTORY_EV_MOVE_DEVICE_OF", second=True)(
        data
    )


# Labels of the events without their own text; each takes the event data.
_HISTORY_LABELS: dict[str, Callable[[dict[str, Any]], str]] = {
    "AddDevice": lambda d: S.HISTORY_EV_ADD_DEVICE.format(name=_quoted(d, "name")),
    "UpsertDeviceBinaryData": lambda d: S.HISTORY_EV_STORE_PLUGIN_DATA.format(
        name=_quoted(d, "name")
    ),
    "RemoveDeviceBinaryData": lambda d: S.HISTORY_EV_REMOVE_PLUGIN_DATA.format(
        name=_quoted(d, "name")
    ),
    "SetDeviceAddinData": lambda d: S.HISTORY_EV_STORE_PLUGIN_DATA.format(
        name=_quoted(d, "app_id")
    ),
    "SetProjectUserFile": lambda d: S.HISTORY_EV_STORE_PLUGIN_DATA.format(
        name=_quoted(d, "filename")
    ),
    "SetParameter": lambda d: S.HISTORY_EV_SET_PARAMETER.format(
        ref=d.get("target") or d.get("ref_id", ""),
        value=_quoted(d, "detail" if d.get("detail") else "value"),
    ),
    "ResetDeviceParameters": lambda d: S.HISTORY_EV_RESET_PARAMETERS_OF.format(
        target=d.get("target", "")
    ),
    "CreateArea": lambda d: S.HISTORY_EV_CREATE_AREA.format(address=d.get("address")),
    "CreateLine": lambda d: S.HISTORY_EV_CREATE_LINE.format(address=d.get("address")),
    "CreateSegment": lambda d: S.HISTORY_EV_ADD_SEGMENT,
    "ImportGroupAddresses": lambda d: str(d.get("label") or S.HISTORY_EV_IMPORT_GAS),
    "LinkComObject": _named("HISTORY_EV_LINK", "HISTORY_EV_LINK_OF", second=True),
    "UnlinkComObject": _named("HISTORY_EV_UNLINK", "HISTORY_EV_UNLINK_OF", second=True),
    "RenameArea": _renamed("HISTORY_EV_RENAME_AREA", "HISTORY_EV_RENAME_AREA_OF"),
    "SetProjectName": lambda d: S.HISTORY_EV_RENAME_PROJECT.format(
        name=_quoted(d, "name")
    ),
    "SetProjectCodePage": lambda d: S.HISTORY_EV_SET_CODE_PAGE.format(
        code_page=code_page_text(d.get("code_page"))
    ),
    "RenameLine": _renamed("HISTORY_EV_RENAME_LINE", "HISTORY_EV_RENAME_LINE_OF"),
    "SetDeviceName": _renamed(
        "HISTORY_EV_RENAME_DEVICE", "HISTORY_EV_RENAME_DEVICE_OF"
    ),
    "MoveDevice": _move_device_label,
    "SetDeviceAdditionalAddresses": lambda d: str(
        d.get("label") or S.HISTORY_ADDITIONAL_ADDRESSES
    ),
    "SetBusInterfaceGroupAddresses": lambda d: S.HISTORY_EV_TUNNEL_GAS_OF.format(
        target=d.get("target", "")
    ),
    "SetSecureTunnelling": lambda d: S.HISTORY_EV_SECURE_TUNNELLING_OFF_OF.format(
        target=d.get("target", "")
    ),
    "SetComObjectFlag": _flag_label,
    "SetComObjectDatapointType": _dpt_label,
    "SetComObjectPriority": _priority_label,
    "SetComObjectDescription": _named(
        "HISTORY_EV_SET_DESCRIPTION", "HISTORY_EV_SET_DESCRIPTION_OF"
    ),
    "SetComObjectSending": _named(
        "HISTORY_EV_SET_SENDING", "HISTORY_EV_SET_SENDING_OF", second=True
    ),
    "SetGroupAddressDatapointType": _dpt_label,
    "AddInstallation": lambda d: S.HISTORY_EV_ADD_INSTALLATION,
    "RemoveDevice": _named("HISTORY_EV_REMOVE_DEVICE", "HISTORY_EV_REMOVE_DEVICE_OF"),
    "RemoveArea": _named("HISTORY_EV_REMOVE_AREA", "HISTORY_EV_REMOVE_AREA_OF"),
    "RemoveLine": _named("HISTORY_EV_REMOVE_LINE", "HISTORY_EV_REMOVE_LINE_OF"),
    "RemoveSegment": _named(
        "HISTORY_EV_REMOVE_SEGMENT", "HISTORY_EV_REMOVE_SEGMENT_OF"
    ),
    "RemoveGroupAddress": _named("HISTORY_EV_REMOVE_GA", "HISTORY_EV_REMOVE_GA_OF"),
    "RemoveFunction": _named(
        "HISTORY_EV_REMOVE_FUNCTION", "HISTORY_EV_REMOVE_FUNCTION_OF"
    ),
    "MoveFunction": lambda d: S.HISTORY_EV_MOVE_FUNCTION,
    # Only inside a paste, the step the history names after the paste.
    "SetFields": lambda d: S.HISTORY_EV_CHANGE,
    "RemoveFunctionGroupAddress": _named(
        "HISTORY_EV_REMOVE_FUNCTION_GA", "HISTORY_EV_REMOVE_FUNCTION_GA_OF", second=True
    ),
    "RemoveSpace": _named("HISTORY_EV_REMOVE_SPACE", "HISTORY_EV_REMOVE_SPACE_OF"),
    "RemoveGroupRange": _named(
        "HISTORY_EV_REMOVE_GROUP_RANGE", "HISTORY_EV_REMOVE_GROUP_RANGE_OF"
    ),
    "UpdateDeviceApplication": lambda d: S.HISTORY_EV_UPDATE_APP,
    "ChangeDeviceApplication": lambda d: S.HISTORY_EV_CHANGE_APP,
    "SetDeviceIpConfig": lambda d: str(d.get("label") or ""),
    "SyncDeviceComObjects": lambda d: S.HISTORY_EV_SYNC_COM_OBJECTS,
    "RebindDeviceComObjects": lambda d: S.HISTORY_EV_SYNC_COM_OBJECTS,
    "EditDeviceInstances": lambda d: S.HISTORY_EV_CONFIG_APP,
    "SyncDeviceModuleInstances": lambda d: S.HISTORY_EV_SYNC_MODULES,
    "SetGroupAddressSecurity": lambda d: S.HISTORY_EV_SET_GA_SECURITY,
    "SetGroupRangeSecurity": lambda d: S.HISTORY_EV_SET_GROUP_SECURITY,
    "SetGroupAddressCentral": lambda d: (
        S.HISTORY_EV_SET_GA_CENTRAL
        if d.get("central")
        else S.HISTORY_EV_UNSET_GA_CENTRAL
    ),
    "SetGroupAddressWrittenByAnotherProgram": lambda d: (
        S.HISTORY_EV_SET_GA_WRITTEN_ELSEWHERE
        if d.get("written")
        else S.HISTORY_EV_UNSET_GA_WRITTEN_ELSEWHERE
    ),
    "SetGroupRangeWrittenByAnotherProgram": lambda d: (
        S.HISTORY_EV_SET_GROUP_WRITTEN_ELSEWHERE
        if d.get("written")
        else S.HISTORY_EV_UNSET_GROUP_WRITTEN_ELSEWHERE
    ),
    "SetDeviceSecureCommissioning": lambda d: S.HISTORY_EV_SET_SECURE_COMMISSIONING,
    "RenameGroupAddress": _renamed("HISTORY_EV_RENAME_GA", "HISTORY_EV_RENAME_GA_OF"),
    "SetGroupAddressAddress": lambda d: S.HISTORY_EV_SET_GA_ADDRESS,
    "SetDeviceCertificates": lambda d: S.HISTORY_EV_SET_CERTIFICATES,
    "SetDeviceDescription": lambda d: S.HISTORY_EV_SET_DEVICE_DESCRIPTION,
    "SetTopologyDescription": lambda d: (
        S.HISTORY_EV_SET_AREA_DESCRIPTION
        if d.get("kind") == "area"
        else S.HISTORY_EV_SET_LINE_DESCRIPTION
    ),
    "SetTopologyAddress": lambda d: (
        S.HISTORY_EV_SET_AREA_ADDRESS
        if d.get("kind") == "area"
        else S.HISTORY_EV_SET_LINE_ADDRESS
    ),
    "SetGroupDescription": lambda d: (
        S.HISTORY_EV_SET_GA_DESCRIPTION
        if d.get("kind") == "group_address"
        else S.HISTORY_EV_SET_GROUP_RANGE_DESCRIPTION
    ),
    "SetGroupRangeAddress": lambda d: S.HISTORY_EV_SET_GROUP_RANGE_ADDRESS,
    "MoveGroupRange": lambda d: S.HISTORY_EV_MOVE_GROUP_RANGE,
    "SetComment": lambda d: (
        S.HISTORY_EV_SET_INSTALLATION_HINTS
        if d.get("field") == "installation_hints"
        else S.HISTORY_EV_SET_COMMENT
    ),
    "SetCompletionStatus": lambda d: S.HISTORY_EV_SET_STATUS.format(
        status=status_label(str(d.get("status", "")))
    ),
    "SetSpaceUsage": lambda d: S.HISTORY_EV_SET_SPACE_USE,
    "SetSpaceDefaultLine": lambda d: S.HISTORY_EV_SET_CURRENT_LINE,
    "SetInstallationAttribute": lambda d: S.HISTORY_EV_SET_IP_ROUTING,
    "SetSegmentBusAccess": lambda d: S.HISTORY_EV_SET_BUS_CONNECTION,
    "CreateTrade": lambda d: S.HISTORY_EV_CREATE_TRADE.format(name=_quoted(d, "name")),
    "SetTradeField": lambda d: (
        _renamed("HISTORY_EV_RENAME_TRADE", "HISTORY_EV_RENAME_TRADE_OF", "value")(d)
        if d.get("field") == "name"
        else S.HISTORY_EV_SET_TRADE_NUMBER
        if d.get("field") == "number"
        else S.HISTORY_EV_SET_TRADE_DESCRIPTION
    ),
    "MoveTrade": lambda d: S.HISTORY_EV_MOVE_TRADE,
    "MoveLine": lambda d: S.HISTORY_EV_MOVE_LINE,
    "MoveSegment": lambda d: S.HISTORY_EV_MOVE_SEGMENT,
    "RemoveTrade": _named("HISTORY_EV_REMOVE_TRADE", "HISTORY_EV_REMOVE_TRADE_OF"),
    "AddTradeDevice": lambda d: S.HISTORY_EV_ADD_TRADE_DEVICE,
    "RemoveTradeDevice": _named(
        "HISTORY_EV_REMOVE_TRADE_DEVICE",
        "HISTORY_EV_REMOVE_TRADE_DEVICE_OF",
        second=True,
    ),
    "SetSegmentDomainAddress": lambda d: S.HISTORY_EV_SET_DOMAIN_ADDRESS,
    "RenameSegment": _renamed(
        "HISTORY_EV_RENAME_SEGMENT", "HISTORY_EV_RENAME_SEGMENT_OF"
    ),
    "SetSegmentMedium": lambda d: S.HISTORY_EV_SET_MEDIUM.format(
        medium=medium_name(str(d.get("medium_type", "")))
    ),
    "SetFunctionDescription": lambda d: S.HISTORY_EV_SET_FUNCTION_DESCRIPTION,
    "CreateFunction": lambda d: S.HISTORY_EV_CREATE_FUNCTION.format(
        name=_quoted(d, "name")
    ),
    "CreateFunctionWithGroupAddresses": lambda d: S.HISTORY_EV_CREATE_FUNCTION.format(
        name=_quoted(d, "name")
    ),
    "RenameFunction": _renamed(
        "HISTORY_EV_RENAME_FUNCTION", "HISTORY_EV_RENAME_FUNCTION_OF"
    ),
    "SetFunctionType": lambda d: S.HISTORY_EV_SET_FUNCTION_TYPE,
    "AddFunctionGroupAddress": lambda d: S.HISTORY_EV_ADD_FUNCTION_GA,
    "SetFunctionGroupAddressRole": lambda d: S.HISTORY_EV_SET_FUNCTION_ROLE.format(
        address=d.get("target", "")
    ),
    "CreateSpace": lambda d: S.HISTORY_EV_CREATE_SPACE.format(name=_quoted(d, "name")),
    "RenameSpace": _renamed("HISTORY_EV_RENAME_SPACE", "HISTORY_EV_RENAME_SPACE_OF"),
    "SetSpaceNumber": lambda d: S.HISTORY_EV_SET_SPACE_NUMBER,
    "SetSpaceDescription": lambda d: S.HISTORY_EV_SET_SPACE_DESCRIPTION,
    "SetSpaceType": lambda d: S.HISTORY_EV_SET_SPACE_TYPE,
    "MoveSpace": lambda d: S.HISTORY_EV_MOVE_SPACE,
    "SetDeviceSpace": lambda d: S.HISTORY_EV_SET_DEVICE_SPACE,
    "SetDeviceCommissioning": lambda d: S.HISTORY_EV_SET_COMMISSIONING,
    "CreateGroupRange": lambda d: S.HISTORY_EV_CREATE_GROUP_RANGE.format(
        name=_quoted(d, "name")
    ),
    "RenameGroupRange": _renamed(
        "HISTORY_EV_RENAME_GROUP_RANGE", "HISTORY_EV_RENAME_GROUP_RANGE_OF"
    ),
}


def _history_label(
    event_type: str,
    data: dict[str, Any],
    style: GroupAddressStyle = GroupAddressStyle.THREE_LEVEL,
) -> str:
    """The text of a step in the history, a new group address in the notation ``style``."""
    if event_type == "Composite":
        # A step named as one event, worded when shown (see CompositeEvent.label_as).
        label_as = cast("dict[str, Any] | None", data.get("label_as"))
        if label_as and label_as.get("type"):
            return _history_label(
                str(label_as["type"]), dict(label_as.get("data") or {}), style
            )
        if data.get("label"):
            return str(data["label"])
        # A composite is a parameter change plus the com-object re-instantiation it triggered; label
        # it by its first sub-event (the SetParameter) so the history reads naturally.
        for sub in data.get("events", []):
            if sub.get("data"):
                return _history_label(str(sub.get("type", "")), sub["data"], style)
        return S.HISTORY_EV_CHANGE
    if event_type == "CreateGroupAddress":
        return S.HISTORY_EV_CREATE_GA.format(
            address=format_ga(int(data.get("address", 0)), style)
        )
    label = _HISTORY_LABELS.get(event_type)
    if label is not None:
        return label(data)
    if event_type.startswith("Remove"):
        return S.HISTORY_EV_REMOVE
    return event_type


type _StepKey = tuple[int, str, str]


class _History(NamedTuple):
    """The effective steps of the history, by their key (see ``ProjectService._read_history``)."""

    # The edits, each with what it changes without marking the devices as to be downloaded.
    edits: dict[_StepKey, tuple[UnlistedEdit, ...]]
    # The downloads of a whole application, each with its devices.
    downloads: dict[_StepKey, frozenset[int]]


def _uses_project_code_page(device: Device) -> bool:
    """Whether the device's application has texts it encodes with the project's codepage."""
    from xknxeditor.namespaces.intermediate.application_program_static_t_options_text_parameter_encoding_selector import (
        TextEncodingSelector,
    )
    from xknxeditor.namespaces.intermediate.parameter_type_t_type_text import (
        ParameterTypeTypeText,
    )

    if device.app is None:
        return False
    options = device.app.program.static.options
    if (
        options is None
        or options.text_parameter_encoding_selector
        is not TextEncodingSelector.USE_PROJECT_CODE_PAGE
    ):
        return False
    idx = device.app.tree_builder().idx
    return any(
        isinstance(idx.type_of(ref), ParameterTypeTypeText)
        for ref in idx.parameter_refs
    )
