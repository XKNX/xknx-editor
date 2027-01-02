"""Commissioning cockpit data: one row per project device with catalog + health status.

Rows are built from the live project and cached by the project's generation and revision and the
language, so the per-frame table render never hits the database. "Attention" is derived from the
shared health checks."""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Collection, Iterator, Sequence
from dataclasses import dataclass, field
from enum import IntEnum
from functools import cached_property
from typing import TYPE_CHECKING, Any

from editor_gui.plugins.cockpit.messages import S
from xknxeditor.app.device import UnloadedDevice, address_order
from xknxeditor.app.device_info import serial_from_project, serial_text
from xknxeditor.app.i18n import get_locale
from xknxeditor.app.local_time import parse_stamp, stamp_text
from xknxeditor.app.plugins.health.service import HealthService, Severity
from xknxeditor.app.plugins.project.commissioning import LOADED_PARTS
from xknxeditor.app.plugins.project.project_items import natural_key
from xknxeditor.app.plugins.project.space_text import space_label
from xknxeditor.app.word_search import search_text

_SEVERITY_RANK = {Severity.ERROR: 0, Severity.WARNING: 1, Severity.INFO: 2}
# The colon that ends the device a finding starts with ("1.1.2  Name: 10 unlinked ..."): with a
# space before it in French, full width (U+FF1A) in Chinese and Japanese.
_LABEL_COLON = re.compile("^\\s*[:\uff1a]\\s*")

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.service import ProjectService
    from xknxeditor.proj.core.service import DeviceInfo, SpaceInfo


class Column(IntEnum):
    """The columns of the table by position. The settings of the table are stored by it: another
    order needs a new id of the table (see ``ui.py``)."""

    ADDRESS = 0
    NAME = 1
    ROOM = 2
    PRODUCT = 3
    LOADED = 4
    LAST_DOWNLOAD = 5
    SERIAL_NUMBER = 6
    STATUS = 7


@dataclass(frozen=True)
class Place:
    """The room (or other building part) a device is in."""

    space_id: int
    # Its name, after those of as many parts around it as tell it apart from any other.
    label: str
    # The names of all parts it is in, from the building down to itself.
    path: tuple[str, ...]


@dataclass
class CockpitRow:
    node_id: int
    individual_address: str
    name: str
    product_name: str
    order_number: str
    commissioning: str = ""  # short "loaded" label for the Loaded column
    commissioning_tooltip: str = ""  # per-flag detail + serial / last download
    # Loaded commissioning flags; -1 without device info or without an application to load.
    loaded_count: int = -1
    issues: list[tuple[Severity, str]] = field(
        default_factory=list[tuple[Severity, str]]
    )
    description: str = ""
    # The line of a device without a device number, as the trees show it ("1.5.-").
    parked_address: str = ""
    # Its application could not be loaded; the first of its ``issues`` says so.
    product_data_missing: bool = False
    place: Place | None = None
    serial_number: str = ""  # "MMMM:SSSSSSSS"
    last_download: str | None = None  # as the project stores it

    @property
    def room(self) -> str:
        return self.place.label if self.place is not None else ""

    @cached_property
    def search_text(self) -> str:
        """What the filter searches, also what is in a hidden column."""
        return search_text(
            (
                self.name,
                self.description,
                self.address_text,
                self.product_name,
                self.order_number,
                self.commissioning,
                *(self.place.path if self.place is not None else ()),
                self.serial_number,
                self.serial_number.replace(":", ""),
            )
        )

    @property
    def address_text(self) -> str:
        return self.individual_address or self.parked_address

    @property
    def needs_attention(self) -> bool:
        return bool(self.issues)

    @property
    def product(self) -> str:
        return self.product_name or self.order_number

    @property
    def top_severity(self) -> Severity | None:
        """Most severe finding on this device, or None when there are no findings."""
        if not self.issues:
            return None
        return min((sev for sev, _ in self.issues), key=lambda s: _SEVERITY_RANK[s])

    @property
    def issue_summary(self) -> str:
        """Short inline text for the status column: the most severe finding's message without the
        device it starts with (the row shows it already), plus ``(+N)`` when further findings
        exist. Missing product data comes before any other finding."""
        if not self.issues:
            return ""
        _, message = (
            self.issues[0]
            if self.product_data_missing
            else min(self.issues, key=lambda i: _SEVERITY_RANK[i[0]])
        )
        # The health checks name the device as the device lists do: "address  name".
        label = (
            f"{self.individual_address}  {self.name}"
            if self.individual_address
            else self.name
        )
        if label and message.startswith(label):
            # The colon after it may have a space before it in some languages.
            rest = _LABEL_COLON.sub("", message[len(label) :], count=1)
            if rest != message[len(label) :]:
                message = rest
        extra = len(self.issues) - 1
        return f"{message}  (+{extra})" if extra else message

    @property
    def issue_tooltip(self) -> str:
        return "\n".join(message for _, message in self.issues)


