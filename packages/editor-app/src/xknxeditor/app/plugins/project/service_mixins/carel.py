"""The Carel Modbus-KNX gateway's configuration: its datapoints, general settings and string
tables in the application's parameters, the flags, data point types and links of their group
objects, and the imported variables in the device's binary data. Each change is one undo step."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import cached_property
from typing import TYPE_CHECKING, Any

from xknxeditor.app.concurrency import revision_cached_by_args
from xknxeditor.app.device import ComObject, Device, device_label
from xknxeditor.app.plugins.project.carel.strings import S
from xknxeditor.app.plugins.project.service_mixins._declared import Declared
from xknxeditor.app.plugins.project.service_mixins.carry_over import (
    ObjectSettings,
    matching_object,
)
from xknxeditor.vendor.carel import gateway, is_carel_gateway, rules
from xknxeditor.vendor.carel.blob import (
    BLOB_NAME,
    Catalogue,
    Languages,
    Variable,
    decode,
    encode,
)
from xknxeditor.vendor.carel.files import description, parse_2cf, parse_2ct

if TYPE_CHECKING:
    from xknxeditor.app.plugin_providers import NativeObject
    from xknxeditor.prod.parser_v2.application_indexer import ApplicationIndexer
    from xknxeditor.prod.parser_v2.calculation import ChangeSet

_TOKEN = re.compile(r"^DPS?T-(\d+)(?:-(\d+))?$")
_FLAGS = ("communication", "read", "write", "transmit", "update", "read_on_init")
_MOVED_FLAGS = ("read", "transmit", "update", "write")
_TEXTS = ("text_override", "function_text_override")


class CarelConfirmation(Exception):
    """A change that needs the user's confirmation first; nothing was changed."""

    def __init__(self, title: str, message: str) -> None:
        super().__init__(message)
        self.title = title
        self.message = message


@dataclass(frozen=True)
class CarelState:
    count: int
    general: gateway.General
    points: tuple[gateway.DataPoint, ...]
    tables: tuple[gateway.StringTable, ...]
    catalogue: Catalogue
    language: str
    datapoint_types: dict[int, str | None]

    @property
    def datapoints(self) -> list[gateway.DataPoint]:
        """The enabled objects, as the configuration lists them."""
        return [p for p in self.points if p.enabled]

    @cached_property
    def descriptions(self) -> list[str]:
        """The Add dialog's description of each imported variable."""
        variables = self.catalogue.variables or ()
        return [
            description(self.catalogue.languages, v, self.language) for v in variables
        ]

    @cached_property
    def variables_by_name(self) -> list[int]:
        """The indexes of the imported variables, as the Add dialog lists them."""
        variables = self.catalogue.variables or ()
        return sorted(
            range(len(variables)), key=lambda i: variables[i].mnemonic.casefold()
        )


@dataclass(frozen=True)
class _ObjectState:
    flags: dict[str, bool]
    datapoint_type: str | None
    links: list[tuple[int, bool]]
    # As stored: None is the application's default.
    priority: str | None
    description: str | None
    texts: dict[str, str | None]


# The keys of the last applications, by the identity of their indexer (it has no weak
# references); the indexer is kept with them so that its id is not reused meanwhile.
_KEYS: dict[int, tuple[ApplicationIndexer, dict[str, str]]] = {}
_KEYS_KEPT = 4


def carel_keys(device: Device) -> dict[str, str]:
    """The ref ids of the gateway's parameters by key (see ``gateway.parameter_key``)."""
    dyn = device.dynamic_ui
    return {} if dyn is None else parameter_keys(dyn.indexer)


