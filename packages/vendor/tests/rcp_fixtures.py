"""A small, made-up RCP project for the tests: a tree of .NET objects written as a
``BinaryFormatter`` stream by :mod:`xknxeditor.vendor.powertool.nrbf`, and a panel built with
it.

Nothing here comes from a real panel: the names follow the shape of the tool's object graph
(``BJE.rcp.RCPData.InnerProject`` and its persistence and product classes), the values are
invented."""

from __future__ import annotations

import io
import struct
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from xknxeditor.vendor.powertool.nrbf import (
    ArrayInfo,
    ClassInfo,
    Document,
    Record,
    Reference,
    TypeInfo,
    Value,
    write_document,
)

_BOOLEAN, _DOUBLE, _INT32 = 1, 6, 8
_LIBRARY_ID = 2

LIBRARY = "BJE.Test, Version=1.0.0.0, Culture=neutral, PublicKeyToken=null"


@dataclass(eq=False)
class Obj:
    """A class instance; ``library`` None makes it a system class (``mscorlib``). A value
    type (``inline``) is written where it is used, a reference type once, by reference."""

    name: str
    members: dict[str, Any] = field(default_factory=dict[str, Any])
    library: str | None = LIBRARY
    inline: bool = False


@dataclass(eq=False)
class Array:
    """An ``object[]``."""

    items: list[Any]


def enum(name: str, value: int) -> Obj:
    """A .NET enum value of type ``name``: a value type with ``value__``."""
    return Obj(name, {"value__": value}, inline=True)


def array_list(items: list[Any], derived: str | None = None) -> Obj:
    """A ``System.Collections.ArrayList`` with ``items`` (plus two unused slots, as its
    buffer has), or a class ``derived`` from it, which names the base class's members."""
    prefix = "ArrayList+" if derived else ""
    members = {
        f"{prefix}_items": Array([*items, None, None]),
        f"{prefix}_size": len(items),
        f"{prefix}_version": 0,
    }
    if derived:
        return Obj(derived, members)
    return Obj("System.Collections.ArrayList", members, library=None)


def hashtable(entries: dict[Any, Any]) -> Obj:
    return Obj(
        "System.Collections.Hashtable",
        {
            "LoadFactor": 0.72,
            "Keys": Array(list(entries)),
            "Values": Array(list(entries.values())),
        },
        library=None,
    )


class _Builder:
    """Turns the tree of :class:`Obj` and :class:`Array` into a
    :class:`~xknxeditor.vendor.powertool.nrbf.Document` for ``write_document``."""

    def __init__(self) -> None:
        self.objects: dict[int, Value] = {}
        self.classes: dict[int, ClassInfo] = {}
        self.arrays: dict[int, ArrayInfo] = {}
        self.primitives: dict[tuple[int, str | int], int] = {}
        self.ids: dict[int, int] = {}
        self.next_id = 1
        self.next_inline = -1

    def reference(self, value: Any) -> Reference:
        """A reference to a string, a class instance or an array, added once."""
        if isinstance(value, str):
            identity = self.next_id
            self.next_id += 1
            self.objects[identity] = value
            return Reference(identity)
        known = self.ids.get(id(value))
        if known is not None:
            return Reference(known)
        if isinstance(value, Obj) and value.inline:
            identity = self.next_inline
            self.next_inline -= 1
        else:
            identity = self.next_id
            self.next_id += 1
        self.ids[id(value)] = identity
        if isinstance(value, Obj):
            record = Record(value.name, {})
            self.objects[identity] = record
            self.classes[identity] = ClassInfo(
                value.name,
                tuple(value.members),
                tuple(self.member_type(v) for v in value.members.values()),
                None if value.library is None else _LIBRARY_ID,
            )
            for name, member in value.members.items():
                record.members[name] = self.member(member)
        else:
            items: list[Value] = []
            self.objects[identity] = items
            self.arrays[identity] = ArrayInfo(16, TypeInfo(2))
            for index, item in enumerate(value.items):
                kind = _boxed(item)
                if kind is not None:
                    self.primitives[identity, index] = kind
                    items.append(item)
                else:
                    items.append(self.member(item))
        return Reference(identity)

    def member(self, value: Any) -> Value:
        if value is None or isinstance(value, bool | int | float):
            return value
        return self.reference(value)

    def member_type(self, value: Any) -> TypeInfo:
        kind = _boxed(value)
        if kind is not None:
            return TypeInfo(0, kind)
        if isinstance(value, str):
            return TypeInfo(1)
        if isinstance(value, Array):
            return TypeInfo(5)
        if isinstance(value, Obj):
            if value.library is None:
                return TypeInfo(3, value.name)
            return TypeInfo(4, value.name, _LIBRARY_ID)
        return TypeInfo(2)


