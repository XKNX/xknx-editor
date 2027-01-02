"""The configuration B.E.G.'s DALI app keeps for a B.E.G. DALI KNX gateway (93302, 93338) in the
device's binary data: the gateway, its DALI devices with their parameters, groups and scenes, and
whether the application's parameters follow the app's device-number binding. Each change is one
undo step. Only the app programs the configuration into the gateway and its DALI devices."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import datetime
from typing import TYPE_CHECKING

from xknxeditor.app.concurrency import revision_cached_by_args
from xknxeditor.app.device import device_label
from xknxeditor.app.plugins.project.beg_dali.strings import S, vendor_texts
from xknxeditor.app.plugins.project.service_mixins._declared import Declared
from xknxeditor.app.title_case import title_case
from xknxeditor.dali.beg import editing, ets
from xknxeditor.dali.beg.blob import (
    SCENE_COUNT,
    DaliDevice,
    Gateway,
    Project,
    is_cg,
    parse_blob,
    serialize_blob,
)
from xknxeditor.dali.beg.data.gateways import GATEWAY_MODELS
from xknxeditor.dali.beg.parameters import (
    MASK,
    device_definitions,
    device_groups,
    device_profile,
    is_light,
    is_pb,
    opened_rows,
    parameter_enabled,
    scene_key,
    shown_value,
    value_text,
)
from xknxeditor.dali.beg.texts import text
from xknxeditor.proj.core.addin_data import BEG_DALI_ENTRY
from xknxeditor.proj.core.service import BinaryDataEntry

if TYPE_CHECKING:
    from xknxeditor.app.device import Device
    from xknxeditor.dali.beg.blob import ParameterRow
    from xknxeditor.dali.beg.catalog import ParameterDefinition

BLOB_NAME = BEG_DALI_ENTRY
# Older versions of the app named the entry after the gateway's individual address.
_OLDER_NAME = f"{BLOB_NAME}_"
# A sensor keeps both in one value: 0 to 2 is the operating mode, 3 is channel 1 off.
_OPERATING_MODE = "LNG_PARAM_MASTER_OPERATING_MODE"
_CHANNEL_1_OFF = 3
_APPLICATIONS = ("M-00C8_A-7401-", "M-00C8_A-7405-")
# A value text of the app with a duration in words, which is shown in the UI language.
_DURATION = re.compile(r"(\d+)(day|week|hours|minutes|seconds)")


def _application_number(device: Device | None) -> str | None:
    """The start of the gateway's application id, which all versions share; None for another
    device."""
    app_id = "" if device is None or device.app is None else device.app.id
    return next((start for start in _APPLICATIONS if app_id.startswith(start)), None)


def is_beg_dali(device: Device | None) -> bool:
    """Whether the device is a B.E.G. DALI KNX gateway (93302: application 7401, 93338: 7405)."""
    return _application_number(device) is not None


def beg_kept_by_update(
    old: Device, updated: Device, entries: Iterable[BinaryDataEntry]
) -> dict[str, BinaryDataEntry]:
    """The entries of B.E.G.'s DALI app among ``entries`` (those of ``old``) for ``updated``, the
    same gateway with another version of its application, by name; none for the other gateway.
    They stay as they are, only a reference to data of the old application is left out."""
    before, after = _application_number(old), _application_number(updated)
    if before is None or before != after:
        return {}
    return {
        entry.name: replace(entry, ref_id="")
        for entry in entries
        if is_beg_record(entry.name)
    }


def is_beg_record(name: str) -> bool:
    """Whether a binary data entry holds the configuration of B.E.G.'s DALI app."""
    return name == BLOB_NAME or name.startswith(_OLDER_NAME)


