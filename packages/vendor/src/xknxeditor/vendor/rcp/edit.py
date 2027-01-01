"""Validated native edits and conditional instance reconciliation."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, cast

from xknxeditor.vendor.numbers import (
    float32,
    float32_text,
    in_float32_range,
    parse_decimal,
    parse_integer,
)
from xknxeditor.vendor.powertool.nrbf import Record, Reference, Value

from .blob import RcpError
from .compile_model import InputBuilder
from .definitions import PRODUCTS, Definitions, assembly
from .instances import Instances
from .model import Panel, object_size
from .mutation import invalidate, refresh_caches
from .pdb.evaluation import Values
from .pdb.layout import Channel, Overlay, Parameter
from .pdb.model import Database, Definition
from .profiles import profile_for_code
from .project import Project
from .reader import read_project
from .timing import (
    clock_text,
    duration_text,
    parse_clock,
    parse_duration,
    quantize_duration,
)

_FLAGS = {
    "communication": "communication",
    "read": "read",
    "write": "isReceive",
    "transmit": "isSend",
    "update": "receive",
    "read_on_init": "stateRequest",
}


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    value: str
    choices: tuple[tuple[str, str], ...] = ()
    writable: bool = True
    default: str = ""


class Editor(InputBuilder):
    def __init__(
        self, project: Project, database: Database, *, culture: str = ""
    ) -> None:
        super().__init__(project, database, culture)
        self.instances = Instances(self.graph, self.layout, culture)

    def channel(self, key: str) -> Record:
        matches = [
            channel
            for device in self.devices()
            for channel in self.tree(device, "prjChannels")
            if self.text(channel, "typeName") == key
        ]
        if len(matches) != 1:
            raise RcpError(f"Unknown or ambiguous channel: {key}")
        return matches[0]

    def device_of(self, channel: Record) -> Record:
        seen: set[int] = set()
        while id(channel) not in seen and len(seen) < 64:
            seen.add(id(channel))
            device = self.member(channel, "device")
            if device is not None:
                return self.graph.record(device)
            channel = self.graph.record(self.member(channel, "prjChannel"))
        raise RcpError("Invalid channel parent chain")

    def context(self, channel: Record) -> tuple[Record, Definition, Values]:
        device = self.device_of(channel)
        product = PRODUCTS + self.text(device, "productTypeName")
        global_values = self.raw_values(device, product)
        application = self.graph.record(self.member(channel, "prjApplication"))
        name = PRODUCTS + self.text(application, "application", "typeNameApplication")
        defaults = self.layout.parameter_defaults(name, global_values)
        return (
            application,
            self.layout.definition(name),
            Values(
                Overlay(self.raw_values(application, name), defaults),
                global_values,
                self.layout.shared,
            ),
        )

    def object_types(self, channel: Record) -> dict[str, int]:
        """The types of ``channel``'s group objects by key, from the current parameters."""
        application, _, context = self.context(channel)
        return {
            key: self._object_type(key, context)
            for key in (
                self.text(o, "prodObject", "typeName")
                for o in self.collection(application, "communicationObjects")
            )
        }

    def _object_type(self, key: str, context: Values) -> int:
        definition = self.layout.definition(PRODUCTS + key)
        return self.layout.integer(
            self.layout.property(definition, "Type", context), context
        )

    def panel(self) -> Panel:
        """The panel with the current types of its group objects."""
        return read_project(self.project.document, self.object_types)

    def applications(self, channel: Record) -> tuple[tuple[str, str], ...]:
        _, _, context = self.context(channel)
        return tuple(
            (
                definition.type_name.removeprefix(PRODUCTS),
                self.layout.text(
                    self.layout.fields(definition, context).get("Name"), self.culture
                )
                or definition.type_name.removeprefix(PRODUCTS),
            )
            for definition in self.layout.applications(
                self.layout.definition(self.text(channel, "fullTypeName")), context
            )
        )

    def _parameter(
        self, channel: Record, key: str
    ) -> tuple[Record, Definition, Values]:
        application, definition, context = self.context(channel)
        name = definition.type_name + "+" + key
        matches = [
            p
            for p in self.tree(application, "prjParameters")
            if self.text(p, "fullTypeName") == name
        ]
        if len(matches) != 1:
            raise RcpError(f"Unknown or unavailable parameter: {key}")
        return matches[0], self.layout.definition(name), context

    def field(self, channel: Record, key: str) -> Field:
        parameter, definition, context = self._parameter(channel, key)
        fields = self.layout.fields(definition, context)
        kind = self.layout.integer(
            self.layout.property(definition, "Type", context), context
        )
        variable = self.layout.database.variable_for(definition)
        choices: list[tuple[str, str]] = []
        if variable is not None and variable.base_type.endswith(".Variable_Enum"):
            options = self.layout.fields(variable, context).get("Options")
            if not isinstance(options, tuple):
                raise RcpError(f"Invalid parameter choices: {key}")
            for option in options:
                if not isinstance(option, tuple) or len(option) != 2:
                    raise RcpError(f"Invalid parameter choice: {key}")
                choices.append(
                    (
                        str(self.layout.integer(option[0], context)),
                        self.layout.text(option[1], self.culture) or "",
                    )
                )
        images = (
            self.layout.fields(variable, context).get("ImageList")
            if variable is not None
            else None
        )
        # A manufacturer bitmap (SubType 2) refers to the project's user symbols instead.
        if (
            kind == 20
            and isinstance(images, tuple)
            and self.layout.integer(fields.get("SubType", 0), context) != 2
        ):
            for image in images:
                if not isinstance(image, tuple) or len(image) != 2:
                    raise RcpError(f"Invalid parameter symbol: {key}")
                index, name = image
                choices.append((str(index), str(name).rsplit(".", 2)[-2]))
        mask = self.layout.integer(fields.get("Mask", 0), context)
        shift = self.layout.integer(fields.get("Shift", 0), context)
        units = (
            self._timer(channel, definition, context)[0] if kind in (12, 13, 14) else ()
        )

        def shown(raw: int, text: object, number: object) -> str:
            value = str((raw & mask) >> shift)
            if kind in (12, 13, 14):
                encoded = int(value)
                if encoded >> 8 >= len(units):
                    raise RcpError("Stored timer range is unavailable")
                return duration_text(units[encoded >> 8] * (encoded & 255))
            if kind == 17:
                return clock_text(int(value))
            if kind == 9:
                size = self.layout.integer(fields.get("Size", 0), context) * 8
                if size not in (8, 16, 32, 64):
                    raise RcpError("Invalid signed parameter size")
                signed = raw & ((1 << size) - 1)
                return str(
                    signed - (1 << size) if signed & (1 << (size - 1)) else signed
                )
            if kind in (11, 22, 24, 25):
                return text if isinstance(text, str) else ""
            if kind == 18:
                return (
                    float32_text(number)
                    if isinstance(number, int | float)
                    else str(number)
                )
            return value

        text = self.layout.text(fields.get("StringValue"), self.culture)
        number = fields.get("FloatValue", 0.0)
        return Field(
            key,
            self.layout.text(fields.get("Text"), self.culture) or key,
            shown(
                self.number(parameter, "paramValue"),
                self.member(parameter, "stringValue")
                if self.member(parameter, "stringValueInitialized")
                else text,
                self.member(parameter, "floatValue")
                if self.member(parameter, "floatValueInitialized")
                else number,
            ),
            tuple(choices),
            kind in (8, 9, 10, 11, 12, 13, 14, 17, 18, 22, 23, 24, 25, 26)
            or (kind == 20 and bool(choices)),
            shown(self.layout.integer(fields.get("Init", 0), context), text, number),
        )

    def _timer(
        self, channel: Record, definition: Definition, context: Values
    ) -> tuple[tuple[int, ...], int, int, Record, Record]:
        fields = self.layout.fields(definition, context)
        keys = fields.get("Range"), fields.get("Factor")
        if not all(isinstance(key, str) for key in keys):
            raise RcpError("Timer has no range or factor parameter")
        range_record, range_definition, _ = self._parameter(channel, str(keys[0]))
        factor_record, factor_definition, _ = self._parameter(channel, str(keys[1]))
        range_variable = self.layout.database.variable_for(range_definition)
        factor_variable = self.layout.database.variable_for(factor_definition)
        if range_variable is None or factor_variable is None:
            raise RcpError("Timer range or factor variable is unavailable")
        options = self.layout.fields(range_variable, context).get("Options")
        bounds = self.layout.fields(factor_variable, context)
        if not isinstance(options, tuple) or any(
            not isinstance(o, tuple) or len(o) != 2 for o in options
        ):
            raise RcpError("Invalid timer range options")
        units = tuple(
            self.layout.integer(o[0], context) for o in options if isinstance(o, tuple)
        )
        return (
            units,
            self.layout.integer(bounds.get("Min"), context),
            self.layout.integer(bounds.get("Max"), context),
            range_record,
            factor_record,
        )

    def _set_parameter(self, channel: Record, key: str, value: str) -> None:
        parameter, definition, context = self._parameter(channel, key)
        info = self.field(channel, key)
        if not info.writable:
            raise RcpError(f"Parameter type is not editable: {key}")
        if info.value == value:
            return
        fields = self.layout.fields(definition, context)
        kind = self.layout.integer(
            self.layout.property(definition, "Type", context), context
        )
        variable = self.layout.database.variable_for(definition)
        bounds = self.layout.fields(variable, context) if variable is not None else {}
        if kind in (11, 22, 24, 25):
            if "\0" in value:
                raise RcpError("Text cannot contain a zero character")
            maximum = bounds.get("Length")
            if maximum is not None:
                capacity = self.layout.integer(maximum, context) - 1
                if kind in (11, 24, 25) and self.number(self.project.root, "code") > 6:
                    capacity //= 3
                if len(value.encode("utf-16-le")) // 2 > capacity:
                    raise RcpError(f"Text exceeds the allowed length: {key}")
            encoding = profile_for_code(self.number(self.project.root, "code")).encoding
            if kind in (11, 24) and encoding is not None:
                try:
                    value.encode(encoding)
                except UnicodeEncodeError:
                    raise RcpError(
                        f"The panel cannot show a character of this text: {key}"
                    ) from None
            self.graph.set(parameter, "stringValue", value)
            self.graph.set(parameter, "stringValueInitialized", True)
        else:
            number = (
                float(parse_decimal(value))
                if kind == 18
                else parse_duration(value)
                if kind in (12, 13, 14)
                else parse_clock(value)
                if kind == 17
                else parse_integer(value)
            )
            if info.choices and value not in dict(info.choices):
                raise RcpError(f"Value is not an allowed choice: {key}")
            self._check_range(key, kind, number, bounds, context)
            if kind == 18:
                number = float32(number)
                if number == float32(float(info.value)):
                    return
                self.graph.set(parameter, "floatValue", number)
                self.graph.set(parameter, "floatValueInitialized", True)
            else:
                assert isinstance(number, int)
                if kind in (12, 13, 14):
                    if duration_text(number) == info.value:
                        return
                    units, minimum, maximum, range_record, factor_record = self._timer(
                        channel, definition, context
                    )
                    index, factor = quantize_duration(number, units, minimum, maximum)
                    number = index << 8 | factor
                    for record, raw_value in (
                        (range_record, index),
                        (factor_record, factor),
                    ):
                        self.graph.set(record, "paramValue", raw_value)
                        self.graph.set(record, "valueSet", True)
                        self.graph.set(record, "isDirty", True)
                mask = self.layout.integer(fields.get("Mask", 0), context)
                shift = self.layout.integer(fields.get("Shift", 0), context)
                if not 0 <= shift < 64:
                    raise RcpError("Invalid parameter shift")
                if kind == 9:
                    bits = self.layout.integer(fields.get("Size", 0), context) * 8
                    if not -(1 << (bits - 1)) <= number < 1 << (bits - 1):
                        raise RcpError("Signed parameter value does not fit")
                    raw = number
                else:
                    if number < 0 or (number << shift) & ~mask:
                        raise RcpError("Parameter value does not fit its mask")
                    raw = (self.number(parameter, "paramValue") & ~mask) | (
                        number << shift
                    )
                    if raw >= 1 << 63:
                        raw -= 1 << 64
                self.graph.set(parameter, "paramValue", raw)
                self.graph.set(parameter, "valueSet", True)
        self.graph.set(parameter, "isDirty", True)
        if definition.type_name in self.layout.shared:
            self.layout.shared[definition.type_name] = self.number(
                parameter, "paramValue"
            )
        if kind not in (11, 18, 22, 24, 25):
            self.reconcile(
                target=None
                if definition.type_name in self.layout.shared
                else self.text(channel, "fullTypeName")
            )

    @staticmethod
    def _check_range(
        key: str,
        kind: int,
        number: float,
        bounds: Mapping[str, Any],
        context: Values,
    ) -> None:
        low, high = (context.evaluate(bounds.get(bound)) for bound in ("Min", "Max"))
        least = low if isinstance(low, int | float) else -math.inf
        most = high if isinstance(high, int | float) else math.inf
        if (
            in_float32_range(number, least, most)
            if kind == 18
            else least <= number <= most
        ):
            return

        def shown(limit: float) -> str:
            if kind == 18:
                return float32_text(limit)
            if kind in (12, 13, 14):
                return duration_text(int(limit))
            return clock_text(int(limit)) if kind == 17 else str(limit)

        allowed = " and ".join(
            f"{word} {shown(limit)}"
            for word, limit in (("at least", least), ("at most", most))
            if math.isfinite(limit)
        )
        raise RcpError(
            f"Value is outside the allowed range: {key}"
            + (f" must be {allowed}" if allowed else "")
        )

    def _object(self, channel: Record, key: str) -> Record:
        application, _, _ = self.context(channel)
        matches = [
            o
            for o in self.collection(application, "communicationObjects")
            if self.text(o, "prodObject", "typeName") == key
        ]
        if len(matches) != 1:
            raise RcpError(f"Unknown or unavailable object: {key}")
        return matches[0]

    def links(
        self, channel: Record, key: str, links: Sequence[Mapping[str, Any]]
    ) -> None:
        obj = self._object(channel, key)
        _, _, context = self.context(channel)
        fields = self.layout.fields(self.layout.definition(PRODUCTS + key), context)
        kind = self._object_type(key, context)
        if object_size(kind) is None:
            raise RcpError("Object size is not known")
        if fields.get("IsSingleGroup") and len(links) > 1:
            raise RcpError("This object permits only one group address")
        if len(links) > 65535:
            raise RcpError("Too many object links")
        identities: set[tuple[bool, int]] = set()
        sending = 0
        for link in links:
            address, internal = link.get("address"), link.get("internal", False)
            send, speaker = link.get("sending", False), link.get("group_speaker", False)
            if (
                type(internal) is not bool
                or type(send) is not bool
                or type(speaker) is not bool
                or type(address) is not int
            ):
                raise RcpError("Invalid address or link flags")
            if not 1 <= address <= (32767 if internal else 0xF7FF):
                raise RcpError("Group address is outside the allowed range")
            identity = (internal, address)
            if identity in identities:
                raise RcpError("Duplicate object link")
            identities.add(identity)
            sending += send
            if sending > 1:
                raise RcpError("Only one address can send for an object")
            if "name" in link and (
                not isinstance(link["name"], str) or "\0" in link["name"]
            ):
                raise RcpError("Invalid address name")
            if "external_id" in link and not isinstance(link["external_id"], str):
                raise RcpError("External identity must be text")
        device = self.device_of(channel)
        room = self.graph.record(self.member(device, "room"))
        project = self.graph.record(
            self.member(self.project.root, "project", "persObject")
        )
        actions: dict[tuple[bool, int], Record] = {}
        for action in (
            *self.collection(project, "actions"),
            *self.collection(room, "actions"),
        ):
            identity = (
                bool(self.member(action, "internalAddress")),
                self.number(action, "groupAddress"),
            )
            if identity in actions and actions[identity] is not action:
                raise RcpError("Ambiguous native group address")
            actions[identity] = action
        previous = {
            (
                bool(self.member(a, "action", "internalAddress")),
                self.number(a, "action", "groupAddress"),
            ): a
            for a in self.collection(obj, "associations")
        }
        associations: list[Reference] = []
        for index, link in enumerate(links):
            address, internal = link["address"], link.get("internal", False)
            action = actions.get((internal, address))
            if action is None:
                reference = self.instances.object(
                    "Action",
                    {
                        **self.instances.data(dirty=True, exists=True),
                        "name": link.get("name", ""),
                        "groupAddress": address,
                        "serializeAll": True,
                        "serializeFlat": False,
                        "objectType": kind,
                        "internalAddress": internal,
                        "function": None,
                        "room": self.graph.reference(room),
                        "associations": None,
                        "displayOrder": len(actions),
                        "externalGroupAddressID": link.get("external_id"),
                    },
                )
                action = self.graph.record(reference)
                self.graph.set(
                    action,
                    "associations",
                    self.instances.collection("Associations", reference),
                )
                actions[internal, address] = action
                for owner in (project, room):
                    self._replace(
                        owner,
                        "actions",
                        [
                            *(
                                self.graph.reference(a)
                                for a in self.collection(owner, "actions")
                            ),
                            reference,
                        ],
                    )
            elif object_size(self.number(action, "objectType")) != object_size(kind):
                raise RcpError("Linked object sizes do not match")
            for key, field in (
                ("name", "name"),
                ("external_id", "externalGroupAddressID"),
            ):
                if key in link:
                    self.graph.set(action, field, link[key])
            association = previous.pop((internal, address), None)
            if association is None:
                reference = self.instances.object(
                    "Association",
                    {
                        **self.instances.data(dirty=True, exists=True),
                        "displayOrder": index,
                        "serializeAll": True,
                        "isFromAnotherRoom": False,
                        "action": self.graph.reference(action),
                        "send": link.get("sending", False),
                        "groupSpeaker": link.get("group_speaker", False),
                        "communicationObject": self.graph.reference(obj),
                    },
                )
                association = self.graph.record(reference)
                self._replace(
                    action,
                    "associations",
                    [
                        *(
                            self.graph.reference(a)
                            for a in self.collection(action, "associations")
                        ),
                        reference,
                    ],
                )
            else:
                self.graph.set(association, "send", link.get("sending", False))
                self.graph.set(association, "displayOrder", index)
                if "group_speaker" in link:
                    self.graph.set(association, "groupSpeaker", link["group_speaker"])
            associations.append(self.graph.reference(association))
            if internal:
                self._internal_address(action)
        for association in previous.values():
            action = self.graph.record(self.member(association, "action"))
            self._replace(
                action,
                "associations",
                [
                    self.graph.reference(a)
                    for a in self.collection(action, "associations")
                    if a is not association
                ],
            )
        self._replace(obj, "associations", associations)
        self._refresh_caches()

    def _internal_address(self, action: Record) -> None:
        address = self.number(action, "groupAddress")
        collection = self.graph.record(
            self.member(self.project.root, "internalAddresses")
        )
        for item in self.collection(self.project.root, "internalAddresses"):
            if self.number(item, "address") == address:
                self.graph.set(item, "name", self.text(action, "name"))
                return
        size = {
            "1 Bit": 0,
            "2 Bit": 1,
            "4 Bit": 3,
            "1 Byte": 7,
            "2 Bytes": 8,
            "3 Bytes": 9,
            "4 Bytes": 10,
            "14 Bytes": 14,
        }[object_size(self.number(action, "objectType")) or ""]
        reference = self.graph.object(
            "BJE.rcp.RCPData.InternalAddress",
            {
                "objectSize": size,
                "objectType": self.number(action, "objectType"),
                "address": address,
                "name": self.text(action, "name"),
            },
            library=assembly("RCPData", "1.3.447.0"),
            types={"objectSize": 15, "address": 15},
        )
        self.graph.replace_items(
            collection, [*self.graph.items(self.graph.reference(collection)), reference]
        )

    def apply(self, edits: Sequence[Mapping[str, Any]]) -> None:
        if not 1 <= len(edits) <= 1000 or any(
            not isinstance(edit, Mapping) for edit in cast(Sequence[object], edits)
        ):
            raise RcpError("Provide between 1 and 1000 edit objects")
        for edit in edits:
            action = edit.get("action")
            key = edit.get("channel")
            if not isinstance(key, str):
                raise RcpError("An edit requires a channel key")
            channel = self.channel(key)
            if action == "parameter":
                parameter, value = edit.get("parameter"), edit.get("value")
                if not isinstance(parameter, str) or not isinstance(value, str):
                    raise RcpError(
                        "Parameter edits require a parameter key and a string value"
                    )
                self._set_parameter(channel, parameter, value)
            elif action == "application":
                name = edit.get("application")
                if not isinstance(name, str) or name not in dict(
                    self.applications(channel)
                ):
                    raise RcpError("Application is not allowed in this slot")
                current = self.text(
                    self.member(channel, "prjApplication"),
                    "application",
                    "typeNameApplication",
                )
                if name != current:
                    self.reconcile(
                        {self.text(channel, "fullTypeName"): PRODUCTS + name},
                        target=self.text(channel, "fullTypeName"),
                    )
            elif action == "name":
                name = edit.get("name")
                if not isinstance(name, str) or "\0" in name or len(name) > 1024:
                    raise RcpError("Invalid channel name")
                if self.text(channel, "name") != name:
                    self.graph.set(channel, "name", name)
                    self.graph.set(channel, "isDirty", True)
                    # Version 2 projects keep no channel name list.
                    names = self.collection(
                        self.project.root.members.get("channelNameList")
                    )
                    index = self.number(channel, "number")
                    if 0 <= index < len(names):
                        self.graph.set(
                            names[index], "name", self.text(channel, "channelTextItem")
                        )
                        self.graph.set(names[index], "newName", name)
            elif action == "links":
                object_key, links = edit.get("object"), edit.get("links")
                if (
                    not isinstance(object_key, str)
                    or not isinstance(links, list)
                    or any(
                        not isinstance(link, dict) for link in cast(list[Any], links)
                    )
                ):
                    raise RcpError(
                        "Link edits require an object key and a list of links"
                    )
                self.links(channel, object_key, cast(list[dict[str, Any]], links))
            elif action == "flags":
                key = edit.get("object")
                flags = edit.get("flags")
                if not isinstance(key, str) or not isinstance(flags, dict) or not flags:
                    raise RcpError("Flag edits require an object key and flags")
                obj = self._object(channel, key)
                for flag, value in cast(dict[str, Any], flags).items():
                    if flag not in _FLAGS or type(value) is not bool:
                        raise RcpError("Unknown object flag or non-boolean value")
                    self.graph.set(obj, _FLAGS[flag], value)
                    self.graph.set(obj, _FLAGS[flag] + "Initialized", True)
                    self.graph.set(obj, "isDirty", True)
            else:
                raise RcpError(f"Unknown edit action: {action}")
        if self.project.changed:
            self._invalidate()

    def _replace(self, owner: Record, field: str, values: Sequence[Reference]) -> None:
        collection = self.member(owner, field)
        if collection is None:
            if values:
                self.graph.set(
                    owner,
                    field,
                    self.instances.collection(
                        field[0].upper() + field[1:],
                        self.graph.reference(owner),
                        values,
                    ),
                )
        elif self.graph.items(collection) != list(values):
            self.graph.replace_items(self.graph.record(collection), values)

    def _parameters(
        self,
        owner: Record,
        parent: Reference,
        expected: tuple[Parameter, ...],
        context: Values,
    ) -> None:
        previous = {
            self.text(p, "fullTypeName"): p
            for p in self.collection(owner, "prjParameters")
        }
        result: list[Reference] = []
        for item in expected:
            parameter = previous.get(item.type_name)
            if parameter is None:
                collection = self.instances.parameters((item,), parent, context)
                result.extend(
                    self.graph.reference(self.graph.record(v))
                    for v in self.graph.items(collection)
                )
                continue
            result.append(self.graph.reference(parameter))
            self.graph.set(
                parameter,
                "parameter",
                self.instances.definitions.holder(
                    self.layout.definition(item.type_name), context
                ),
            )
            self._parameters(
                parameter, self.graph.reference(parameter), item.children, context
            )
        self._replace(owner, "prjParameters", result)

    def _channel(
        self, channel: Record, expected: Channel, global_values: Mapping[str, int]
    ) -> None:
        application = self.graph.record(self.member(channel, "prjApplication"))
        previous = PRODUCTS + self.text(
            application, "application", "typeNameApplication"
        )
        defaults = self.layout.parameter_defaults(expected.application, global_values)
        values = Values(
            Overlay(
                self.raw_values(application, expected.application)
                if previous == expected.application
                else {},
                defaults,
            ),
            global_values,
            self.layout.shared,
        )
        definition = self.layout.definition(expected.application)
        if previous != expected.application:
            for obj in self.collection(application, "communicationObjects"):
                self._drop_links(obj)
            temporary = self.instances.channel(
                expected,
                self.graph.reference(self.device_of(channel)),
                global_values,
            )
            replacement = self.graph.record(self.member(temporary, "prjApplication"))
            self.graph.set(channel, "prjApplication", self.graph.reference(replacement))
            self.graph.set(replacement, "prjChannel", self.graph.reference(channel))
            application = replacement
            for parameter in self.collection(application, "prjParameters"):
                self.graph.set(parameter, "prjChannel", self.graph.reference(channel))
            for obj in self.collection(application, "communicationObjects"):
                self.graph.set(obj, "prjChannel", self.graph.reference(channel))
        # Older projects keep no type; it is then the application's own.
        if "typeInitialized" in application.members:
            self.graph.set(
                application,
                "type",
                self.instances.definitions.enum("AppType", expected.application_type),
            )
            self.graph.set(application, "typeInitialized", True)
        self.graph.set(
            channel,
            "applicationTextItem",
            self.layout.text(
                self.layout.fields(definition, values).get("Name"), self.culture
            ),
        )
        self.graph.set(
            channel,
            "parameterValueList",
            self.instances.condition_values(definition, values.local, values),
        )
        self._parameters(
            application, self.graph.reference(channel), expected.parameters, values
        )
        previous_objects = {
            PRODUCTS + self.text(o, "prodObject", "typeName"): o
            for o in self.collection(application, "communicationObjects")
        }
        objects: list[Reference] = []
        for name in expected.objects:
            obj = previous_objects.pop(name, None)
            if obj is not None:
                kind = self._object_type(name.removeprefix(PRODUCTS), values)
                size = object_size(kind)
                # An object without a size of its own takes that of its link.
                if size is not None and kind not in (24, 25, 26, 27, 30):
                    self._drop_links(obj, size)
            objects.append(
                self.graph.reference(obj)
                if obj is not None
                else self.instances.object_instance(
                    name, self.graph.reference(channel), values
                )
            )
        for obj in previous_objects.values():
            self._drop_links(obj)
        self._replace(application, "communicationObjects", objects)
        self._channels(channel, expected.children, global_values)

    def _channels(
        self,
        parent: Record,
        expected: tuple[Channel, ...],
        global_values: Mapping[str, int],
    ) -> None:
        previous = {
            self.text(c, "fullTypeName"): c
            for c in self.collection(parent, "prjChannels")
        }
        device = (
            parent if parent.type_name.endswith(".Device") else self.device_of(parent)
        )
        result: list[Reference] = []
        for item in expected:
            channel = previous.pop(item.type_name, None)
            if channel is None:
                reference = self.instances.channel(
                    item,
                    self.graph.reference(device),
                    global_values,
                    None if parent is device else self.graph.reference(parent),
                )
                channel = self.graph.record(reference)
            self._channel(channel, item, global_values)
            result.append(self.graph.reference(channel))
        for channel in previous.values():
            for descendant in (channel, *self.tree(channel, "prjChannels")):
                for obj in self.collection(
                    self.member(descendant, "prjApplication"), "communicationObjects"
                ):
                    self._drop_links(obj)
        self._replace(parent, "prjChannels", result)

    def _drop_links(self, obj: Record, size: str | None = None) -> None:
        """Drop ``obj``'s links, or with ``size`` those to group addresses of another size."""
        kept: list[Reference] = []
        for association in self.collection(obj, "associations"):
            action = self.graph.record(self.member(association, "action"))
            if (
                size is not None
                and object_size(self.number(action, "objectType")) == size
            ):
                kept.append(self.graph.reference(association))
                continue
            self._replace(
                action,
                "associations",
                [
                    self.graph.reference(a)
                    for a in self.collection(action, "associations")
                    if a is not association
                ],
            )
        self._replace(obj, "associations", kept)

    def reconcile(
        self, selections: Mapping[str, str] | None = None, *, target: str | None = None
    ) -> None:
        self.instances.definitions = Definitions(self.graph, self.layout, self.culture)
        for device in self.devices():
            scope = (
                next(
                    (
                        c
                        for c in self.tree(device, "prjChannels")
                        if self.text(c, "fullTypeName") == target
                    ),
                    None,
                )
                if target is not None
                else None
            )
            if target is not None and scope is None:
                continue
            product = self.layout.definition(
                PRODUCTS + self.text(device, "productTypeName")
            )
            global_values = Overlay(
                self.raw_values(device, product.type_name),
                self.layout.parameter_defaults(product.type_name, {}, product=True),
            )
            context = Values(global_=global_values, shared=self.layout.shared)
            selected: dict[str, str] = {}
            parameters: dict[str, dict[str, int]] = {}
            for channel in self.tree(device, "prjChannels"):
                application, definition, _ = self.context(channel)
                key = self.text(channel, "fullTypeName")
                selected[key] = definition.type_name
                parameters[key] = {
                    self.text(p, "fullTypeName"): self.number(p, "paramValue")
                    for p in self.tree(application, "prjParameters")
                }
            selected.update(selections or {})
            if scope is not None:
                expected_channel = self.layout.channel(
                    self.layout.definition(target or ""),
                    global_values,
                    selected=selected,
                    parameters=parameters,
                )
                self._channel(scope, expected_channel, global_values)
                continue
            expected = tuple(
                self.layout.channel(
                    d, global_values, selected=selected, parameters=parameters
                )
                for d in self.layout.children(product, "channel", context)
            )
            self._channels(device, expected, global_values)
        self._refresh_products()
        self._refresh_caches()

    def _refresh_products(self) -> None:
        project = self.graph.record(
            self.member(self.project.root, "project", "persObject")
        )
        factory = self.graph.record(self.member(project, "productFactory"))
        table = self.graph.record(self.member(factory, "elements"))
        keys, values = (
            self.graph.items(table.members["Keys"]),
            self.graph.items(table.members["Values"]),
        )

        def identity(value: Value) -> tuple[object, ...]:
            resolved = self.graph.resolve(value)
            if isinstance(resolved, Record) and resolved.type_name == "System.Guid":
                return tuple(resolved.members.values())
            raise RcpError("Invalid product cache identity")

        entries = {
            identity(key): (key, value) for key, value in zip(keys, values, strict=True)
        }
        for name, holder in self.instances.definitions.holders.items():
            key = self.graph.record(self.instances.definitions.products[name]).members[
                "Element+itemID"
            ]
            entries[identity(key)] = (key, holder)
        self.graph.set(factory, "elements", self.graph.table(entries.values()))

    def _refresh_caches(self) -> None:
        refresh_caches(self)
        shared = self.graph.resolve(self.project.root.members.get("superGlobalList"))
        if isinstance(shared, Record) and shared.members.get("list2") is not None:
            for item in self.collection(shared, "list2"):
                name = self.text(item, "<Parameter>k__BackingField", "Data")
                if name in self.layout.shared:
                    self.graph.set(
                        item, "<ObjectValue>k__BackingField", self.layout.shared[name]
                    )
                    self.project.document.primitives[
                        self.graph.reference(item).id, "<ObjectValue>k__BackingField"
                    ] = 9

    def _invalidate(self) -> None:
        invalidate(self)


def edit_project(
    data: bytes,
    database: Database,
    edits: Sequence[Mapping[str, Any]],
    *,
    culture: str = "",
) -> bytes:
    """Validate an entire edit list on an isolated graph, then return its stored format."""
    project = Project(data)
    Editor(project, database, culture=culture).apply(edits)
    return project.save()