def _download_order(row: CockpitRow) -> tuple[int, float, str]:
    """By time; one that cannot be read after them, none at the end."""
    if not row.last_download:
        return 2, 0.0, ""
    moment = parse_stamp(row.last_download)
    if moment is None:
        return 1, 0.0, row.last_download
    return 0, moment.timestamp(), ""


_SORT_KEYS: dict[Column, Callable[[CockpitRow], Any]] = {
    Column.ADDRESS: lambda r: address_order(r.individual_address),
    Column.NAME: lambda r: r.name.casefold(),
    Column.ROOM: lambda r: (not r.room, natural_key(r.room)),
    Column.PRODUCT: lambda r: r.product.casefold(),
    Column.LOADED: lambda r: r.loaded_count,
    Column.LAST_DOWNLOAD: _download_order,
    Column.SERIAL_NUMBER: lambda r: (not r.serial_number, r.serial_number),
    Column.STATUS: lambda r: len(r.issues),
}


def sort_rows(
    rows: list[CockpitRow], column: int, descending: bool = False
) -> list[CockpitRow]:
    """``rows`` ordered by the given table column, ties by individual address."""
    key = _SORT_KEYS[Column(column)]
    return sorted(
        rows,
        key=lambda r: (key(r), address_order(r.individual_address), r.node_id),
        reverse=descending,
    )


def device_places(spaces: Sequence[SpaceInfo]) -> dict[int, Place]:
    """The place of every device in the building tree ``spaces``, by node id."""

    def walk(
        spaces: Sequence[SpaceInfo], around: tuple[str, ...]
    ) -> Iterator[tuple[SpaceInfo, tuple[str, ...]]]:
        for space in spaces:
            path = (*around, space_label(space))
            yield space, path
            yield from walk(space.children, path)

    found = list(walk(spaces, ()))
    # How many building parts have the same names at the end of their path.
    ends = Counter(path[-n:] for _, path in found for n in range(1, len(path) + 1))
    places: dict[int, Place] = {}
    for space, path in found:
        if not space.devices:
            continue
        # The fewest names nothing else has; more only while they tell it apart from others.
        length = min(range(1, len(path) + 1), key=lambda n: (ends[path[-n:]], n))
        place = Place(space.id, " / ".join(path[-length:]), path)
        for device in space.devices:
            places.setdefault(device.id, place)
    return places


def _commissioning(
    info: DeviceInfo | None, pending: Collection[str] = ()
) -> tuple[str, str, int]:
    """Return a short "loaded" label, a detailed tooltip and the number of loaded flags.
    ``pending``: the parts the device needs a download for (``pending_downloads``). A coupler
    needs its communication part, although it is marked as loaded, while it holds an outdated
    filter table."""
    if info is None:
        return "", "", -1
    flags = [
        (label, getattr(info, flag) and LOADED_PARTS[flag] not in pending)
        for label, flag in (
            (S.COCKPIT_LOADED_TOOLTIP_IA, "individual_address_loaded"),
            (S.COCKPIT_LOADED_TOOLTIP_APP, "application_program_loaded"),
            (S.COCKPIT_LOADED_TOOLTIP_COMM, "communication_part_loaded"),
            (S.COCKPIT_LOADED_TOOLTIP_MEDIUM, "medium_config_loaded"),
            (S.COCKPIT_LOADED_TOOLTIP_PARAMS, "parameters_loaded"),
        )
    ]
    done = sum(1 for _, v in flags if v)
    if done == 0:
        label = S.COCKPIT_LOADED_NONE
    elif done == len(flags):
        label = S.COCKPIT_LOADED_FULL
    else:
        label = S.COCKPIT_LOADED_PARTIAL.format(done=done, total=len(flags))
    lines = [f"{'✓' if v else '·'} {name}" for name, v in flags]
    if serial := serial_text(serial_from_project(info.serial_number)):
        lines.append(S.COCKPIT_LOADED_TOOLTIP_SERIAL.format(serial=serial))
    if info.last_download:
        lines.append(
            S.COCKPIT_LOADED_TOOLTIP_LAST_DOWNLOAD.format(
                when=stamp_text(info.last_download)
            )
        )
    return label, "\n".join(lines), done