def beg_record(
    entries: Iterable[BinaryDataEntry], address: str
) -> BinaryDataEntry | None:
    """The entry the app reads the configuration of the gateway at the individual address
    ``address`` from: the one under the name it gives it, else the one older versions of the
    app named after that address; None when neither holds data. Another one is out of
    date."""
    held = {entry.name: entry for entry in entries if entry.data}
    return held.get(BLOB_NAME) or held.get(f"{_OLDER_NAME}{address}")


def beg_for_another_gateway(
    data: bytes, address: str, application_id: str
) -> tuple[bytes, bool]:
    """The configuration for another gateway of the application at ``address`` (see
    ``editing.for_another_gateway``) and whether DALI devices found on the bus were left
    out. Raises ``ValueError`` for data that cannot be read."""
    project = editing.for_application(parse_blob(data), application_id)
    copied, found = editing.for_another_gateway(project, address)
    return serialize_blob(copied), found


@dataclass(frozen=True, slots=True)
class BegChoice:
    value: int
    text: str


@dataclass(frozen=True, slots=True)
class BegParameter:
    """A parameter of a DALI device: ``key`` names it in a change (its section and name in the
    app), ``kind`` is "choice" (one of ``choices``), "switch" (0 or 1), "level" (0 to 100 %, or
    101: not set) or "number" (``minimum`` to ``maximum``). ``value`` is the value stored,
    ``shown_value`` the one the app shows and selects (channel 1 of a sensor stores its
    operating mode while it is on, and shows it as on), ``text`` the value as the app shows
    it, with its unit. ``enabled`` False: it cannot be changed now (the operating mode while
    channel 1 is off)."""

    key: str
    section: str
    name: str
    value: int
    shown_value: int
    text: str
    enabled: bool
    kind: str
    minimum: int
    maximum: int
    unit: str
    choices: tuple[BegChoice, ...]


@dataclass(frozen=True, slots=True)
class BegDevice:
    """A DALI device of the gateway. ``id`` names it in a change; ``role`` is "lamp" (in any
    number of groups and scenes), "push_button" (a coupler whose channels each send to a group)
    or "control" (a sensor sending to one group); ``short_address`` is None for a device without
    one, ``device_number`` the number (0 to 63) of the application's "Device" parameters it is
    bound to, None when unbound, ``highest_device_number`` the highest it can be bound to (63, or 15
    for a control device on hardware 2.0); ``scenes`` holds the level of each of the 16 scenes of a lamp
    (None: not in the scene), empty for other devices."""

    id: int
    name: str
    type_name: str
    device_type: int
    role: str
    short_address: int | None
    location: str
    device_number: int | None
    highest_device_number: int
    channels: int
    virtual: bool
    groups: tuple[int, ...]
    scenes: tuple[int | None, ...]
    parameters: tuple[BegParameter, ...]


@dataclass(frozen=True, slots=True)
class BegSummary:
    """The configuration of a gateway. ``stored`` False: the app has stored none yet (the
    first change starts one); ``error`` tells why a stored one cannot be read. ``mismatches``
    lists the device numbers whose application parameters do not match the binding, when
    ``binding_checked`` (the application's parameters are known)."""

    stored: bool
    error: str | None
    model: str
    hardware_version: str
    name: str
    description: str
    scene_names: tuple[str, ...]
    devices: tuple[BegDevice, ...]
    binding_checked: bool
    mismatches: tuple[int, ...]


def _model(application_id: str) -> str:
    model = next(
        (m for m in GATEWAY_MODELS if f"-{m.program_id}-" in application_id), None
    )
    return "" if model is None else text(model.name_key, vendor_texts)


def _kind(definition: ParameterDefinition) -> str:
    if definition.ui_type in ("RADIO", "RADIO_G") and definition.choices:
        return "choice"
    if definition.ui_type == "SWITCH":
        return "switch"
    if definition.ui_type == "SWITCH_PCT":
        return "level"
    return "number"


def _label(key: str) -> str:
    """A label or heading of the app in the UI language; one in English (the app has
    none in the language) in title case."""
    shown = text(key, vendor_texts)
    return title_case(shown) if shown == text(key) else shown


