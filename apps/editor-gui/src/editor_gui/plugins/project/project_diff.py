"""Compare two KNX projects: devices and group addresses, added / removed / changed.

Pure over :class:`ProjectSnapshot` so it is unit-tested without imgui or a database. A snapshot
is the catalog-free slice both an open project and a project loaded from a file can provide (see
``project_snapshot.read_project_snapshot``). :func:`diff_projects` reports how ``other`` differs
from ``base`` (added = only in other, removed = only in base, changed = present in both with
differing attributes).

Devices are matched as the same device, not only by their address, so a device that got another
individual address is one changed device: first by the id the project file it was imported from
gave it, then (both files being the same project) by its id in the project, then by its address,
then, without an address, by what it is.
Their parameters and group objects are compared by a ``details`` callback, which needs their
applications, only for the devices whose stored settings differ.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import Future
from dataclasses import dataclass, field


@dataclass(frozen=True)
class StoredSettings:
    """What a device's parameters and group objects are built from, as values by a name that is
    the same in every project of the device.

    ``chosen`` holds what was set in the project: a value only one device has is a difference.
    ``derived`` holds what follows from the application and the chosen values: a project file has
    it written out, the editor leaves it out, so it only counts where both devices have it."""

    chosen: Mapping[str, str] = field(default_factory=dict[str, str])
    derived: Mapping[str, str] = field(default_factory=dict[str, str])

    def differs(self, other: StoredSettings) -> bool:
        return self._lacks(other) or other._lacks(self)

    def _lacks(self, other: StoredSettings) -> bool:
        """Whether ``other`` has another value for one of these, or lacks a chosen one."""
        return any(
            other.get(name, value) != value for name, value in self.derived.items()
        ) or any(other.get(name) != value for name, value in self.chosen.items())

    def get(self, name: str, default: str | None = None) -> str | None:
        value = self.chosen.get(name)
        return value if value is not None else self.derived.get(name, default)


@dataclass(frozen=True)
class DeviceSnap:
    """A device as compared: identified by ``id`` (in its project) and ``source_id`` (the id in
    the project file it was imported from, "" for one added in the editor). ``product`` and
    ``order`` are texts of the catalog product ``product_ref``, in the language it was read in."""

    ia: str
    name: str
    product: str
    order: str
    id: int = 0
    source_id: str = ""
    application: str = ""
    location: str = ""
    settings: StoredSettings = field(default_factory=StoredSettings)
    product_ref: str = ""


@dataclass(frozen=True)
class GaSnap:
    """A group address as compared: its address is the key, everything else is compared.

    ``security`` is the mode that counts ("Auto", "On" or "Off"), ``own_security`` its own one,
    which a main or middle group can override. ``key_digest`` tells keys apart without holding
    one; "" without a stored key. ``comment`` is stored with its formatting."""

    address: str
    name: str
    dpt: str
    description: str = ""
    comment: str = ""
    security: str = "Auto"
    own_security: str = "Auto"
    key_digest: str = field(default="", repr=False)
    central: bool = False
    unfiltered: bool = False


@dataclass(frozen=True)
class ProjectSnapshot:
    name: str
    devices: tuple[DeviceSnap, ...]
    group_addresses: dict[str, GaSnap]  # keyed by formatted address
    # The project's id; two files of the same project share it (and their device ids).
    project_id: str = ""


@dataclass(frozen=True)
class DetailRow:
    """One parameter or group object of a changed device: its value in the open project
    (``current``) and in the other one (``other``), "" where it does not exist."""

    section: str  # "parameter" | "group_object"
    label: str
    kind: str  # "added" | "removed" | "changed"
    current: str
    other: str


@dataclass(frozen=True)
class FieldChange:
    """A field that differs: ``name`` as in ``FIELD_NAMES``, with its value in the open project
    (``current``) and in the other one (``other``), both None for one that only is reported to
    differ (a key, stored settings)."""

    name: str
    current: str | bool | None = None
    other: str | bool | None = None


# The fields a comparison reports, as the detail of an entry names them.
FIELD_NAMES = {
    "address": "address",
    "name": "name",
    "product": "product",
    "order": "order",
    "application": "application",
    "location": "location",
    "dpt": "DPT",
    "description": "description",
    "comment": "comment",
    "comment_format": "formatting of the comment",
    "security": "security",
    "key": "security key",
    "central": "central",
    "unfiltered": "unfiltered",
    # Stored settings that differ only where no parameter or group object shows it (e.g. a
    # hidden parameter).
    "settings": "stored settings",
}


@dataclass(frozen=True)
class DiffEntry:
    key: str
    kind: str  # "added" | "removed" | "changed"
    # What was added or removed, or the ``changes`` in words.
    detail: str
    # The parameters and group objects that differ, for a changed device.
    rows: tuple[DetailRow, ...] = ()
    # The fields that differ, for a changed device or group address.
    changes: tuple[FieldChange, ...] = ()


@dataclass
class DiffResult:
    devices: list[DiffEntry]
    group_addresses: list[DiffEntry]

    @property
    def total(self) -> int:
        return len(self.devices) + len(self.group_addresses)


@dataclass(frozen=True)
class DiffOutcome:
    """A comparison's ``result``, or the ``error`` to show; ``needs_password`` when the other
    project is password-protected and the (given) password did not open it."""

    result: DiffResult | None
    error: str = ""
    needs_password: bool = False
    # The user stopped it.
    canceled: bool = False


class DiffCanceled(Exception):
    """A comparison the user stopped."""


@dataclass
class DiffJob:
    """A comparison running on a worker thread: ``future`` ends with its outcome, ``done`` of
    ``total`` changed devices are compared so far (``total`` 0 while the projects are read)."""

    future: Future[DiffOutcome] = field(default_factory=lambda: Future[DiffOutcome]())
    done: int = 0
    total: int = 0
    cancel_requested: bool = False

    def progress(self, done: int, total: int) -> None:
        self.done, self.total = done, total

    def cancel(self) -> None:
        """Stop it before the next device; it ends with a canceled outcome."""
        self.cancel_requested = True


# The differing parameters and group objects of a device in both projects (base, other).
DeviceDetails = Callable[[DeviceSnap, DeviceSnap], list[DetailRow]]
# How far the detailed comparison is: devices compared, of how many.
DiffProgress = Callable[[int, int], None]

# The detail of a change in the stored settings that no parameter or group object shows.
HIDDEN_SETTINGS = "stored settings differ (not shown as a parameter or group object)"


def diff_projects(
    base: ProjectSnapshot,
    other: ProjectSnapshot,
    details: DeviceDetails | None = None,
    progress: DiffProgress | None = None,
) -> DiffResult:
    """Report how ``other`` differs from ``base`` for devices and group addresses; ``details``
    lists the differing parameters and group objects of a device whose settings differ, and
    ``progress`` learns how many of those devices are compared."""
    same_project = bool(base.project_id) and base.project_id == other.project_id
    return DiffResult(
        devices=_diff_devices(
            match_devices(base.devices, other.devices, same_project=same_project),
            details,
            progress,
        ),
        group_addresses=_diff_section(
            base.group_addresses, other.group_addresses, _ga_changes, _ga_label
        ),
    )


def match_devices(
    base: Iterable[DeviceSnap],
    other: Iterable[DeviceSnap],
    *,
    same_project: bool = False,
) -> list[tuple[DeviceSnap | None, DeviceSnap | None]]:
    """Pair the devices of two projects that are the same device: by the id of the project file
    they were imported from, then (``same_project``: two files of one project) by their id for
    those added in the editor, then by their individual address. Those without an address are
    paired by name, product, application and location, the ones with the same settings first. A
    device left over is only in its project (the pair's other side is None)."""
    left = list(base)
    right = list(other)
    pairs: list[tuple[DeviceSnap | None, DeviceSnap | None]] = []

    def pair_by(key: Callable[[DeviceSnap], object | None]) -> None:
        by_key = _unique(right, key)
        mine = _unique(left, key)
        for k, device in mine.items():
            match = by_key.get(k)
            if match is not None:
                pairs.append((device, match))
                left.remove(device)
                right.remove(match)

    pair_by(lambda d: d.source_id or None)
    if same_project:
        pair_by(lambda d: d.id if not d.source_id else None)
    pair_by(lambda d: d.ia or None)
    _pair_without_address(left, right, pairs)
    pairs.extend((device, None) for device in left)
    pairs.extend((None, device) for device in right)
    return pairs


def _pair_without_address(
    left: list[DeviceSnap],
    right: list[DeviceSnap],
    pairs: list[tuple[DeviceSnap | None, DeviceSnap | None]],
) -> None:
    """Move the devices of ``left`` and ``right`` without an address that are alike to
    ``pairs``."""

    def alike(a: DeviceSnap, b: DeviceSnap) -> bool:
        return not (a.ia or b.ia or _device_changes(a, b))

    for same_settings in (True, False):
        for device in [d for d in left if not d.ia]:
            match = next(
                (
                    d
                    for d in right
                    if alike(device, d)
                    and not (same_settings and device.settings.differs(d.settings))
                ),
                None,
            )
            if match is not None:
                pairs.append((device, match))
                left.remove(device)
                right.remove(match)


def _unique(
    devices: list[DeviceSnap], key: Callable[[DeviceSnap], object | None]
) -> dict[object, DeviceSnap]:
    """The devices by ``key``, leaving out a key that is None or that several devices share."""
    found: dict[object, DeviceSnap] = {}
    shared: set[object] = set()
    for device in devices:
        k = key(device)
        if k is None:
            continue
        if k in found:
            shared.add(k)
        found[k] = device
    return {k: d for k, d in found.items() if k not in shared}


def _diff_devices(
    pairs: list[tuple[DeviceSnap | None, DeviceSnap | None]],
    details: DeviceDetails | None,
    progress: DiffProgress | None = None,
) -> list[DiffEntry]:
    differing = [bool(b and o and b.settings.differs(o.settings)) for b, o in pairs]
    total = sum(differing) if details else 0
    if progress is not None:
        progress(0, total)
    rows: dict[int, tuple[DetailRow, ...]] = {}
    if details is not None:
        for index in _by_application(pairs, differing):
            b, o = pairs[index]
            assert b is not None and o is not None
            rows[index] = tuple(details(b, o))
            if progress is not None:
                progress(len(rows), total)
    entries: list[DiffEntry] = []
    for index, ((b, o), settings_differ) in enumerate(
        zip(pairs, differing, strict=True)
    ):
        if b is None:
            assert o is not None
            entries.append(DiffEntry(_device_key(o), "added", _device_label(o)))
        elif o is None:
            entries.append(DiffEntry(_device_key(b), "removed", _device_label(b)))
        else:
            entry = _changed_device(b, o, settings_differ, rows.get(index, ()))
            if entry is not None:
                entries.append(entry)
    return sorted(entries, key=lambda e: e.key)


def _by_application(
    pairs: list[tuple[DeviceSnap | None, DeviceSnap | None]], differing: list[bool]
) -> list[int]:
    """The indexes of the ``differing`` pairs, those of one application one after the other: only
    some applications stay in memory, so going back and forth would load them again each time."""

    def application(index: int) -> tuple[str, str]:
        b, o = pairs[index]
        assert b is not None and o is not None
        return b.application or b.product_ref, o.application or o.product_ref

    return sorted(
        (i for i, differs in enumerate(differing) if differs), key=application
    )


def _changed_device(
    b: DeviceSnap, o: DeviceSnap, settings_differ: bool, rows: tuple[DetailRow, ...]
) -> DiffEntry | None:
    """The entry of a device in both projects, with the ``rows`` of its details; None when
    nothing differs."""
    changes = _device_changes(b, o)
    if settings_differ and not rows:
        changes = (*changes, FieldChange("settings"))
    if not changes and not rows:
        return None
    # Named by its address in the open project, where it is looked for.
    return DiffEntry(
        _device_key(b), "changed", _changes_text(changes), rows, tuple(changes)
    )


def _device_key(d: DeviceSnap) -> str:
    return d.ia or "-"


def _diff_section[V](
    base: dict[str, V],
    other: dict[str, V],
    changes_of: Callable[[V, V], tuple[FieldChange, ...]],
    label: Callable[[V], str],
) -> list[DiffEntry]:
    """Diff two keyed dicts: present-only entries are added/removed, common ones with changes
    changed."""
    entries: list[DiffEntry] = []
    for key in sorted(set(base) | set(other)):
        b = base.get(key)
        o = other.get(key)
        if b is None:
            assert o is not None
            entries.append(DiffEntry(key, "added", label(o)))
        elif o is None:
            entries.append(DiffEntry(key, "removed", label(b)))
        elif changes := changes_of(b, o):
            entries.append(
                DiffEntry(key, "changed", _changes_text(changes), changes=changes)
            )
    return entries


def _device_label(d: DeviceSnap) -> str:
    # A device the user named shows only that name, an unnamed one its product.
    return d.name or d.product or d.order


def _ga_label(g: GaSnap) -> str:
    return f"{g.name} ({g.dpt})" if g.dpt else g.name


def _changes_text(changes: Iterable[FieldChange]) -> str:
    """'<field> X -> Y' for each change, joined by ', '."""
    return ", ".join(_change_text(change) for change in changes)


def _change_text(change: FieldChange) -> str:
    if change.name == "settings":
        return HIDDEN_SETTINGS
    label = FIELD_NAMES[change.name]
    if change.current is None and change.other is None:
        return f"{label} differs"
    return f"{label} {_value(change.current)} -> {_value(change.other)}"


def _value(value: str | bool | None) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    return repr(value or "")


def _field_changes(
    *fields: tuple[str, str | bool, str | bool],
) -> tuple[FieldChange, ...]:
    """The change of each differing (name, base, other)."""
    return tuple(FieldChange(name, b, o) for name, b, o in fields if b != o)


def _device_changes(b: DeviceSnap, o: DeviceSnap) -> tuple[FieldChange, ...]:
    # The same catalog product read in another language is no difference, nor is an application
    # a project of an early version does not name.
    same_product = bool(b.product_ref) and b.product_ref == o.product_ref
    unnamed = same_product and not (b.application and o.application)
    return _field_changes(
        ("address", b.ia, o.ia),
        ("name", b.name, o.name),
        ("product", b.product, b.product if same_product else o.product),
        ("order", b.order, b.order if same_product else o.order),
        ("application", b.application, b.application if unnamed else o.application),
        ("location", b.location, o.location),
    )


def _ga_changes(b: GaSnap, o: GaSnap) -> tuple[FieldChange, ...]:
    changes = list(
        _field_changes(
            ("name", b.name, o.name),
            ("dpt", b.dpt, o.dpt),
            ("description", b.description, o.description),
        )
    )
    changes += _comment_changes(b.comment, o.comment)
    # Its own mode is only named where the one that counts is the same.
    changes += _field_changes(("security", b.security, o.security)) or _field_changes(
        ("security", b.own_security, o.own_security)
    )
    # A project file has a key only while it is in use, the editor keeps it: that only one
    # project has one is no difference.
    if b.key_digest and o.key_digest and b.key_digest != o.key_digest:
        changes.append(FieldChange("key"))
    changes += _field_changes(
        ("central", b.central, o.central), ("unfiltered", b.unfiltered, o.unfiltered)
    )
    return tuple(changes)


def _comment_changes(current: str, other: str) -> tuple[FieldChange, ...]:
    """How two comments differ, compared as they are read, not by how they are stored."""
    from xknxeditor.proj.core.rich_text import parse_rich_text, plain_text

    if current == other:
        return ()
    a, b = parse_rich_text(current), parse_rich_text(other)
    if a == b:
        return ()
    return _field_changes(("comment", plain_text(a), plain_text(b))) or (
        FieldChange("comment_format"),
    )
