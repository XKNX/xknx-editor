import contextlib
import functools
from collections.abc import (
    Callable,
    Collection,
    Generator,
    Mapping,
)
from dataclasses import replace
from typing import TYPE_CHECKING, Any, cast

from xknxeditor.app.device import (
    ComObject,
    Device,
    device_label,
)
from xknxeditor.app.dpt import dpt_from_token
from xknxeditor.app.dpt_formats import type_label
from xknxeditor.app.plugin_providers import fixed_priority
from xknxeditor.app.plugins.logger.service import SHOWN_AS_TOAST
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service_mixins._declared import Declared
from xknxeditor.app.plugins.project.service_mixins.security_rules import (
    flags_let_send,
)
from xknxeditor.namespaces.intermediate import (
    ComObjectInstanceRef,
)
from xknxeditor.namespaces.intermediate.enable_t import Enable
from xknxeditor.proj.core.addressing import (
    format_ga,
)
from xknxeditor.proj.core.dpt import normalize_datapoint_type

if TYPE_CHECKING:
    from xknxeditor.proj.core.service import (
        LinkAddress,
    )
    from xknxeditor.proj.models import ComObject as ComObjectRow

__all__ = [
    "_FLAG_COLUMNS",
    "ComObjectsMixin",
    "_co_instance_ref_from_row",
    "object_history_target",
]


# The log entry of a link to a group address of another data point type.
LINKED_OTHER_TYPE = (
    "linked com-object DPT differs from group address DPT; keeping existing"
)

# How many of these links a message names; the others are counted.
_OTHER_TYPES_SHOWN = 5

_FLAG_COLUMNS: dict[str, str] = {
    "communication": "communication_flag",
    "read": "read_flag",
    "write": "write_flag",
    "transmit": "transmit_flag",
    "update": "update_flag",
    "read_on_init": "read_on_init_flag",
}


def _co_instance_ref_from_row(
    row: Any, ref_id: str | None = None
) -> ComObjectInstanceRef | None:
    def _e(v: bool | None) -> Enable | None:
        return None if v is None else (Enable.ENABLED if v else Enable.DISABLED)

    from xknxeditor.namespaces.intermediate import ComObjectPriority

    priority = getattr(row, "priority", None)
    datapoint_type = getattr(row, "datapoint_type_override", None)
    if (
        priority is None
        and datapoint_type is None
        and all(
            getattr(row, col) is None
            for col in (
                "communication_flag",
                "read_flag",
                "write_flag",
                "transmit_flag",
                "update_flag",
                "read_on_init_flag",
            )
        )
    ):
        return None
    return ComObjectInstanceRef(
        ref_id=ref_id if ref_id is not None else row.ref_id,
        priority=ComObjectPriority(priority) if priority is not None else None,
        datapoint_type=[datapoint_type] if datapoint_type else [],
        communication_flag=_e(row.communication_flag),
        read_flag=_e(row.read_flag),
        write_flag=_e(row.write_flag),
        transmit_flag=_e(row.transmit_flag),
        update_flag=_e(row.update_flag),
        read_on_init_flag=_e(row.read_on_init_flag),
    )


def object_history_target(device: Device, co: ComObject) -> str:
    """A group object as the history names it: the device's individual address (its name
    without one), the object's number and name ("1.1.5 #1 Step")."""
    return " ".join(
        part
        for part in (
            device.individual_address or device.display_name,
            f"#{co.number}",
            co.name,
        )
        if part
    )