def _section(definition: ParameterDefinition) -> str:
    section = _label(definition.base_section)
    return (
        section if definition.instance is None else f"{section} {definition.instance}"
    )


def _value_text(definition: ParameterDefinition, value: int) -> str:
    """The value as the app shows it, a duration in words in the UI language."""
    shown = value_text(definition, value, vendor_texts)
    duration = _DURATION.fullmatch(shown)
    if duration is None:
        return shown
    count, unit = int(duration[1]), duration[2]
    return S.duration(unit, count)


def _parameter(
    definition: ParameterDefinition, rows: dict[str, ParameterRow]
) -> BegParameter:
    kind = _kind(definition)
    choices = [
        BegChoice(choice.id, text(choice.text, vendor_texts))
        for choice in (definition.choices or () if kind == "choice" else ())
    ]
    value = rows[definition.key].value
    shown = shown_value(definition, value)
    shown_text = _value_text(definition, shown)
    if kind == "choice" and all(choice.value != shown for choice in choices):
        off = definition.name == _OPERATING_MODE and shown == _CHANNEL_1_OFF
        shown_text = text("LNG_PARAM_CH1_DEACTIVE", vendor_texts) if off else str(shown)
        choices.append(BegChoice(shown, shown_text))
    elif kind == "level" and value == MASK:
        shown_text = text("LNG_PARAM_DEACTIVE", vendor_texts)
    return BegParameter(
        key=definition.key,
        section=_section(definition),
        name=_label(definition.base_name),
        value=value,
        shown_value=shown,
        text=shown_text,
        enabled=parameter_enabled(definition.key, rows),
        kind=kind,
        minimum=definition.minimum,
        maximum=definition.maximum,
        unit=definition.unit,
        choices=tuple(choices),
    )


def _role(device_type: int) -> str:
    if is_light(device_type):
        return "lamp"
    return "push_button" if is_pb(device_type) else "control"


def _device(gateway: Gateway, device: DaliDevice) -> BegDevice:
    rows = opened_rows(device)
    parameters = tuple(
        _parameter(definition, rows)
        for definition in device_definitions(device)
        if definition.dca and definition.key in rows
    )
    scenes: tuple[int | None, ...] = ()
    if is_light(device.device_type):
        levels = [
            None if row is None else row.value
            for row in (rows.get(scene_key(n)) for n in range(SCENE_COUNT))
        ]
        scenes = tuple(None if v in (None, MASK, 255) else v for v in levels)
    bound = 1 <= device.device_number <= editing.DEVICE_NUMBERS
    return BegDevice(
        id=device.id,
        name=device.name,
        type_name=device_profile(
            device.device_type, device.part_number, vendor_texts
        ).name,
        device_type=device.device_type,
        role=_role(device.device_type),
        short_address=device.short_address if device.short_address < 64 else None,
        location=device.location,
        device_number=device.device_number - 1 if bound else None,
        highest_device_number=editing.max_device_number(gateway, device) - 1,
        channels=device.channels,
        virtual=device.virtual,
        groups=device_groups(device),
        scenes=scenes,
        parameters=parameters,
    )


def _whole(value: str | None) -> int | None:
    try:
        return None if value is None else int(value)
    except ValueError:
        return None


