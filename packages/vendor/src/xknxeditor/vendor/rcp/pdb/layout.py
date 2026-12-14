"""Product defaults and conditional channel trees derived from a caller's database."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass

from .evaluation import Values
from .interpreter import instance_fields
from .model import Database, Definition, DefinitionKind, Expression, PdbError, Value


@dataclass(frozen=True)
class Parameter:
    type_name: str
    raw: int
    string: str | None
    floating: float
    children: tuple[Parameter, ...]


@dataclass(frozen=True)
class Channel:
    type_name: str
    application: str
    application_type: int
    parameters: tuple[Parameter, ...]
    objects: tuple[str, ...]
    children: tuple[Channel, ...]


@dataclass(frozen=True)
class Device:
    type_name: str
    logical_address: int
    display_order: int
    parameters: tuple[Parameter, ...]
    channels: tuple[Channel, ...]


class Overlay(Mapping[str, int]):
    def __init__(self, values: Mapping[str, int], defaults: Mapping[str, int]) -> None:
        self.values_map = values
        self.defaults = defaults

    def __getitem__(self, key: str) -> int:
        return self.values_map[key] if key in self.values_map else self.defaults[key]

    def __iter__(self) -> Iterator[str]:
        return iter(dict.fromkeys((*self.defaults, *self.values_map)))

    def __len__(self) -> int:
        return len(set(self.defaults) | set(self.values_map))


class _Defaults(Mapping[str, int]):
    def __init__(self, layout: Layout, scope: str, global_: Mapping[str, int]) -> None:
        self.layout = layout
        self.scope = scope
        self.definitions = layout.scope_parameters(scope)
        self.context = Values(self, global_, layout.shared)
        self.pending: set[str] = set()
        self.cache: dict[str, int] = {}

    def __getitem__(self, name: str) -> int:
        if name in self.cache:
            return self.cache[name]
        if name not in self.definitions:
            raise KeyError(name)
        if name in self.pending or len(self.pending) >= 64:
            raise PdbError(f"Cyclic parameter defaults in {self.scope}: {name}")
        self.pending.add(name)
        try:
            definition = self.definitions[name]
            raw = self.layout.fields(definition, self.context).get("Init")
            value = self.layout.integer(raw, self.context)
            self.cache[name] = value
            return value
        finally:
            self.pending.remove(name)

    def __iter__(self) -> Iterator[str]:
        return iter(self.definitions)

    def __len__(self) -> int:
        return len(self.definitions)


class Layout:
    """Select product definitions without inventing missing factories or input values.

    This is a logical layout, not a serialized project. Shared parameter defaults
    come from fully extracted registrations and may be overridden by the caller.
    """

    def __init__(
        self, database: Database, *, shared: Mapping[str, int] | None = None
    ) -> None:
        self.database = database
        self.shared: dict[str, int] = {}
        self._scope_parameters: dict[str, dict[str, Definition]] = {}
        for definition in database.of_kind("parameter"):
            factory = definition.methods.get("Create")
            if factory is None or not factory.understood or len(factory.cases) != 1:
                continue
            case = factory.cases[0]
            if case.guards:
                continue
            for effect in case.effects:
                if effect.operation == "define-global":
                    identity, default, _ = effect.arguments
                    if (
                        not isinstance(identity, Expression)
                        or identity.operation != "type"
                        or not isinstance(identity.arguments[0], str)
                    ):
                        raise PdbError("Invalid shared parameter identity")
                    if isinstance(default, Expression) and default.operation == "box":
                        default = default.arguments[1]
                    self.shared.setdefault(
                        identity.arguments[0], self.integer(default, Values())
                    )
        self.shared.update(shared or {})

    def scope_parameters(self, scope: str) -> Mapping[str, Definition]:
        """The parameter definitions inside ``scope`` by their name there."""
        found = self._scope_parameters.get(scope)
        if found is None:
            found = {
                d.type_name.removeprefix(scope + "+"): d
                for d in self.database.descendants(scope, "parameter")
            }
            self._scope_parameters[scope] = found
        return found

    def definition(self, name: str) -> Definition:
        try:
            return self.database.definitions[name]
        except KeyError as exc:
            raise PdbError(f"Missing product definition {name}") from exc

    def parameter_defaults(
        self, scope: str, global_: Mapping[str, int], *, product: bool = False
    ) -> Mapping[str, int]:
        defaults = _Defaults(self, scope, global_)
        if product:
            defaults.context = Values(global_=defaults, shared=self.shared)
        return defaults

    def fields(self, definition: Definition, values: Values) -> dict[str, Value]:
        self._attributes(definition)
        method = definition.methods.get("Create")
        if method is None:
            raise PdbError(f"Missing factory for {definition.type_name}")
        case = values.case(method)
        fields = instance_fields(case.value)
        if fields is None or "ItemID" not in fields:
            raise PdbError(f"Invalid factory for {definition.type_name}")
        if any(
            effect.operation not in ("register-global", "define-global")
            for effect in case.effects
        ):
            raise PdbError(f"Unsupported factory effects in {definition.type_name}")
        return {**definition.fields, **fields}

    def available(self, definition: Definition, values: Values) -> bool:
        self._attributes(definition)
        if not definition.attributes.get("Conditional", False):
            return True
        method = definition.methods.get("CanCreate")
        if method is None:
            raise PdbError(f"Missing condition for {definition.type_name}")
        result = values.result(method)
        if result not in (0, 1) or not isinstance(result, int):
            raise PdbError(f"Invalid condition for {definition.type_name}")
        return bool(result)

    @staticmethod
    def _attributes(definition: Definition) -> None:
        if definition.diagnostics:
            raise PdbError(
                f"Incomplete definition {definition.type_name}: {definition.diagnostics[0].construct}"
            )

    @staticmethod
    def integer(value: Value, values: Values) -> int:
        result = values.evaluate(value)
        if isinstance(result, bool) or not isinstance(result, int):
            raise PdbError("Expected an integer product field")
        return result

    def property(self, definition: Definition, name: str, values: Values) -> Value:
        method = definition.methods.get("get_" + name)
        if method is not None:
            return values.result(method)
        fields = self.fields(definition, values)
        if name not in fields:
            raise PdbError(f"Missing {definition.type_name}.{name}")
        return fields[name]

    def children(
        self, definition: Definition, kind: DefinitionKind, values: Values
    ) -> tuple[Definition, ...]:
        result: list[Definition] = []
        for name in definition.children:
            child = self.definition(name)
            if child.kind == kind and self.available(child, values):
                result.append(child)
        return tuple(result)

    def text(self, value: Value, culture: str = "") -> str | None:
        if (
            isinstance(value, Expression)
            and value.operation == "resource"
            and len(value.arguments) == 1
        ):
            key = value.arguments[0]
            if not isinstance(key, str):
                raise PdbError("Invalid product text key")
            for language in dict.fromkeys((culture, culture.split("-")[0], "")):
                texts = self.database.texts.get(language, {})
                if key in texts:
                    return texts[key]
            # A key no resource of the culture chain has reads as no text.
            return None
        if value is None or isinstance(value, str):
            return value
        raise PdbError("Expected a product text")

    def parameters(
        self,
        parent: Definition,
        values: Values,
        *,
        culture: str = "",
        depth: int = 0,
        overrides: Mapping[str, int] | None = None,
    ) -> tuple[Parameter, ...]:
        if depth >= 64:
            raise PdbError("Parameter tree depth limit exceeded")
        result: list[Parameter] = []
        for definition in self.children(parent, "parameter", values):
            fields = self.fields(definition, values)
            floating = fields.get("FloatValue", 0.0)
            if not isinstance(floating, int | float):
                raise PdbError(
                    f"Invalid floating point default in {definition.type_name}"
                )
            result.append(
                Parameter(
                    definition.type_name,
                    (overrides or {}).get(
                        definition.type_name, self.integer(fields.get("Init"), values)
                    ),
                    self.text(fields.get("StringValue"), culture),
                    float(floating),
                    self.parameters(
                        definition,
                        values,
                        culture=culture,
                        depth=depth + 1,
                        overrides=overrides,
                    ),
                )
            )
        return tuple(result)

    def applications(
        self, channel: Definition, values: Values
    ) -> tuple[Definition, ...]:
        names = self.property(channel, "Applications", values)
        if not isinstance(names, tuple) or not names:
            raise PdbError(f"Channel {channel.type_name} has no applications")
        namespace = channel.type_name.rsplit(".", 1)[0]
        result: list[Definition] = []
        for name in names:
            if not isinstance(name, str):
                raise PdbError("Invalid application type name")
            definition = self.definition(namespace + "." + name)
            if definition.kind != "application":
                raise PdbError(f"Invalid application definition {name}")
            if self.available(definition, values):
                result.append(definition)
        if not result:
            raise PdbError(f"No available application for {channel.type_name}")
        return tuple(result)

    def channel(
        self,
        definition: Definition,
        global_: Mapping[str, int],
        *,
        culture: str = "",
        depth: int = 0,
        selected: Mapping[str, str] | None = None,
        parameters: Mapping[str, Mapping[str, int]] | None = None,
    ) -> Channel:
        if depth >= 64:
            raise PdbError("Channel tree depth limit exceeded")
        global_values = Values(global_=global_, shared=self.shared)
        allowed = self.applications(definition, global_values)
        choice = (selected or {}).get(definition.type_name, allowed[0].type_name)
        application = next((app for app in allowed if app.type_name == choice), None)
        if application is None:
            raise PdbError(
                f"Application {choice} is not allowed in {definition.type_name}"
            )
        defaults = _Defaults(self, application.type_name, global_)
        overrides = (parameters or {}).get(definition.type_name, {})
        values = Values(
            Overlay(
                {
                    name.removeprefix(application.type_name + "+"): raw
                    for name, raw in overrides.items()
                },
                defaults,
            ),
            global_,
            self.shared,
        )
        defaults.context = values
        fields = self.fields(application, values)
        if fields.get("Auto", 0):
            raise PdbError(
                f"Automatic partner application is not supported: {application.type_name}"
            )
        if self.fields(definition, global_values).get("DoubleChannel"):
            raise PdbError(f"Partner channel is not supported: {definition.type_name}")
        settings = self.parameters(
            application, values, culture=culture, overrides=overrides
        )
        application_type = self.integer(
            self.property(application, "Type", values), values
        )
        pending = list(settings)
        while pending:
            parameter = pending.pop()
            pd = self.definition(parameter.type_name)
            if self.integer(self.property(pd, "Type", values), values) == 23:
                application_type |= parameter.raw
            pending.extend(parameter.children)
        children: list[Channel] = []
        if application_type & 0x20:
            for child in self.children(definition, "channel", values):
                kind = self.integer(self.property(child, "AppType", values), values)
                if kind == 0 or kind & application_type:
                    children.append(
                        self.channel(
                            child,
                            global_,
                            culture=culture,
                            depth=depth + 1,
                            selected=selected,
                            parameters=parameters,
                        )
                    )
        objects = self.children(application, "object", values)
        for obj in objects:
            self.fields(obj, values)
            self.integer(self.property(obj, "Type", values), values)
        return Channel(
            definition.type_name,
            application.type_name,
            application_type,
            settings,
            tuple(d.type_name for d in objects),
            tuple(children),
        )

    def defaults(self, *, culture: str = "") -> tuple[Device, ...]:
        """Construct default logical devices in product order; no instance IDs are reused."""
        result: list[Device] = []
        for index, product in enumerate(self.database.products):
            defaults = _Defaults(self, product.type_name, {})
            global_values = Values(global_=defaults, shared=self.shared)
            defaults.context = global_values
            if not self.available(product, global_values):
                continue
            result.append(
                Device(
                    product.type_name,
                    index,
                    self.integer(
                        self.property(product, "DisplayOrder", global_values),
                        global_values,
                    ),
                    self.parameters(product, global_values, culture=culture),
                    tuple(
                        self.channel(d, defaults, culture=culture)
                        for d in self.children(product, "channel", global_values)
                    ),
                )
            )
        return tuple(result)