class CockpitService:
    def __init__(self, project: ProjectService) -> None:
        self._project = project
        self._health = HealthService(project)
        self._cache: list[CockpitRow] | None = None
        self._cache_key: tuple[int, object, str] | None = None
        # Whether the rows may follow an edit now; until they may, the last ones stay (see
        # LateViews). Set by the plugin.
        self.may_follow: Callable[[], bool] = lambda: True
        # The project and the language the last rows are of.
        self._cache_of: tuple[object, str] | None = None

    def skipped_count(self) -> int:
        """Devices whose application could not be loaded: they have a row, but no parameters."""
        return len(self._project.unloaded_devices)

    def rows(self) -> list[CockpitRow]:
        """One row per device, built again only when the project or the language changed (after
        an edit once ``may_follow`` says so).

        While a background task holds the project (rebuilding the devices) its reads are empty
        placeholders, so its last rows stay until it is done: built from them, the table stayed
        empty until the next edit. None are shown for another project that is being opened. The
        lock is held for the whole build, so that no task starts between two reads: every device
        would count as OK until the next edit."""
        lock = self._project.io_lock
        if not lock.acquire(blocking=False):
            generation = getattr(self._project, "generation", None)
            if self._cache_of is None or self._cache_of[0] != generation:
                return []
            return self._cache or []
        try:
            generation = getattr(self._project, "generation", None)
            key = (self._project.revision, generation, get_locale())
            if self._cache is None or self._cache_key != key:
                of = (generation, get_locale())
                if (
                    self._cache is not None
                    and self._cache_of == of
                    and not self.may_follow()
                ):
                    return self._cache
                self._cache = self._build()
                self._cache_key, self._cache_of = key, of
            return self._cache
        finally:
            lock.release()

    def _build(self) -> list[CockpitRow]:
        if not self._project.is_open:
            return []
        by_device: dict[int, list[tuple[Severity, str]]] = {}
        for f in self._health.device_findings():
            if f.device_node_id is not None:
                by_device.setdefault(f.device_node_id, []).append(
                    (f.severity, f.message)
                )
        devices = [*self._project.devices, *self._project.unloaded_devices]
        infos = self._project.get_device_infos()
        pending = self._project.pending_downloads()
        places = device_places(self._project.get_space_tree())
        rows: list[CockpitRow] = []
        for d in devices:
            info = infos.get(d.node_id)
            missing = isinstance(d, UnloadedDevice)
            # A product without an application program (a power supply) is never downloaded.
            label, tooltip, loaded_count = _commissioning(
                info if missing or d.has_application else None,
                pending.get(d.node_id, ()),
            )
            rows.append(
                CockpitRow(
                    node_id=d.node_id,
                    individual_address=d.individual_address or "",
                    name=d.display_name,
                    product_name=info.product_name if info else "",
                    order_number=info.order_number if info else "",
                    commissioning=label,
                    commissioning_tooltip=tooltip,
                    loaded_count=loaded_count,
                    issues=by_device.get(d.node_id, []),
                    description=d.description,
                    parked_address=""
                    if d.individual_address
                    else self._project.parked_address(d.node_id),
                    product_data_missing=missing,
                    place=places.get(d.node_id),
                    serial_number=serial_text(serial_from_project(info.serial_number))
                    or ""
                    if info
                    else "",
                    last_download=info.last_download if info else None,
                )
            )
        return rows