class BegDaliMixin(Declared):
    @staticmethod
    def is_beg_dali(device: Device | None) -> bool:
        return is_beg_dali(device)

    def _beg_device(self, node_id: int) -> Device:
        device = self.find_device_by_node_id(node_id)
        if device is None or not is_beg_dali(device):
            raise ValueError(S.NOT_A_GATEWAY)
        return device

    def without_beg_binding(
        self, device: Device, params: Iterable[tuple[str, str]]
    ) -> list[tuple[str, str]]:
        """The parameter values ``params`` for ``device``: without those that follow the device
        numbers of its configuration when it has one of its own, which it keeps."""
        own: frozenset[str] = frozenset()
        if is_beg_dali(device) and self._beg_record(device)[0] is not None:
            assert device.app is not None
            own = ets.binding_refs(device.app.id)
        return [(ref, value) for ref, value in params if ref not in own]

    @staticmethod
    def _beg_record(
        device: Device,
    ) -> tuple[BinaryDataEntry | None, tuple[str, ...]]:
        """The entry the configuration is read from (see ``beg_record``), and the entries of
        the older name, which the app deletes when it stores the configuration."""
        entries = [BinaryDataEntry.of(row) for row in device.binary_data]
        older = tuple(e.name for e in entries if e.name.startswith(_OLDER_NAME))
        return beg_record(entries, device.individual_address), older

    def _beg_project(
        self, device: Device
    ) -> tuple[Project, BinaryDataEntry | None, tuple[str, ...]]:
        """The stored configuration with its entry, or the empty one the app starts with and
        None, with the entries of the older name (see ``_beg_record``)."""
        assert device.app is not None
        record, older = self._beg_record(device)
        if record is None:
            date = datetime.now()
            address = device.individual_address
            return editing.new_project(device.app.id, address, date), None, older
        # The app takes the hardware version of the application, not the stored one.
        project = editing.for_application(parse_blob(record.data), device.app.id)
        if not project.gateways:
            raise ValueError("no gateway")
        return project, record, older

    def _beg_mismatches(
        self, device: Device, gateway: Gateway
    ) -> tuple[int, ...] | None:
        """The device numbers whose application parameters do not match the binding; None
        for an application whose parameters are not known."""
        assert device.app is not None
        wanted = ets.ets_parameter_values(device.app.id, gateway)
        if not wanted:
            return None
        values = {
            value.parameter_id: number
            for value in wanted
            if (number := _whole(device.get_param_value(value.ref_id))) is not None
        }
        return ets.binding_mismatches(device.app.id, gateway, values)

    @revision_cached_by_args
    def beg_dali(self, node_id: int) -> BegSummary:
        """The configuration of the B.E.G. DALI gateway as its B.E.G. DALI tab shows it, the
        texts in the UI language. Shared by every caller until the next change: do not change
        it."""
        device = self._beg_device(node_id)
        assert device.app is not None
        model = _model(device.app.id)
        try:
            project, record, _older = self._beg_project(device)
        except ValueError as exc:
            return BegSummary(True, str(exc), model, "", "", "", (), (), False, ())
        gateway = project.gateways[0]
        mismatches = self._beg_mismatches(device, gateway)
        return BegSummary(
            stored=record is not None,
            error=None,
            model=model,
            hardware_version=gateway.hw_version,
            name=gateway.name,
            description=gateway.description,
            scene_names=gateway.scene_names,
            devices=tuple(_device(gateway, d) for d in gateway.devices),
            binding_checked=mismatches is not None,
            mismatches=mismatches or (),
        )

    def _beg_change(
        self, node_id: int, label: str, change: Callable[[Project], Project]
    ) -> None:
        """Make ``change`` on the configuration (the app's empty one when none is stored) and
        store it as one undo step labelled ``label``; nothing when ``change`` gives the
        configuration itself."""
        device = self._beg_device(node_id)
        try:
            project, record, older = self._beg_project(device)
        except ValueError as exc:
            raise ValueError(S.UNREADABLE.format(error=exc)) from exc
        changed = change(project)
        if changed is project:
            return
        # The app keeps the gateway's individual address in the configuration as well.
        changed = editing.update_gateway(changed, address=device.individual_address)
        data = serialize_blob(changed)
        step = f"{device_label(device)}: {label}"
        if not older:
            self.persist_device_blob(device, BLOB_NAME, data, label=step)
            return
        # Stored under the name the app gives it now, the older entries deleted with it.
        if self._pid is None or self._edit_blocked(node_id):
            return
        entry = BinaryDataEntry(BLOB_NAME, data)
        if record is not None:
            entry = replace(record, name=BLOB_NAME, data=data)
        with self.grouped_steps(step, structural=False):
            with self._io_lock:
                self._svc.copy_device_binary_data(
                    self._pid,
                    node_id,
                    [entry],
                    remove=older,
                )
            self._refresh_device(node_id)

    def beg_dali_set_parameter(
        self, node_id: int, dali_device: int, key: str, value: int
    ) -> None:
        """Set the parameter ``key`` (see ``BegParameter.key``) of a DALI device (its id) to
        ``value``; the groups and scenes that follow from it change with it."""
        self._beg_change(
            node_id,
            S.HISTORY_PARAMETER,
            lambda p: editing.set_parameter(p, dali_device, key, value),
        )

    def beg_dali_set_group(
        self,
        node_id: int,
        dali_device: int,
        group: int,
        member: bool,
        channel: int | None = None,
    ) -> None:
        """Put a DALI device into group ``group`` (0 to 15) or take it out: a lamp can be in
        any number of them, a control device sends to one (taken out, it sends to all), a
        push-button coupler's ``channel`` (from 1) sends to one."""
        self._beg_change(
            node_id,
            S.HISTORY_GROUP,
            lambda p: editing.set_group(p, dali_device, group, member, channel=channel),
        )

    def beg_dali_set_scene(
        self, node_id: int, dali_device: int, scene: int, level: int | None
    ) -> None:
        """Set the level (0 to 100 %) of a lamp in scene ``scene`` (0 to 15); None takes it out
        of the scene."""
        self._beg_change(
            node_id,
            S.HISTORY_SCENE,
            lambda p: editing.set_scene(p, dali_device, scene, level),
        )

    def beg_dali_set_location(
        self, node_id: int, dali_device: int, location: str
    ) -> None:
        """Set the location text of a DALI device."""
        self._beg_change(
            node_id,
            S.HISTORY_LOCATION,
            lambda p: editing.set_location(p, dali_device, location),
        )

    def beg_dali_set_device_number(
        self, node_id: int, dali_device: int, number: int | None
    ) -> None:
        """Bind a DALI device to the application's device number ``number`` (its parameters
        "Device n" and "Device Type n"; 0 to the device's ``highest_device_number``), None
        releases it. The application's parameters stay as they are, ``beg_dali`` tells when
        they do not match."""

        def change(project: Project) -> Project:
            if number is None:
                return editing.unbind_device_number(project, dali_device)
            gateway = project.gateways[0]
            device = editing.find_device(project, dali_device)
            highest = editing.max_device_number(gateway, device) - 1
            if not 0 <= number <= highest:
                raise ValueError(S.NUMBER_RANGE.format(maximum=highest))
            # The app stores the number counted from 1, 0 meaning unbound.
            try:
                return editing.bind_device_number(project, dali_device, number + 1)
            except editing.BegEditError:
                holders = sorted(
                    (
                        d
                        for d in gateway.devices
                        if d.device_number == number + 1
                        and d.id != dali_device
                        and d.line == device.line
                    ),
                    key=lambda d: is_cg(d.device_type) != is_cg(device.device_type),
                )
                if not holders:
                    raise
                taken = S.NUMBER_TAKEN.format(number=number, device=holders[0].name)
                raise ValueError(taken) from None

        self._beg_change(node_id, S.HISTORY_DEVICE_NUMBER, change)

    def beg_dali_set_gateway(
        self,
        node_id: int,
        *,
        name: str | None = None,
        description: str | None = None,
    ) -> None:
        """Set the gateway's name or description (None: left as it is)."""
        self._beg_change(
            node_id,
            S.HISTORY_GATEWAY,
            lambda p: editing.update_gateway(p, name=name, description=description),
        )
