import contextlib
import datetime
import functools
from collections import defaultdict
from collections.abc import (
    Callable,
    Collection,
    Generator,
    Iterable,
    Iterator,
    Mapping,
)
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from xknxeditor.app.concurrency import (
    io_guarded,
    revision_cached,
)
from xknxeditor.app.device import (
    ComObject,
    Device,
    UnloadedDevice,
    device_label,
)
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service_mixins._declared import Declared
from xknxeditor.app.plugins.project.service_mixins.downloads import (
    _ALL_LOADED,
    _parse_individual_address,
)
from xknxeditor.app.plugins.project.service_mixins.security_rules import (
    IpSecureInterface,
    IpSecureSettings,
    KeyringExport,
    _app_bus_interfaces,
    _bus_interfaces,
    _int_or,
    _secure_sender_score,
    _security_role_masks,
    _tunnelling_interfaces,
    flags_let_send,
    tunnelling_users,
)
from xknxeditor.prod import Application
from xknxeditor.proj.core.ip_secure import PASSWORD_ACCESS_TYPES
from xknxeditor.proj.core.medium import IP_ROUTER_MASKS
from xknxeditor.proj.core.whole_file import write_whole

if TYPE_CHECKING:
    from xknxeditor.app.plugins.connection.service import SecureTunnel
    from xknxeditor.download.secure_config import GroupSecurity
    from xknxeditor.proj import ProjectService as _ProjectService
    from xknxeditor.proj.core.fdsk import Fdsk
    from xknxeditor.proj.core.service import (
        DeviceKeys,
        GroupAddressSecurityError,
        LinkAddress,
        SecureCommissioningImpact,
    )

# How many group addresses the message about those now in the clear names, and how many devices
# the one about security tables that are too small.
_UNSECURED_SHOWN = 5
_OUTGROWN_SHOWN = 5

__all__ = [
    "FACTORY_RESET",
    "OutgrownTables",
    "SecurityAnswers",
    "SecurityMixin",
    "SecurityTablesFull",
]


# The erase code of a factory reset with the individual address, and the parts of a device a Master
# Reset takes by its erase code (KNX Application Layer, A_Restart): the individual address, the
# application, the parameters, the links, everything but the address.
FACTORY_RESET = 2
_LOST_BY_RESET: dict[int, tuple[str, ...]] = {
    FACTORY_RESET: _ALL_LOADED,
    3: ("individual_address_loaded",),
    4: (
        "application_program_loaded",
        "communication_part_loaded",
        "parameters_loaded",
    ),
    5: ("parameters_loaded",),
    6: ("communication_part_loaded",),
    7: tuple(part for part in _ALL_LOADED if part != "individual_address_loaded"),
}


class SecurityTablesFull(ValueError):
    """Copies were not made: a device has no room for them in its security tables, which the
    text says."""


def _table_owner(device: Device) -> str:
    """How a message names the device whose security tables are full."""
    return f"{device.individual_address or '-'} {device.display_name}".strip()


def _limits(device: Device) -> tuple[int, int]:
    """How many group keys (``MaxSecurityGroupKeyTableEntries``) and individual addresses
    (``MaxSecurityIndividualAddressEntries``) the device's application allows; 0: any
    number."""
    if device.app is None:
        return 0, 0
    # Not from the program: a group address can have devices of many applications.
    facts = device.app.facts
    return (
        facts.max_security_group_key_table_entries,
        facts.max_security_individual_address_entries,
    )


@dataclass(frozen=True)
class OutgrownTables:
    """A device whose security tables need more than its application allows: how many group keys
    and individual addresses (of senders) they need, and how many places they have (0: any
    number)."""

    device: Device
    group_keys: int
    group_key_places: int
    senders: int
    sender_places: int

    def lines(self) -> list[str]:
        """What a message says about it, a line per table."""
        return [
            text.format(device=_table_owner(self.device), places=places, needed=needed)
            for text, needed, places in (
                (S.SECURE_TABLES_KEYS_NEEDED, self.group_keys, self.group_key_places),
                (S.SECURE_TABLES_SENDERS_NEEDED, self.senders, self.sender_places),
            )
            if places and needed > places
        ]


def _all_outgrown(
    devices: Mapping[int, Device],
    before: Mapping[int, tuple[int, int]],
    after: Mapping[int, tuple[int, int]],
) -> Iterator[OutgrownTables]:
    """Those of ``devices`` (by node id) with a security table that has outgrown what their
    application allows, by the sizes ``before`` and ``after`` a step: a table that is too large
    already but does not grow is no obstacle."""
    for node_id, size in after.items():
        old = before.get(node_id, (0, 0))
        grown = [n for n in (0, 1) if size[n] > old[n]]
        # The limits last: the first time, they are read from the product's file.
        if not grown or (device := devices.get(node_id)) is None:
            continue
        limits = _limits(device)
        if any(limits[n] and size[n] > limits[n] for n in grown):
            yield OutgrownTables(device, size[0], limits[0], size[1], limits[1])


def _any_grown(
    before: Mapping[int, tuple[int, int]], after: Mapping[int, tuple[int, int]]
) -> bool:
    """Whether a security table is larger by the sizes ``after`` a step than ``before`` it."""
    return any(
        size[n] > before.get(node_id, (0, 0))[n]
        for node_id, size in after.items()
        for n in (0, 1)
    )


def _outgrown(
    devices: Mapping[int, Device],
    before: Mapping[int, tuple[int, int]],
    after: Mapping[int, tuple[int, int]],
) -> Device | None:
    """The first device of :func:`_all_outgrown`."""
    first = next(_all_outgrown(devices, before, after), None)
    return None if first is None else first.device


def _near_their_limits(
    svc: "_ProjectService",
    pid: str,
    devices: Mapping[int, Device],
    new_links: int = 0,
) -> dict[int, Device]:
    """Those of ``devices`` (by node id) whose security tables could need more than their
    application allows, with ``new_links`` more group addresses each. Mostly no table can reach
    its limit, which is known without counting them."""
    linked, senders = svc.security_table_bounds(pid, list(devices))
    return {
        node_id: device
        for node_id, device in devices.items()
        for keys_limit, senders_limit in [_limits(device)]
        if (keys_limit and linked[node_id] + new_links > keys_limit)
        or (senders_limit and senders > senders_limit)
    }


@dataclass
class SecurityAnswers:
    """What :meth:`SecurityMixin.asking_security_once` has asked, at the ``revision`` of the
    project: which devices (by node id) are commissioned securely and which group objects (by
    database id) require security."""

    revision: int
    secure: dict[int, bool] = field(default_factory=dict[int, bool])
    required: dict[int, bool] = field(default_factory=dict[int, bool])