class ComObjectsMixin(Declared):
    def product_flags(
        self, device: Device, co_ids: Collection[str]
    ) -> dict[str, dict[str, bool]]:
        """The flags the group objects ``co_ids`` have by default, without what was changed on
        the device: those the plug-in gives them for its configuration, else those of the
        product. One whose product is not known is left out."""
        roles = self._object_roles(device) or {}
        dyn = device.dynamic_ui
        found: dict[str, dict[str, bool]] = {}
        for co_id in co_ids:
            if co_id in roles:
                given = roles[co_id][0].flags
                found[co_id] = {name: bool(given.get(name)) for name in _FLAG_COLUMNS}
            elif (
                dyn is not None
                and (flags := dyn.product_com_object_flags(co_id)) is not None
            ):
                found[co_id] = flags
        return found

    def set_flag(self, device: Device, co_id: str, flag_name: str, value: bool) -> None:
        if self._pid is None or self._edit_blocked(device.node_id):
            return
        co = device.find_com_object(co_id)
        column = _FLAG_COLUMNS.get(flag_name)
        if co is None or co.db_id is None or column is None:
            return
        row = self._find_com_object_row(co.db_id)
        if row is None or (
            getattr(row, column) == value
            and getattr(row, column + "_override") == value
        ):
            return
        target = object_history_target(device, co)
        if self._set_native_object_fields(
            device,
            co_id,
            {column: value, column + "_override": value},
            S.HISTORY_EV_SET_FLAG,
            {
                "type": "SetComObjectFlag",
                "data": {"target": target, "flag": column, "value": value},
            },
        ):
            return
        step = functools.partial(
            self._svc.set_com_object_flag,
            self._pid,
            co.db_id,
            column,
            value,
            target=target,
        )
        # Once it can send, the object takes a place in the tables of the devices that hear it.
        starts_sending = not flags_let_send(co.flags) and flags_let_send(
            replace(co.flags, **{flag_name: value})
        )
        if (
            self._step_blocked(step)
            or (starts_sending and self._tables_full(step))
            or not step()
        ):
            return
        # In place instead of a full rebuild (which would reset the Configure panel's tree/edit
        # state): reflect on the live com-object and push the com-object's full override set into the
        # live dynamic UI — exactly what a rebuild reconstructs from the DB — then bump non-structurally
        # so revision-keyed panels (Health/Cockpit) refresh.
        setattr(co.flags, flag_name, value)
        device.edited_in_place = True
        row = self._find_com_object_row(co.db_id)
        if row is not None:
            coir = _co_instance_ref_from_row(row, ref_id=co_id) or ComObjectInstanceRef(
                ref_id=co_id
            )
            device.set_com_obj_instance_ref(co_id, coir)
        self._bump(structural=False)

    def set_com_object_datapoint_type(
        self, device: Device, co_id: str, value: str | None
    ) -> None:
        """Pin (or clear with an empty/``None`` ``value``) the per-instance DatapointType of a group
        object. ``value`` is a dotted code (``5.001``) or ETS token (``DPST-5-1``); clearing inherits
        the application/product default again."""
        if self._pid is None or self._edit_blocked(device.node_id):
            return
        co = device.find_com_object(co_id)
        if co is None or co.db_id is None:
            return
        token = normalize_datapoint_type(value) if value else None
        if not self._svc.set_com_object_datapoint_type(
            self._pid, co.db_id, token, target=object_history_target(device, co)
        ):
            return
        # Reflect on the live com-object. With a value, update the override and the resolved display
        # DPT in place (non-structural bump keeps the Configure tree/edit state). On a clear, the
        # default DPT is only known after a rebuild, so bump structurally to pull it from the catalog.
        co.datapoint_type_override = token
        row = self._find_com_object_row(co.db_id)
        if row is not None:
            device.set_com_obj_instance_ref(
                co_id,
                _co_instance_ref_from_row(row, co_id)
                or ComObjectInstanceRef(ref_id=co_id),
            )
        if token:
            co.dpt = dpt_from_token(token)
        device.edited_in_place = True
        self._bump(structural=token is None)

    def set_com_object_priority(
        self, device: Device, co_id: str, value: str | None
    ) -> None:
        """Set (or clear with ``None``, inherit the default) the per-instance Priority of a group
        object."""
        if self._pid is None or self._edit_blocked(device.node_id):
            return
        co = device.find_com_object(co_id)
        if co is None or co.db_id is None:
            return
        from xknxeditor.proj.core.events import COM_OBJECT_PRIORITIES

        if value is not None and value not in COM_OBJECT_PRIORITIES:
            raise ValueError(f"Unknown com-object priority {value!r}")
        row = self._find_com_object_row(co.db_id)
        if row is None:
            return
        # The value stored already is no edit, unless the device cannot get it: then it is
        # refused below like any other.
        if row.priority == value and (
            value is None or fixed_priority(device) in (None, value)
        ):
            return
        target = object_history_target(device, co)
        if self._set_native_object_fields(
            device,
            co_id,
            {"priority": value},
            S.HISTORY_EV_SET_PRIORITY,
            {
                "type": "SetComObjectPriority",
                "data": {"target": target, "priority": value},
            },
        ):
            return
        if not self._svc.set_com_object_priority(
            self._pid, co.db_id, value, target=target
        ):
            return
        row = self._find_com_object_row(co.db_id)
        if row is not None:
            device.set_com_obj_instance_ref(
                co_id,
                _co_instance_ref_from_row(row, co_id)
                or ComObjectInstanceRef(ref_id=co_id),
            )
        # Set: reflect in place (non-structural). Clear: the default is only known after a rebuild.
        if value:
            co.priority = value
        device.edited_in_place = True
        self._bump(structural=value is None)

    def _set_native_object_fields(
        self,
        device: Device,
        reference: str,
        fields: Mapping[str, Any],
        label: str,
        label_as: Mapping[str, Any] | None = None,
    ) -> bool:
        """Change a group object of a device configured through a plug-in; ``label_as`` names
        the step in the history as that event (worded when shown)."""
        from xknxeditor.app.plugin_providers import (
            NativeObjectEditValidator,
            provider_for,
        )

        with self._io_lock:
            current = self.find_device_by_node_id(device.node_id) or device
            provider = provider_for(current)
            if provider is None:
                return False
            if hasattr(provider, "validate_object_edit"):
                cast(NativeObjectEditValidator, provider).validate_object_edit(
                    current, fields
                )
            state = provider.read(current)
            sources = (
                state.objects if state.source_objects is None else state.source_objects
            )
            source = next((obj for obj in sources if obj.reference == reference), None)
            if source is None:
                raise ValueError("Group object has no unique compatible native role")
            target = next(obj for obj in state.objects if obj.key == source.key)
            self._configure_plugin(
                current,
                provider,
                state,
                label=label,
                object_changes={target.reference: fields},
                label_as=label_as,
            )
            return True

    def set_com_object_description(
        self, device: Device, co_id: str, value: str | None
    ) -> None:
        """Set (or clear with an empty/``None`` value) the per-instance Description of a group
        object. The description is shown as a tooltip; it has no application default to fall back to,
        so a clear just empties it."""
        if self._pid is None:
            return
        co = device.find_com_object(co_id)
        if co is None or co.db_id is None:
            return
        normalized = value or None
        if not self._svc.set_com_object_description(
            self._pid, co.db_id, normalized, target=object_history_target(device, co)
        ):
            return
        co.description = normalized or ""
        device.edited_in_place = True
        self._bump(structural=False)

    def _find_com_object_row(self, co_db_id: int) -> "ComObjectRow | None":
        """The core ComObject ORM row for ``co_db_id`` (to rebuild its instance-ref overrides)."""
        if self._pid is None:
            return None
        from xknxeditor.proj.models import ComObject as ComObjectRow

        return self._svc.row(self._pid, ComObjectRow, co_db_id)

    def link_com_object_to_ga(
        self,
        com_object_id: int,
        group_address_id: int,
        is_sending: bool = False,
        *,
        on_refused: Callable[[str], None] | None = None,
    ) -> int | None:
        """Link a group object to a group address; the id of the link, or None when it was
        refused. ``on_refused`` gets the reason when KNX Secure does not allow the link, before
        it is logged. One that is there already stays the only one, and its id is returned;
        ``is_sending`` lets the object send on it."""
        if self._pid is None or self._link_blocked(com_object_id, group_address_id):
            return None
        for link in self.get_links_for_com_object(com_object_id):
            if link.group_address_id == group_address_id and (
                link.is_sending or not is_sending
            ):
                return link.id
        from xknxeditor.proj import GroupAddressSecurityError

        def refuse(reason: str) -> None:
            if on_refused is not None:
                on_refused(reason)
            self._log.error(reason)

        with self._svc.address_for_link(
            self._pid, group_address_id, com_object_id
        ) as ga:
            if ga is None:
                return None
            if self._link_would_unsecure(com_object_id, ga):
                refuse(S.GA_SECURE_REQUIRED)
                return None
            full = self._security_tables_overflow(
                com_object_id, ga, is_sending=is_sending
            )
            if full is not None:
                refuse(S.GA_SECURE_TABLES_FULL.format(device=full))
                return None
            derive = self._dpt_to_derive_on_link(com_object_id, ga)
            step = functools.partial(
                self._svc.link_com_object,
                self._pid,
                com_object_id,
                group_address_id,
                sending=is_sending,
                derive_datapoint_type=derive,
                target=self._object_history_target_of(com_object_id),
            )
            if self._step_blocked(step):
                return None
            try:
                with self.noticing_unsecured():
                    link_id = step()
            except GroupAddressSecurityError:
                refuse(S.GA_SECURE_LINK_REFUSED)
                return None
            self._note_other_type(com_object_id, ga)
        self._bump_linked()
        return link_id

    def set_com_object_sending(self, com_object_id: int, group_address_id: int) -> bool:
        """Let a group object send on this one of the group addresses it is linked to, in place
        of the one it sent on, as one undo step. Checked like a new link; refused also when the
        device's plug-in configuration decides on it. Returns whether the object sends on the
        group address now; raises ``ValueError`` when it is not linked to it."""
        if self._pid is None:
            return False
        link = next(
            (
                link
                for link in self.get_links_for_com_object(com_object_id)
                if link.group_address_id == group_address_id
            ),
            None,
        )
        if link is None:
            raise ValueError("The group object is not linked to this group address")
        if link.is_sending:
            return True
        if self._plugin_decides_sending(com_object_id):
            self._refuse_edit(S.PLUGIN_DECIDES_SENDING)
            return False
        with self._svc.address_for_link(
            self._pid, group_address_id, com_object_id
        ) as ga:
            if ga is None:
                return False
            full = self._security_tables_overflow(com_object_id, ga, link.id)
            if full is not None:
                self._refuse_edit(S.GA_SECURE_TABLES_FULL.format(device=full))
                return False
            step = functools.partial(
                self._svc.set_com_object_sending,
                self._pid,
                link.id,
                target=self._object_history_target_of(com_object_id),
            )
            if self._step_blocked(step):
                return False
            step()
            # A type that differs is told, as on linking. The address keeps the one it has.
            self._note_other_type(com_object_id, ga, sending=True)
        self._bump(structural=False)
        return True

    def _plugin_decides_sending(self, com_object_id: int) -> bool:
        """Whether the plug-in configuration of the group object's device decides on which
        address the object sends, so that the project's choice would not reach the device."""
        from xknxeditor.app.plugin_providers import SendingAddressProvider, provider_for

        entry = self._objects_by_id().get(com_object_id)
        if entry is None:
            return False
        device, co = entry
        provider = provider_for(device)
        return isinstance(
            provider, SendingAddressProvider
        ) and provider.decides_sending(device, co.id)

    def _object_history_target_of(self, co_db_id: int) -> str:
        """The group object with the database id ``co_db_id`` as the history names it ("" when
        it is not shown)."""
        entry = self._objects_by_id().get(co_db_id)
        return object_history_target(*entry) if entry else ""

    def _com_object_dpt_token(self, co_db_id: int) -> str | None:
        """The ETS DPT token of a com-object (resolved via the cached device view-models)."""
        entry = self._objects_by_id().get(co_db_id)
        return entry[1].dpt.token if entry else None

    def _dpt_to_derive_on_link(
        self, com_object_id: int, ga: "LinkAddress"
    ) -> str | None:
        """DPT token to type the group address with on link, or ``None`` to leave it.

        Only an empty group-address DPT is filled; a differing existing one is kept (and told, see
        :meth:`_note_other_type`), never overwritten.
        """
        if ga.datapoint_type:
            return None
        return self._com_object_dpt_token(com_object_id) or None

    def _note_other_type(
        self, com_object_id: int, ga: "LinkAddress", *, sending: bool = False
    ) -> None:
        """The group object was linked to ``ga`` (``sending``: made to send on it): when that had
        another data point type, it is logged and the user is told (see
        :meth:`_other_types_notice`)."""
        token = self._com_object_dpt_token(com_object_id)
        if not token or not ga.datapoint_type or ga.datapoint_type == token:
            return
        log = functools.partial(
            self._log.warning,
            LINKED_OTHER_TYPE,
            group_address=format_ga(ga.address, self.group_address_style),
            existing=ga.datapoint_type,
            com_object=token,
            shown=SHOWN_AS_TOAST,
        )

        def tell() -> None:
            log()
            pair = (com_object_id, ga.id)
            self._other_types[pair] = sending or self._other_types.get(pair, False)

        self._tell_when_made(tell)

    @contextlib.contextmanager
    def _one_message_for_links(self) -> Generator[None]:
        """The links made inside are told in one message at the end, also when they are made on
        another thread while the window goes on drawing."""
        self._linking_actions.append(None)
        try:
            yield
        finally:
            self._linking_actions.pop()

    def _other_types_notice(self) -> str | None:
        """The message about the group objects linked since the last call to a group address of
        another data point type; None without one. Those not linked any more, as after an undo,
        and those whose types are the same by now are left out."""
        # Not while another thread has the project: the next frame tells it.
        if (
            not self._other_types
            or self._linking_actions
            or not self._io_lock.acquire(blocking=False)
        ):
            return None
        try:
            lines = self._other_types_lines()
            self._other_types.clear()
        finally:
            self._io_lock.release()
        if not lines:
            return None
        text = "\n".join(lines[:_OTHER_TYPES_SHOWN])
        if (more := len(lines) - _OTHER_TYPES_SHOWN) > 0:
            text += "\n" + S.PARAMETER_REMOVED_LINKS_MORE.format(count=more)
        # The toast then leads to the entry of the last link instead of adding one.
        self._log.told_as(LINKED_OTHER_TYPE, text)
        return text

    def _other_types_lines(self) -> list[str]:
        """A line for each of the noted links that is still there, by group address."""
        links = {
            (link.com_object_id, link.group_address_id): link.is_sending
            for link in self.device_links()
        }
        found: list[tuple[tuple[int, int, str, int], str]] = []
        names = self.type_names()
        objects = self._objects_by_id()
        addresses = {ga.id: ga for ga in self.group_addresses}
        for (object_id, ga_id), made_sending in self._other_types.items():
            is_sending = links.get((object_id, ga_id))
            entry, ga = objects.get(object_id), addresses.get(ga_id)
            if entry is None or ga is None or is_sending is None:
                continue
            device, co = entry
            token = co.dpt.token
            if (
                (made_sending and not is_sending)
                or not token
                or not ga.datapoint_type
                or ga.datapoint_type == token
            ):
                continue
            text = S.LINKED_OTHER_TYPE.format(
                device=device_label(device),
                object=f"{co.number} {co.name}".strip(),
                object_type=type_label(token, names) or token,
                address=f"{ga.address} {ga.name}".strip(),
                type=type_label(ga.datapoint_type, names) or ga.datapoint_type,
            )
            found.append(((ga.raw, ga.id, device_label(device), co.number), text))
        return [text for _, text in sorted(found)]

    def unlink_com_object_from_ga(
        self,
        assignment_id: int,
        com_object_id: int = 0,
        group_address_id: int = 0,
        is_sending: bool = False,
    ) -> None:
        if self._pid is None:
            return
        co_db_id = com_object_id or self._svc.com_object_of_link(
            self._pid, assignment_id
        )
        if self.programming_conflict(None) is not None and any(
            self._edit_blocked(node)
            for node in self._svc.devices_affected_by_unlink(self._pid, assignment_id)
        ):
            return
        step = functools.partial(
            self._svc.unlink_com_object,
            self._pid,
            assignment_id,
            target=self._object_history_target_of(co_db_id) if co_db_id else "",
        )
        if self._step_blocked(step):
            return
        with self.noticing_outgrown():
            step()
        self._bump(structural=False)
