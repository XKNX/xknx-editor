"""Construct project instances with separate type and instance identities."""

from __future__ import annotations

from collections.abc import Iterable, Mapping

from xknxeditor.vendor.powertool.nrbf import Record, Reference, Value

from .definitions import PERSISTENCE, PRODUCTS, Definitions, assembly
from .graph import Graph
from .pdb.evaluation import Values
from .pdb.layout import Channel, Device, Layout, Parameter
from .pdb.model import Definition, PdbError


class Instances:
    def __init__(self, graph: Graph, layout: Layout, culture: str = "") -> None:
        self.graph = graph
        self.layout = layout
        self.definitions = Definitions(graph, layout, culture)
        self.culture = culture
        self.created: dict[str, list[Reference]] = {}

    def data(
        self, *, dirty: bool = False, exists: bool = False, plugin: bool = False
    ) -> dict[str, Value]:
        return {
            "itemID": self.graph.guid(),
            "isDirty": dirty,
            "isNew": True,
            "exists": exists,
            "isDeleted": False,
            "bNew": False,
            "deleted": False,
            "isCopyOf": False,
            "plugIn": plugin,
        }

    def object(
        self,
        name: str,
        fields: Mapping[str, Value],
        *,
        types: Mapping[str, int] | None = None,
    ) -> Reference:
        reference = self.graph.object(
            PERSISTENCE + name, fields, library=assembly("PrjPersistence"), types=types
        )
        self.created.setdefault(name, []).append(reference)
        return reference

    def set(self, reference: Reference, **fields: Value) -> None:
        record = self.graph.record(reference)
        for name, value in fields.items():
            self.graph.set(record, name, value)

    def collection(
        self, name: str, parent: Reference, items: Iterable[Value] = ()
    ) -> Reference:
        fields: dict[str, Value] = {
            "parent": parent,
            "ar": self.graph.list(items),
            "con": None,
        }
        if name == "Devices":
            fields.update(referenceCount=0, referenceCountCoupler=0)
        elif name == "Actions":
            fields["secondParent"] = None
        return self.object(
            name, fields, types={"referenceCount": 15, "referenceCountCoupler": 15}
        )

    def condition_values(
        self, definition: Definition, values: Mapping[str, int], context: Values
    ) -> Reference:
        method = definition.methods.get("get_ParametersUsedInConditions")
        names = context.result(method) if method else ()
        if not isinstance(names, tuple) or not all(isinstance(n, str) for n in names):
            raise PdbError("Invalid condition parameter names")
        result: dict[str, int | None] = {}
        for name in names:
            assert isinstance(name, str)
            result[name] = values.get(name)
        return self.definitions.value_list(result)

    def parameters(
        self, items: tuple[Parameter, ...], parent: Reference, context: Values
    ) -> Reference:
        references: list[Reference] = []
        parent_kind = self.graph.record(parent).type_name.removeprefix(PERSISTENCE)
        parent_field = {
            "Device": "device",
            "PrjChannel": "prjChannel",
            "PrjParameter": "prjParameter",
        }[parent_kind]
        for item in items:
            definition = self.layout.definition(item.type_name)
            holder = self.definitions.holder(definition, context)
            variable = self.layout.database.variable_for(definition)
            if variable is not None and not variable.base_type.endswith(
                ".Variable_Bitmap"
            ):
                self.definitions.holder(variable, context)
            parameter = self.object(
                "PrjParameter",
                {
                    **self.data(),
                    "serializeAll": True,
                    "device": None,
                    "prjChannel": None,
                    "prjParameter": None,
                    "parameter": holder,
                    "prjParameters": None,
                    "paramValue": item.raw,
                    "valueSet": True,
                    "fullTypeName": item.type_name,
                    "typeName": item.type_name.removeprefix(PRODUCTS),
                    "stringValue": None,
                    "stringValueInitialized": False,
                    "floatValue": 0.0,
                    "floatValueInitialized": False,
                },
                types={"paramValue": 9, "floatValue": 11},
            )
            self.set(
                parameter,
                **{parent_field: parent},
                prjParameters=self.parameters(item.children, parameter, context),
            )
            references.append(parameter)
        return self.collection("PrjParameters", parent, references)

    def object_instance(
        self, name: str, channel: Reference, context: Values
    ) -> Reference:
        definition = self.layout.definition(name)
        product = self.layout.fields(definition, context)
        fields = {
            **self.data(exists=True),
            "prjChannel": channel,
            "serializeAll": True,
            "type": self.definitions.enum("ObjectType", 0),
            "prodObject": self.definitions.holder(definition, context),
            "serializeFlat": False,
            **dict.fromkeys(
                (
                    "isSend",
                    "isReceive",
                    "communication",
                    "read",
                    "receive",
                    "stateRequest",
                ),
                False,
            ),
            **dict.fromkeys(
                (
                    n + "Initialized"
                    for n in (
                        "isSend",
                        "isReceive",
                        "communication",
                        "read",
                        "receive",
                        "stateRequest",
                    )
                ),
                False,
            ),
            "position": self.layout.integer(product.get("Position", 0), context),
            "channel": None,
            "associations": None,
        }
        result = self.object("CommunicationObject", fields)
        self.set(result, associations=self.collection("Associations", result))
        return result

    def channel(
        self,
        item: Channel,
        device: Reference,
        global_: Mapping[str, int],
        parent: Reference | None = None,
    ) -> Reference:
        definition = self.layout.definition(item.type_name)
        app_definition = self.layout.definition(item.application)
        defaults = self.layout.parameter_defaults(item.application, global_)
        context = Values(defaults, global_, self.layout.shared)
        global_values = Values(global_=global_, shared=self.layout.shared)
        fields = self.layout.fields(definition, global_values)
        app_fields = self.layout.fields(app_definition, context)
        name = self.layout.text(fields.get("Name"), self.culture)
        channel = self.object(
            "PrjChannel",
            {
                **self.data(dirty=True, exists=True),
                "prjChannel": parent,
                "prjChannels": None,
                "applications": None,
                "prjApplication": None,
                "channelTextItem": name,
                "dchannelTextItem": self.layout.text(fields.get("DName"), self.culture),
                "applicationTextItem": self.layout.text(
                    app_fields.get("Name"), self.culture
                ),
                "fullTypeName": item.type_name,
                "typeName": item.type_name.removeprefix(PRODUCTS),
                "name": name,
                "number": self.layout.integer(fields.get("Num", 0), global_values),
                "wasSet": True,
                "setVisible": False,
                "visible": False,
                "isHidden": False,
                "parameterValueList": self.condition_values(
                    app_definition, defaults, context
                ),
                "serializeAll": True,
                "device": device,
                "channel": self.definitions.holder(definition, global_values),
            },
            types={"number": 15},
        )
        allowed = self.layout.applications(definition, global_values)
        application = self.object(
            "PrjApplication",
            {
                **self.data(),
                "prjParameters": self.parameters(item.parameters, channel, context),
                "communicationObjects": self.collection(
                    "CommunicationObjects",
                    channel,
                    (self.object_instance(n, channel, context) for n in item.objects),
                ),
                "prjChannel": channel,
                "application": self.definitions.holder(app_definition, context),
                "displayOrder": 0,
                "version": 1,
                "typeInitialized": True,
                "type": self.definitions.enum("AppType", item.application_type),
            },
        )
        applications = self.object(
            "Applications",
            {
                "ArrayList+_items": self.graph.array(
                    self.definitions.holder(a, global_values) for a in allowed
                ),
                "ArrayList+_size": len(allowed),
                "ArrayList+_version": len(allowed),
            },
        )
        self.set(
            channel,
            applications=applications,
            prjApplication=application,
            prjChannels=self.collection(
                "PrjChannels",
                channel,
                (self.channel(c, device, global_, channel) for c in item.children),
            ),
        )
        return channel

    def device(self, item: Device, room: Reference) -> Reference:
        definition = self.layout.definition(item.type_name)
        defaults = self.layout.parameter_defaults(item.type_name, {}, product=True)
        context = Values(global_=defaults, shared=self.layout.shared)
        product = self.definitions.product(definition, context)
        fields = self.layout.fields(definition, context)
        device = self.object(
            "Device",
            {
                **self.data(dirty=True, plugin=True),
                "serializeAll": True,
                "prjChannels": None,
                "prjParameters": None,
                "room": room,
                "product": self.definitions.holder(definition, context),
                "productTypeName": item.type_name.removeprefix(PRODUCTS),
                "physAddr": item.logical_address,
                "addressProgrammed": False,
                "applicationProgrammed": False,
                "repeaterProgrammed": False,
                "installationPlace": None,
                "projectedImage": None,
                "loadedImage": None,
                "productGuid": self.graph.record(product).members["Element+itemID"],
                "allowCallOfParametersChanged": True,
                "allowCallOfParametersChangedBL": False,
                "globalInit": False,
                "minFreeAssociations": 0,
                "parameterValueList": self.condition_values(
                    definition, defaults, context
                ),
                "displayOrder": item.display_order,
                "textItem": self.layout.text(fields.get("Name"), self.culture),
            },
        )
        self.set(
            device,
            prjChannels=self.collection(
                "PrjChannels",
                device,
                (self.channel(c, device, defaults) for c in item.channels),
            ),
            prjParameters=self.parameters(item.parameters, device, context),
        )
        return device

    def records(self, name: str) -> tuple[Record, ...]:
        return tuple(self.graph.record(r) for r in self.created.get(name, ()))