class SecurityMixin(Declared):
    def com_object_acknowledges(
        self, com_object_id: int, group_address_id: int
    ) -> bool | None:
        """Return the link's Powerline acknowledgement, or None for other media."""
        from xknxeditor.proj.core.acknowledgements import acknowledges
        from xknxeditor.proj.models import ComObject as StoredComObject
        from xknxeditor.proj.models import GroupAddress

        if self._pid is None:
            return None
        co = self._svc.row(self._pid, StoredComObject, com_object_id)
        ga = self._svc.row(self._pid, GroupAddress, group_address_id)
        if (
            co is None
            or ga is None
            or co.device.segment is None
            or co.device.segment.medium_type != "MT-1"
        ):
            return None
        return acknowledges(co, ga)

    def set_com_object_acknowledgement(
        self, com_object_id: int, group_address_id: int, enabled: bool
    ) -> None:
        """Change the acknowledging object on a Powerline device, with undo."""
        if self._object_blocked(com_object_id):
            return
        if (
            self._pid is None
            or self.com_object_acknowledges(com_object_id, group_address_id) is None
        ):
            raise ValueError("Acknowledgement requires a Powerline group-address link")
        self._svc.set_com_object_acknowledgement(
            self._pid, com_object_id, group_address_id, enabled
        )
        self._bump(structural=False)

    def _group_security(self, device: Device) -> "GroupSecurity | None":
        """The keys of the device's secured group addresses and their senders, for a device whose
        application supports KNX Data Secure, with the Security Proxy Group Key Table of a coupler
        used as Security Proxy; ``None`` when none of its group addresses is secured and it is no
        such coupler."""
        from xknxeditor.download.secure_config import GroupSecurity, ProxyEntry

        if self._pid is None or device.app is None:
            return None
        if not device.app.facts.is_secure_enabled:
            return None
        keys, senders = self._svc.group_security(
            self._pid,
            device.node_id,
            self._com_object_can_send,
            self._tunnel_senders(),
        )
        p2p = self._svc.p2p_security(
            self._pid, device.node_id, _security_role_masks(device)
        )
        proxy = self._security_proxy(device)
        entries: list[ProxyEntry] | None = None
        if proxy is not None:
            rows, proxy_senders = proxy
            entries = [
                ProxyEntry(address, key, primary) for address, key, primary in rows
            ]
            merged = dict(senders)
            for address, sequence in proxy_senders:
                merged[address] = max(sequence, merged.get(address, 0))
            senders = sorted(merged.items())
        if not keys and not p2p and entries is None:
            return None
        return GroupSecurity(keys=keys, senders=senders, p2p=p2p, proxy=entries)

    @io_guarded(dict)
    def _objects_by_id(self) -> dict[int, tuple[Device, ComObject]]:
        """Look up live objects across link edits. Replacing the list or any device drops
        the index. Security decisions and flags must still be read for each link."""
        devices = self.devices
        if self._object_index is None:
            self._object_index = {
                co.db_id: (device, co)
                for device in devices
                for co in device.com_objects
                if co.db_id is not None
            }
        return self._object_index

    def com_object_requires_security(self, com_object_id: int) -> bool:
        """Whether the application requires KNX Data Secure for a group object (its
        ``SecurityRequired``): it may then only be linked to secured group addresses."""
        from xknxeditor.proj.core.application_digest import security_digest

        entry = self._objects_by_id().get(com_object_id)
        if entry is None:
            return False
        device, co = entry
        if device.app is None:
            return False
        return security_digest(device.app).requires_security(co.id)

    @contextlib.contextmanager
    def asking_security_once(self) -> Generator[None]:
        """For many links in a row: each device and each group object is asked only once whether
        it is commissioned securely or requires security. No other thread can edit the project
        meanwhile, and any edit but a link has all of them asked again."""
        with self._io_lock:
            if self._security_answers is not None:
                yield
                return
            self._security_answers = SecurityAnswers(self._version)
            try:
                yield
            finally:
                self._security_answers = None

    def _current_answers(self) -> SecurityAnswers | None:
        """What :meth:`asking_security_once` has asked and still holds; None outside of it."""
        answers = self._security_answers
        if answers is not None and answers.revision != self._version:
            answers = self._security_answers = SecurityAnswers(self._version)
        return answers

    def _bump_linked(self) -> None:
        """:meth:`_bump` after a new link, which changes neither the Tool Key of a device nor
        what an application requires: the answers asked before it still hold."""
        answers = self._current_answers()
        self._bump(structural=False)
        if answers is not None:
            answers.revision = self._version

    def _link_needs_security(self, com_object_id: int) -> bool:
        """:meth:`com_object_requires_security`, asked once in :meth:`asking_security_once`."""
        answers = self._current_answers()
        if answers is None:
            return self.com_object_requires_security(com_object_id)
        if com_object_id not in answers.required:
            answers.required[com_object_id] = self.com_object_requires_security(
                com_object_id
            )
        return answers.required[com_object_id]

    def _link_device_secure(self, node_id: int) -> bool:
        """:meth:`secure_commissioning_of`, asked once in :meth:`asking_security_once`."""
        answers = self._current_answers()
        if answers is None:
            return self.secure_commissioning_of(node_id)
        if node_id not in answers.secure:
            answers.secure[node_id] = self.secure_commissioning_of(node_id)
        return answers.secure[node_id]

    def _security_tables_overflow(
        self,
        com_object_id: int,
        ga: "LinkAddress",
        sending_link: int | None = None,
        *,
        is_sending: bool = False,
    ) -> str | None:
        """The device (``address name``) whose security tables the link would make larger than
        its application allows, or ``None`` when they fit (see :meth:`_outgrown`).
        ``is_sending``: the new link is to be the object's sending one (its first always is).
        ``sending_link``: the group object has the link already, with this id, and is to send
        on it."""
        device = self._device_without_room(
            com_object_id, ga, sending_link, is_sending=is_sending
        )
        return None if device is None else _table_owner(device)

    def _device_without_room(
        self,
        com_object_id: int,
        ga: "LinkAddress",
        sending_link: int | None = None,
        *,
        is_sending: bool = False,
    ) -> Device | None:
        """The device :meth:`_security_tables_overflow` names."""
        # With the lock: while another thread has it, the devices read as none.
        with self._io_lock:
            if self._pid is None or self._tables_checked_later:
                return None
            objects = self._objects_by_id()
            devices: dict[int, Device] = {}
            for co_id in [*ga.links, com_object_id]:
                if co_id not in objects:
                    continue
                device, _ = objects[co_id]
                if (
                    device.node_id not in devices
                    and device.app is not None
                    and device.app.facts.is_secure_enabled
                    and self._link_device_secure(device.node_id)
                ):
                    devices[device.node_id] = device
            if not devices:
                return None
            devices = _near_their_limits(self._svc, self._pid, devices, new_links=1)
            if not devices:
                return None
            table_sizes = functools.partial(
                self._svc.security_table_sizes, self._pid, list(devices)
            )
            before = table_sizes()
            if sending_link is None:
                after = table_sizes(
                    with_link=(com_object_id, ga.id), link_sends=is_sending
                )
            else:
                after = table_sizes(sending_link=sending_link)
            return _outgrown(devices, before, after)

    @contextlib.contextmanager
    def noticing_unsecured(self) -> Generator[set[int]]:
        """Tell the user which group addresses the edits made inside put in the clear (see
        :meth:`_unsecured_notice`), as a link to a device in the clear does with those that are
        secured automatically. Filled at the end: their ids; empty within another one or an undo
        step, which tells them."""
        unsecured: set[int] = set()
        pid = self._pid
        # The keys are stored with the project password: without one nothing is secured.
        if pid is None or self._noticing_unsecured or self.project_password is None:
            yield unsecured
            return
        with self._io_lock:
            before = self._svc.secured_group_addresses(pid)
        if self._secured_before_step is not None:
            # The step compares at its end, for this edit and those after it.
            self._secured_before_step.update(before)
            self._noticing_unsecured = True
            yield unsecured
            return
        # Also with nothing secured: those within this one need not look again.
        self._noticing_unsecured = True
        try:
            yield unsecured
        finally:
            self._noticing_unsecured = False
            if before:
                unsecured |= self._unsecured_since(pid, before)

    @contextlib.contextmanager
    def _noticing_unsecured_once(self) -> Generator[None]:
        """For an undo step: the edits inside that use :meth:`noticing_unsecured` are looked at
        together, from the first of them to the end, as each look evaluates the whole project.
        A step without such an edit costs and tells nothing."""
        pid = self._pid
        if (
            pid is None
            or self._noticing_unsecured
            or self._secured_before_step is not None
        ):
            yield
            return
        before = self._secured_before_step = set[int]()
        try:
            yield
        finally:
            self._secured_before_step = None
            self._noticing_unsecured = False
            if before:
                self._unsecured_since(pid, before)

    def _unsecured_since(self, pid: str, before: set[int]) -> set[int]:
        """The group addresses secured ``before`` that are in the clear now, noted for
        :meth:`_unsecured_notice`."""
        if self._pid != pid:
            return set()
        with self._io_lock:
            unsecured = before - self._svc.secured_group_addresses(pid)
        self._unsecured.update(unsecured)
        return unsecured

    def _unsecured_notice(self) -> str | None:
        """The message about the group addresses edits put in the clear since the last call;
        None without one. Those secured again by now, as after an undo, are left out."""
        # Not while another thread has the project: the next frame tells it.
        if not self._unsecured or not self._io_lock.acquire(blocking=False):
            return None
        try:
            unsecured = [
                f"{ga.address} {ga.name}".strip()
                for ga in self.group_addresses
                if ga.id in self._unsecured and not ga.data_secure
            ]
            self._unsecured.clear()
        finally:
            self._io_lock.release()
        if not unsecured:
            return None
        count = len(unsecured)
        lines = [S.GA_NO_LONGER_SECURED(count).format(count=count)]
        lines += unsecured[:_UNSECURED_SHOWN]
        if (more := count - _UNSECURED_SHOWN) > 0:
            lines.append(S.PARAMETER_REMOVED_LINKS_MORE.format(count=more))
        return "\n".join(lines)

    @contextlib.contextmanager
    def noticing_outgrown(self) -> Generator[list[OutgrownTables]]:
        """Tell the user which devices have too little room in their security tables after the
        edits made inside (see :meth:`_outgrown_notice`): a group address is secured once the
        last device in the clear has gone from it, and then takes places in the tables of the
        others. Nothing is refused, as a device that is gone has to be deletable. Filled at the
        end; empty within another one, which tells them, and within ``whole_copy``, which
        refuses what has no room. Without a grown table it costs nothing: the steps themselves
        find those."""
        found: list[OutgrownTables] = []
        pid = self._pid
        if pid is None or self._noticing_outgrown or self._tables_checked_later:
            yield found
            return
        start = self._svc.cursor(pid)
        grown: set[int] = set()
        self._noticing_outgrown = True
        try:
            with self._svc.grown_security_tables(pid) as grown:
                yield found
        finally:
            self._noticing_outgrown = False
            if self._pid == pid and grown and self._svc.cursor(pid) > start:
                with self._io_lock:
                    before = self._outgrown_since(pid, start, grown)
                    found += self._outgrown_now(before)
                for tables in found:
                    node_id = tables.device.node_id
                    self._outgrown_before.setdefault(node_id, before[node_id])

    def _outgrown_since(
        self, pid: str, start: int, grown: Collection[int]
    ) -> dict[int, tuple[int, int]]:
        """How large the security tables of the devices ``grown`` were when the history was at
        ``start``, of those that need more than their application allows now. Not of a device
        that was not there yet: a copy that takes a device's place may be as full as that was."""
        sizes = self._svc.security_table_sizes(pid, sorted(grown))
        devices = {device.node_id: device for device in self.devices}
        too_large = [t.device.node_id for t in _all_outgrown(devices, {}, sizes)]
        if not too_large:
            return {}
        # Only now, as it is rarely needed: the edits are taken back for a moment.
        with self._svc.trial(pid):
            while self._svc.cursor(pid) > start and self._svc.undo(pid):
                pass
            there = {device.id for device in self._svc.devices(pid)}
            secure = self._svc.secure_commissioned_devices(pid)
            before = self._svc.security_table_sizes(
                pid, [node_id for node_id in too_large if node_id in secure]
            )
        return {
            node_id: before.get(node_id, (0, 0))
            for node_id in too_large
            if node_id in there
        }

    def _outgrown_now(
        self, before: Mapping[int, tuple[int, int]]
    ) -> list[OutgrownTables]:
        """Those of the devices ``before`` (by node id, with the sizes of their security tables
        then) whose tables have outgrown their application since."""
        if self._pid is None or not before:
            return []
        there = self._svc.secure_commissioned_devices(self._pid) & before.keys()
        sizes = self._svc.security_table_sizes(self._pid, sorted(there))
        devices = {device.node_id: device for device in self.devices}
        return list(_all_outgrown(devices, before, sizes))

    @io_guarded(list)
    @revision_cached
    def outgrown_security_tables(self) -> list[OutgrownTables]:
        """Every device whose security tables need more than its application allows as the project
        is now, whichever edit or import made them so: its next download is refused."""
        if self._pid is None or not (secure := self.secure_device_ids()):
            return []
        devices = {
            device.node_id: device
            for device in self.devices
            if device.node_id in secure
            and device.app is not None
            and device.app.facts.is_secure_enabled
            and any(_limits(device))
        }
        if not devices:
            return []
        devices = _near_their_limits(self._svc, self._pid, devices)
        if not devices:
            return []
        sizes = self._svc.security_table_sizes(self._pid, sorted(devices))
        return list(_all_outgrown(devices, {}, sizes))

    def _outgrown_notice(self) -> str | None:
        """The message about the devices whose security tables edits have made too large since
        the last call; None without one. Those with enough room again by now, as after an undo,
        are left out."""
        # Not while another thread has the project: the next frame tells it.
        if not self._outgrown_before or not self._io_lock.acquire(blocking=False):
            return None
        try:
            found = self._outgrown_now(self._outgrown_before)
            self._outgrown_before.clear()
        finally:
            self._io_lock.release()
        if not found:
            return None
        lines = [S.SECURE_TABLES_TOO_SMALL]
        for tables in found[:_OUTGROWN_SHOWN]:
            lines += tables.lines()
        if (more := len(found) - _OUTGROWN_SHOWN) > 0:
            lines.append(S.PARAMETER_REMOVED_LINKS_MORE.format(count=more))
        return "\n".join(lines)

    def _tables_full(self, step: Callable[[], object]) -> bool:
        """Whether ``step`` (an edit in the core service) is refused because it would make the
        security tables of a device larger than its application allows; the user is told."""
        return self._refuse_edit(self._tables_full_reason(step))

    def _place_full(self, step: Callable[[], object]) -> bool:
        """As :meth:`_tables_full` for a ``step`` that gives devices another place or address: a
        device sends only once it has an individual address, and its line decides which group
        addresses are secured for it. Without a device commissioned securely nothing is
        counted."""
        return self._refuse_edit(self._secured_tables_full(step))

    def _group_place_full(self, step: Callable[[], object]) -> str | None:
        """Why the security tables of a device have no room for ``step``, which gives group
        addresses another number or group, or None. Only a group that forces its Security makes
        a difference: without one nothing is counted."""
        with self._io_lock:
            if self._pid is None or not self._svc.groups_force_security(self._pid):
                return None
        return self._secured_tables_full(step)

    def _secured_tables_full(self, step: Callable[[], object]) -> str | None:
        """As :meth:`_tables_full_reason`, without trying ``step`` out in a project that has no
        device commissioned securely."""
        with self._io_lock:
            if self._pid is None or not self._svc.secure_commissioned_devices(
                self._pid
            ):
                return None
        return self._tables_full_reason(step)

    def _tables_full_reason(self, step: Callable[[], object]) -> str | None:
        """Why the security tables of the project's devices have no room for ``step``, or
        ``None``. The step is tried out and taken back; one that is refused for another reason
        is not told here."""
        with self._io_lock:
            if self._pid is None or self._tables_checked_later:
                return None
            before = self._svc.security_table_sizes(self._pid)
            with self._svc.trial(self._pid):
                try:
                    step()
                except (KeyError, ValueError):
                    return None
                after = self._svc.security_table_sizes(self._pid)
            # Reading the devices builds them again after an edit: only for a table that grows.
            if not _any_grown(before, after):
                return None
            devices = {device.node_id: device for device in self.devices}
            device = _outgrown(devices, before, after)
        if device is None:
            return None
        return S.SECURE_TABLES_NO_ROOM.format(device=_table_owner(device))

    def _copies_full_reason(
        self,
        before: Mapping[int, tuple[int, int]],
        existing: Collection[int],
        replaced: Device | None = None,
    ) -> str | None:
        """Why the security tables have no room for the copies made since they had the sizes
        ``before`` and the project the devices ``existing``, or ``None``. A copy that took the
        place of the device ``replaced`` may have tables as much too large as that one had."""
        with self._io_lock:
            if self._pid is None:
                return None
            after = self._svc.security_table_sizes(self._pid)
            if replaced is not None:
                old = before.get(replaced.node_id, (0, 0))
                limits = _limits(replaced)
                # Only what was too large already: the copy's application may allow less.
                keys, senders = (
                    size if limit and size > limit else 0
                    for size, limit in zip(old, limits, strict=True)
                )
                copies = after.keys() - set(existing)
                before = {**before, **dict.fromkeys(copies, (keys, senders))}
            devices = {device.node_id: device for device in self.devices}
            device = _outgrown(devices, before, after)
        if device is None:
            return None
        if device.node_id not in existing:
            # A copy, which is taken back: its address would tell nothing.
            return S.SECURE_TABLES_COPY_NO_ROOM.format(device=device.display_name)
        return S.SECURE_TABLES_NO_ROOM.format(device=_table_owner(device))

    def _new_place_refused(self, error: "GroupAddressSecurityError") -> str:
        """Why a group address, or a group, cannot be put where its Security would change, or
        cannot be secured or assigned because of a tunnel: the device and the group address it
        is refused for, and the reason a link, or an assignment to a tunnel, gives."""
        reason = (
            S.GA_SECURE_TUNNEL_REFUSED
            if error.bus_interface
            else S.GA_SECURE_LINK_REFUSED
            if error.mode == "On"
            else S.GA_SECURE_REQUIRED
        )
        return self._refused_for(error.device_id, error.group_address_id, reason)

    def _refused_for(
        self, device_id: int | None, group_address_id: int | None, reason: str
    ) -> str:
        """``reason`` with the device and the group address it is refused for, if known."""
        devices: list[Device | UnloadedDevice] = [
            *self.devices,
            *self.unloaded_devices,
        ]
        device = next((d for d in devices if d.node_id == device_id), None)
        ga = next(
            (ga for ga in self.group_addresses if ga.id == group_address_id), None
        )
        if device is None or ga is None:
            return reason
        name = f"{device.individual_address or '-'} {device.display_name}".strip()
        return f"{name}, {ga.address}: {reason}"

    def _make_secured(self, step: Callable[[], object]) -> None:
        """Make ``step``, which sets a Security mode. ``GroupAddressSecurityError`` when it is
        refused; because of a tunnel, with the reason to show, which names its device."""
        from xknxeditor.proj import GroupAddressSecurityError

        try:
            step()
        except GroupAddressSecurityError as exc:
            if not exc.bus_interface:
                raise
            raise GroupAddressSecurityError(
                self._new_place_refused(exc), by_group=exc.by_group, bus_interface=True
            ) from exc

    def _link_would_unsecure(self, com_object_id: int, ga: "LinkAddress") -> bool:
        """Whether linking the group object would put a group object that requires security on a
        group address in the clear: the object requires it and the group address would not be
        secured, or the object's device is commissioned in the clear and a group object on the
        group address requires it (3/5/3 1.5.3)."""
        if self._pid is None:
            return False
        objects = self._objects_by_id()
        if com_object_id not in objects:
            return False
        device, _ = objects[com_object_id]

        def secure(other: Device) -> bool:
            return self._link_device_secure(other.node_id)

        # The mode that counts: a group above the address may force it.
        mode = ga.effective_security_mode
        if self._link_needs_security(com_object_id):
            if mode == "Off" or not secure(device):
                return True
            if mode != "On" and not all(
                secure(objects[link][0]) for link in ga.links if link in objects
            ):
                return True
        if mode not in ("On", "Off") and not secure(device):
            return any(self._link_needs_security(link) for link in ga.links)
        return False

    def _interface_would_unsecure(
        self, device: Device, ref_id: str, group_address_ids: Collection[int]
    ) -> str | None:
        """Why the group addresses cannot be assigned to the device's bus interface: it would put
        a group object that requires security on one in the clear (which one is told), as linking a device commissioned in
        the clear to them would (see :meth:`_link_would_unsecure`): the interface is not secured.
        Only its own setting counts, not the secure commissioning of its device. One with
        Security ``On`` stays secured; the core service refuses it for such an interface."""
        if self._pid is None or self._svc.bus_interface_secured(
            self._pid, device.node_id, ref_id
        ):
            return None
        wanted = {
            ga.id
            for ga in self.group_addresses
            if ga.id in group_address_ids
            # The mode that counts: a group above the address may force it.
            and (ga.forced_by.mode if ga.forced_by is not None else ga.security_mode)
            not in ("On", "Off")
        }
        for link in self.device_links():
            if link.group_address_id in wanted and self.com_object_requires_security(
                link.com_object_id
            ):
                return self._refused_for(
                    device.node_id, link.group_address_id, S.GA_SECURE_REQUIRED
                )
        return None

    def _tunnel_senders(self) -> dict[int, list[tuple[int, int]]]:
        """The tunnels of the project's KNX IP Secure interfaces by the group addresses assigned
        to them (raw group address -> ``(raw tunnelling address, device node id)``): a tool sends
        on those secured group addresses through that tunnel, so the devices on them accept it as
        a sender."""
        from xknx.telegram import IndividualAddress

        if self._pid is None:
            return {}
        result: dict[int, list[tuple[int, int]]] = {}
        for device in self.devices:
            settings = self.ip_secure_settings(device)
            if settings is None:
                continue
            assigned = self._svc.bus_interface_group_addresses(
                self._pid, device.node_id
            )
            for interface in settings.interfaces:
                if interface.address is None:
                    continue
                tunnel = IndividualAddress(interface.address).raw
                for group_address in assigned.get(interface.ref_id, []):
                    result.setdefault(group_address, []).append(
                        (tunnel, device.node_id)
                    )
        return result

    def _com_object_can_send(self, com_object_id: int) -> bool:
        """Whether a group object can send on its group addresses (see :func:`flags_let_send`).
        An object not in the cached view-models counts as one that can."""
        entry = self._objects_by_id().get(com_object_id)
        return entry is None or flags_let_send(entry[1].flags)

    def download_tool_key(self, device: Device) -> bytes | None:
        """The Tool Key a download gives the device: its own when its secure commissioning is
        activated, else ``None`` (a download in the clear, or with a keyring's key)."""
        if self._pid is None or device.app is None:
            return None
        if not device.app.facts.is_secure_enabled:
            return None
        keys = self.device_keys(device)
        return keys.tool_key if keys is not None else None

    def download_disables_security(self, device: Device) -> bool:
        """Whether a download switches the device to plain communication: its secure
        commissioning is deactivated, but it still holds a Tool Key from an earlier secure
        download, so it is reached with that key once more."""
        if self._pid is None or device.app is None:
            return False
        if not device.app.facts.is_secure_enabled:
            return False
        keys = self.device_keys(device)
        return (
            keys is not None
            and keys.tool_key is None
            and keys.loaded_tool_key is not None
        )

    def secure_commissioning(self, device: Device) -> bool | None:
        """Whether the device is commissioned securely; ``None`` when its application does not
        support KNX Data Secure."""
        if self._pid is None or device.app is None:
            return None
        if not device.app.facts.is_secure_enabled:
            return None
        return self._svc.secure_commissioning(self._pid, device.node_id)

    @io_guarded(frozenset)
    @revision_cached
    def secure_device_ids(self) -> frozenset[int]:
        """The devices commissioned securely (KNX Data Secure), by node id; read once per change
        for the rows that mark them."""
        if self._pid is None:
            return frozenset()
        return frozenset(self._svc.secure_commissioned_devices(self._pid))

    @io_guarded(frozenset)
    @revision_cached
    def loaded_key_ids(self) -> frozenset[int]:
        """The devices that hold a Tool Key of the project (loaded by a secure download), by node
        id: deleting one deletes the only key it can be reached with."""
        if self._pid is None:
            return frozenset()
        return frozenset(self._svc.loaded_key_devices(self._pid))

    def secure_commissioning_of(self, node_id: int) -> bool:
        """Whether the device with ``node_id`` is commissioned securely."""
        return self._pid is not None and self._svc.secure_commissioning(
            self._pid, node_id
        )

    def secure_commissioning_impact(
        self, device: Device
    ) -> "SecureCommissioningImpact | None":
        """What deactivating the device's secure commissioning would change."""
        if self._pid is None:
            return None
        return self._svc.secure_commissioning_impact(
            self._pid, device.node_id, self.com_object_requires_security
        )

    def set_secure_commissioning(self, device: Device, activated: bool) -> bool:
        """Activate or deactivate the device's secure commissioning (one undo step); activating
        needs a project password (``ProjectPasswordRequired``) and room in the security tables
        of the device and of those it communicates with. Returns whether it was not refused."""
        if self._pid is None:
            return False
        with self._io_lock:
            if self._refuse_edit(
                self.commissioning_conflict(device.node_id, activating=activated)
            ):
                return False
            step = functools.partial(
                self._svc.set_secure_commissioning,
                self._pid,
                device.node_id,
                activated,
                self.com_object_requires_security,
                ip_secure=self.ip_secure_device(device),
            )
            if self._step_blocked(step) or (activated and self._tables_full(step)):
                return False
            step()
            if activated:
                self._ensure_ip_secrets(
                    device.node_id,
                    device.app,
                    self._svc.device(self._pid, device.node_id).hardware2program_ref_id,
                )
        self._bump(structural=True)
        return True

    def ip_secure_device(self, device: Device) -> bool:
        """Whether the device is a KNX IP Secure device: an IP device whose application supports
        KNX Data Secure and has tunnelling or routing bus interfaces."""
        if self._pid is None or device.app is None:
            return False
        try:
            ref = self._svc.device(self._pid, device.node_id).hardware2program_ref_id
        except KeyError:
            return False
        return self._ip_secure_application(device.app, ref)

    def secure_tunnels(self, host_address: str) -> "list[SecureTunnel]":
        """The KNX IP Secure tunnels of the project's interface at ``host_address`` (secure
        commissioning activated), with their passwords."""
        from xknxeditor.app.plugins.connection.service import SecureTunnel

        device = next(
            (d for d in self.devices if d.individual_address == host_address), None
        )
        settings = self.ip_secure_settings(device) if device is not None else None
        if settings is None:
            return []
        return [
            SecureTunnel(
                interface.user_id,
                interface.address,
                interface.password,
                settings.authentication_code or None,
            )
            for interface in settings.interfaces
            if interface.access == "Tunneling"
            and interface.address
            and interface.password
            and interface.user_id is not None
        ]

    def secures_tunnels(self, host_address: str) -> bool:
        """Whether the tunnels of the project's interface at ``host_address`` are secured; True
        when the project has no such device."""
        device = next(
            (d for d in self.devices if d.individual_address == host_address), None
        )
        if device is None:
            return True
        settings = self.ip_secure_settings(device)
        return settings is not None and settings.secure_tunnelling

    def secure_backbone(self) -> tuple[bytes, int] | None:
        """The project's KNX IP Secure routing backbone ``(key, latency ms)``, unless its backbone
        security is switched off."""
        if self._pid is None:
            return None
        installation = self._svc.installation_attributes(self._pid)
        if installation.get("IPRoutingBackboneSecurity") == "Off":
            return None
        key = self._svc.ip_backbone_key(self._pid)
        if key is None:
            return None
        return key, _int_or(installation.get("IPRoutingLatencyTolerance"), 2000)

    def access_key(self) -> int:
        """The project's access key (BCU key) devices with access protection are authorized
        with; the free access key without a project."""
        if self._pid is None:
            return 0xFFFFFFFF
        return self._svc.bcu_key(self._pid)

    @io_guarded(lambda: None)
    def data_secure_stamp(self) -> tuple[int, ...] | None:
        """Another one whenever :meth:`data_secure_tables` may give other tables; None while
        another thread has the project."""
        if self._pid is None:
            return (self.generation,)
        return (
            self.generation,
            *self._products_for_security(self._pid),
            self._svc.data_secure_writes(self._pid),
            self._sender_changes,
        )

    def stored_group_keys(self) -> dict[int, bytes]:
        """The keys the open project has stored (raw group address -> key), {} without a project.
        Unlike :meth:`data_secure_tables` it makes none and changes nothing, and leaves out
        a damaged key: for showing telegrams, not for sending them."""
        if self._pid is None:
            return {}
        with self._io_lock:
            return self._svc.stored_group_keys(self._pid, skip_damaged=True)

    def data_secure_tables(
        self, local_address: int | None = None, rf_domain_address: int | None = None
    ) -> tuple[dict[int, bytes], dict[int, int], set[int]] | None:
        """The project's Data Secure tables for a connection whose individual address is
        ``local_address`` (raw; None when unknown), through an RF interface with
        ``rf_domain_address``: the key of every group address that has one,
        every device that can send on a secured group address with its last valid Sequence
        Number, and the group addresses the connection sends secured (see
        ``ProjectService.connection_group_security`` of the core)."""
        from xknxeditor.proj import ProjectPasswordRequired

        if self._pid is None:
            return None
        with self._io_lock:
            self._products_for_security(self._pid)
            try:
                keys, secured = self._svc.connection_group_security(
                    self._pid, local_address, rf_domain_address
                )
            except ProjectPasswordRequired:
                return None
            if not keys:
                return None
            senders = self._svc.secure_senders(self._pid, self._com_object_can_send)
            return keys, senders, secured

    def secure_group_sender(self, group_address: int, *, write: bool) -> Device | None:
        """The device that sends a write (``write``) or read on the group address (raw) for a
        connection that sends it secured (see
        ``xknxeditor.download.group_object_diagnostics``): of the group objects sending on it
        in a security domain where it is secured, the one that suits best (see
        :func:`_secure_sender_score`), the first of equals; None when none suits."""
        if self._pid is None:
            return None
        with self._io_lock:
            candidates = self._svc.secure_sender_candidates(self._pid, group_address)
        flags = {
            co.db_id: co.flags
            for device in self.devices
            for co in device.com_objects
            if co.db_id is not None
        }
        best: tuple[int, int] | None = None
        for candidate in candidates:
            if not candidate.individual_address_loaded:
                continue
            if not candidate.application_program_loaded:
                continue
            co_flags = flags.get(candidate.com_object_id)
            if co_flags is None:
                continue
            tx, rx = (
                self._rf_capabilities(candidate.device_id)
                if candidate.rf
                else (None, None)
            )
            score = _secure_sender_score(
                co_flags,
                write=write,
                transmit_only=candidate.rf and rx is None and tx is not None,
                slow=candidate.rf and rx == "Slow",
            )
            if best is None or score > best[0]:
                best = (score, candidate.device_id)
        return None if best is None else self.find_device_by_node_id(best[1])

    def group_address_security(self, ga_id: int) -> dict[str, Any]:
        """Why a group address is secured or in the clear, per security domain (see
        ``xknxeditor.proj.core.ga_security.group_address_security``). KeyError for an unknown
        id."""
        if self._pid is None:
            raise KeyError("No project is open.")
        with self._io_lock:
            return self._svc.group_address_security(self._pid, ga_id)

    def export_keyring(self, path: Path, password: str) -> KeyringExport:
        """Write the project's key material as a keyring (``.knxkeys``) to ``path``, encrypted and
        signed with ``password``: the backbone key, every device commissioned securely (with the
        Tool Key it holds, else the one it gets), the tunnels of the KNX IP Secure devices (with
        the group addresses assigned to them that are secured where the device is, and their
        senders there) and the key of every group address that has one. Returns how many
        devices it holds and what it leaves out: devices without an individual address, and the
        tunnels of devices whose product data, which tells their users, is missing."""
        from xknx.telegram import IndividualAddress

        from xknxeditor.datasecure import (
            KeyringDevice,
            KeyringTunnel,
            create_keyring,
            serialize_keyring,
        )

        if self._pid is None:
            raise ValueError("No project is open.")
        installation = self._svc.installation_attributes(self._pid)
        with self._io_lock:
            group_keys = self._svc.group_keys(self._pid)
        tunnel_senders = self._tunnel_senders()
        devices: list[KeyringDevice] = []
        tunnels: list[KeyringTunnel] = []
        without_address: list[str] = []
        without_tunnels: list[str] = []
        for device in (*self.devices, *self.unloaded_devices):
            address = device.individual_address
            keys = self.device_keys(device)
            tool_key = (keys.loaded_tool_key or keys.tool_key) if keys else None
            if tool_key is None:
                continue
            if not address:
                without_address.append(device_label(device))
                continue
            if isinstance(device, UnloadedDevice):
                settings, tunnels_missing = self._unloaded_ip_secure_settings(device)
                if tunnels_missing:
                    without_tunnels.append(device_label(device))
            else:
                settings = self.ip_secure_settings(device)
            devices.append(
                KeyringDevice(
                    address,
                    tool_key=tool_key,
                    sequence_number=self._svc.device_sequence_number(
                        self._pid, device.node_id
                    ),
                    management_password=settings.commissioning_password or None
                    if settings
                    else None,
                    authentication=settings.authentication_code or None
                    if settings
                    else None,
                )
            )
            if settings is None:
                continue
            assigned = self._svc.bus_interface_group_addresses(
                self._pid, device.node_id
            )
            for interface in settings.interfaces:
                if interface.access != "Tunneling" or not interface.address:
                    continue
                if not interface.password or interface.user_id is None:
                    continue
                tunnel = IndividualAddress(interface.address)
                with self._io_lock:
                    secured = self._svc.tunnel_group_addresses(
                        self._pid,
                        device.node_id,
                        tunnel.raw,
                        assigned.get(interface.ref_id, []),
                        self._com_object_can_send,
                        tunnel_senders,
                    )
                tunnels.append(
                    KeyringTunnel(
                        host=address,
                        individual_address=interface.address,
                        user_id=interface.user_id,
                        password=interface.password,
                        authentication=settings.authentication_code or None,
                        group_addresses={
                            ga: [str(IndividualAddress(raw)) for raw in senders]
                            for ga, senders in secured.items()
                            if ga in group_keys
                        },
                    )
                )
        created = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%S")
        keyring = create_keyring(
            self._project_name_for_keyring(),
            password,
            created,
            backbone_key=self._svc.ip_backbone_key(self._pid),
            multicast_address=installation.get("IPRoutingMulticastAddress")
            or "224.0.23.12",
            latency=_int_or(installation.get("IPRoutingLatencyTolerance"), 2000),
            tunnels=tunnels,
            devices=devices,
            group_keys=group_keys,
        )
        write_whole(path, serialize_keyring(keyring))
        self._log.info(
            "keyring exported",
            devices=len(devices),
            tunnels=len(tunnels),
            without_address=without_address,
            without_tunnels=without_tunnels,
        )
        return KeyringExport(len(devices), without_address, without_tunnels)

    def _unloaded_ip_secure_settings(
        self, device: UnloadedDevice
    ) -> tuple[IpSecureSettings | None, bool]:
        """What the project itself tells of the KNX IP Secure settings of a device without product
        data (``None`` when it is not commissioned securely), and whether it holds passwords of
        bus interfaces: which of them are tunnels, and their users, only the product data tells."""
        if self._pid is None or not self._svc.secure_commissioning(
            self._pid, device.node_id
        ):
            return None, False
        secrets = self._svc.ip_secrets(self._pid, device.node_id)
        settings = IpSecureSettings(
            authentication_code=secrets.device_authentication_code or "",
            commissioning_password=secrets.management_password or "",
            secure_tunnelling=all(b.secure for b in secrets.bus_interfaces),
            interfaces=[],
        )
        return settings, any(b.password for b in secrets.bus_interfaces)

    def _project_name_for_keyring(self) -> str:
        info = self.get_project_metadata()
        return (info.name if info is not None else "") or "Project"

    def ip_secure_settings(self, device: Device) -> IpSecureSettings | None:
        """The device's KNX IP Secure settings, for a KNX IP Secure device commissioned securely;
        ``None`` otherwise. Cached per project revision (the settings panel asks every frame)."""
        key = (device.node_id, self._version)
        cached = self._ip_secure_cache.get(device.node_id)
        if cached is not None and cached[0] == key:
            return cached[1]
        settings = self._read_ip_secure_settings(device)
        self._ip_secure_cache[device.node_id] = (key, settings)
        return settings

    def _read_ip_secure_settings(self, device: Device) -> IpSecureSettings | None:
        # The project's secure commissioning first: it rules out nearly every device without
        # loading its application program.
        if self._pid is None or not self._svc.secure_commissioning(
            self._pid, device.node_id
        ):
            return None
        if not self.ip_secure_device(device):
            return None
        secrets = self._svc.ip_secrets(self._pid, device.node_id)
        kinds = {ref: (access, index) for ref, access, index in _bus_interfaces(device)}
        octets = self._svc.device_additional_addresses(self._pid, device.node_id)
        _users, user_ids, _tunnelling = tunnelling_users(
            secrets.management_password or "",
            {b.ref_id: b.password for b in secrets.bus_interfaces},
            _tunnelling_interfaces(device),
            octets,
        )
        prefix = device.individual_address.rsplit(".", 1)[0]
        interfaces: list[IpSecureInterface] = []
        for bus_interface in secrets.bus_interfaces:
            access, index = kinds.get(bus_interface.ref_id, ("", 0))
            if access not in PASSWORD_ACCESS_TYPES:
                continue
            address = None
            octet = octets[index - 1] if 0 < index <= len(octets) else None
            if access == "Tunneling" and octet is not None and prefix:
                address = f"{prefix}.{octet}"
            interfaces.append(
                IpSecureInterface(
                    ref_id=bus_interface.ref_id,
                    access=access,
                    user_id=user_ids.get(bus_interface.ref_id),
                    address=address,
                    password=bus_interface.password or "",
                )
            )
        return IpSecureSettings(
            authentication_code=secrets.device_authentication_code or "",
            commissioning_password=secrets.management_password or "",
            secure_tunnelling=all(b.secure for b in secrets.bus_interfaces),
            interfaces=interfaces,
        )

    def secure_tunnelling_impact(self, device: Device) -> list[tuple[str, int]]:
        """The group addresses the device's tunnels lose once they are not secured, as they have
        to be: ``(ref_id of the bus interface, group address id)``."""
        if self._pid is None:
            return []
        return self._svc.secure_tunnelling_impact(
            self._pid, device.node_id, self.com_object_requires_security
        )

    def set_ip_secure_settings(
        self,
        device: Device,
        *,
        authentication_code: str | None = None,
        commissioning_password: str | None = None,
        interface_password: tuple[str, str] | None = None,
        secure_tunnelling: bool | None = None,
    ) -> None:
        """Change one of the device's KNX IP Secure settings (see the core ``set_ip_secrets``);
        ``ValueError`` for a password the device cannot take. Tunnels no longer secured lose the
        group addresses of :meth:`secure_tunnelling_impact`, as one undo step with the switch.
        Securing them is refused when the security tables of a device have no room for it."""
        if self._pid is None or self._edit_blocked(device.node_id):
            return
        step = functools.partial(
            self._svc.set_ip_secrets,
            self._pid,
            device.node_id,
            authentication_code=authentication_code,
            management_password=commissioning_password,
            bus_interface_passwords=dict([interface_password])
            if interface_password
            else None,
            secure_tunnelling=secure_tunnelling,
            requires_security=self.com_object_requires_security,
        )
        # Once secured, the tunnels secure the group addresses assigned to them.
        if self._step_blocked(step) or (secure_tunnelling and self._tables_full(step)):
            return
        with self._io_lock:
            step()
        self._bump(structural=False)

    def _ip_secure_application(
        self, app: Application, hardware_ref: str | None
    ) -> bool:
        # The hardware first: the catalog tells it without loading the application program.
        if not hardware_ref or not self._catalog.hardware_is_ip_enabled(hardware_ref):
            return False
        return app.facts.is_secure_enabled and any(
            access in PASSWORD_ACCESS_TYPES
            for _ref, access, _index in _app_bus_interfaces(app)
        )

    def _secures_routing(
        self, app: Application | None, hardware_ref: str | None
    ) -> bool:
        """Whether a device with this application and hardware program can secure the KNXnet/IP
        routing: one that supports KNX Secure and is a KNXnet/IP router. Most applications of
        routers have bus interfaces for their tunnels only, so the hardware tells it: a coupler
        whose application has the mask version of a router (see :meth:`_device_roles`)."""
        if app is None or not app.facts.is_secure_enabled:
            return False
        if any(
            access == "Routing" for _ref, access, _index in _app_bus_interfaces(app)
        ):
            return True
        if not hardware_ref:
            return False
        is_coupler, mask = self._catalog.program_roles([hardware_ref]).get(
            hardware_ref, (False, "")
        )
        return is_coupler and mask in IP_ROUTER_MASKS

    def _ensure_ip_secrets(
        self, node_id: int, app: Application | None, hardware_ref: str | None
    ) -> None:
        """Give a KNX IP Secure device its passwords when it has none yet (the caller holds the
        IO lock)."""
        if self._pid is None or app is None:
            return
        if not self._ip_secure_application(app, hardware_ref):
            return
        kinds = _app_bus_interfaces(app)
        refs = [ref for ref, access, _index in kinds if access in PASSWORD_ACCESS_TYPES]
        self._svc.ensure_ip_secrets(self._pid, node_id, refs)
        # A secure IP router routes with the installation's backbone key.
        if self._secures_routing(app, hardware_ref):
            # Those the project has already do not hold the key it gets now.
            self._svc.ensure_backbone_key(
                self._pid,
                self.backbone_key_devices()
                if self._svc.ip_backbone_key(self._pid) is None
                else (),
            )

    def _bus_interface_names(
        self, refs: Iterable[str], app: Application, *known: Application
    ) -> dict[str, str]:
        """The bus interfaces of ``app`` in place of those of another application among ``refs``
        (``@RefId`` -> the one in ``app``): of the same kind on the same address index, in the
        order of the application where several are. One ``app`` has none for is left out, as is
        one whose application is neither ``known`` nor in the catalog."""
        own = _app_bus_interfaces(app)
        others: dict[str, set[str]] = defaultdict(set)
        for ref in refs:
            application_id = ref.rpartition("_BI-")[0]
            if application_id and all(ref != own_ref for own_ref, *_ in own):
                others[application_id].add(ref)
        names: dict[str, str] = {}
        for application_id, stored in others.items():
            other = next(
                (a for a in known if a.id == application_id), None
            ) or self._catalog.get_application(application_id)
            if other is None:
                continue
            free = list(own)
            for ref, access, index in _app_bus_interfaces(other):
                match = next((o for o in free if o[1:] == (access, index)), None)
                if match is None:
                    continue
                free.remove(match)
                if ref in stored:
                    names[ref] = match[0]
        return names

    def _repair_bus_interfaces(self) -> None:
        """Give the bus interfaces an application change of an earlier version left with the ids
        of the old application those of the device's own: their passwords belong to no tunnel
        otherwise. On opening a project, and after undoing or redoing such a change."""
        if self._pid is None or self._read_only or self._model_snapshot:
            return
        try:
            for node_id, program, application, refs in self._svc.foreign_bus_interfaces(
                self._pid
            ):
                app = self._resolve_app(program, application)
                if app is None or not (names := self._bus_interface_names(refs, app)):
                    continue
                if not self._svc.rename_bus_interfaces(self._pid, node_id, names):
                    continue
                self._log.info("bus interfaces repaired", device=node_id)
                self._complete_ip_secrets(node_id, app, program)
        except Exception as e:
            # The project opens without it: the passwords stay stored as they are.
            self._log.warning(
                "bus interfaces not repaired", error=f"{type(e).__name__}: {e}"
            )

    def _complete_ip_secrets(
        self, node_id: int, app: Application, hardware_ref: str | None
    ) -> None:
        """Give the tunnels a device commissioned securely got with its application ``app``
        their passwords (the caller holds the IO lock)."""
        if self.project_password is not None and self.secure_commissioning_of(node_id):
            self._ensure_ip_secrets(node_id, app, hardware_ref)

    def backbone_security(self) -> str | None:
        """The installation's KNX IP Secure routing setting (``"On"``/``"Off"``, ``None`` =
        Auto); see the core ``backbone_security``."""
        return self._svc.backbone_security(self._pid) if self._pid is not None else None

    def set_backbone_security(self, mode: str | None) -> None:
        """Set the installation's KNX IP Secure routing; On needs a project password
        (``ProjectPasswordRequired``) for its key. The devices that route with the key have to
        be downloaded once it is secured or switched off. Auto makes the key as well when a
        router needs it (see :meth:`prepare_backbone_key`)."""
        if self._pid is None:
            return
        if self._refuse_edit(self._routing_conflict()):
            return
        with self._io_lock:
            self._svc.set_backbone_security(
                self._pid, mode, self.backbone_key_devices()
            )
        self._bump(structural=False)
        self.prepare_backbone_key()

    def prepare_backbone_key(self) -> None:
        """Make the backbone key a router commissioned securely needs, when the project has none
        and its backbone security is not switched off: earlier versions commissioned most routers
        without one. All devices that route with the key have to be downloaded then. On opening a
        project and before a download; without a project password, which the key needs, once it
        is set."""
        if self._pid is None or self._read_only or self.project_password is None:
            return
        # Not to wait for a catalog import on the UI thread.
        if not self._io_lock.acquire(blocking=False):
            return
        try:
            if (
                self._svc.backbone_security(self._pid) == "Off"
                or self._svc.ip_backbone_key(self._pid) is not None
                or not (secure := self.secure_device_ids())
                or secure.isdisjoint(routers := self.backbone_key_devices())
                # A download that runs does not write it. The next one makes it.
                or self._routing_conflict() is not None
            ):
                return
            # Another editor may have made one.
            self._svc.require_unchanged(self._pid)
            self._svc.ensure_backbone_key(self._pid, routers)
            self._log.info("backbone key made", devices=len(routers))
            self._bump(structural=False)
        except Exception as e:
            # The project works without it, and is given one the next time.
            self._log.warning("backbone key not made", error=f"{type(e).__name__}: {e}")
        finally:
            self._io_lock.release()

    @io_guarded(list)
    @revision_cached
    def device_certificate_list(self) -> list[tuple[bytes, str]]:
        """The project's device certificates as ``(serial number, the device with it)``, the
        device as ``address name`` or empty when no device has its serial number."""
        if self._pid is None:
            return []
        serials = [
            fdsk.serial_number
            for fdsk in self._svc.device_certificates(self._pid).values()
        ]
        if not serials:
            return []
        matches = self._svc.device_serials(self._pid, serials)
        # As before, the last device in address order wins for a shared serial.
        owners: dict[bytes, str] = {}
        if matches:
            for d in self.devices:
                if (serial := matches.get(d.node_id)) is not None:
                    owners[serial] = (
                        f"{d.individual_address or '-'} {d.display_name}".strip()
                    )
        return [(serial, owners.get(serial, "")) for serial in serials]

    def _device_serial(self, node_id: int) -> bytes | None:
        from xknxeditor.app.device_info import serial_from_project

        info = self.get_device_info(node_id)
        return serial_from_project(info.serial_number) if info is not None else None

    def remove_device_certificate(self, serial_number: bytes) -> bool:
        """Remove a certificate in one undo step. Return False if the edit was refused."""
        if self._pid is None:
            return False
        if self._refuse_edit(self._certificate_conflict(serial_number)):
            return False
        with self._io_lock:
            self._svc.remove_device_certificate(self._pid, serial_number)
        self._bump(structural=False)
        return True

    def security_proxy_coupler(self, device: Device) -> bool:
        """Whether the device is a coupler with the security extensions (its hardware program's
        ``CouplerCapabilities`` has ``SecurityProxy``) commissioned securely. Cached (see
        _device_read): the device settings ask every frame."""
        if self._pid is None or device.app is None:
            return False
        return self._device_read(
            "security_proxy_coupler",
            device.node_id,
            lambda: self._security_proxy_coupler(device.node_id),
        )

    def _security_proxy_coupler(self, node_id: int) -> bool:
        assert self._pid is not None
        try:
            ref = self._svc.device(self._pid, node_id).hardware2program_ref_id
        except KeyError:
            return False
        if not ref or "SecurityProxy" not in self._catalog.coupler_capabilities(ref):
            return False
        return self._svc.secure_commissioning(self._pid, node_id)

    def unicast_broadcast_blocking(self, device: Device) -> str | None:
        """The coupler's blocking setting (``"On"``/``"Off"``, ``None`` = Auto)."""
        if self._pid is None:
            return None
        return self._svc.unicast_broadcast_blocking(self._pid, device.node_id)

    def set_unicast_broadcast_blocking(self, device: Device, mode: str | None) -> None:
        if self._edit_blocked(device.node_id):
            return
        if self._pid is None:
            return
        with self._io_lock:
            self._svc.set_unicast_broadcast_blocking(self._pid, device.node_id, mode)
        self._bump(structural=False)

    def download_routing_blocking(self, device: Device) -> bool | None:
        """Whether a download blocks point-to-point and broadcast messages on both sides of the
        device, a coupler with the security extensions; ``None`` for any other device. Auto
        blocks them while the coupler is used as a Security Proxy (KNX AN192 3.5.2.2): while it
        translates a group address secured on one of its sides only."""
        if not self.security_proxy_coupler(device):
            return None
        mode = self.unicast_broadcast_blocking(device)
        if mode in ("On", "Off"):
            return mode == "On"
        proxy = self._security_proxy(device)
        return bool(proxy and proxy[0])

    def _security_proxy(
        self, device: Device
    ) -> tuple[list[tuple[int, bytes, bool]], list[tuple[int, int]]] | None:
        """The Security Proxy Group Key Table of a coupler with the security extensions
        commissioned securely (see the core ``security_proxy_table``): the group addresses it
        routes, secured on one of its sides only, and their senders on the secured side; None
        for any other device."""
        if self._pid is None or device.app is None:
            return None
        program = device.app.program
        if not program.max_security_proxy_group_key_table_entries:
            return None
        if not self.security_proxy_coupler(device):
            return None
        address = _parse_individual_address(device.individual_address)
        sides = self._coupler_sides(device, address) if address is not None else None
        if sides is None:
            return None
        inside, outside, _segment = sides
        return self._svc.security_proxy_table(
            self._pid,
            device.node_id,
            inside & outside,
            self._com_object_can_send,
            self._tunnel_senders(),
        )

    def record_factory_reset(self, device: Device) -> None:
        """A factory reset (with the individual address) gave the device its FDSK back: it no
        longer holds a Tool Key, so its next secure download needs its device certificate."""
        if self._pid is None:
            return
        with self._io_lock:
            self._svc.set_tool_key_unloaded(self._pid, device.node_id)
        self._bump(structural=False)

    def record_master_reset(
        self, device: Device, erase_code: int, *, confirmed: bool = True
    ) -> None:
        """Record what a Master Reset with ``erase_code`` (an erase code of A_Restart) took from
        the device; a confirmed restart takes nothing.

        One the device did not confirm (``confirmed``) may have taken it: the parts count as not
        loaded, which costs a needless download at worst. The Tool Key stays: the device is
        reached with it, else with its FDSK, while a key given up here could be lost for good."""
        lost = _LOST_BY_RESET.get(erase_code)
        if self._pid is None or lost is None:
            return
        # First, as it is stored also when another editor has changed the project.
        if erase_code == FACTORY_RESET and confirmed:
            self.record_factory_reset(device)
        flags: dict[str, Any] = dict.fromkeys(lost, False)
        self.set_device_commissioning(
            device.node_id,
            download=True,
            clear_load_data="application_program_loaded" in lost,
            **flags,
        )

    def record_secure_download(
        self, device: Device, result: object, tool_key: bytes | None
    ) -> None:
        """Record what a secured download left in the device (its ``DownloadResult``): the Tool
        Key it uses now (``tool_key``, the one the download was given, else the one of those it
        may have that it answered to) and its next Sequence
        Number Sending, or the FDSK again after an unload that reset it to its factory state or a
        download that switched it to plain communication. A
        reset the device did not confirm leaves the Tool Key, as in :meth:`record_master_reset`."""
        if self._pid is None:
            return
        if getattr(result, "factory_reset", False) or getattr(
            result, "factory_key_restored", False
        ):
            self.record_factory_reset(device)
            return
        if tool_key is not None and getattr(result, "tool_key_loaded", False):
            self.set_tool_key_loaded(device, tool_key)
        elif answered := getattr(result, "answered_key", None):
            with self._io_lock:
                self._svc.set_tool_key_answered(self._pid, device.node_id, answered)
            self._bump(structural=False)
        sequence = getattr(result, "sequence_number", None)
        if isinstance(sequence, int):
            with self._io_lock:
                self._svc.set_device_sequence_number(
                    self._pid, device.node_id, sequence
                )
            self._bump(structural=False)

    def set_tool_key_loaded(self, device: Device, tool_key: bytes) -> None:
        """Record that the device uses ``tool_key`` after a secure download; see the core
        method."""
        if self._pid is None:
            return
        with self._io_lock:
            self._svc.set_tool_key_loaded(self._pid, device.node_id, tool_key)
        self._bump(structural=False)

    def set_tool_key_unconfirmed(self, device: Device, tool_key: bytes) -> None:
        """Record that the device may use ``tool_key``, which a download sent it without its
        answer arriving; see the core method."""
        if self._pid is None:
            return
        with self._io_lock:
            self._svc.set_tool_key_unconfirmed(self._pid, device.node_id, tool_key)
        self._bump(structural=False)

    def add_device_certificate(self, code: str) -> "Fdsk":
        """Add the device certificate (FDSK label code) to the project; see the core method."""
        if self._pid is None:
            raise ValueError("no project is open")
        with self._io_lock:
            from xknxeditor.proj.core.fdsk import parse_fdsk

            if reason := self._certificate_conflict(parse_fdsk(code).serial_number):
                raise ValueError(reason)
            fdsk = self._svc.add_device_certificate(self._pid, code)
        self._bump(structural=False)
        self._log.info("device certificate added")
        return fdsk

    def set_project_password(self, password: str | None) -> None:
        """Set or change the project password, or remove it with ``None``. The project's secrets
        are encrypted again with it, so this is not an undo step. A project with KNX Secure data
        keeps its password (see :meth:`project_needs_password` and
        :meth:`history_needs_password`)."""
        if self._pid is None:
            return
        if not password and self.project_needs_password():
            raise ValueError("a project with KNX Secure data needs a password")
        with self._io_lock:
            self._svc.set_project_password(self._pid, password or None)
        self._bump(structural=False)
        self.prepare_backbone_key()
        self._log.info(
            "project password set" if password else "project password removed"
        )

    @property
    def project_password(self) -> str | None:
        """The password of the open project, ``None`` when it is not protected."""
        return self._svc.project_password(self._pid) if self._pid is not None else None

    def needs_password_setup(self) -> bool:
        """Whether the open project holds KNX Secure data but no password protects it yet."""
        return self._pid is not None and self._svc.needs_password(self._pid)

    def reveal(self, data: bytes) -> bytes:
        """Serialized project XML with the project's encrypted secrets in the clear."""
        return self._svc.reveal(self._pid, data) if self._pid is not None else data

    @io_guarded(lambda: False)
    @revision_cached
    def project_needs_password(self) -> bool:
        """Whether the project holds KNX Secure data, whose keys an export protects only with the
        project password."""
        return self._pid is not None and self._svc.has_secure_data(self._pid)

    @io_guarded(lambda: True)
    @revision_cached
    def history_needs_password(self) -> bool:
        """Whether the undo history holds KNX Secure keys, e.g. of a removed device: without the
        project password they would be in the project file in the clear."""
        return self._pid is not None and self._svc.history_has_secure_data(self._pid)

    @io_guarded(lambda: True)
    @revision_cached
    def has_group_keys(self) -> bool:
        """Whether a group address of the project has a key for KNX Data Secure."""
        return self._pid is not None and bool(self._svc.group_key_digests(self._pid))

    def device_keys(self, device: Device | UnloadedDevice) -> "DeviceKeys | None":
        """The device's KNX Data Secure tool keys from the project, or ``None`` when it has none."""
        if self._pid is None:
            return None
        return self._svc.device_keys(self._pid, device.node_id)

    def device_certificate_state(self, device: Device) -> tuple[bytes | None, bool]:
        """The serial number the project holds the device's certificate for (``None`` without
        one) and whether the device uses its own Tool Key (the certificate is then needed again
        only after a factory reset). Cached by revision: the device settings read it every
        frame."""
        if self._pid is None:
            return None, False
        cache_key = f"device_certificate_state:{device.node_id}"
        hit = self._revision_cache.get(cache_key)
        if hit is not None and hit[0] == self.revision:
            return cast("tuple[bytes | None, bool]", hit[1])
        keys = self.device_keys(device)
        serial = (
            self._device_serial(device.node_id)
            if keys is not None and keys.fdsk is not None
            else None
        )
        state = (serial, keys is not None and keys.loaded_tool_key is not None)
        self._revision_cache[cache_key] = (self.revision, state)
        return state
