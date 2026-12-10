"""Serialize instantiated product definitions using their declared field contracts."""

from __future__ import annotations

from collections.abc import Mapping
from uuid import UUID

from xknxeditor.vendor.powertool.nrbf import Reference, Value

from .graph import Graph
from .pdb.evaluation import Values
from .pdb.interpreter import instance_fields
from .pdb.layout import Layout
from .pdb.model import Definition, Expression, PdbError

PD = "BJE.pp.ProductData."
PERSISTENCE = "BJE.pp.Persistence."
ENUMS = "BJE.pp.PDBEnums."
PRODUCTS = "BJE.RCP.ProductDatabase."


def assembly(name: str, version: str = "4.5.470.0") -> str:
    return f"{name}, Version={version}, Culture=neutral, PublicKeyToken=null"


# Field name, public property, primitive or enum type, initial field value.
type Field = tuple[str, str, int | str | None, int | float | str | None]
_PARAMETER: tuple[Field, ...] = (
    ("stringValue", "StringValue", None, None),
    ("floatValue", "FloatValue", 11, 0.0),
    ("addressAttribute", "AddressAttribute", "AddrAttribute", 0),
    ("addr", "Addr", 15, 0),
    ("size", "Size", 15, 0),
    ("mask", "Mask", 16, 0),
    ("shift", "Shift", 2, 0),
    ("init", "Init", 9, 0),
    ("type", "Type", "ParamType", 0),
    ("text", "Text", None, None),
    ("var", "Variable", None, None),
    ("displayOrder", "DisplayOrder", 8, 0),
    ("visible", "Visible", 1, 0),
    ("applIndex", "ApplIndex", 15, 0),
    ("<SubType>k__BackingField", "SubType", "ParameterSubType", 0),
)
_CONTRACTS: dict[str, tuple[Field, ...]] = {
    "Parameter": _PARAMETER,
    "Channel": (
        ("name", "Name", None, None),
        ("num", "Num", 15, 0),
        ("dnum", "DNum", 15, 0),
        ("dname", "DName", None, None),
        ("visible", "Visible", 1, 0),
        ("displayOrder", "DisplayOrder", 8, 0),
        ("appType", "AppType", "AppType", 0),
    ),
    "Application": (
        ("name", "Name", None, None),
        ("reference", "Reference", 15, 0),
        ("version", "Version", 15, 0),
        ("status", "Status", "Status", 0),
        ("type", "Type", "AppType", 0),
        ("minMaskVersion", "MinMaskVersion", 14, 0),
        ("minMaskRevision", "MinMaskRevision", 2, 0),
        ("referenced", "Referenced", "references", None),
        ("absolute", "Absolute", 1, 0),
        ("auto", "Auto", 1, 0),
    ),
    "ProdObject": (
        ("name", "Name", None, None),
        ("position", "Position", 8, 0),
        ("ramptr", "Ramptr", 8, 0),
        ("attrib", "Attrib", "ObjectMemoryLocation", 0),
        ("visible", "Visible", 1, 0),
        ("isSend", "IsSend", 1, 1),
        ("isReceive", "IsReceive", 1, 1),
        ("communication", "Communication", 1, 1),
        ("read", "Read", 1, 1),
        ("receive", "Receive", 1, 1),
        ("stateRequest", "StateRequest", 1, 0),
        ("isSingleGroup", "IsSingleGroup", 1, 0),
        ("objectType", "Type", "ObjectType", 0),
        ("displayOrder", "DisplayOrder", 8, 0),
    ),
    "Product": (
        ("displayOrder", "DisplayOrder", 8, 0),
        ("shared", "Shared", None, None),
        ("name", "Name", None, None),
        ("bCU", "BCU", "BCUType", 0),
        ("reference", "Reference", 15, 0),
        ("orderNo", "OrderNo", None, None),
        ("version", "Version", 15, 0),
        ("type", "Type", "ProductType", 0),
        ("eIBCode", "EibCode", 15, 0),
        ("status", "Status", "Status", 0),
        ("topBitMap", "TopBitMap", None, None),
        ("bottomBitMap", "BottomBitMap", None, None),
        ("pDFFile", "PDFFile", None, None),
        ("pDFPage", "PDFPage", 15, 0),
        ("infoText", "InfoText", 8, 0),
        ("uIPlugin", "UIPlugin", 8, 0),
        ("iconID", "IconID", "IconID", 0),
        ("minMaskVersion", "MinMaskVersion", 14, 0),
        ("minMaskRevision", "MinMaskRevision", 2, 0),
        ("dialogID", "DialogID", "DialogID", 0),
    ),
    "Variable_UnSigned": (("max", "Max", 16, 0), ("min", "Min", 16, 0)),
    "Variable_Signed": (("max", "Max", 9, 0), ("min", "Min", 9, 0)),
    "Variable_Float": (("max", "Max", 11, 0.0), ("min", "Min", 11, 0.0)),
    "Variable_String": (("len", "Length", 15, 0), ("init", "Init", None, None)),
    "Variable_Timer": (
        ("max", "Max", 16, 0),
        ("min", "Min", 16, 0),
        ("step", "Step", 15, 0),
        ("format", "Format", None, None),
    ),
    "Variable_Enum": (("option", "Options", "options", None),),
}
_ENUM_PRIMITIVES = {"AddrAttribute": 7, "ObjectMemoryLocation": 2, "ProductType": 2}


