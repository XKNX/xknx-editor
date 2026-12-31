"""The facade product and the motor of each channel of a Griesser actuator, as its
configuration picks them: the choice sets the channel's product and motor settings. Each
change is one undo step."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING

from xknxeditor.app.concurrency import revision_cached_by_args
from xknxeditor.app.device import Device, device_label
from xknxeditor.app.plugins.project.griesser.strings import S
from xknxeditor.app.plugins.project.griesser.view import GriesserView, griesser_view
from xknxeditor.app.plugins.project.service_mixins._declared import Declared
from xknxeditor.vendor import griesser

if TYPE_CHECKING:
    from xknxeditor.prod.parser_v2.application_indexer import ApplicationIndexer
    from xknxeditor.prod.parser_v2.calculation import ChangeSet

# The parameters of the last applications by name, by the identity of their indexer (it has
# no weak references); the indexer is kept with them so that its id is not reused meanwhile.
_NAMES: dict[int, tuple[ApplicationIndexer, dict[str, str]]] = {}
_NAMES_KEPT = 4


def _names(indexer: ApplicationIndexer) -> dict[str, str]:
    cached = _NAMES.get(id(indexer))
    if cached is not None and cached[0] is indexer:
        return cached[1]
    found = dict[str, str]()
    for ref_id in indexer.parameter_refs:
        if (name := indexer.parameter_name(ref_id)) is not None:
            found.setdefault(name, ref_id)
    _NAMES[id(indexer)] = (indexer, found)
    while len(_NAMES) > _NAMES_KEPT:
        del _NAMES[next(iter(_NAMES))]
    return found


def griesser_refs(device: Device) -> dict[str, str]:
    """The ref ids of the device's parameters by name; empty for another manufacturer's."""
    dyn = device.dynamic_ui
    if dyn is None or device.app is None:
        return {}
    if not device.app.id.startswith(f"{griesser.MANUFACTURER}_"):
        return {}
    return _names(dyn.indexer)


def griesser_channels(device: Device | None) -> list[int]:
    """The channels whose product and motor the device's configuration picks."""
    return [] if device is None else griesser.channels(griesser_refs(device))


def is_griesser(device: Device | None) -> bool:
    return bool(griesser_channels(device))


@dataclass(frozen=True)
class GriesserChannel:
    number: int
    description: str
    choice: griesser.Choice

    def motors(self) -> tuple[griesser.Motor, ...]:
        """The motors the channel's product can have; all of them for an unknown product."""
        product = self.choice.product
        return tuple(
            m for m in griesser.MOTORS if product is None or m.id in product.motors
        )

    def has(self, library: str, product: griesser.Product) -> bool:
        return self.choice.library == library and self.choice.product == product

    def may_have(self, library: str, product: griesser.Product) -> bool:
        """Whether the channel can be given ``product`` of ``library``: a hidden product
        only where it is already."""
        return not product.hidden or self.has(library, product)