def parameter_keys(indexer: ApplicationIndexer) -> dict[str, str]:
    """The ref ids of the parameters of the application of ``indexer`` by key."""
    cached = _KEYS.get(id(indexer))
    if cached is not None and cached[0] is indexer:
        return cached[1]
    found = dict[str, str]()
    for ref_id, ref in indexer.parameter_refs.items():
        name = indexer.parameter_name(ref_id)
        base = indexer.parameters.get(ref.ref_id)
        if name is None or base is None:
            continue
        kind = indexer.parameter_types.get(getattr(base, "parameter_type", ""))
        found.setdefault(
            gateway.parameter_key(name, kind.name if kind else None), ref_id
        )
    _KEYS[id(indexer)] = (indexer, found)
    while len(_KEYS) > _KEYS_KEPT:
        del _KEYS[next(iter(_KEYS))]
    return found


def is_carel(device: Device | None) -> bool:
    """Whether the device is a Carel gateway with the configuration's parameters."""
    if device is None or device.app is None or not is_carel_gateway(device.app.id):
        return False
    return gateway.object_count(carel_keys(device)) > 0


def knx_type_token(knx_type: int, override: str | None) -> str:
    """The data point type the KNX type list shows: the group object's when it is of the
    datapoint's KNX type, else that of the KNX type."""
    if override and (match := _TOKEN.match(override)):
        main = int(match.group(1))
        sub = int(match.group(2)) if match.group(2) else None
        if (
            rules.knx_type_of(main, sub) == knx_type
            and rules.main_type(knx_type) == main
        ):
            return override
    if knx_type == rules.PERCENT:
        return "DPST-5-1"
    if knx_type == rules.ANGLE:
        return "DPST-5-3"
    return f"DPT-{knx_type}"


def _object_of(device: Device, number: int) -> ComObject | None:
    return next((co for co in device.com_objects if co.number == number), None)


def _language() -> str:
    from xknxeditor.app.languages import product_text_languages

    parts = product_text_languages().split("-")
    return (parts[1] if len(parts) > 1 else parts[0]).upper()