class Definitions:
    def __init__(self, graph: Graph, layout: Layout, culture: str = "") -> None:
        self.graph = graph
        self.layout = layout
        self.culture = culture
        self.products: dict[str, Reference] = {}
        self.holders: dict[str, Reference] = {}

    def enum(self, name: str, number: int) -> Reference:
        return self.graph.object(
            ENUMS + name,
            {"value__": number},
            library=assembly("PDBEnums"),
            types={"value__": _ENUM_PRIMITIVES.get(name, 8)},
            struct_=True,
        )

    def product(self, definition: Definition, values: Values) -> Reference:
        if definition.type_name in self.products:
            return self.products[definition.type_name]
        self.layout.fields(definition, values)
        fields = instance_fields(values.case(definition.methods["Create"]).value)
        if fields is None:
            raise PdbError("Invalid product instance fields")
        base = definition.base_type.removeprefix(PD)
        fields_out: dict[str, Value] = {}
        types: dict[str, int] = {}
        if base == "Timer":
            fields_out.update(
                {
                    "Timer+range": self.layout.text(fields.get("Range"), self.culture),
                    "Timer+factor": self.layout.text(
                        fields.get("Factor"), self.culture
                    ),
                }
            )
            base = "Parameter"
        if base not in _CONTRACTS:
            raise PdbError(f"Unsupported product field contract {definition.base_type}")
        for name, prop, kind, default in _CONTRACTS[base]:
            field_name = base + "+" + name
            raw = fields.get(prop, default)
            if kind is None:
                value: Value = self.layout.text(raw, self.culture)
            elif kind in ("references", "options"):
                if raw is None:
                    value = None
                else:
                    pairs: list[tuple[Value, Value]] = []
                    if not isinstance(raw, tuple):
                        raise PdbError(
                            f"Invalid product list {definition.type_name}.{prop}"
                        )
                    for pair in raw:
                        if not isinstance(pair, tuple) or len(pair) != 2:
                            raise PdbError("Invalid product list entry")
                        key, item = pair
                        if kind == "options":
                            pairs.append(
                                (
                                    self.layout.integer(key, values),
                                    self.layout.text(item, self.culture),
                                )
                            )
                        else:
                            pairs.append(
                                (self.layout.text(key), self.layout.text(item))
                            )
                    table = self.graph.table(pairs)
                    if kind == "options":
                        keys = self.graph.record(table).members["Keys"]
                        assert isinstance(keys, Reference)
                        for index in range(len(pairs)):
                            self.graph.document.primitives[keys.id, index] = 9
                        order = self.graph.array(k for k, _ in pairs)
                        for index in range(len(pairs)):
                            self.graph.document.primitives[order.id, index] = 9
                        value = self.graph.object(
                            ENUMS + "OptionStruct",
                            {"option": self.graph.list(), "hashList": table},
                            library=assembly("PDBEnums"),
                            struct_=True,
                        )
                        options = self.graph.record(
                            self.graph.record(value).members["option"]
                        )
                        self.graph.set(options, "_items", order)
                        self.graph.set(options, "_size", len(pairs))
                        self.graph.set(options, "_version", len(pairs))
                    else:
                        value = self.graph.object(
                            PD + "Referenced",
                            {"referenced": table},
                            library=assembly("ProductData"),
                        )
            elif isinstance(kind, str):
                value = self.enum(kind, self.layout.integer(raw, values))
            else:
                types[field_name] = kind
                if kind == 1:
                    boolean = values.evaluate(raw)
                    if not isinstance(boolean, bool | int) or boolean not in (0, 1):
                        raise PdbError("Invalid boolean product field")
                    value = bool(boolean)
                elif kind == 11:
                    if not isinstance(raw, int | float):
                        raise PdbError("Invalid floating point field")
                    value = float(raw)
                else:
                    number = self.layout.integer(raw, values)
                    value = number
            fields_out[field_name] = value
        identity = fields.get("ItemID")
        if (
            not isinstance(identity, Expression)
            or identity.operation != "guid"
            or not isinstance(identity.arguments[0], str)
        ):
            raise PdbError("Invalid product definition identity")
        fields_out.update(
            {
                "Element+itemID": self.graph.guid(UUID(identity.arguments[0])),
                "Element+exists": False,
                "Element+elementVersion": 1,
            }
        )
        types["Element+elementVersion"] = 15
        result = self.graph.object(
            definition.type_name,
            fields_out,
            library=assembly(
                self.layout.database.assembly_name,
                self.layout.database.assembly_version,
            ),
            types=types,
        )
        self.products[definition.type_name] = result
        return result

    def holder(self, definition: Definition, values: Values) -> Reference:
        if definition.type_name in self.holders:
            return self.holders[definition.type_name]
        base = definition.base_type.removeprefix(PD)
        product = self.product(definition, values)
        fields: dict[str, Value]
        if base.startswith("Variable_"):
            fields = {"pDBVariable": product}
        else:
            field_name, type_name = {
                "Product": ("product", "typeName"),
                "Application": ("application", "typeNameApplication"),
                "Channel": ("channel", "typeNameChannel"),
                "Parameter": ("parameter", "typeName"),
                "Timer": ("parameter", "typeName"),
                "ProdObject": ("prodObject", "typeName"),
            }[base]
            fields = {
                field_name: product,
                type_name: definition.type_name.removeprefix(PRODUCTS),
            }
            if base == "Application":
                fields["version"] = 1
            elif base == "Timer":
                fields = {
                    "timer": product,
                    "Parameter+parameter": product,
                    "Parameter+typeName": fields["typeName"],
                }
        result = self.graph.object(
            PERSISTENCE + base, fields, library=assembly("PrjPersistence")
        )
        self.holders[definition.type_name] = result
        return result

    def value_list(self, parameters: Mapping[str, int | None]) -> Reference:
        pairs = tuple(parameters.items())
        table = self.graph.table(pairs)
        array = self.graph.record(table).members["Values"]
        assert isinstance(array, Reference)
        for index, (_, value) in enumerate(pairs):
            if value is not None:
                self.graph.document.primitives[array.id, index] = 9
        return self.graph.object(
            PD + "ParameterValueList",
            {"paramList": table},
            library=assembly("ProductData"),
        )
