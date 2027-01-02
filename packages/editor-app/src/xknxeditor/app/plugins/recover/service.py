"""Recover-plugin service: scan the bus, identify devices, read them back, add to a project.

Bus work (scan, identify, read-back) runs on the connection's asyncio loop via
``api.connection.run_async``; the resulting :class:`RecoverEntry` list is polled on
the UI thread. What the window's buttons add is written into the project on a worker thread
that holds it (see :meth:`RecoverService._run_shortly`), everything else on the UI thread:
:class:`ProjectService` is not thread-safe. All bus access is read-only.
"""

from __future__ import annotations

import asyncio
import dataclasses
import threading
from concurrent.futures import Future
from contextlib import aclosing, suppress
from dataclasses import dataclass, field, replace
from functools import partial
from itertools import batched
from pathlib import Path
from typing import TYPE_CHECKING, Any, TypedDict, cast

from sqlalchemy.exc import SQLAlchemyError
from xknx.exceptions import CouldNotParseAddress
from xknx.telegram import IndividualAddress

from xknxeditor.app.kept_products import kept_products_text
from xknxeditor.app.plugins.connection.service import (
    SHOWN_IN_OPERATIONS,
    refusals_shown,
)
from xknxeditor.app.plugins.recover.differences import differences_text
from xknxeditor.app.plugins.recover.in_project import (
    ProjectDevice,
    ProjectDevices,
    ProjectMatches,
    app_id_of,
    devices_by_address,
    project_matches,
)
from xknxeditor.app.plugins.recover.matching import (
    CatalogCandidate,
    OnlineVersion,
    catalog_candidates,
)
from xknxeditor.app.plugins.recover.unanswered import (
    LinkWatch,
    ScanLists,
    ScanReport,
    scan_lists,
    watch_link,
)
from xknxeditor.app.plugins.recover.unread import unread_text
from xknxeditor.app.programming import (
    VERDICT_BENIGN,
    VERDICT_DIFFERENT,
    VERDICT_INCOMPLETE,
    VERDICT_NOT_LOADED,
    VERDICT_NOTHING_COMPARED,
    PreflightClassification,
    ReadingRoutes,
    classify_preflight,
    preflight_verdict,
)
from xknxeditor.prod.parser_v2.allocator import AllocatorOverflow
from xknxeditor.proj import ProjectStorageError
from xknxeditor.proj.core.event_store import history_from, history_origin
from xknxeditor.proj.core.medium import MediumError
from xknxeditor.proj.models import HistoryOrigin
from xknxeditor.recover import (
    AppId,
    ProbeOutcome,
    RecoveryEffort,
    devices_from_snapshot,
    iter_addresses,
    probe_and_identify,
    probe_overlapping,
    recover_device_at,
    search_again,
    snapshots_json,
    validate_group_communication,
    verify_recovered,
)
from xknxeditor.recover.parameters import with_calculated_values
from xknxeditor.recover.recover import com_object_ref_by_number, seed_dynamic_ui

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Awaitable, Callable

    from xknx import XKNX

    from xknxeditor.app.device import Device
    from xknxeditor.app.plugins.base import Logger, PluginAPI
    from xknxeditor.app.plugins.project.service import DeviceProduct
    from xknxeditor.app.plugins.project.service_mixins.carry_over import DevicePlace
    from xknxeditor.catalog import DifferingProgram
    from xknxeditor.download.factory_image import FactoryImage
    from xknxeditor.download.preflight import PreflightReport
    from xknxeditor.prod import Application
    from xknxeditor.proj.core.service import DeviceSettings
    from xknxeditor.recover import LinkWarning, RecoveredDevice
    from xknxeditor.recover.parameters import ParameterDecoder
    from xknxeditor.recover.recover import KnownValues

# Pause between devices so the KNXnet/IP tunnel settles before the next connect.
_SETTLE_SECONDS = 0.15
# How many addresses a scan waits for at a time. A silent one takes about 6 s where the interface
# does not tell that nobody took the telegram, and its four frames, each sent four times, keep a TP
# line busy for about 0.3 s: 16 leave the line about a third of its time.
_SEARCH_PARALLEL = 16
# After how many addresses the devices found are read. The end of each block waits for its last
# silent address.
_SEARCH_BLOCK = 64
# How many devices the request for an account for the alternative catalog names.
_ACCOUNT_DEVICES = 10


@dataclass(frozen=True, slots=True)
class _MissingAccount:
    """A download the alternative catalog refused without an account, and the addresses of the
    devices whose application it has and did not deliver."""

    error: Exception
    addresses: frozenset[str]


@dataclass(frozen=True, slots=True)
class Verification:
    """What Verify found of a device: ``result`` in the words of a programming test
    (``preflight_verdict``), its changed bytes classified as there, and the report."""

    result: str
    classes: PreflightClassification
    report: PreflightReport

    @classmethod
    def of(cls, report: PreflightReport) -> Verification:
        classes = classify_preflight(report, frozenset(), {})
        return cls(preflight_verdict(report, classes), classes, report)


@dataclass
class RecoverEntry:
    """One discovered device and its recovery progress."""

    address: str
    mask_version: int
    app_id: AppId | None = None
    product_ref_id: str | None = None
    hardware2program_ref_id: str | None = None
    product_name: str | None = None
    # What the new device shows of its product.
    product: DeviceProduct | None = None
    application: Application | None = None
    recovered: RecoveredDevice | None = None
    state: str = ""
    selected: bool = True
    # Multiple variants or a different application version require confirmation.
    ambiguous: bool = False
    candidates: int = 0
    catalog_candidates: list[CatalogCandidate] = field(
        default_factory=list[CatalogCandidate]
    )
    match_reason: str = ""
    product_mask_version: str | None = None
    compatibility_checked: bool = False
    online_versions: tuple[OnlineVersion, ...] = ()
    # What the last Verify found, or why it failed; both None before.
    verification: Verification | None = None
    verify_error: str | None = None
    # True once this device has been written into a project, or was found in it (live
    # auto-apply does not add it again). Whether that is the project open now, and whether it
    # still has the device: ``RecoverService.is_applied``.
    applied: bool = False
    # Whether the project had it when it was last looked at (for ``is_applied``, while a
    # background task holds the project).
    there: bool = True
    # True once live auto-apply has tried this device: a failed one is not retried every
    # frame, only by an explicit add.
    auto_tried: bool = False
    # Why it could not be read, why the last attempt to add it to a project failed, or why its
    # new result did not replace it there, shown in its details.
    error: str | None = None
    # Why ``recovered`` is still the earlier result after the device was read again, shown in
    # its details.
    kept_reason: str | None = None
    # The device this recovery added to the project, which a new result replaces (unless it
    # holds a loaded KNX Secure key, or its settings were changed since).
    device_id: int | None = None
    # Each device it was added as in that project (an undo can bring an earlier one back) with
    # what was set on it then, to tell whether it was changed since.
    added: tuple[tuple[int, DeviceSettings | None], ...] = ()
    # The project session ``applied`` and ``device_id`` belong to: in another project, that id
    # is another device's.
    session: int | None = None
    # The operation that produced the result, for a later automatic add or replacement.
    origin: HistoryOrigin = "user"

    @property
    def recoverable(self) -> bool:
        return self.application is not None

    @property
    def version_mismatch(self) -> bool:
        if self.app_id is None:
            return False
        layout_id = (
            self.recovered.application_id
            if self.recovered is not None
            else self.application.id
            if self.application is not None
            else ""
        )
        layout = app_id_of(layout_id)
        return (
            layout is not None
            and layout.application_version != self.app_id.application_version
        )

    @property
    def other_versions_available(self) -> bool:
        return (
            bool(self.online_versions)
            and self.recovered is None
            and (not self.recoverable or self.version_mismatch)
        )


def _unknown_parts(unrecoverable: int, not_found: int) -> list[str]:
    """The parameters read without a value, as parts of a list of counts: those that cannot
    be recovered and those not found yet, each only when there are some."""
    from xknxeditor.app.plugins.recover.messages import S

    parts: list[str] = []
    if unrecoverable:
        parts.append(
            S.PARAMETERS_UNRECOVERABLE(unrecoverable) % {"count": unrecoverable}
        )
    if not_found:
        parts.append(S.PARAMETERS_NOT_FOUND(not_found) % {"count": not_found})
    return parts


def _incomplete(entry: RecoverEntry) -> bool:
    """Whether a selected entry was read back and its parameters do not fit what was read."""
    return (
        entry.selected
        and entry.application is not None
        and entry.recovered is not None
        and not entry.recovered.parameters.complete
    )


def _less_complete(recovered: RecoveredDevice, earlier: RecoveredDevice) -> bool:
    """Whether ``earlier`` is to be kept: its parameters fit what was read, and those of
    ``recovered`` do not, or ``recovered`` lacks further parts of the device. A device with a
    protected part is never read whole, so its parameters count on their own."""
    return earlier.parameters.complete and (
        not recovered.parameters.complete or set(earlier.unread) < set(recovered.unread)
    )


def _take_result(
    entry: RecoverEntry, recovered: RecoveredDevice, origin: HistoryOrigin = "user"
) -> None:
    """Give ``entry`` what was read off its device. An earlier result is not replaced
    by a less complete one."""
    from xknxeditor.app.plugins.recover.messages import S

    earlier = entry.recovered
    if earlier is not None and _less_complete(recovered, earlier):
        entry.kept_reason = S.KEPT_COMPLETE
        return
    entry.origin = origin
    entry.recovered = recovered
    entry.state = _recovered_state(recovered)
    entry.error = None
    entry.kept_reason = None
    # What Verify found was about the earlier result.
    entry.verification = entry.verify_error = None


def _verify_text(entry: RecoverEntry) -> str:
    """What Verify found, or why it failed; empty before."""
    from xknxeditor.app.plugins.recover.messages import S

    if entry.verify_error is not None:
        return S.DETAIL_VERIFY_FAILED % {"error": entry.verify_error}
    if entry.verification is None:
        return ""
    result = entry.verification.result
    if result == VERDICT_DIFFERENT:
        count = entry.verification.classes.config_bytes
        return S.DETAIL_VERIFY_DIFFERS(count) % {"count": count}
    return {
        VERDICT_NOT_LOADED: S.DETAIL_VERIFY_NOT_LOADED,
        VERDICT_NOTHING_COMPARED: S.DETAIL_VERIFY_NOTHING_COMPARED,
        VERDICT_INCOMPLETE: S.DETAIL_VERIFY_INCOMPLETE,
        VERDICT_BENIGN: S.DETAIL_VERIFIED_BENIGN,
    }.get(result, S.DETAIL_VERIFIED)


def _recovered_state(recovered: RecoveredDevice) -> str:
    """The state of a device read back: whether everything was read off it, and whether its
    parameters fit what was."""
    from xknxeditor.app.plugins.recover.messages import S

    if recovered.unread:
        return S.STATE_UNREAD
    if recovered.parameters.complete:
        return S.STATE_RECOVERED
    return S.STATE_INCOMPLETE


class _SearchHooks(TypedDict):
    editable_parameter_refs: frozenset[str]
    parameter_candidates: tuple[dict[str, str], ...]
    known_values: KnownValues | None
    parameter_decoder: ParameterDecoder | None