class CarelMixin(Declared):
    @staticmethod
    def is_carel(device: Device | None) -> bool:
        return is_carel(device)

    def _carel_device(self, node_id: int) -> Device:
        device = self.find_device_by_node_id(node_id)
        if device is None or not is_carel(device):
            raise ValueError(S.NOT_A_GATEWAY)
        return device

    def _carel_plan(self, device: Device) -> gateway.Plan:
        keys = carel_keys(device)
        dyn = device.dynamic_ui
        encoding = dyn.text_encoding if dyn is not None else "latin-1"

        def value(k: str) -> str | None:
            ref = keys.get(k)
            return None if ref is None else device.get_param_value(ref)

        return gateway.Plan(value, encoding)

    @revision_cached_by_args
    def carel(self, node_id: int) -> CarelState:
        """The gateway's configuration as its configuration tool shows it. Shared by every
        caller until the next change: do not change it."""
        device = self._carel_device(node_id)
        plan = self._carel_plan(device)
        count = gateway.object_count(carel_keys(device))
        points = tuple(gateway.datapoint(plan, n) for n in range(1, count + 1))
        return CarelState(
            count=count,
            general=gateway.general(plan),
            points=points,
            tables=tuple(
                gateway.string_table(plan, t) for t in range(rules.STRING_TABLES)
            ),
            catalogue=decode(self.device_binary_data(device, BLOB_NAME)),
            language=_language(),
            datapoint_types={
                p.number: co.datapoint_type_override
                for p in points
                if p.enabled and (co := _object_of(device, p.number)) is not None
            },
        )

    # -- the step every change goes through ------------------------------------------------

    def _carel_change[T](
        self,
        node_id: int,
        label: str,
        change: Callable[[gateway.Plan, int], T],
        *,
        blob: Callable[[T], bytes] | None = None,
        objects: Callable[[T], None] | None = None,
    ) -> T:
        """Plan the change on the parameters, set them as planned with the binary data
        ``blob`` gives for the plan's result (if any) and then let ``objects`` adjust the group
        objects, all as one undo step labelled ``label``."""
        from xknxeditor.prod.script.values import check_value

        if reason := self.programming_conflict(node_id):
            raise ValueError(reason)
        device = self._carel_device(node_id)
        keys = carel_keys(device)
        plan = self._carel_plan(device)
        result = change(plan, gateway.object_count(keys))
        gateway.open_page(plan)
        dyn = device.dynamic_ui
        assert dyn is not None
        edits: dict[str, str] = {}
        for k, value in plan.edits():
            ref = keys[k]
            edits[ref] = check_value(
                value, dyn.indexer.type_of(ref), text_encoding=dyn.text_encoding
            )
        title = f"{device_label(device)}: {label}"
        with self.one_undo_step(title, atomic=True):
            old_active = self.parameter_driven_com_objects(device)
            changes: ChangeSet = {
                ref: (device.get_param_value(ref), value)
                for ref, value in edits.items()
            }
            device.apply_param_values(edits)
            try:
                self._persist_param_changes(
                    device,
                    changes,
                    old_active,
                    label=title,
                    binary_data={BLOB_NAME: blob(result)} if blob is not None else None,
                )
            except Exception:
                device.apply_param_values({r: old for r, (old, _) in changes.items()})
                self._refresh_device(node_id)
                raise
            if objects is not None:
                objects(result)
        return result

    def _carel_links(self, device: Device, number: int) -> list[tuple[int, bool]]:
        co = _object_of(device, number)
        if co is None or co.db_id is None:
            return []
        return [
            (link.group_address_id, link.is_sending)
            for link in self.get_links_for_com_object(co.db_id)
        ]

    def _carel_object_state(self, device: Device, number: int) -> _ObjectState | None:
        co = _object_of(device, number)
        if co is None:
            return None
        row = self._find_com_object_row(co.db_id) if co.db_id is not None else None
        return _ObjectState(
            {f: getattr(co.flags, f) for f in _FLAGS},
            co.datapoint_type_override,
            self._carel_links(device, number),
            priority=row.priority if row is not None else None,
            description=row.description_override if row is not None else None,
            texts={name: getattr(row, name, None) for name in _TEXTS},
        )

    def _carel_set_flags(
        self, node_id: int, number: int, flags: dict[str, bool]
    ) -> None:
        for flag, value in flags.items():
            device = self._carel_device(node_id)
            co = _object_of(device, number)
            if co is not None and getattr(co.flags, flag) != value:
                self.set_flag(device, co.id, flag, value)

    def _carel_set_own(
        self, node_id: int, states: Mapping[int, _ObjectState | None]
    ) -> None:
        """Give the objects the priority, the description and the texts of ``states`` by number;
        what a state does not have (None: nothing) goes back to the application's default."""
        if self._pid is None or not states:
            return
        objects = {co.number: co for co in self._carel_device(node_id).com_objects}
        texts: list[list[Any]] = []
        for number, state in states.items():
            co = objects.get(number)
            row = (
                self._find_com_object_row(co.db_id)
                if co is not None and co.db_id is not None
                else None
            )
            if row is None:
                continue
            target = self._object_history_target_of(row.id)
            self._svc.set_com_object_priority(
                self._pid, row.id, state.priority if state else None, target=target
            )
            self._svc.set_com_object_description(
                self._pid, row.id, state.description if state else None, target=target
            )
            changed = {
                name: value
                for name in _TEXTS
                if getattr(row, name) != (value := state.texts[name] if state else None)
            }
            if changed:
                texts.append(["com_object", row.id, changed])
        self._svc.set_fields(self._pid, texts)
        self._bump_device(node_id)

    def _carel_set_type(self, node_id: int, number: int, token: str | None) -> None:
        device = self._carel_device(node_id)
        co = _object_of(device, number)
        if co is not None and co.datapoint_type_override != token:
            self.set_com_object_datapoint_type(device, co.id, token)

    def _carel_set_links(
        self, node_id: int, number: int, links: list[tuple[int, bool]]
    ) -> None:
        """Give the object ``links`` in their order: its links are removed, then added."""
        device = self._carel_device(node_id)
        co = _object_of(device, number)
        if co is None or co.db_id is None:
            if links:
                raise ValueError(S.LINKS_NOT_MOVED)
            return
        current = self.get_links_for_com_object(co.db_id)
        if [(a.group_address_id, a.is_sending) for a in current] == links:
            return
        refusals: list[str] = []
        for link in current:
            self.unlink_com_object_from_ga(link.id, co.db_id, link.group_address_id)
        for group_address_id, sending in links:
            self.link_com_object_to_ga(
                co.db_id, group_address_id, sending, on_refused=refusals.append
            )
        if self._carel_links(self._carel_device(node_id), number) != links:
            raise ValueError(refusals[0] if refusals else S.LINKS_NOT_MOVED)

    def _carel_confirm(self, confirmed: bool, title: str, message: str) -> None:
        if not confirmed:
            raise CarelConfirmation(title, message)

    # -- copies of a gateway ---------------------------------------------------------------

    def carel_values(self, device: Device) -> dict[str, str]:
        """The value of every parameter of the configuration by ref id, also of those at their
        default, for a copy onto a gateway that has datapoints of its own."""
        values = {
            ref: device.get_param_value(ref) for ref in carel_keys(device).values()
        }
        return {ref: value for ref, value in values.items() if value is not None}

    def carel_object_settings(self, device: Device) -> tuple[ObjectSettings, ...]:
        """The flags and the data point type of each datapoint's group object, which belong to
        the datapoint. Empty for a device that is no gateway."""
        if not is_carel(device):
            return ()
        numbers = {p.number for p in self.carel(device.node_id).datapoints}
        return tuple(
            replace(
                settings,
                priority=None,
                description=None,
                texts={},
                acknowledges=None,
            )
            for settings in self.object_settings(device)
            if settings.number in numbers
        )

    def keep_resized_objects(
        self, node_id: int, before: Sequence[ObjectSettings]
    ) -> None:
        """A KNX type of another size gives a datapoint another group object: let it have the
        settings the one of the same number had ``before``, except its data point type. Not one
        undo step on its own."""
        device = self._carel_device(node_id)
        present = {co.id for co in device.com_objects}
        gone = [
            replace(settings, size="", datapoint_type=None)
            for settings in before
            if settings.reference not in present
        ]
        if gone:
            self.apply_object_settings(node_id, gone, reset=False)

    def apply_carel_objects(
        self, node_id: int, settings: Sequence[ObjectSettings]
    ) -> None:
        """Give the group objects of a gateway with the same datapoints the ``settings`` of
        :meth:`carel_object_settings`: the set flags, and the data point type also when none is
        set. Not one undo step on its own."""
        if self._pid is None or not settings:
            return
        self.apply_object_settings(node_id, settings, reset=False)
        objects = self._carel_device(node_id).com_objects
        for wanted in settings:
            co = matching_object(objects, wanted.number, wanted.size)
            if (
                wanted.datapoint_type is None
                and co is not None
                and co.db_id is not None
                and co.datapoint_type_override
            ):
                self._svc.set_com_object_datapoint_type(
                    self._pid,
                    co.db_id,
                    None,
                    target=self._object_history_target_of(co.db_id),
                )
        self._bump_device(node_id)

    def carel_object_roles(
        self, device: Device
    ) -> dict[str, tuple[NativeObject, tuple[str, ...]]]:
        """Each datapoint's group object as the configuration tool sets it up, with what tells
        the datapoint from another one, by reference."""
        from xknxeditor.app.plugin_providers import NativeObject

        found: dict[str, tuple[NativeObject, tuple[str, ...]]] = {}
        for point in self.carel(device.node_id).datapoints:
            co = _object_of(device, point.number)
            if co is None:
                continue
            datapoint = (
                point.varname,
                point.modbus,
                point.access,
                point.address_read,
                point.address_write,
                point.bit_position,
                point.num_bits,
                point.knx_type,
            )
            found[co.id] = (
                NativeObject(
                    key=str(point.number),
                    reference=co.id,
                    size=co.object_size,
                    dpt=knx_type_token(point.knx_type, None),
                    flags=rules.flags_for_access(point.access),
                ),
                # Not the application: a datapoint is the same in each version of it.
                ("carel", *map(str, datapoint)),
            )
        return found

    # -- operations ----------------------------------------------------------------------

    def carel_import(
        self,
        node_id: int,
        variables_file: bytes,
        translations_file: bytes | None,
        crosstable: int | None,
        *,
        confirmed: bool = False,
    ) -> int:
        """Import a variable file (``.2cf``) with its translations (``.2ct``, None without):
        every datapoint is deleted (asks first when there are any), the crosstable (1..5,
        None: none chosen) moves addresses of a file that asks for one. A file without
        variables is refused. The number of variables imported."""
        self._carel_device(node_id)
        try:
            file = parse_2cf(variables_file)
            if not file.variables:
                raise ValueError("The .2cf file has no variables")
            languages = (
                parse_2ct(translations_file)
                if translations_file is not None
                else Languages()
            )
        except ValueError as exc:
            raise ValueError(S.FILE_UNREADABLE.format(error=exc)) from exc
        if points := self.carel(node_id).datapoints:
            device = self._carel_device(node_id)
            question = S.CONFIRM_IMPORT
            if any(self._carel_links(device, p.number) for p in points):
                question = f"{S.CONFIRM_REMOVE_LINKS}\n\n{question}"
            self._carel_confirm(confirmed, S.WARNING, question)

        def change(
            plan: gateway.Plan, count: int
        ) -> tuple[tuple[Variable, ...], Languages]:
            return gateway.import_file(plan, count, file, languages, crosstable)

        variables, _kept = self._carel_change(
            node_id, S.HISTORY_IMPORT, change, blob=lambda r: encode(*r)
        )
        return len(variables)

    def carel_add(self, node_id: int, variable: int) -> int:
        """Add a datapoint for the imported variable at index ``variable`` (from 0) on the
        first free object; its number."""
        state = self.carel(node_id)
        variables = state.catalogue.variables
        if not variables:
            raise ValueError(S.NO_VARIABLES)
        if not 0 <= variable < len(variables):
            raise ValueError(S.UNKNOWN_VARIABLE.format(index=variable))
        chosen = variables[variable]
        text = state.descriptions[variable]

        def change(plan: gateway.Plan, count: int) -> int:
            return gateway.add(plan, count, chosen, text)

        def objects(number: int) -> None:
            self._carel_set_flags(node_id, number, rules.flags_for_access(chosen.rw))

        return self._carel_change(node_id, S.HISTORY_ADD, change, objects=objects)

    def carel_delete(
        self, node_id: int, number: int, *, confirmed: bool = False
    ) -> None:
        """Delete the datapoint on object ``number``: the later ones move down by one object
        with what is set on their group objects: flags, data point types, links, priority,
        description and texts. Asks first when the deleted one has links."""
        device = self._carel_device(node_id)
        if self._carel_links(device, number):
            self._carel_confirm(confirmed, S.REMOVE_LINKS_TITLE, S.CONFIRM_REMOVE_LINKS)
        points = {p.number: p for p in self.carel(node_id).datapoints}
        before = {n: self._carel_object_state(device, n) for n in points}

        def change(plan: gateway.Plan, count: int) -> list[tuple[int, int]]:
            return gateway.delete(plan, count, number)

        def objects(moves: list[tuple[int, int]]) -> None:
            for source, target in moves:
                state = before.get(source)
                if state is None:
                    # Nothing stored to move: the target starts like a new datapoint.
                    access = rules.flags_for_access(points[source].access)
                    self._carel_set_flags(node_id, target, access)
                    self._carel_set_type(node_id, target, None)
                    self._carel_set_links(node_id, target, [])
                    continue
                flags = {f: state.flags[f] for f in _MOVED_FLAGS}
                self._carel_set_flags(
                    node_id,
                    target,
                    {"communication": True, "read_on_init": False, **flags},
                )
                self._carel_set_type(node_id, target, state.datapoint_type)
                self._carel_set_links(node_id, target, state.links)
            self._carel_set_own(
                node_id, {target: before.get(source) for source, target in moves}
            )

        self._carel_change(node_id, S.HISTORY_DELETE, change, objects=objects)

    def carel_restore_types(self, node_id: int) -> None:
        """Give each datapoint's group object the data point type of its KNX type where the
        object's own type is of another (a gateway read back keeps only the KNX type)."""
        device = self._carel_device(node_id)
        for point in self.carel(node_id).datapoints:
            co = _object_of(device, point.number)
            if co is None:
                continue
            own = (
                f"DPST-{co.dpt.major}-{co.dpt.minor}"
                if co.dpt.has_subtype
                else f"DPT-{co.dpt.major}"
            )
            if knx_type_token(point.knx_type, own) != own:
                token = knx_type_token(point.knx_type, None)
                self._carel_set_type(node_id, point.number, token)

    def carel_set_knx_type(
        self, node_id: int, number: int, token: str, *, confirmed: bool = False
    ) -> None:
        """Set the KNX type of a datapoint by its data point type (``DPT-9``, ``DPST-5-1``):
        a type of another size changes the group object (asks first when it has links), whose
        flags, priority, description and texts stay."""
        main, sub = _parse_type(token)
        knx_type = rules.knx_type_of(main, sub)
        device = self._carel_device(node_id)
        point = _point(self.carel(node_id), number)
        resized = rules.object_size_index(point.knx_type) != rules.object_size_index(
            knx_type
        )
        if resized and self._carel_links(device, number):
            self._carel_confirm(confirmed, S.REMOVE_LINKS_TITLE, S.CONFIRM_REMOVE_LINKS)
        state = self._carel_object_state(device, number)

        def change(plan: gateway.Plan, _count: int) -> None:
            _require_datapoint(plan, number)
            gateway.set_knx_type(plan, number, knx_type)

        def objects(_result: None) -> None:
            if resized and state is not None:
                self._carel_set_flags(node_id, number, state.flags)
                self._carel_set_own(node_id, {number: state})
            self._carel_set_type(node_id, number, rules.datapoint_type(main, sub))

        self._carel_change(node_id, S.HISTORY_CHANGE, change, objects=objects)

    def carel_set(self, node_id: int, number: int, field: str, value: str) -> None:
        """Set a setting of the datapoint on object ``number``: ``name``, ``description``,
        ``endianness``, ``bit_position``, ``num_bits``, ``factor`` (A), ``offset`` (B),
        ``rounding`` (0..4), ``truth_value``, ``invert`` (0/1), ``string_table`` (0..7, 255
        none), ``send_condition`` (0..2), ``difference``, ``cyclic`` (0/1), ``interval``."""
        setter = _FIELD_SETTERS.get(field)
        if setter is None:
            raise ValueError(f"Unknown datapoint setting {field!r}")

        def change(plan: gateway.Plan, _count: int) -> None:
            _require_datapoint(plan, number)
            if field not in gateway.datapoint(plan, number).editable_settings:
                raise ValueError(
                    f"The datapoint on object {number} has no setting {field!r} now"
                )
            setter(plan, number, value)

        self._carel_change(node_id, S.HISTORY_CHANGE, change)

    def carel_set_general(self, node_id: int, key: str, value: int) -> None:
        """Set a general setting (``gateway.GENERAL_LIMITS`` or ``gateway.BAUD``); the
        maximum coils or registers per request chain the reads again."""

        def change(plan: gateway.Plan, count: int) -> None:
            gateway.set_general(plan, count, key, value)

        self._carel_change(node_id, S.HISTORY_SETTINGS, change)

    def carel_set_table(
        self,
        node_id: int,
        table: int,
        *,
        name: str | None = None,
        count: int | None = None,
    ) -> None:
        """Rename string table ``table`` (0..7) or set its number of entries (0..16)."""
        _check_table(table)

        def change(plan: gateway.Plan, _count: int) -> None:
            if name is not None:
                gateway.set_table_name(plan, table, name)
            if count is not None:
                gateway.set_entry_count(plan, table, count)

        self._carel_change(node_id, S.HISTORY_TABLE, change)

    def carel_set_entry(
        self,
        node_id: int,
        table: int,
        entry: int,
        *,
        value: int | None = None,
        text: str | None = None,
    ) -> None:
        """Set the value (0..32767) or the text (up to 14 characters) of an entry (from 0)."""
        _check_table(table)

        def change(plan: gateway.Plan, _count: int) -> None:
            gateway.set_entry(plan, table, entry, value, text)

        self._carel_change(node_id, S.HISTORY_TABLE, change)