class GriesserMixin(Declared):
    @staticmethod
    def is_griesser(device: Device | None) -> bool:
        return is_griesser(device)

    def _griesser_device(self, node_id: int) -> Device:
        device = self.find_device_by_node_id(node_id)
        if device is None or not is_griesser(device):
            raise ValueError(S.NOT_AN_ACTUATOR)
        return device

    @revision_cached_by_args
    def griesser(self, node_id: int) -> tuple[GriesserChannel, ...]:
        """Each channel's product and motor, of the channels the configuration shows. Shared
        by every caller until the next change."""
        device = self._griesser_device(node_id)
        refs = griesser_refs(device)
        dyn = device.dynamic_ui
        assert dyn is not None
        active = dyn.active_parameter_ref_ids()

        def value(name: str) -> str | None:
            ref = refs.get(name)
            return None if ref is None else device.get_param_value(ref)

        return tuple(
            GriesserChannel(
                number=n,
                description=value(griesser.parameter(griesser.DESCRIPTION, n)) or "",
                choice=griesser.choice_of(value, n),
            )
            for n in griesser_channels(device)
            if refs[griesser.parameter(griesser.PRODUCT, n)] in active
        )

    @revision_cached_by_args
    def griesser_view(self, node_id: int) -> GriesserView:
        """What the Griesser tab shows and offers for each channel, in the current
        language."""
        return griesser_view(self.griesser(node_id))

    def _griesser_channels(
        self, node_id: int, numbers: Sequence[int]
    ) -> list[GriesserChannel]:
        if not numbers:
            raise ValueError(S.NO_CHANNEL)
        current = {c.number: c for c in self.griesser(node_id)}
        found: list[GriesserChannel] = []
        for number in numbers:
            channel = current.get(number)
            if channel is None:
                raise ValueError(S.UNKNOWN_CHANNEL.format(channel=number))
            found.append(channel)
        return found

    def griesser_set(
        self,
        node_id: int,
        channels: Sequence[int],
        *,
        library: str | None = None,
        product: int | None = None,
        motor: int | None = None,
    ) -> None:
        """Give ``channels`` the ``product`` of ``library`` and/or the ``motor`` (ids), with the
        settings they set, as one undo step. Without a motor a new product keeps the channel's
        when it can have it, else it gets the product's own; a product, also the same one
        again, sets its settings anew. A hidden product is only set again where it is."""
        if reason := self.programming_conflict(node_id):
            raise ValueError(reason)
        device = self._griesser_device(node_id)
        if product is None and library is None and motor is None:
            raise ValueError(S.NOTHING_TO_CHANGE)
        chosen: tuple[str, griesser.Product] | None = None
        if product is not None or library is not None:
            found = (
                griesser.find_product(library, product)
                if library is not None and product is not None
                else None
            )
            if found is None or library is None:
                raise ValueError(S.UNKNOWN_PRODUCT)
            chosen = (library, found)
        names: dict[str, str] = {}
        for channel in self._griesser_channels(node_id, channels):
            if chosen is not None and not channel.may_have(*chosen):
                raise ValueError(S.UNKNOWN_PRODUCT)
            target = chosen[1] if chosen is not None else channel.choice.product
            allowed = (
                target.motors
                if target is not None
                else tuple(m.id for m in griesser.MOTORS)
            )
            motor_id = motor
            if motor_id is None:
                motor_id = channel.choice.motor_id
                if motor_id not in allowed and target is not None:
                    motor_id = target.default_motor
            found_motor = griesser.find_motor(motor_id)
            if found_motor is None or motor_id not in allowed:
                raise ValueError(S.MOTOR_NOT_OFFERED.format(channel=channel.number))
            names.update(griesser.edits(channel.number, found_motor, chosen))
        label = S.CHANGE_PRODUCT if chosen is not None else S.CHANGE_MOTOR
        self._griesser_write(device, names, label)

    def griesser_copy(self, node_id: int, source: int, channels: Sequence[int]) -> None:
        """Give ``channels`` the product and motor of channel ``source`` with their settings
        as it has them, as one undo step. A hidden product only goes where it is."""
        if reason := self.programming_conflict(node_id):
            raise ValueError(reason)
        device = self._griesser_device(node_id)
        (origin,) = self._griesser_channels(node_id, [source])
        refs = griesser_refs(device)

        def value(name: str) -> str | None:
            return device.get_param_value(refs[name])

        names: dict[str, str] = {}
        product = origin.choice.product
        for channel in self._griesser_channels(node_id, channels):
            if channel.number == origin.number:
                continue
            if product is not None and not channel.may_have(
                origin.choice.library, product
            ):
                raise ValueError(S.UNKNOWN_PRODUCT)
            names.update(griesser.copied(value, origin.number, channel.number))
        self._griesser_write(device, names, S.CHANGE_PRODUCT)

    def _griesser_write(
        self, device: Device, names: dict[str, str], label: str
    ) -> None:
        """Write the parameter values (by name) raw as one undo step; nothing when they are
        the device's already."""
        from xknxeditor.prod.script.values import check_value

        refs = griesser_refs(device)
        dyn = device.dynamic_ui
        assert dyn is not None
        edits = {
            refs[name]: check_value(
                value, dyn.indexer.type_of(refs[name]), text_encoding=dyn.text_encoding
            )
            for name, value in names.items()
        }
        changes: ChangeSet = {
            ref: (old, value)
            for ref, value in edits.items()
            if (old := device.get_param_value(ref)) != value
        }
        if not changes:
            return
        title = f"{device_label(device)}: {label}"
        with self.one_undo_step(title, atomic=True):
            old_active = self.parameter_driven_com_objects(device)
            device.apply_param_values({ref: new for ref, (_, new) in changes.items()})
            try:
                self._persist_param_changes(device, changes, old_active, label=title)
            except Exception:
                device.apply_param_values({r: old for r, (old, _) in changes.items()})
                self._refresh_device(device.node_id)
                raise