def _search_hooks(application: Application) -> _SearchHooks:
    """What the search of the parameters of a device of ``application`` takes from the families
    with a configuration of their own (see ``recover_parameters``)."""
    from xknxeditor.app.plugin_providers import ParameterReader, device_reader
    from xknxeditor.app.plugins.recover import carel, mdt, smarttouch

    reader = device_reader(application)

    return {
        "editable_parameter_refs": mdt.editable_parameter_refs(application)
        | smarttouch.editable_parameter_refs(application)
        | carel.editable_parameter_refs(application),
        "parameter_candidates": mdt.parameter_candidates(application),
        "known_values": smarttouch.known_values(application)
        or carel.known_values(application),
        "parameter_decoder": reader.decoder
        if isinstance(reader, ParameterReader)
        else None,
    }


def _error_text(error: BaseException) -> str:
    """The text of a failed read or add, as the editor shows it: in the user's language where it
    has one that fits. The technical details go to the log."""
    from xknxeditor.app.plugins.connection.lost_connection import connection_lost
    from xknxeditor.app.plugins.project.download_error_text import download_error_text
    from xknxeditor.app.plugins.project.medium_text import medium_error_text
    from xknxeditor.app.plugins.project.messages import S as PROJECT_S
    from xknxeditor.download.errors import (
        CompareMismatch,
        LoadStateError,
        TooManyEntries,
    )

    if isinstance(error, MediumError):
        return medium_error_text(error)
    if connection_lost(error):
        return PROJECT_S.CONNECTION_LOST
    # The texts of these tell what to do about a download. For a device that is only read, their
    # own say more, e.g. which table it has no memory for.
    if not isinstance(error, LoadStateError | CompareMismatch | TooManyEntries) and (
        text := download_error_text(error)
    ):
        return text
    return str(error) or type(error).__name__


def project_file(path: str) -> Path:
    """The project file a user names with ``path``: with ".xknx" added when it is missing."""
    return Path(path if path.lower().endswith(".xknx") else f"{path}.xknx")