def _point(state: CarelState, number: int) -> gateway.DataPoint:
    if not 1 <= number <= state.count or not state.points[number - 1].enabled:
        raise ValueError(f"Object {number} is no datapoint")
    return state.points[number - 1]


def _check_table(table: int) -> None:
    if not 0 <= table < rules.STRING_TABLES:
        raise ValueError(
            f"The gateway has string tables 0 to {rules.STRING_TABLES - 1}"
        )


def _require_datapoint(plan: gateway.Plan, number: int) -> None:
    if plan.field("enable", number) != 1:
        raise ValueError(f"Object {number} is no datapoint")


def _parse_type(token: str) -> tuple[int, int | None]:
    parts = token.strip().upper().split("-")
    try:
        if parts[0] == "DPT" and len(parts) == 2:
            main, sub = int(parts[1]), None
        elif parts[0] == "DPST" and len(parts) == 3:
            main, sub = int(parts[1]), int(parts[2])
        else:
            raise ValueError
    except ValueError:
        raise ValueError(f"{token!r} is no data point type (DPT-9, DPST-9-1)") from None
    knx_type = rules.knx_type_of(main, sub)
    if knx_type not in rules.KNX_TYPES or rules.main_type(knx_type) != main:
        raise ValueError(f"The gateway has no KNX type {token}")
    return main, sub