def _boxed(value: Any) -> int | None:
    """The primitive type of a number or Boolean (as the stream boxes it)."""
    if isinstance(value, bool):
        return _BOOLEAN
    if isinstance(value, int):
        return _INT32
    if isinstance(value, float):
        return _DOUBLE
    return None


def document(root: Obj) -> Document:
    """The object graph of ``root``, including shared and cyclic references."""
    builder = _Builder()
    reference = builder.reference(root)
    return Document(
        reference,
        builder.objects,
        0,
        {_LIBRARY_ID: LIBRARY},
        builder.classes,
        builder.arrays,
        builder.primitives,
    )


def serialize(root: Obj) -> bytes:
    """``root`` and everything it refers to as a ``BinaryFormatter`` stream."""
    return write_document(document(root))


def system_b_download(stream: bytes, sysb: bytes = b"\x01\x02\x03\x04") -> bytes:
    """``SystemBDownload`` data: the project zipped in ``RCPX``, then a
    ``SYSB`` section (an invented download image)."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("rcpblob.tmp", stream)
    package = buffer.getvalue()
    return (
        b"RCPX"
        + struct.pack("<I", len(package))
        + package
        + b"SYSB"
        + struct.pack("<I", len(sysb))
        + sysb
    )


# --- the panel ---------------------------------------------------------------------------

_P = "BJE.RCP.ProductDatabase."
_PERSISTENCE = "BJE.pp.Persistence."


def address(main: int, middle: int, sub: int) -> int:
    return (main << 11) | (middle << 8) | sub


def _definition(
    name: str,
    text: str,
    kind: int,
    variable: str = "",
    mask: int = 0xFFFF,
    visible: bool = True,
    shift: int = 0,
    size: int = 2,
    subtype: int = 0,
    text_default: str = "",
    float_default: float = 0.0,
) -> Obj:
    return Obj(
        _P + name,
        {
            "Parameter+text": text,
            "Parameter+var": variable,
            "Parameter+type": enum("BJE.RCP.ProductDatabase.ParameterType", kind),
            "Parameter+mask": mask,
            "Parameter+shift": shift,
            "Parameter+size": size,
            "Parameter+<SubType>k__BackingField": enum(
                "BJE.pp.PDBEnums.ParameterSubType", subtype
            ),
            "Parameter+stringValue": text_default,
            "Parameter+floatValue": float_default,
            "Parameter+visible": visible,
        },
    )


def _variable(name: str, options: dict[int, str]) -> Obj:
    return Obj(
        _P + name,
        {
            "Variable_Enum+option": Obj(
                "BJE.pp.PDBEnums.OptionStruct",
                {"hashList": hashtable(options), "option": array_list(list(options))},
            )
        },
    )


def _parameter(
    key: str,
    definition: Obj,
    value: int = 0,
    text: str | None = None,
    number: float = 0.0,
    children: list[Obj] | None = None,
    timer: bool = False,
    string_initialized: bool = True,
    float_initialized: bool = True,
) -> Obj:
    holder = (
        Obj(
            _PERSISTENCE + "Timer",
            {"Parameter+parameter": definition, "timer": definition},
        )
        if timer
        else Obj(_PERSISTENCE + "Parameter", {"parameter": definition})
    )
    return Obj(
        _PERSISTENCE + "PrjParameter",
        {
            "typeName": key,
            "parameter": holder,
            "paramValue": value,
            "stringValue": text,
            "stringValueInitialized": string_initialized,
            "floatValue": number,
            "floatValueInitialized": float_initialized,
            "prjParameters": Obj(
                _PERSISTENCE + "PrjParameters", {"ar": array_list(children or [])}
            ),
        },
    )


def _product_object(key: str, name: str, object_type: int, flags: str) -> Obj:
    return Obj(
        _PERSISTENCE + "ProdObject",
        {
            "prodObject": Obj(
                _P + key,
                {
                    "ProdObject+name": name,
                    "ProdObject+objectType": enum(_P + "ObjectType", object_type),
                    **{
                        "ProdObject+" + field: letter in flags
                        for field, letter in _FLAG_FIELDS.items()
                    },
                },
            ),
            "typeName": key,
        },
    )


_FLAG_FIELDS = {
    "communication": "C",
    "read": "R",
    "isReceive": "W",
    "isSend": "T",
    "receive": "U",
    "stateRequest": "I",
}


def _object(
    key: str,
    name: str,
    object_type: int,
    flags: str,
    links: list[tuple[int, str, bool, bool]] | None = None,
    link_type: int = 0,
    initialized: str = "CRWTUI",
    defaults: str = "",
) -> Obj:
    """A group object with ``flags`` (letters of C R W T U I) and ``links`` (address, name,
    sending, internal); a link's group address has ``link_type`` (else the object's)."""
    associations = [
        Obj(
            _PERSISTENCE + "Association",
            {
                "action": Obj(
                    _PERSISTENCE + "Action",
                    {
                        "groupAddress": ga,
                        "name": text,
                        "objectType": link_type or object_type,
                        "internalAddress": internal,
                    },
                ),
                "send": sending,
            },
        )
        for ga, text, sending, internal in links or []
    ]
    return Obj(
        _PERSISTENCE + "CommunicationObject",
        {
            "prodObject": _product_object(key, name, object_type, defaults),
            **{
                field + "Initialized": letter in initialized
                for field, letter in _FLAG_FIELDS.items()
            },
            "communication": "C" in flags,
            "read": "R" in flags,
            "isReceive": "W" in flags,
            "isSend": "T" in flags,
            "receive": "U" in flags,
            "stateRequest": "I" in flags,
            "associations": Obj(
                _PERSISTENCE + "Associations", {"ar": array_list(associations)}
            ),
        },
    )


def _channel(
    name: str,
    type_name: str,
    application: str,
    kind: str = "",
    parameters: list[Obj] | None = None,
    objects: list[Obj] | None = None,
    channels: list[Obj] | None = None,
    hidden: bool = False,
    visible: bool = True,
    app_type: int | None = None,
) -> Obj:
    return Obj(
        _PERSISTENCE + "PrjChannel",
        {
            "name": name,
            "channelTextItem": None,
            "applicationTextItem": kind or None,
            "typeName": type_name,
            "setVisible": True,
            "visible": visible,
            "isHidden": hidden,
            "prjApplication": Obj(
                _PERSISTENCE + "PrjApplication",
                {
                    "typeInitialized": True,
                    "type": enum(
                        "BJE.pp.PDBEnums.AppType",
                        (0x20 if channels else 1) if app_type is None else app_type,
                    ),
                    "application": Obj(
                        _PERSISTENCE + "Application",
                        {"typeNameApplication": application},
                    ),
                    "prjParameters": Obj(
                        _PERSISTENCE + "PrjParameters",
                        {"ar": array_list(parameters or [])},
                    ),
                    "communicationObjects": Obj(
                        _PERSISTENCE + "CommunicationObjects",
                        {"ar": array_list(objects or [])},
                    ),
                },
            ),
            "prjChannels": Obj(
                _PERSISTENCE + "PrjChannels", {"ar": array_list(channels or [])}
            ),
        },
    )


def _function(key: str, name: str | None, order: int, channels: list[Obj]) -> Obj:
    return Obj(
        _PERSISTENCE + "Device",
        {
            "productTypeName": key,
            "textItem": name,
            "displayOrder": order,
            "prjChannels": Obj(
                _PERSISTENCE + "PrjChannels", {"ar": array_list(channels)}
            ),
        },
    )


# Group addresses of the panel.
SWITCH = address(1, 0, 1)
SWITCH_STATUS = address(1, 0, 2)
DIM_VALUE = address(1, 0, 3)
NIGHT = address(1, 2, 3)
INTERNAL = address(31, 7, 255)


def panel_root() -> Obj:
    """The RCP tool's project: three functions (listed out of display order), the pages with
    an active page of two controls (one active) and an inactive page, five group objects."""
    pages_variable = _variable("App_General+Var_Pages", {0: "Page 1", 1: "Page 2"})
    mode_variable = _variable("Var_Mode", {0: "Switch", 1: "Push", 2: "Toggle"})
    general = _channel(
        "General",
        "Prod_BasicSettings+Ch_General",
        "App_General",
        parameters=[
            _parameter(
                "App_General+Par_StartPageUse",
                _definition("Par_StartPageUse", "Start page", 26, "Var_Pages"),
                1,
            ),
            _parameter(
                "App_General+Par_Brightness",
                _definition("Par_Brightness", "Brightness", 18),
                number=42.5,
            ),
            _parameter(
                "App_General+Par_Display",
                _definition("Par_Display", "Display", 7),
                children=[
                    _parameter(
                        "App_General+Par_Contrast",
                        _definition("Par_Contrast", "Contrast", 10),
                        7,
                    ),
                    _parameter(
                        "App_General+Par_Hidden",
                        _definition("Par_Hidden", "Hidden", 10, visible=False),
                        3,
                    ),
                ],
            ),
            _parameter(
                "App_General+Par_Holidays", _definition("Par_Holidays", "Holidays", 15)
            ),
        ],
        objects=[
            _object(
                "App_General+Obj_Night",
                "Night mode",
                1,
                "CWU",
                [(NIGHT, "Night", False, False)],
                initialized="RWTI",
                defaults="CRWU",
            )
        ],
    )
    control = _channel(
        "Control 1",
        "Prod_HomepageButtons+Ch_Page1+Ch_Control1",
        "App_CtrlSTaster",
        "Push button",
        parameters=[
            _parameter(
                "App_CtrlSTaster+Par_CtrlButtonName",
                _definition("Par_CtrlButtonName", "Name", 24),
                text="Ceiling light",
            ),
            _parameter(
                "App_CtrlSTaster+Par_Mode",
                _definition("Par_Mode", "Mode", 23, "Var_Mode", mask=0x30, shift=4),
                0x20,
            ),
            _parameter(
                "App_CtrlSTaster+Par_Symbol",
                _definition("Par_Symbol", "Symbol", 20, mask=0, subtype=2),
                17,
            ),
        ],
        objects=[
            _object(
                "App_CtrlSTaster+Obj_Switch",
                "Switch",
                1,
                "CWT",
                [
                    (SWITCH, "Light", True, False),
                    (SWITCH_STATUS, "Light status", False, False),
                ],
            ),
            _object(
                "App_CtrlSTaster+Obj_Value",
                "Value",
                24,
                "CRWI",
                [(DIM_VALUE, "Dim value", False, False), (INTERNAL, "", True, True)],
                link_type=12,
            ),
        ],
    )
    unused = _channel(
        "Control 2",
        "Prod_HomepageButtons+Ch_Page1+Ch_Control2",
        "App_CtrlInactive",
    )
    page = _channel(
        "Page 1",
        "Prod_HomepageButtons+Ch_Page1",
        "App_Page",
        "Page",
        parameters=[
            _parameter(
                "App_Page+Par_ButtonText",
                _definition("Par_ButtonText", "Text", 24, text_default="Kitchen"),
                text="",
                string_initialized=False,
            ),
            _parameter(
                "App_Page+Par_ButtonSymbol",
                _definition("Par_ButtonSymbol", "Symbol for page", 20),
                12,
            ),
        ],
        channels=[
            _channel(
                "Hidden partner",
                "Ch_Hidden",
                "App_Hidden",
                hidden=True,
                visible=False,
                objects=[
                    _object(
                        "Obj_Hidden", "Hidden", 1, "CT", [(123, "Skipped", True, False)]
                    )
                ],
            ),
            control,
            unused,
        ],
    )
    hidden_page = _channel(
        "Page 2",
        "Prod_HomepageButtons+Ch_Page2",
        "App_PageInaktiv",
        channels=[
            _channel(
                "Control 1",
                "Prod_HomepageButtons+Ch_Page2+Ch_Control1",
                "App_CtrlValue",
                "Value",
                objects=[_object("App_CtrlValue+Obj_Value", "Value", 20, "CRT")],
            )
        ],
    )
    timer_definition = _definition("Par_Delay", "Delay", 14)
    timer_definition.members["Timer+range"] = "Par_Range"
    timer_definition.members["Timer+factor"] = "Par_Factor"
    timer_range = _definition("App_Timer+Par_Range", "Range", 8, "Var_Range")
    timer_factor = _definition("App_Timer+Par_Factor", "Factor", 10)
    timer = _channel(
        "Time program 1",
        "Prod_TimePrograms+Ch_1",
        "App_Timer",
        "Time program",
        parameters=[
            _parameter(
                "App_Timer+Par_Delay",
                timer_definition,
                0x0103,
                timer=True,
            ),
            _parameter("App_Timer+Par_Range", timer_range, 1),
            _parameter("App_Timer+Par_Factor", timer_factor, 3),
        ],
        objects=[_object("App_Timer+Obj_Out", "Output", 99, "CT")],
    )
    devices = [
        _function("Prod_HomepageButtons", "Pages", 2, [page, hidden_page]),
        _function("Prod_BasicSettings", "Basic settings", 1, [general]),
        _function("Prod_TimePrograms", None, 3, [timer]),
    ]
    products = Obj(
        _PERSISTENCE + "Products",
        {
            "variables": array_list(
                [
                    pages_variable,
                    mode_variable,
                    _variable("App_Timer+Var_Range", {1: "1 s", 30: "30 s"}),
                ]
            ),
            "application": Obj(_P + "App_CtrlValue", {"Application+name": "Value"}),
        },
    )
    return project_root(
        devices,
        products,
        [
            Obj(
                "BJE.rcp.RCPData.ChannelName",
                {"key": 0, "name": "Page 1", "newName": "Kitchen"},
            ),
            Obj(
                "BJE.rcp.RCPData.ChannelName",
                {"key": 1, "name": "Page 2", "newName": "Page 2"},
            ),
        ],
    )


def project_root(
    devices: list[Obj],
    products: Obj | None = None,
    channel_names: list[Obj] | None = None,
) -> Obj:
    return Obj(
        "BJE.rcp.RCPData.InnerProject",
        {
            "channelNameList": Obj(
                "BJE.rcp.RCPData.ChannelNameList",
                {"ar": array_list(channel_names or [])},
            ),
            "project": Obj(
                "BJE.pp.BLogic.Project",
                {
                    "devicesList": Obj(
                        "BJE.pp.Collection",
                        {
                            "Collection+persObject": Obj(
                                _PERSISTENCE + "Devices",
                                {
                                    "ar": array_list(
                                        devices, derived=_PERSISTENCE + "DeviceList"
                                    )
                                },
                            )
                        },
                    )
                },
            ),
            "products": products,
        },
    )


def panel_stream() -> bytes:
    return serialize(panel_root())


def panel_blob() -> bytes:
    """``SystemBDownload`` data of the made-up panel."""
    return system_b_download(panel_stream())


def local_raw_projects(assembly: str) -> tuple[Path, ...]:
    """The local raw .rcp projects (Git-ignored, optional) made with the product database
    ``assembly``, e.g. "PDB_6136_100C_102"."""
    root = next(p for p in Path(__file__).parents if (p / "apps").exists())
    marker = f"{assembly}, Version=".encode()
    return tuple(
        p for p in sorted(root.glob(".*/rcp/*.rcp")) if marker in p.read_bytes()
    )