class RecoverService:
    """Drives bus scan, device identification, read-back and project assembly."""

    def __init__(self, api: PluginAPI) -> None:
        self._api = api
        self._log: Logger | None = None
        self.entries: list[RecoverEntry] = []
        self.phase: str = "idle"  # idle | scanning | scanned | recovering | recovered
        self.error: str | None = None
        self._pending: Future[Any] | None = None
        # Live scan progress (written from the bus thread, read each UI frame).
        self.scan_done = 0
        self.scan_total = 0
        self.scan_current = ""
        # What the last scan tells of the addresses without a device it could read.
        self._report: ScanReport | None = None
        self._lists: ScanLists | None = None
        self._lists_key: tuple[ScanReport | None, int, int] = (None, 0, 0)
        # The devices of the open project, in the state of it the key names, and the devices
        # found compared with them.
        self._project_devices: ProjectDevices | None = None
        self._project_devices_key = (0, 0, 0)
        self._matches: (
            tuple[list[RecoverEntry], ProjectDevices, ProjectMatches] | None
        ) = None
        self.recover_done = 0
        self.recover_total = 0
        self.recover_current = ""
        self.recover_stage = ""
        # Online-catalog auto-fetch for devices missing from the local catalog.
        self.fetch_status = ""
        self.fetch_error = ""
        # The hardware programs the catalog has from a project with other product data than a
        # download, and the text that tells it.
        self.kept_programs: list[DifferingProgram] = []
        self.kept_products = ""
        self._catalog_changed = False
        self._fetch_thread: threading.Thread | None = None
        # The state of the catalog (its ``generation``) the devices are matched against.
        self._matched_generation = 0
        # Outcome of the last add-to-project action, shown in the window.
        self.apply_status = ""
        # The devices the last add-to-project action could not add, shown in the window.
        self.apply_error = ""
        # How many devices the last add-to-project action tried and could not add.
        self.apply_failed = 0
        # Whether an add, a snapshot import or matching against a changed catalog runs on a
        # worker thread, or is about to.
        self.working = False
        # Cooperative cancel flag for a running scan/recover/verify.
        self._cancel = False
        # Add recovered devices to the open project as soon as they are read. Off at first: a
        # scan meant to only read must not change the open project unnoticed.
        self.auto_apply = False
        # How many values the search for the settings a device keeps no copy of tries.
        self.effort = RecoveryEffort.MEDIUM
        # A search again in what was read (no bus), run on a worker thread.
        self._search_origin: HistoryOrigin = "user"
        self._search: Future[list[tuple[RecoverEntry, RecoveredDevice]]] | None = None
        # The product chosen for the device that search is for: taken with its result.
        self._chosen: CatalogCandidate | None = None
        # The devices with a new result, of a search again or of reading them again, still to be
        # replaced in the project. The bus thread appends to it.
        self._new_results: list[RecoverEntry] = []

    def set_logger(self, log: Logger) -> None:
        self._log = log

    # --- guards -----------------------------------------------------------

    def connected(self) -> bool:
        return self._api.connection.xknx is not None

    def has_project(self) -> bool:
        return self._api.project.is_open

    def is_open_project(self, path: Path) -> bool:
        """Whether ``path`` is the file of the open project."""
        return self._api.project.is_open_at(path)

    def waiting(self) -> bool:
        """Whether a background task holds the project, so nothing can be added right now."""
        return self._api.project.loading

    @property
    def busy(self) -> bool:
        """Whether something runs that a new scan, or another action, has to wait for."""
        # A bus operation OR the online-catalog fetch: both must block a new scan,
        # otherwise a fetch could re-identify a list a new scan has replaced.
        return self.working or self.can_stop

    @property
    def can_stop(self) -> bool:
        """Whether something runs that :meth:`stop` ends."""
        return (
            self._pending is not None
            or self._fetch_thread is not None
            or (self._search is not None and not self._search.done())
        )

    def _refused_on_local_device(self, targets: list[RecoverEntry]) -> bool:
        """Refuse reading back devices other than the USB interface's own one while the
        connection reaches only that (the reason is the window's error)."""
        reason = self._api.connection.local_device_refusal(
            *(entry.address for entry in targets)
        )
        if reason is None:
            return False
        self.error = reason
        with refusals_shown():
            self._api.connection.refuse("recover", reason)
        return True

    def _cancelled(self) -> bool:
        """Whether Stop was pressed: a running search ends with its result so far."""
        return self._cancel

    def stop(self) -> None:
        """Request the running scan/recover/verify to stop after the current device."""
        self._cancel = True

    # --- scan + identify --------------------------------------------------

    def start_scan(self, start: str, end: str) -> None:
        """Scan ``[start, end]`` and identify each responder against the catalog. The results of
        the last scan are replaced, but stay when this one cannot start."""
        if self.busy or not self.connected():
            return
        try:
            addresses = list(iter_addresses(start, end))
        except (ValueError, CouldNotParseAddress) as exc:
            self.error = str(exc)
            return
        # Only the own device while the connection reaches a USB interface's own device.
        if reason := self._api.connection.local_device_range_refusal(start, end):
            self.error = reason
            with refusals_shown():
                self._api.connection.refuse("recover", reason)
            return
        # Take the single bus-operation slot so a program/test cannot run on the
        # same tunnel at the same time (and vice versa).
        if not self._api.connection.begin_operation("recover", f"{start}..{end}"):
            self.error = "A bus operation is already running"
            return
        self._cancel = False
        self.error = None
        entries, phase, last_report = self.entries, self.phase, self._report
        project = self._api.project
        report = self._report = ScanReport(
            len(addresses), project.download_generation if project.is_open else None
        )
        self.entries = []
        self._forget_fetch_messages()
        self.scan_done = 0
        self.scan_total = 0
        self.scan_current = ""
        self.phase = "scanning"
        self._pending = self._api.connection.run_async(
            self._scan_and_identify(addresses, report)
        )
        if self._pending is None:
            self.entries, self.phase, self._report = entries, phase, last_report
            self._api.connection.end_operation()
            return
        self.apply_status = ""
        self.apply_error = ""

    async def _scan_and_identify(
        self, addresses: list[IndividualAddress], report: ScanReport
    ) -> list[RecoverEntry]:
        xknx = self._api.connection.xknx
        assert xknx is not None
        self.scan_total = len(addresses)
        # Probe + read the application id over a SINGLE connection per device (via
        # probe_and_identify), then let the tunnel settle before the next address.
        # Reconnecting per read makes rapid scans return stale/truncated data, so
        # the same device would identify differently between runs.
        found: list[RecoverEntry] = []
        with watch_link(xknx) as link:
            async with aclosing(
                self._to_read(xknx, addresses, report, link)
            ) as to_read:
                async for address, answered in to_read:
                    if self._cancel:
                        break
                    self.scan_current = str(address)
                    self.scan_done += 1
                    losses = link.losses
                    probe = await probe_and_identify(xknx, address)
                    outcome = probe.outcome
                    if answered and outcome is ProbeOutcome.SILENT:
                        # It was there a moment ago.
                        outcome = ProbeOutcome.UNREADABLE
                    report.note(
                        str(address),
                        outcome,
                        stopped=self._cancel,
                        lost=link.losses > 0,
                        lost_meanwhile=link.losses > losses,
                        own=address == xknx.current_address,
                    )
                    device = probe.device
                    if device is None:
                        continue
                    entry = RecoverEntry(
                        address=device.address, mask_version=device.mask_version
                    )
                    entry.app_id = probe.app_id
                    self._identify_catalog(entry)
                    found.append(entry)
                    # Publish a fresh list by reassignment (never append to the list the UI
                    # is iterating) so the window shows devices as they are found without a
                    # "list changed size during iteration" race on the UI thread.
                    self.entries = list(found)
                    await asyncio.sleep(_SETTLE_SECONDS)
                    if self._log is not None:
                        self._log.info(
                            "device found",
                            address=entry.address,
                            mask=f"{entry.mask_version:#06x}",
                            state=entry.state,
                        )
        self.scan_current = ""
        return list(found)

    async def _to_read(
        self,
        xknx: XKNX,
        addresses: list[IndividualAddress],
        report: ScanReport,
        link: LinkWatch,
    ) -> AsyncGenerator[tuple[IndividualAddress, bool]]:
        """The addresses to read a device at, in their order, and whether one answered there.
        They are asked for that first, a block at a time and several at once, and the silent ones
        noted in ``report``, so that the scan does not wait for each of them in turn. Nobody is
        asked while a device is read."""
        for block in batched(addresses, _SEARCH_BLOCK, strict=False):
            if self._cancel:
                return
            if len(block) == 1:
                yield block[0], False
                continue
            there: set[IndividualAddress] = set()

            def asking(address: IndividualAddress) -> bool:
                if not self._cancel:
                    self.scan_current = str(address)
                return not self._cancel

            def done(
                address: IndividualAddress,
                outcome: ProbeOutcome,
                there: set[IndividualAddress] = there,
            ) -> None:
                if outcome in (ProbeOutcome.ANSWERED, ProbeOutcome.UNREADABLE):
                    there.add(address)
                    return
                self.scan_done += 1
                report.note(
                    str(address),
                    outcome,
                    stopped=self._cancel,
                    lost=link.losses > 0,
                    lost_meanwhile=False,
                    own=address == xknx.current_address,
                )

            await probe_overlapping(
                xknx, block, parallel=_SEARCH_PARALLEL, asking=asking, done=done
            )
            if there:
                await asyncio.sleep(_SETTLE_SECONDS)
            for address in block:
                if address in there:
                    yield address, True

    def scan_report(self) -> ScanReport | None:
        """What the last scan tells of the range as a whole, None before one has ended."""
        return None if self.phase == "scanning" else self._report

    def scan_lists(self) -> ScanLists:
        """The devices of the open project that did not answer the last scan, and the addresses
        whose device could not be read, as the project has them now. A project that was not open
        during the scan gets no silent devices of it."""
        report = self.scan_report()
        if report is None or not (report.silent or report.unreadable):
            return ScanLists()
        project = self._api.project
        if not project.is_open or project.download_generation != report.session:
            return scan_lists(report, None)
        # While a background task holds the project it reads as empty: the last lists stay.
        with project.reading() as held:
            if not held:
                if self._lists is not None and self._lists_key[0] is report:
                    return self._lists
                return scan_lists(report, None)
            devices = id(project.devices)
            key = (report, project.revision, devices)
            if self._lists is None or self._lists_key != key:
                self._lists, self._lists_key = scan_lists(report, project), key
            return self._lists

    def project_matches(self) -> ProjectMatches | None:
        """The devices the project open now has at the address of each device found, and whether
        each runs the application the project has for it; None without an open project."""
        project = self._api.project
        if not project.is_open and self._project_devices is None:
            return None
        # While a background task holds the project it reads as empty: what was known of it
        # stays, and nothing is said about another project.
        with project.reading() as held:
            if held and not project.is_open:
                self._project_devices = self._matches = None
                return None
            devices = self._read_project_devices() if held else self._project_devices
            if (
                devices is None
                or self._project_devices_key[0] != project.download_generation
            ):
                return {}
        entries = self.entries
        if (
            self._matches is None
            or self._matches[0] is not entries
            or self._matches[1] is not devices
        ):
            self._matches = (entries, devices, project_matches(entries, devices))
        return self._matches[2]

    def _read_project_devices(self) -> ProjectDevices:
        """The devices of the open project by their address, read again only after a change. The
        caller holds the project."""
        project = self._api.project
        key = (project.download_generation, project.revision, id(project.devices))
        if self._project_devices is None or self._project_devices_key != key:
            self._project_devices = devices_by_address(project)
            self._project_devices_key = key
        return self._project_devices

    def _devices_at(self, address: str) -> tuple[ProjectDevice, ...]:
        """The devices the open project has at ``address``. The caller holds the project."""
        return self._read_project_devices().get(address, ())

    def _identify_catalog(
        self, entry: RecoverEntry, *, application_id: str | None = None
    ) -> None:
        """Match local layouts; different versions or multiple variants need confirmation."""
        from xknxeditor.app.plugins.recover.messages import S

        entry.catalog_candidates = []
        entry.candidates = 0
        entry.application = None
        entry.product_ref_id = entry.hardware2program_ref_id = entry.product_name = None
        entry.product = None
        entry.product_mask_version = None
        entry.match_reason = ""
        entry.ambiguous = False
        entry.selected = False
        mask = f"MV-{entry.mask_version:04X}"
        master = self._api.connection.master
        entry.compatibility_checked = (
            master is not None and master.mask(mask) is not None
        )
        if entry.app_id is None:
            entry.state = S.STATE_UNPROGRAMMED
            return
        with self._api.catalog.io_lock:
            entry.catalog_candidates = catalog_candidates(
                self._api.catalog,
                entry.app_id,
                mask,
                master,
                application_id=application_id,
            )
            entry.candidates = len(entry.catalog_candidates)
            if not entry.catalog_candidates:
                entry.state = S.STATE_NO_APP
                return
            self._use_candidate(entry, entry.catalog_candidates[0])

    def _use_candidate(self, entry: RecoverEntry, candidate: CatalogCandidate) -> None:
        from xknxeditor.app.plugins.project.service import DeviceProduct
        from xknxeditor.app.plugins.recover.messages import S

        application = self._api.catalog.get_application(candidate.application_id)
        entry.application = application
        entry.product_ref_id = candidate.product_ref_id
        entry.hardware2program_ref_id = candidate.hardware2program_ref_id
        entry.product_name = candidate.product_name
        entry.product = DeviceProduct(
            candidate.product_name,
            candidate.hardware_name,
            candidate.order_number,
            candidate.manufacturer_name,
        )
        entry.product_mask_version = candidate.mask_version
        entry.match_reason = candidate.match_reason
        entry.ambiguous = len(
            entry.catalog_candidates
        ) > 1 or candidate.match_reason.startswith("different_version")
        entry.state = (
            S.STATE_NO_APP
            if application is None
            else S.STATE_AMBIGUOUS
            if entry.ambiguous
            else S.STATE_FOUND
        )
        entry.selected = application is not None and not entry.ambiguous

    def choose_candidate(self, address: str, candidate_index: int) -> None:
        """Choose a zero-based candidate, as long as the device is not in the open project.
        Before read-back, selection confirms the layout. The result of a device already read
        is kept, or worked out again in the background from what was read (no bus) when it
        depends on the product: the product is taken when that ends."""
        if self.busy or self._search is not None:
            raise ValueError("recovery is still running")
        entry = next(
            (entry for entry in self.entries if entry.address == address), None
        )
        if entry is None:
            raise ValueError(f"not found by the scan: {address}")
        if self.is_applied(entry):
            raise ValueError(
                "the device is in the open project: change its product there"
            )
        if not 0 <= candidate_index < len(entry.catalog_candidates):
            raise ValueError("candidate index out of range")
        candidate = entry.catalog_candidates[candidate_index]
        if entry.recovered is None:
            self._use_candidate(entry, candidate)
            return
        if not self.can_choose(entry, candidate):
            raise ValueError(
                "the device was read with another application program than this product's: "
                "scan again before choosing it"
            )
        if self._result_depends_on_product(entry):
            self._chosen = candidate
            self._search_in_background([entry], entry.recovered.effort, candidate)
        else:
            self._change_product(entry, candidate, entry.recovered)

    @staticmethod
    def can_choose(entry: RecoverEntry, candidate: CatalogCandidate) -> bool:
        """Whether ``candidate`` can be chosen for ``entry`` without reading the device: what is
        read off it, and what it means, follows from the application program."""
        return (
            entry.recovered is None
            or candidate.application_id == entry.recovered.application_id
        )

    def _result_depends_on_product(self, entry: RecoverEntry) -> bool:
        """Whether the parameters found in what was read off ``entry`` can differ between the
        products to choose from. Only the contents their properties leave the factory with
        differ between products of one application program. A snapshot does not tell which
        product it was read with, so all of them have to be alike."""
        assert entry.recovered is not None
        if not entry.recovered.property_values:
            return False
        images = [
            self._factory_image(candidate.hardware2program_ref_id)
            for candidate in entry.catalog_candidates
            if self.can_choose(entry, candidate)
        ]
        return any(image != images[0] for image in images)

    def _change_product(
        self,
        entry: RecoverEntry,
        candidate: CatalogCandidate,
        recovered: RecoveredDevice,
    ) -> None:
        """Make ``candidate`` the product of ``entry``, already read, with the result
        ``recovered``. It stays selected or not, as the user left it."""
        selected = entry.selected
        self._use_candidate(entry, candidate)
        entry.selected = selected and entry.recoverable
        entry.recovered = replace(
            recovered,
            factory_image=self._factory_image(candidate.hardware2program_ref_id),
        )
        entry.state = _recovered_state(recovered)
        # Why adding it as the earlier product failed.
        entry.error = None

    # --- read-back --------------------------------------------------------

    def start_recover(self) -> None:
        """Read back every selected, recoverable device over the bus."""
        if self.busy or not self.connected():
            return
        targets = [e for e in self.entries if e.selected and e.recoverable]
        if not targets:
            return
        if self._refused_on_local_device(targets):
            return
        if not self._api.connection.begin_operation("recover", "read-back"):
            self.error = "A bus operation is already running"
            return
        self._cancel = False
        self.error = None
        self.apply_status = ""
        self.apply_error = ""
        self.recover_done = 0
        self.recover_total = len(targets)
        self.recover_current = ""
        self.phase = "recovering"
        self._pending = self._api.connection.run_async(
            self._recover(targets, history_origin.get())
        )
        if self._pending is None:
            self.phase = "scanned"
            self._api.connection.end_operation()

    async def _recover(
        self, targets: list[RecoverEntry], origin: HistoryOrigin = "user"
    ) -> list[RecoverEntry]:
        from xknxeditor.app.plugins.recover.messages import S

        xknx = self._api.connection.xknx
        assert xknx is not None
        routes = ReadingRoutes(xknx, self._cancelled)
        for done, entry in enumerate(targets, start=1):
            if self._cancel:
                break
            assert entry.application is not None
            self.recover_current = entry.address
            self.recover_done = done
            self.recover_stage = ""
            try:
                from xknxeditor.app.plugins.recover import dali, smarttouch
                from xknxeditor.app.plugins.recover.mdt import addin_reader

                address = IndividualAddress(entry.address)
                max_apdu_length, over_couplers = await routes.to(
                    address,
                    self._api.connection.interface_max_apdu_length,
                )
                if self._cancel:
                    break
                # A device configured through a manufacturer's plug-in keeps that
                # configuration of its own: it is read as well.
                recovered = await recover_device_at(
                    xknx,
                    entry.address,
                    entry.application,
                    native_read=self._native_reader(entry),
                    addin_read=dali.addin_reader(entry.application)
                    or addin_reader(entry.application.id),
                    segment_read=smarttouch.segment_reader(entry.application),
                    **_search_hooks(entry.application),
                    interface_max_apdu_length=max_apdu_length,
                    over_couplers=over_couplers,
                    got_through=partial(routes.got_through, address),
                    progress=self._on_recover_stage,
                    project_code_page=self._api.project.project_code_page(),
                    effort=self.effort,
                    cancel=self._cancelled,
                    master=self._api.connection.master,
                    factory_image=self._factory_image(entry.hardware2program_ref_id),
                    ip_device=entry.hardware2program_ref_id is not None
                    and self._api.catalog.hardware_is_ip_enabled(
                        entry.hardware2program_ref_id
                    ),
                )
                again = entry.recovered is not None
                _take_result(
                    entry, replace(recovered, observed_app_id=entry.app_id), origin
                )
                if again and entry.kept_reason is None:
                    self._new_results.append(entry)
                if self._log is not None:
                    self._log.info(
                        "device recovered",
                        address=entry.address,
                        group_addresses=len(recovered.group_addresses),
                        links=len(recovered.links),
                        parameters=len(recovered.parameters.values),
                        unknown=len(recovered.parameters.unknown),
                        not_read=list(recovered.unread),
                        earlier_result_kept=entry.kept_reason is not None,
                    )
            except Exception as exc:  # bus/read failure for one device: keep going
                if entry.recovered is None:
                    entry.state = S.STATE_ERROR
                    entry.error = _error_text(exc)
                else:
                    entry.kept_reason = S.KEPT_FAILED % {"error": _error_text(exc)}
                if self._log is not None:
                    self._log.warning(
                        "recover failed", address=entry.address, error=str(exc)
                    )
            # Let the tunnel settle between devices: back-to-back point-to-point
            # sessions over one connection can otherwise deliver a late telegram
            # into the next device's read and desync it.
            await asyncio.sleep(_SETTLE_SECONDS)
        self.recover_current = ""
        self.recover_stage = ""
        return self.entries

    def _on_recover_stage(self, stage: str) -> None:
        self.recover_stage = stage

    def recovery_totals(self) -> dict[str, int]:
        """Aggregate counts over all recovered devices, for the overview line: the parameters
        read without a value split into those that cannot be recovered and those not found yet
        (see ``RecoveredParameters``)."""
        totals = {
            "devices": 0,
            "group_addresses": 0,
            "links": 0,
            "unrecoverable": 0,
            "not_found": 0,
        }
        for entry in self.entries:
            recovered = entry.recovered
            if recovered is None:
                continue
            totals["devices"] += 1
            totals["group_addresses"] += len(recovered.group_addresses)
            totals["links"] += len(recovered.links)
            totals["unrecoverable"] += len(recovered.parameters.unrecoverable)
            totals["not_found"] += len(recovered.parameters.not_found)
        return totals

    def summary(self) -> str:
        """The overview line of every device read: how many, and what was read of them."""
        from xknxeditor.app.plugins.recover.messages import S

        totals = self.recovery_totals()
        parts = [
            S.GROUP_ADDRESSES(totals["group_addresses"])
            % {"count": totals["group_addresses"]},
            S.LINKS(totals["links"]) % {"count": totals["links"]},
            *_unknown_parts(totals["unrecoverable"], totals["not_found"]),
        ]
        head = S.RECOVERED_DEVICES(totals["devices"]) % {"count": totals["devices"]}
        return f"{head}: {', '.join(parts)}."

    @staticmethod
    def entry_detail(entry: RecoverEntry) -> str:
        """A short per-device summary of what was read (a device that can be read and is not
        read yet says so, or why reading it failed)."""
        from xknxeditor.app.plugins.recover.messages import S

        version_note = RecoverService.version_warning(entry)
        recovered = entry.recovered
        if recovered is None:
            parts = (
                [entry.error or S.DETAIL_NOT_READ] if entry.recoverable else list[str]()
            )
            if entry.product_mask_version is not None:
                parts.append(
                    S.DETAIL_MASK
                    % {
                        "device": f"MV-{entry.mask_version:04X}",
                        "product": entry.product_mask_version,
                    }
                )
            if entry.app_id is not None and not entry.compatibility_checked:
                parts.append(S.DETAIL_NO_MASTER)
            if version_note:
                parts.append(version_note)
            return " | ".join(parts)
        parameters = recovered.parameters
        counts = (
            (S.GROUP_ADDRESSES, len(recovered.group_addresses)),
            (S.LINKS, len(recovered.links)),
            (S.PARAMETERS, len(parameters.values)),
        )
        detail = ", ".join(
            [
                *(text(count) % {"count": count} for text, count in counts),
                *_unknown_parts(
                    len(parameters.unrecoverable), len(parameters.not_found)
                ),
            ]
        )
        # First, so that a narrow column shows it: the counts say nothing of these parts.
        if recovered.unread:
            detail = f"{unread_text(recovered.unread)} | {detail}"
        if not parameters.complete:
            differs = (
                (S.BYTES, parameters.differing_bytes),
                (S.GROUP_OBJECTS, parameters.differing_objects),
            )
            detail += " | " + S.DETAIL_INCOMPLETE % {
                "what": ", ".join(
                    text(count) % {"count": count} for text, count in differs if count
                )
            }
            if parameters.limited:
                detail += f", {S.DETAIL_MORE_EFFORT}"
            if places := differences_text(parameters):
                detail += f" | {places}"
        if name := recovered.dossier.friendly_name:
            detail += f" | {name}"
        order = recovered.dossier.order_info
        if order:
            detail += f" | {order}"
        if verify := _verify_text(entry):
            detail += f" | {verify}"
        if entry.kept_reason:
            detail += f" | {entry.kept_reason}"
        if entry.error:
            detail += f" | {entry.error}"
        if version_note:
            detail += f" | {version_note}"
        return detail

    @staticmethod
    def version_warning(entry: RecoverEntry) -> str:
        """Keep the observed and decoding versions visible even after byte verification."""
        from xknxeditor.app.plugins.recover.messages import S

        if not entry.version_mismatch or entry.app_id is None:
            return ""
        layout = app_id_of(
            entry.recovered.application_id
            if entry.recovered is not None
            else entry.application.id
            if entry.application is not None
            else ""
        )
        assert layout is not None
        return S.VERSION_MISMATCH % {
            "installed": entry.app_id.version_text,
            "used": layout.version_text,
        }

    # --- polling (UI thread) ----------------------------------------------

    def poll(self) -> None:
        """Advance the phase when a pending bus operation or search has finished, and write what
        was read into the open project: the new results of devices it has already, and newly
        read devices (when ``auto_apply``)."""
        self.advance()
        self._finish_search()
        # The devices are being matched again: what is noted at them now would be lost.
        if self.working:
            return
        # While a background task holds the project it reads as empty: a later frame writes. The
        # lock is kept for the whole write, so none can take the project in the middle of it.
        lock = self._api.project.io_lock
        if not lock.acquire(blocking=False):
            return
        try:
            self._replace_added()
            # Live: as soon as a device has been read, add it to the open project so it
            # shows under Devices immediately (not only after an explicit apply).
            self._auto_apply()
        finally:
            lock.release()

    @property
    def has_new_results(self) -> bool:
        """Whether :meth:`poll` still has to replace devices by their new results."""
        return bool(self._new_results)

    def advance(self) -> None:
        """Advance the phase when a pending bus operation has finished (no project edits)."""
        if self._catalog_changed and self._fetch_thread is None:
            self._catalog_changed = False
            self._api.project.refresh_catalog_resolution()
        if self._pending is None or not self._pending.done():
            return
        future, self._pending = self._pending, None
        exc = None if future.cancelled() else future.exception()
        # The bus operation is over (success, failure or cancel): release the slot
        # so programming/testing (or another scan) can use the tunnel again. The Operations
        # panel keeps it in its history with how it ended.
        if exc is not None:
            if self._log is not None:
                self._log.warning(
                    "recover operation failed",
                    phase=self.phase,
                    error=str(exc) or type(exc).__name__,
                    shown=SHOWN_IN_OPERATIONS,
                )
            self._api.connection.end_operation("failed", _error_text(exc))
        elif future.cancelled() or self._cancel:
            self._api.connection.end_operation("canceled")
        else:
            self._api.connection.end_operation()
        if future.cancelled():
            self.phase = "idle" if self.phase == "scanning" else "scanned"
            return
        if exc is not None:
            self.error = _error_text(exc)
            self.phase = "idle" if self.phase == "scanning" else "scanned"
            return
        result = future.result()
        if self.phase == "scanning":
            self.entries = result
            self.phase = "scanned"
            self._start_autofetch()
        elif self.phase == "recovering" or self.phase == "verifying":
            self.phase = "recovered"

    # --- search again in what was read (no bus) ----------------------------

    def can_search_again(self) -> bool:
        """Whether a selected device read back does not fit what was read off it."""
        return any(_incomplete(entry) for entry in self.entries)

    def start_search_again(self) -> None:
        """Search the parameters of the selected devices whose result does not fit what was read
        off them again, with ``effort``, in what was read: no bus. A device already added to
        the open project is replaced when the search ends (see :meth:`_replace_added`)."""
        if self.busy or self._search is not None:
            return
        targets = [entry for entry in self.entries if _incomplete(entry)]
        if targets:
            self._search_in_background(targets, self.effort)

    def _search_in_background(
        self,
        targets: list[RecoverEntry],
        effort: RecoveryEffort,
        product: CatalogCandidate | None = None,
    ) -> None:
        """Search the parameters of ``targets``, all read, on a worker thread: as devices of
        ``product`` when one is given. :meth:`_finish_search` takes the results."""
        self._cancel = False
        self.apply_status = ""
        self.apply_error = ""
        self.recover_done = 0
        self.recover_total = len(targets)
        self.recover_current = ""
        self.phase = "searching"
        code_page = self._api.project.project_code_page()
        master = self._api.connection.master
        future: Future[list[tuple[RecoverEntry, RecoveredDevice]]] = Future()
        self._search_origin = history_origin.get()
        self._search = future

        def run() -> None:
            results: list[tuple[RecoverEntry, RecoveredDevice]] = []
            for done, entry in enumerate(targets, start=1):
                if self._cancel:
                    break
                assert entry.recovered is not None and entry.application is not None
                self.recover_current = entry.address
                self.recover_done = done
                try:
                    device = entry.recovered
                    if product is not None:
                        device = replace(
                            device,
                            factory_image=self._factory_image(
                                product.hardware2program_ref_id
                            ),
                        )
                    found = search_again(
                        device,
                        entry.application,
                        effort,
                        code_page,
                        cancel=self._cancelled,
                        master=master,
                        **_search_hooks(entry.application),
                    )
                except Exception as exc:  # one device failing must not stop the others
                    if self._log is not None:
                        self._log.warning(
                            "search again failed", address=entry.address, error=str(exc)
                        )
                    if product is not None:
                        # The product stays as it was: say why.
                        entry.error = _error_text(exc)
                    continue
                results.append((entry, found))
            future.set_result(results)

        threading.Thread(target=run, name="recover-search", daemon=True).start()

    def _finish_search(self) -> None:
        """Take the results of a finished search again: each device gets its new result (no
        project edits)."""
        search = self._search
        if search is None or not search.done():
            return
        self._search = None
        chosen, self._chosen = self._chosen, None
        self.recover_current = ""
        self.phase = "recovered"
        for entry, recovered in search.result():
            if chosen is None:
                entry.recovered = recovered
                entry.state = _recovered_state(recovered)
            elif self.is_applied(entry):
                # Added meanwhile (over MCP), as the earlier product: the project has that one.
                continue
            else:
                self._change_product(entry, chosen, recovered)
            entry.verification = entry.verify_error = None
            if self._log is not None:
                self._log.info(
                    "device searched again",
                    address=entry.address,
                    effort=recovered.effort.value,
                    complete=recovered.parameters.complete,
                    differing_bytes=recovered.parameters.differing_bytes,
                    differing_objects=recovered.parameters.differing_objects,
                )
            entry.origin = self._search_origin
            # A device whose product can be chosen is not in the project.
            if chosen is None:
                self._new_results.append(entry)

    def _replace_added(self) -> None:
        """Replace the devices this recovery added to the project open now by their new results
        (one undo step each), which keep what no search can find (see :meth:`_take_over`). One
        that was removed or whose settings were changed since, or that holds a loaded KNX Secure
        key, is left alone, and so is one found in the project: the entry says so."""
        from xknxeditor.app.plugins.recover.messages import S

        while self._new_results:
            entry = self._new_results.pop(0)
            if (
                entry.recovered is None
                or entry.session != self._api.project.download_generation
            ):
                continue
            if entry.device_id is None:
                if self.is_applied(entry):
                    entry.state = S.STATE_EXISTS
                continue
            entry.device_id = self._added_device(entry)
            if entry.device_id is None:
                entry.error = S.NOT_REPLACED
            elif reason := self._why_kept(entry, entry.device_id):
                entry.error = reason
            else:
                with history_from(entry.origin):
                    self._add_recovered(entry, replace=entry.device_id)
                continue
            # The new result is not in the project: it can be added when asked for, but is not
            # added by itself next to what the user made of the device.
            entry.applied = False
            entry.auto_tried = True
            if self._log is not None:
                self._log.warning("device not replaced", address=entry.address)

    def _why_kept(self, entry: RecoverEntry, device_id: int) -> str | None:
        """Why the device ``device_id``, which ``entry`` was added as, must not be replaced; None
        when it can be."""
        from xknxeditor.app.plugins.recover.messages import S

        if self._holds_loaded_key(device_id):
            return S.NOT_REPLACED_LOADED_KEY
        settings = self._api.project.device_settings(device_id)
        if (device_id, settings) not in entry.added:
            return S.NOT_REPLACED_CHANGED
        return None

    def _take_over(
        self, device_id: int, name: str, serial: str, place: DevicePlace
    ) -> None:
        """Give the device ``device_id`` what no search can find of the one it replaces: its
        name and serial number, and what :meth:`ProjectService.device_place` tells (texts,
        status, room, trades, additional addresses, IP settings). Raises when a part of it cannot
        be taken over, so that nothing is lost."""
        from xknxeditor.app.plugins.project.messages import S

        project = self._api.project
        lost = project.take_over_place(device_id, place)
        # Secure commissioning goes with its key, which no device holds yet.
        if lost := [what for what in lost if what != S.CONFIGURE_SECURE_COMMISSIONING]:
            raise RuntimeError(", ".join(lost))
        project.set_device_text(device_id, name=name)
        if serial:
            project.set_device_commissioning(device_id, serial_number=serial)

    def _holds_loaded_key(self, device_id: int) -> bool:
        """Whether the device ``device_id`` was downloaded securely: the key it holds, the only
        one it can be reached with, is deleted with it."""
        return device_id in self._api.project.loaded_key_ids()

    def _added_device(self, entry: RecoverEntry) -> int | None:
        """The device in the open project that ``entry`` was added as, None when it is not there
        any more. The database gives the id of a removed device to the next one, so the address
        and the product have to be the same too."""
        project = self._api.project
        if entry.session != project.download_generation:
            return None
        ids = {device_id for device_id, _settings in entry.added}
        device = next(
            (d for d in self._devices_at(entry.address) if d.node_id in ids), None
        )
        if device is None:
            return None
        info = project.get_device_info(device.node_id)
        if (
            info is None
            or info.product_ref_id != entry.product_ref_id
            or info.hardware2program_ref_id != entry.hardware2program_ref_id
        ):
            return None
        return device.node_id

    # --- read-only round-trip verification --------------------------------

    def chosen(self) -> list[RecoverEntry]:
        """The selected devices read back: those Verify, Export Snapshot and the adds work on."""
        return [e for e in self.entries if e.selected and e.recovered is not None]

    def start_verify(self) -> None:
        """Re-encode each selected recovered device's group comms and diff against the bus."""
        if self.busy or not self.connected():
            return
        targets = self.chosen()
        if not targets:
            return
        if self._refused_on_local_device(targets):
            return
        if not self._api.connection.begin_operation("recover", "verify"):
            self.error = "A bus operation is already running"
            return
        self._cancel = False
        self.error = None
        self.phase = "verifying"
        self._pending = self._api.connection.run_async(self._verify(targets))
        if self._pending is None:
            self.phase = "recovered"
            self._api.connection.end_operation()

    async def _verify(self, targets: list[RecoverEntry]) -> list[RecoverEntry]:
        xknx = self._api.connection.xknx
        assert xknx is not None
        routes = ReadingRoutes(xknx, self._cancelled)
        for entry in targets:
            if self._cancel:
                break
            if entry.recovered is None or entry.application is None:
                continue
            try:
                max_apdu_length, _ = await routes.to(
                    IndividualAddress(entry.address),
                    self._api.connection.interface_max_apdu_length,
                )
                if self._cancel:
                    break
                report = await verify_recovered(
                    xknx,
                    entry.recovered,
                    entry.application,
                    master=self._api.connection.master,
                    interface_max_apdu_length=max_apdu_length,
                )
                entry.verification = Verification.of(report)
                entry.verify_error = None
            except Exception as exc:  # one device's verify failing must not abort
                entry.verification = None
                entry.verify_error = _error_text(exc)
                if self._log is not None:
                    self._log.warning(
                        "verify failed", address=entry.address, error=str(exc)
                    )
            await asyncio.sleep(_SETTLE_SECONDS)  # let the tunnel settle
        return self.entries

    def link_warnings(self) -> list[LinkWarning]:
        """Cross-device group-communication anomalies over all recovered devices."""
        recovered = [e.recovered for e in self.entries if e.recovered is not None]
        return validate_group_communication(recovered)

    def snapshot_text(self) -> str:
        """A JSON forensic snapshot of every selected recovered device."""
        recovered = [e.recovered for e in self.chosen() if e.recovered is not None]
        return snapshots_json(recovered)

    def _factory_image(
        self, hardware2program_ref_id: str | None
    ) -> FactoryImage | None:
        """The image devices of this product leave the factory with (its ``LoadedImage``), or
        ``None`` when it has none or it cannot be read."""
        from xknxeditor.download.factory_image import (
            FactoryImageError,
            parse_factory_image,
        )

        if hardware2program_ref_id is None:
            return None
        data = self._api.catalog.factory_image(hardware2program_ref_id)
        try:
            return parse_factory_image(data.image if data is not None else None)
        except FactoryImageError:
            return None

    def _device_name(self, entry: RecoverEntry, recovered: RecoveredDevice) -> str:
        """The name of the device read back: the one it holds (an IP device), unless that is
        only the text of its product, which a device nobody gave a name holds; else the matched
        product's name, else its address."""
        from xknxeditor.download.ip_config import stored_names
        from xknxeditor.prod.errors import ArchiveError

        fallback = entry.product_name or entry.address
        name = recovered.dossier.friendly_name
        if name is None:
            return fallback
        texts = [entry.product_name]
        if entry.hardware2program_ref_id and entry.product_ref_id:
            # The product file is only asked for its text: a damaged one leaves it out.
            with suppress(ArchiveError, KeyError, OSError):
                texts.append(
                    self._api.catalog.product_text(
                        entry.hardware2program_ref_id, entry.product_ref_id
                    )
                )
        return (
            fallback
            if any(name in stored_names(text) for text in texts if text)
            else name
        )

    def _native_reader(
        self, entry: RecoverEntry
    ) -> Callable[[Any], Awaitable[object]] | None:
        """What reads the configuration a device of ``entry``'s product keeps of a
        manufacturer's plug-in off it; None for a product without one."""
        from types import SimpleNamespace

        from xknxeditor.app.plugin_providers import device_reader

        reader = device_reader(entry.application)
        if reader is None:
            return None
        program_ref = entry.hardware2program_ref_id
        product = cast(
            "Device",
            SimpleNamespace(
                app=entry.application,
                binary_data=(),
                order_number="",
                plugin_baggage=self._api.project.plugin_baggage_source(program_ref),
            ),
        )
        return lambda programmer: reader.read_device(programmer, product)

    def import_snapshot(self, text: str, name: str) -> int:
        """Take the devices of a snapshot (see ``snapshot_text``) as read: each is matched
        against the catalog as a scanned one, and replaces a device of the same address in the
        list. Needs no bus. Returns how many devices it holds; one that is no snapshot leaves
        the list as it is and says why (``apply_error``)."""
        from xknxeditor.app.plugins.recover.messages import S

        self.apply_status = ""
        self.apply_error = ""
        try:
            devices = devices_from_snapshot(text)
        except ValueError as exc:
            self.apply_error = S.SNAPSHOT_UNREADABLE % {"file": name, "error": exc}
            return 0
        entries = {entry.address: entry for entry in self.entries}
        if entries.keys() <= {device.address for device in devices}:
            # All are matched with the present catalog here, so not once more afterwards.
            self._matched_generation = self._api.catalog.generation
        for device in devices:
            entry = RecoverEntry(
                address=device.address,
                mask_version=device.mask_version,
                app_id=device.observed_app_id or app_id_of(device.application_id),
                recovered=device,
                origin=history_origin.get(),
            )
            self._identify_snapshot(entry, device)
            entries[device.address] = entry
        self.entries = list(entries.values())
        self.phase = "recovered"
        self.apply_status = S.SNAPSHOT_IMPORTED(len(devices)) % {
            "count": len(devices),
            "file": name,
        }
        return len(devices)

    def _identify_snapshot(self, entry: RecoverEntry, device: RecoveredDevice) -> None:
        """Match ``entry`` of a snapshot, with what was read off its ``device``."""
        from xknxeditor.app.plugins.recover.messages import S

        self._identify_catalog(entry, application_id=device.application_id)
        application = entry.application
        if application is None:
            return
        # A snapshot of an older version can lack what the calculations compute: computed before
        # the group objects are resolved from the values.
        try:
            values = with_calculated_values(application, device.parameters.values)
            refs = com_object_ref_by_number(
                application, seed_dynamic_ui(application, values)
            )
        except AllocatorOverflow as exc:
            entry.recovered = None
            entry.state = S.STATE_ERROR
            entry.error = _error_text(exc)
            return
        entry.recovered = replace(
            device,
            parameters=replace(device.parameters, values=values),
            com_object_refs=refs,
            # A search again compares the properties with the factory contents too.
            factory_image=self._factory_image(entry.hardware2program_ref_id),
        )
        entry.state = _recovered_state(entry.recovered)

    # --- products that came into the catalog since --------------------------

    def match_changed_catalog(self) -> None:
        """Match the devices in the background against products that came into the catalog since
        (an import, another project), without reading them again. Every frame, main thread."""
        catalog = self._api.catalog
        generation = catalog.generation
        if not self.entries:
            self._matched_generation = generation
        if (
            generation == self._matched_generation
            or self.busy
            or self._search is not None
            or self._new_results
        ):
            return
        # An import still at work: once it is done.
        if not catalog.io_lock.acquire(blocking=False):
            return
        catalog.io_lock.release()
        self._matched_generation = generation
        self.working = True
        threading.Thread(
            target=self._match_again, name="recover-match", daemon=True
        ).start()

    def _match_again(self) -> None:
        entries = self.entries
        try:
            matched = [self._matched_again(entry) for entry in entries]
            # What MCP adds or imports meanwhile holds the lock.
            with self._api.catalog.io_lock:
                if self.entries is entries:
                    self.entries = [
                        before if self.is_applied(before) else after
                        for before, after in zip(entries, matched, strict=True)
                    ]
                else:
                    self._matched_generation = -1  # other devices: once more
        except Exception as exc:
            self._catalog_error("catalog", exc)
        finally:
            self.working = False

    def _matched_again(self, entry: RecoverEntry) -> RecoverEntry:
        """``entry`` with the products the catalog has now: itself when they are the same. The
        product it has stays its product, as long as none fits the device better."""
        from xknxeditor.app.plugins.recover.messages import S

        app_id, device = entry.app_id, entry.recovered
        if app_id is None or self.is_applied(entry):
            return entry
        with self._api.catalog.io_lock:
            found = catalog_candidates(
                self._api.catalog,
                app_id,
                f"MV-{entry.mask_version:04X}",
                self._api.connection.master,
                application_id=None if device is None else device.application_id,
            )
            if not found or (
                entry.application is not None
                and found
                == [c for c in entry.catalog_candidates if self.can_choose(entry, c)]
            ):
                return entry
            fresh = replace(entry)
            application = entry.application
            if application is not None and any(
                (c.product_ref_id, c.hardware2program_ref_id, c.application_id)
                == (entry.product_ref_id, entry.hardware2program_ref_id, application.id)
                for c in found
            ):
                fresh.catalog_candidates = found
                fresh.candidates = len(found)
                if device is None and len(found) > 1:
                    fresh.ambiguous = True
                    if fresh.state == S.STATE_FOUND:
                        fresh.state = S.STATE_AMBIGUOUS
            elif device is None:
                self._identify_catalog(fresh)
            elif application is None:
                self._identify_snapshot(fresh, device)
            else:
                # Read with a product the catalog does not have any more: it stays.
                return entry
        return fresh

    # --- online-catalog auto-fetch ---------------------------------------

    def _needs_catalog(self, entry: RecoverEntry) -> bool:
        return (
            entry.app_id is not None
            and entry.recovered is None
            and (
                not entry.recoverable
                or entry.match_reason.startswith("different_version")
            )
        )

    def _unresolved_manufacturers(self) -> list[str]:
        return list(
            dict.fromkeys(
                entry.app_id.manufacturer_id
                for entry in self.entries
                if self._needs_catalog(entry) and entry.app_id is not None
            )
        )

    def _start_autofetch(self) -> None:
        """Try exact application metadata in the alternative catalog, then the online catalog."""
        if self._fetch_thread is not None or self._cancel:
            return
        if not self._unresolved_manufacturers():
            return
        self._forget_fetch_messages()
        thread = threading.Thread(target=self._autofetch, daemon=True)
        self._fetch_thread = thread
        thread.start()

    def _autofetch(self) -> None:
        from xknxeditor.app.plugins.catalog.online_catalog import OnlineCatalogError

        missing: _MissingAccount | None = None
        # The manufacturers the online catalog was asked about, without a stop meanwhile.
        asked: set[str] = set()
        try:
            try:
                missing = self._fetch_alternative()
                manufacturers = self._unresolved_manufacturers()
                for index, manufacturer_id in enumerate(manufacturers, start=1):
                    if self._cancel:
                        break
                    self.fetch_status = (
                        f"catalog {index}/{len(manufacturers)}: {manufacturer_id}"
                    )
                    try:
                        self._fetch_manufacturer(manufacturer_id, OnlineCatalogError)
                    finally:
                        if not self._cancel:
                            asked.add(manufacturer_id)
                    self._reidentify_unresolved()
            except Exception as exc:
                self._catalog_error("catalog", exc)
            if missing is not None:
                self._request_account(missing, asked)
        finally:
            self.fetch_status = ""
            self._fetch_thread = None

    def _request_account(self, missing: _MissingAccount, asked: set[str]) -> None:
        """Ask for an account for the alternative catalog when a device of a manufacturer in
        ``asked`` still lacks the application that catalog has, and name these devices."""
        from xknxeditor.app.plugins.recover.messages import S

        devices = [
            (entry.address, entry.app_id)
            for entry in self.entries
            if entry.address in missing.addresses
            and self._needs_catalog(entry)
            and entry.app_id is not None
            and entry.app_id.manufacturer_id in asked
        ]
        if not devices:
            return
        master = self._api.connection.master
        names = master.manufacturers if master is not None else {}
        lines = [S.CATALOG_LOGIN_REQUIRED]
        for address, app_id in devices[:_ACCOUNT_DEVICES]:
            lines.append(
                S.CATALOG_LOGIN_DEVICE
                % {
                    "address": address,
                    "manufacturer": names.get(app_id.manufacturer_id)
                    or app_id.manufacturer_id,
                    "number": f"{app_id.application_number:04X}",
                    "version": app_id.version_text,
                }
            )
        if (more := len(devices) - _ACCOUNT_DEVICES) > 0:
            lines.append(S.CATALOG_LOGIN_MORE(more) % {"count": more})
        self._catalog_error(
            "alternative catalog", missing.error, message="\n".join(lines)
        )

    def _catalog_error(
        self, source: str, error: Exception, *, message: str | None = None
    ) -> None:
        if message is None:
            message = f"{source}: {error}"
        self.fetch_error = f"{self.fetch_error}\n{message}".strip()
        if self._log is not None:
            self._log.error(
                "recovery catalog fetch failed", source=source, error=str(error)
            )

    def _forget_fetch_messages(self) -> None:
        self.fetch_error = ""
        self.kept_programs = []
        self.kept_products = ""

    def _tell_kept(self, programs: list[DifferingProgram]) -> None:
        """Tell in the window which products from a project have other product data than a
        download (see :func:`kept_products_text`)."""
        if not programs:
            return
        self.kept_programs = list(dict.fromkeys([*self.kept_programs, *programs]))
        self.kept_products = (
            kept_products_text(self._api.catalog.get_products(), self.kept_programs)
            or ""
        )

    def _fetch_alternative(self) -> _MissingAccount | None:
        """Import what the alternative catalog has for the open devices. Without an account it
        delivers nothing: whether to ask for one is known only after the online catalog."""
        from xknxeditor.app.plugins.catalog.alternative import AlternativeCatalogError

        if self._cancel or not any(
            self._needs_catalog(entry) for entry in self.entries
        ):
            return None
        client = self._api.catalog.alternative
        self.fetch_status = "alternative catalog"
        client.load_cache()
        try:
            client.refresh()
        except AlternativeCatalogError as exc:
            self._catalog_error("alternative catalog", exc)
        # The products of each device's application, by address: the entries are replaced later.
        found: dict[str, set[str]] = {}
        for entry in self.entries:
            if not self._needs_catalog(entry) or entry.app_id is None:
                continue
            mask = f"MV-{entry.mask_version:04X}"
            master = self._api.connection.master
            compatible = master.compatible_masks(mask) if master is not None else ()
            found[entry.address] = {
                item.id
                for item in client.find_application(
                    entry.app_id.manufacturer_id,
                    entry.app_id.application_number,
                    entry.app_id.application_version,
                    (mask, *compatible),
                )
            }
        downloads = sorted(set[str]().union(*found.values()))
        missing: _MissingAccount | None = None
        for index, entry_id in enumerate(downloads, start=1):
            if self._cancel:
                break
            self.fetch_status = f"alternative catalog {index}/{len(downloads)}"
            try:
                data = client.download(entry_id)
                if self._cancel:
                    break
                # A .vd1-.vd5 product database is converted first, outside the lock.
                data = self._api.catalog.knxprod_bytes(data)
                if self._cancel:
                    break
                with self._api.catalog.io_lock:
                    if self._cancel:
                        break
                    differing: list[DifferingProgram] = []
                    self._api.catalog.import_knxprod_data(
                        data, differing=differing.append
                    )
                    self._catalog_changed = True
                    self._tell_kept(differing)
            except AlternativeCatalogError as exc:
                if exc.code == "NO_ACCOUNT":
                    left = set(downloads[index - 1 :])
                    missing = _MissingAccount(
                        exc,
                        frozenset(
                            address for address, items in found.items() if items & left
                        ),
                    )
                    break
                self._catalog_error("alternative catalog", exc)
                if (
                    exc.status in (401, 403, 429, 503)
                    or exc.code == "DOWNLOAD_DAILY_LIMIT"
                ):
                    break
            except Exception as exc:
                self._catalog_error("alternative catalog import", exc)
        self._reidentify_unresolved()
        return missing

    def _fetch_manufacturer(
        self, manufacturer_id: str, error_type: type[Exception]
    ) -> None:
        # The "M-XXXX" number is hex (M-0083 = 0x0083 = 131), which is the id the
        # online catalog expects; a decimal parse (83) is rejected as Bad Request.
        try:
            mid = int(manufacturer_id[2:], 16)
        except ValueError:
            return
        try:
            items = self._api.catalog.online_catalog_items(mid)
        except error_type as exc:
            self._catalog_error(manufacturer_id, exc)
            return
        if self._cancel:
            return
        entries: list[RecoverEntry] = []
        for entry in self.entries:
            if (
                self._needs_catalog(entry)
                and entry.app_id is not None
                and entry.app_id.manufacturer_id == manufacturer_id
            ):
                versions = {
                    item.id: OnlineVersion(
                        item.id, item.name, item.order_number, item.application_version
                    )
                    for item in items
                    if item.downloadable
                    and item.application_manufacturer_id == mid
                    and item.application_number == entry.app_id.application_number
                    and item.application_version is not None
                    and item.application_version != entry.app_id.application_version
                }
                entry = replace(
                    entry,
                    online_versions=tuple(
                        sorted(
                            versions.values(),
                            key=lambda item: (
                                item.application_version,
                                item.product_name,
                                item.catalog_item_id,
                            ),
                        )
                    ),
                )
            entries.append(entry)
        self.entries = entries
        wanted = {
            (entry.app_id.application_number, entry.app_id.application_version)
            for entry in self.entries
            if self._needs_catalog(entry)
            and entry.app_id is not None
            and entry.app_id.manufacturer_id == manufacturer_id
        }
        item_ids = sorted(
            {
                item.id
                for item in items
                if item.downloadable
                and item.application_manufacturer_id == mid
                and (item.application_number, item.application_version) in wanted
            }
        )
        if not item_ids:
            if self._log is not None:
                self._log.info(
                    "no online catalog product for the devices' applications",
                    manufacturer=manufacturer_id,
                )
            return
        added = self._download_online(manufacturer_id, item_ids)
        if added is None:
            return
        self._api.catalog.refresh()
        self._catalog_changed = True
        if self._log is not None:
            self._log.info(
                "fetched manufacturer catalog",
                manufacturer=manufacturer_id,
                products=len(item_ids),
                added=added,
            )

    def _download_online(self, manufacturer_id: str, item_ids: list[str]) -> int | None:
        """Download and import the online catalog products; how many product versions were
        added, None when none could be downloaded. A failed download or import of several
        products is tried again product by product, so one failure leaves the others: by the
        catalog when the service refuses to bundle them, which then reports each failure."""
        failures: list[tuple[str, Exception]] = []
        batches = (
            [item_ids] if len(item_ids) == 1 else [item_ids, *([i] for i in item_ids)]
        )
        added: int | None = None
        for index, batch in enumerate(batches):
            if self._cancel:
                break
            self.fetch_status = f"catalog {manufacturer_id}"
            if len(batch) == 1:
                self.fetch_status += f": {index or 1}/{len(item_ids)}"
            try:
                with self._api.catalog.io_lock:
                    if self._cancel:
                        break
                    differing: list[DifferingProgram] = []
                    added = (added or 0) + len(
                        self._api.catalog.download_online_products(
                            batch,
                            on_failure=lambda item, exc: failures.append((item, exc)),
                            differing=differing.append,
                        )
                    )
                    self._tell_kept(differing)
            except Exception as exc:
                if len(batch) == 1:
                    self._catalog_error(batch[0], exc)
                if not failures:
                    continue
            for item, error in failures:
                self._catalog_error(item, error)
            if len(batch) > 1:
                break
        return added

    def _reidentify_unresolved(self) -> None:
        entries: list[RecoverEntry] = []
        for entry in self.entries:
            if self._needs_catalog(entry):
                entry = replace(entry)
                self._identify_catalog(entry)
            entries.append(entry)
        self.entries = entries

    def start_load_other_version(self, address: str, catalog_item_id: str) -> None:
        """Import one explicitly chosen online article; never starts bus recovery."""
        if self.busy:
            raise ValueError("recovery is still running")
        entry = next(
            (entry for entry in self.entries if entry.address == address), None
        )
        if entry is None or not entry.other_versions_available:
            raise ValueError("no other application versions available for this device")
        option = next(
            (
                item
                for item in entry.online_versions
                if item.catalog_item_id == catalog_item_id
            ),
            None,
        )
        if option is None:
            raise ValueError("catalog item is not an offered application version")
        self._cancel = False
        self._forget_fetch_messages()
        thread = threading.Thread(
            target=self._load_other_version, args=(address, option), daemon=True
        )
        self._fetch_thread = thread
        thread.start()

    def _load_other_version(self, address: str, option: OnlineVersion) -> None:
        try:
            self.fetch_status = option.product_name
            with self._api.catalog.io_lock:
                if self._cancel:
                    return
                differing: list[DifferingProgram] = []
                self._api.catalog.download_online_products(
                    [option.catalog_item_id], differing=differing.append
                )
                self._catalog_changed = True
                self._tell_kept(differing)
            self._reidentify_unresolved()
            entries: list[RecoverEntry] = []
            for entry in self.entries:
                entry = replace(
                    entry,
                    online_versions=tuple(
                        item
                        for item in entry.online_versions
                        if item.catalog_item_id != option.catalog_item_id
                    ),
                )
                if entry.address == address:
                    entry.selected = False
                entries.append(entry)
            self.entries = entries
        except Exception as exc:
            self._catalog_error(option.catalog_item_id, exc)
        finally:
            self.fetch_status = ""
            self._fetch_thread = None

    # --- assemble into a project ------------------------------------------

    def _auto_apply(self) -> None:
        """Add newly-recovered devices to the open project (live), if enabled. One that is not
        selected waits for the user: left out on purpose, or its product has to be checked."""
        if not self.auto_apply or not self._api.project.is_open:
            return
        for entry in self.entries:
            if entry.applied or entry.auto_tried or entry.version_mismatch:
                continue
            if entry.recovered is None or entry.product_ref_id is None:
                continue
            entry.auto_tried = True
            if entry.selected:
                with history_from(entry.origin):
                    self._add_recovered(entry)

    def is_applied(self, entry: RecoverEntry) -> bool:
        """Whether ``entry`` was added to the project open now, or found in it, and the project
        still has it: not after the add was undone or the device deleted, until a redo."""
        project = self._api.project
        if not entry.applied or entry.session != project.download_generation:
            return False
        # While a background task holds the project it reads as empty: the last answer stays.
        with project.reading() as held:
            if held:
                entry.there = (
                    bool(self._devices_at(entry.address))
                    if entry.device_id is None
                    else self._added_device(entry) is not None
                )
        return entry.there

    def entry_state(self, entry: RecoverEntry) -> str:
        """The state of ``entry`` as shown: that it was found in a project says nothing about
        another one opened since."""
        from xknxeditor.app.plugins.recover.messages import S

        if (
            entry.state == S.STATE_EXISTS
            and entry.recovered is not None
            and not self.is_applied(entry)
        ):
            return _recovered_state(entry.recovered)
        return entry.state

    def added_unread(self) -> list[RecoverEntry]:
        """The devices this recovery added to the project open now, by itself too, although
        parts of them could not be read."""
        return [
            entry
            for entry in self.entries
            if entry.recovered is not None
            and entry.recovered.unread
            and entry.device_id is not None
            and self.is_applied(entry)
        ]

    def apply_warning(self) -> str:
        """What the user has to know of the devices added, "" when there is nothing."""
        from xknxeditor.app.plugins.recover.messages import S

        count = len(self.added_unread())
        return S.ADDED_UNREAD(count) % {"count": count} if count else ""

    def apply_to_project(self) -> int:
        """Write every selected recovered device not yet added into the open project, retrying
        the ones an earlier attempt could not add; returns how many were added."""
        added, _failed = self._apply_pending()
        return added

    def _apply_pending(self) -> tuple[int, int]:
        """Add every selected recovered device not yet added; returns (added, failed)."""
        added = 0
        failed = 0
        # Held for all of them: the project reads as empty while a background task has it.
        with self._api.project.io_lock:
            for entry in self.chosen():
                if self.is_applied(entry) or entry.application is None:
                    continue
                if entry.product_ref_id is None:
                    continue
                if self._add_recovered(entry):
                    added += 1
                elif entry.error is not None:
                    failed += 1
        return added, failed

    def _report_apply(self, status: str, failed: int) -> None:
        """Show the outcome of an add-to-project action, and the devices it could not add."""
        from xknxeditor.app.plugins.recover.messages import S

        self.apply_status = status
        self.apply_failed = failed
        self.apply_error = S.APPLY_FAILED(failed) % {"count": failed} if failed else ""

    def apply_to_open_project(self) -> int:
        """Add recovered devices to the currently open project, with a status message."""
        from xknxeditor.app.plugins.recover.messages import S

        added, failed = self._apply_pending()
        path = self._api.project.path
        target = path.name if path is not None else "?"
        self._report_apply(
            S.APPLY_MERGED(added) % {"count": added, "target": target}, failed
        )
        return added

    def create_project_and_apply(self, path: Path, *, replace: bool = False) -> int:
        """Create a fresh project at ``path`` and add every selected recovered device to it.
        Raises ``FileExistsError`` for an existing file, unless ``replace`` is set, and always for
        the open project. The project in a file that is replaced is saved as a backup before; when
        that fails, nothing is replaced (``ProjectStorageError``)."""
        from xknxeditor.app.plugins.recover.messages import S

        # Imported here: the runtime imports this module.
        from xknxeditor.app.runtime.projects import add_recent

        if self.is_open_project(path):
            raise FileExistsError(f"{path} is the open project and is not replaced")
        if path.exists() and not replace:
            raise FileExistsError(f"{path} already exists")
        # Live auto-apply may have added devices to a previously-open project; the
        # new project is empty, so re-add all recovered devices to it.
        project = self._api.project
        project.new(path)
        if project.path is not None:
            add_recent(str(project.path))
        for entry in self.entries:
            entry.applied = False
            entry.auto_tried = False
            # Why a device could not be read stays.
            if entry.recovered is not None:
                entry.error = None
        added, failed = self._apply_pending()
        self._report_apply(
            S.APPLY_NEW(added) % {"count": added, "target": path.name}, failed
        )
        return added

    # --- the window's actions, on a worker thread --------------------------

    def start_add_to_open_project(self) -> None:
        """:meth:`apply_to_open_project` on a worker thread; nothing when another project is open
        by the time it begins."""
        from xknxeditor.app.plugins.recover.messages import S

        project = self._api.project
        session = project.download_generation

        def add() -> None:
            if project.download_generation == session:
                self.apply_to_open_project()

        self._run_shortly(S.ADDING_DEVICES, add)

    def start_new_project(
        self,
        path: Path,
        *,
        replace: bool = False,
        on_saved: Callable[[Path, Callable[[Path], None]], None] | None = None,
    ) -> None:
        """:meth:`create_project_and_apply` on a worker thread; the window shows why it failed.
        Once it is done, ``on_saved`` gets ``path`` and what copies the project to a file."""
        from xknxeditor.app.plugins.recover.messages import S

        def create() -> None:
            try:
                self.create_project_and_apply(path, replace=replace)
                if on_saved is not None:
                    on_saved(path, self._api.project.copy_to)
            except (OSError, SQLAlchemyError, ProjectStorageError) as exc:
                self.apply_status = ""
                self.apply_error = S.NEW_FAILED % {"error": exc}

        self._run_shortly(S.CREATING_PROJECT, create)

    def start_import_snapshot(self, text: str, name: str) -> None:
        """:meth:`import_snapshot` on a worker thread."""
        from xknxeditor.app.plugins.recover.messages import S

        self._run_shortly(
            S.IMPORTING_SNAPSHOT, lambda: self.import_snapshot(text, name)
        )

    def _run_shortly(self, text: str, work: Callable[[], object]) -> None:
        """Run ``work`` on a worker thread that holds the project, and read there what the views
        show; ``text`` tells the user what it does (directly without an app). Nothing while one
        runs already."""
        if self.working:
            return
        if self._api.run_short is None:
            work()
            return

        def run() -> None:
            project = self._api.project
            try:
                with project.io_lock:
                    work()
                    project.prepare_views()
            finally:
                self.working = False

        self.working = True
        self._api.run_short(text, run)

    def _add_recovered(
        self, entry: RecoverEntry, *, replace: int | None = None
    ) -> bool:
        """Add a recovered device to the project; with ``replace`` instead of the device of
        that node id (in the same undo step), of which it keeps what no search can find.
        Returns whether it was added."""
        from xknxeditor.app.plugins.recover.messages import S

        project = self._api.project
        recovered = entry.recovered
        application = entry.application
        assert recovered is not None and application is not None
        assert entry.product_ref_id is not None
        # A device already sits at this address (project already had it, or a
        # previous apply): skip rather than crash on the unique-address check. Mark
        # it applied so live auto-apply does not retry it every frame.
        existing = (
            project.find_device_by_address(entry.address) if replace is None else None
        )
        if existing is not None and self._added_device(entry) == existing.node_id:
            # The device this recovery added and a new result did not replace: say why again,
            # or replace it now that nothing speaks against it any more.
            if reason := self._why_kept(entry, existing.node_id):
                entry.error = reason
                return False
            replace, existing = existing.node_id, None
        if existing is not None:
            entry.applied = entry.there = True
            if entry.session != project.download_generation:
                entry.added = ()
            entry.session = project.download_generation
            # Not the device an earlier add may have made, in another project.
            entry.device_id = None
            entry.state = S.STATE_EXISTS
            # Not a failure any more, even if an earlier attempt failed.
            entry.error = None
            return False
        # A failed add takes back what it changed (an area, line or segment it created, a
        # line's medium), so the project stays as it was.
        start = project.cursor
        added = False
        # The live auto-apply in poll runs on the UI thread; any failure must be contained,
        # never propagate into the render loop.
        try:
            # The device with its settings, flags, group addresses and links: one undo step.
            with project.one_undo_step():
                place = name = None
                serial = ""
                if replace is not None:
                    place = project.device_place(replace)
                    info = project.get_device_info(replace)
                    if place is None or info is None:
                        raise RuntimeError(f"{entry.address} is not in the project")
                    # What it names as lost was there when the device was added: it is what
                    # was read, and the new result has it again.
                    place = dataclasses.replace(place, lost=())
                    name, serial = info.name, info.serial_number
                    project.remove_device(replace)
                # Place the device on the segment for its own area/line (creating them
                # if needed) and set the address at creation, so no fragile post-hoc
                # "move".
                # Always the line of its address, on a segment of a medium its hardware
                # supports (an empty line of another medium is changed to one).
                segment_id = (
                    place.segment_id
                    if place is not None
                    else project.find_or_create_segment_for_address(
                        entry.address, entry.hardware2program_ref_id
                    )
                )
                try:
                    device_octet = int(entry.address.split(".")[-1])
                except ValueError:
                    device_octet = None
                # Only an IP device holds a name of its own.
                device_name = self._device_name(entry, recovered)
                device_id = project.add_device(
                    entry.product_ref_id,
                    entry.hardware2program_ref_id,
                    device_name,
                    application,
                    segment_id=segment_id,
                    address=device_octet,
                    product=entry.product,
                    # Recovered values are applied as instance overrides at creation, so
                    # an inactive/conditional parameter is stored (and ignored by the
                    # evaluator) rather than raising mid-device via a live set.
                    parameters=list(recovered.parameters.values.items()),
                    # The addresses the device uses are not read from the bus: picking free ones
                    # could take the numbers of devices recovered later.
                    with_additional_addresses=False,
                )
                device = None
                if device_id is not None:
                    # No device holds a description: the individual address records where
                    # the device came from.
                    note = self.version_warning(entry)
                    project.set_device_description(
                        device_id,
                        "",
                        f"{entry.address} | {note}" if note else entry.address,
                    )
                    device = next(
                        (d for d in project.devices if d.node_id == device_id), None
                    )
                if device_id is None or device is None:
                    raise RuntimeError(f"{entry.address} was not added")
                from xknxeditor.app.plugins.recover import (
                    carel,
                    dali,
                    siemens,
                    siemens_dali2,
                    smarttouch,
                )
                from xknxeditor.dali.profiles import profile_for as dali_profile
                from xknxeditor.vendor.mdt import profile_for_application

                mdt_refs = None
                if (
                    (
                        siemens.supports(application.id)
                        or siemens_dali2.supports(application.id)
                    )
                    and not recovered.addin_data
                    and self._log is not None
                ):
                    self._log.warning(
                        "recovery snapshot contains no Siemens DALI configuration",
                        address=entry.address,
                    )
                if siemens.supports(application.id):
                    siemens.apply_recovered(project, device, recovered)
                    device = project.find_device_by_node_id(device_id) or device
                elif siemens_dali2.supports(application.id):
                    siemens_dali2.apply_recovered(project, device, recovered)
                    device = project.find_device_by_node_id(device_id) or device
                elif (
                    profile := dali_profile(application.id)
                ) is not None or dali.has_capture(recovered):
                    if (
                        profile is None
                        or not profile.supports_recovery
                        or not recovered.addin_data
                    ) and self._log is not None:
                        self._log.warning(
                            "recovery snapshot contains no DALI configuration that can be used"
                            if recovered.addin_data
                            else "recovery snapshot contains no DALI configuration",
                            address=entry.address,
                        )
                    # Leaves out the data of an application without a profile.
                    dali.apply_recovered(project, device, recovered)
                    device = project.find_device_by_node_id(device_id) or device
                elif recovered.addin_data or profile_for_application(application.id):
                    mdt_refs = project.recover_mdt_dca(device_id, recovered.addin_data)
                    device = project.find_device_by_node_id(device_id) or device
                # Prefer the device-matched map computed during recovery (module
                # instances seeded from the recovered parameters); fall back to default.
                number_to_ref = recovered.com_object_refs or com_object_ref_by_number(
                    application
                )
                if mdt_refs is not None:
                    number_to_ref = mdt_refs
                if self._log is not None:
                    persisted = [
                        co
                        for co in getattr(device, "com_objects", [])
                        if getattr(co, "db_id", None) is not None
                    ]
                    self._log.debug(
                        "recover apply device",
                        address=entry.address,
                        device_id=device_id,
                        com_objects=len(getattr(device, "com_objects", [])),
                        persisted_com_objects=len(persisted),
                        number_to_ref=len(number_to_ref),
                        links=len(recovered.links),
                        group_objects=len(recovered.group_objects),
                    )
                native = self._apply_native(device, recovered, application)
                if native is not None:
                    # The plug-in's configuration places the objects (their flags are
                    # set there as well): an association names the slot of the device's
                    # object table.
                    device, number_to_ref = native
                else:
                    # The gateway's configuration tool switches the communication of an
                    # unlinked object on. Of any other device an "off" is only left out
                    # when the download switched it off.
                    self._apply_flags(
                        device,
                        recovered,
                        number_to_ref,
                        unlinked_communication=not carel.supports(application),
                        off_without_link=lambda: self._off_without_link(
                            entry, application
                        ),
                    )
                if carel.supports(application):
                    # Before the links: a group address takes its type from the object.
                    carel.apply_recovered(project, device_id)
                    device = project.find_device_by_node_id(device_id) or device
                with project.noticing_unsecured():
                    self._apply_links(device, recovered, number_to_ref)
                project.recalculate_params(
                    device_id, list(recovered.parameters.values), stored=True
                )
                if smarttouch.supports(application):
                    smarttouch.apply_recovered(project, device_id, recovered)
                if place is not None and name is not None:
                    self._take_over(device_id, name, serial, place)
                entry.device_id = device_id
                added = True
        except Exception as exc:  # never crash the render loop / batch on one device
            # Not marked applied: an explicit add tries it again (live auto-apply does
            # not, see ``auto_tried``).
            entry.state = S.STATE_ERROR
            entry.error = _error_text(exc)
            if self._log is not None:
                self._log.warning(
                    "add to project failed", address=entry.address, error=str(exc)
                )
        if not added:
            try:
                while project.cursor > start and project.undo():
                    pass
            except Exception as exc:
                if self._log is not None:
                    self._log.warning(
                        "undoing a failed add failed",
                        address=entry.address,
                        error=str(exc),
                    )
            return False
        entry.applied = entry.there = True
        if entry.session != project.download_generation:
            entry.added = ()
        entry.session = project.download_generation
        assert entry.device_id is not None
        added_as = (entry.device_id, project.device_settings(entry.device_id))
        entry.added = (*entry.added, added_as)
        # Not "skipped" or "failed" any more, as an earlier attempt may have left it.
        entry.state = _recovered_state(recovered)
        entry.error = None
        return True

    def _apply_native(
        self, device: Any, recovered: RecoveredDevice, application: Any
    ) -> tuple[Any, dict[int, str]] | None:
        """Give ``device`` the configuration of a manufacturer's plug-in read off it and the
        object flags read off it, unless that configuration holds them (in the undo step of
        the device), and return the device and the reference of each slot of its object
        table; None for a device without one."""
        from xknxeditor.app.plugin_providers import ParameterReader, device_reader

        native_image = recovered.native_image or getattr(recovered, "native_data", None)
        if native_image is None:
            return None
        reader = device_reader(application)
        if reader is None or isinstance(reader, ParameterReader):
            return None
        project = self._api.project
        project.import_plugin_config(device, reader.recover(device, native_image).data)
        device = project.find_device_by_node_id(device.node_id) or device
        slots = reader.slot_references(device)
        if not reader.keeps_object_flags:
            # Such a download switches the communication of an unlinked object off.
            self._apply_flags(device, recovered, slots, unlinked_communication=False)
            device = project.find_device_by_node_id(device.node_id) or device
        return device, slots

    def _off_without_link(self, entry: RecoverEntry, application: Any) -> bool:
        """Whether a download of the product switches the communication of its group objects
        without a link off."""
        from xknxeditor.download.image import communication_follows_links

        return communication_follows_links(
            application, self._factory_image(entry.hardware2program_ref_id)
        )

    def _apply_flags(
        self,
        device: Any,
        recovered: RecoveredDevice,
        number_to_ref: dict[int, str],
        *,
        unlinked_communication: bool = True,
        off_without_link: Callable[[], bool] = lambda: False,
    ) -> None:
        """Set the flags and the priority of ``recovered``'s group objects on ``device``;
        without ``unlinked_communication`` the communication flag of a group object without
        a link stays as it is. When ``off_without_link`` (asked only when it matters) says
        that a download switches the communication of such an object off, it stays on where
        only the device has it off: the object communicates once it is linked."""
        from xknxeditor.proj.core.events import COM_OBJECT_PRIORITIES

        project = self._api.project
        by_link: bool | None = None
        linked = {link.group_object_number for link in recovered.links}
        for number, group_object in recovered.group_objects.items():
            ref_id = number_to_ref.get(number)
            com_object = device.find_com_object(ref_id) if ref_id is not None else None
            if ref_id is None or com_object is None:
                continue
            communication = (
                group_object.communication
                if unlinked_communication or number in linked
                else None
            )
            if (
                communication is False
                and number not in linked
                and com_object.flags.communication
            ):
                if by_link is None:
                    by_link = off_without_link()
                if by_link:
                    communication = None
            for flag, value in (
                ("communication", communication),
                ("read", group_object.read),
                ("write", group_object.write),
                ("transmit", group_object.transmit),
                ("update", group_object.update),
                ("read_on_init", group_object.read_on_init),
            ):
                # A memory-mapped table holds no read-on-init: the product's stays. A flag
                # the group object has already is not set again.
                if value is not None and getattr(com_object.flags, flag) != value:
                    project.set_flag(device, ref_id, flag, value)
            # A device can hold the priority System, which a project does not know: the
            # product's stays.
            priority = group_object.priority
            if priority in COM_OBJECT_PRIORITIES and com_object.priority != priority:
                project.set_com_object_priority(device, ref_id, priority)

    def _apply_links(
        self,
        device: Any,
        recovered: RecoveredDevice,
        number_to_ref: dict[int, str],
    ) -> None:
        project = self._api.project
        # Only for this device: when adding it fails, the group addresses made here are gone.
        ga_ids: dict[int, int] = {}
        # The sending ones first (see object_linking.sending_first).
        for link in sorted(recovered.links, key=lambda link: not link.sending):
            ref_id = number_to_ref.get(link.group_object_number)
            com_object = device.find_com_object(ref_id) if ref_id is not None else None
            db_id = (
                getattr(com_object, "db_id", None) if com_object is not None else None
            )
            if self._log is not None:
                # One line per link: which links resolve to a persisted com object (and so
                # get a group address) vs. which are dropped, and why.
                self._log.debug(
                    "recover link",
                    address=recovered.address,
                    group_object=link.group_object_number,
                    group_address=link.group_address,
                    ref_id=ref_id,
                    com_object_found=com_object is not None,
                    db_id=db_id,
                    sending=link.sending,
                )
            if ref_id is None or com_object is None or db_id is None:
                continue
            ga_id = ga_ids.get(link.group_address)
            if ga_id is None:
                ga_id = project.create_group_address_value(link.group_address)
                if ga_id is None:
                    continue
                ga_ids[link.group_address] = ga_id
            project.link_com_object_to_ga(db_id, ga_id, is_sending=link.sending)

    def reset(self) -> None:
        self.entries = []
        self._report = None
        self.phase = "idle"
        self.error = None