def _int(text: str) -> int:
    try:
        return int(text.strip())
    except ValueError:
        raise ValueError(f"{text!r} is not a whole number") from None


def _set_factor(plan: gateway.Plan, number: int, text: str) -> None:
    gateway.set_scaling(plan, number, text, gateway.datapoint(plan, number).offset)


def _set_offset(plan: gateway.Plan, number: int, text: str) -> None:
    gateway.set_scaling(plan, number, gateway.datapoint(plan, number).factor, text)


_FIELD_SETTERS: dict[str, Callable[[gateway.Plan, int, str], None]] = {
    "name": lambda p, n, v: gateway.set_text(p, n, "name", v),
    "description": lambda p, n, v: gateway.set_text(p, n, "description", v),
    "endianness": lambda p, n, v: gateway.set_endianness(p, n, _int(v)),
    "bit_position": lambda p, n, v: gateway.set_bit_position(p, n, _int(v)),
    "num_bits": lambda p, n, v: gateway.set_num_bits(p, n, _int(v)),
    "factor": _set_factor,
    "offset": _set_offset,
    "rounding": lambda p, n, v: gateway.set_choice(p, n, "rounding", _int(v)),
    "truth_value": lambda p, n, v: gateway.set_truth_value(p, n, _int(v)),
    "invert": lambda p, n, v: gateway.set_choice(p, n, "boolMatchInvert", _int(v)),
    "string_table": lambda p, n, v: gateway.set_choice(
        p, n, "stringTableIndex", _int(v)
    ),
    "send_condition": lambda p, n, v: gateway.set_send_condition(p, n, _int(v)),
    "difference": gateway.set_difference,
    "cyclic": lambda p, n, v: gateway.set_choice(p, n, "enableCyclicSend", _int(v)),
    "interval": lambda p, n, v: gateway.set_interval(p, n, _int(v)),
}
