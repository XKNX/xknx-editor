"""Project health checks: derive actionable commissioning problems from the live project state.

Pure computation over the GUI :class:`ProjectService` — no imgui. Results are cached by the
project revision so the panel can call :meth:`findings` every frame cheaply.

Every finding names its check (:data:`CHECKS`): the panel groups the findings by it, and a check
can be hidden per project (kept in the settings file ``health.json``, by the project's GUID)."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, cast

from xknx.exceptions import CouldNotParseAddress
from xknx.telegram import IndividualAddress

from xknxeditor.app.csv_file import csv_text
from xknxeditor.app.device import UnloadedDevice, device_label
from xknxeditor.app.dpt import dpt_from_token
from xknxeditor.app.i18n import get_locale, in_locale
from xknxeditor.app.plugins.health.messages import S
from xknxeditor.app.plugins.project.ip_text import ip_fault_text
from xknxeditor.app.settings import load_settings, save_settings
from xknxeditor.proj.core.addressing import is_group_address, parse_ia
from xknxeditor.proj.core.ip_settings import (
    IpFault,
    address_fault,
    fixed_address_faults,
)

if TYPE_CHECKING:
    from xknxeditor.app.device import Device
    from xknxeditor.app.plugins.project.service import ProjectService
    from xknxeditor.proj.core.service import DeviceLinkInfo


class Severity(Enum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


# Errors first, then warnings, then hints.
SEVERITY_ORDER = (Severity.ERROR, Severity.WARNING, Severity.INFO)

# The checks, one per kind of finding.
CHECK_NO_ADDRESS = "no_address"
CHECK_DUPLICATE_ADDRESS = "duplicate_address"
CHECK_INVALID_ADDRESS = "invalid_address"
CHECK_COUPLER_WITHOUT_FILTER_TABLE = "coupler_without_filter_table"
CHECK_DUPLICATE_GROUP_ADDRESS = "duplicate_group_address"
CHECK_INVALID_GROUP_ADDRESS = "invalid_group_address"
CHECK_INCOMPLETE_IP_SETTINGS = "incomplete_ip_settings"
CHECK_DUPLICATE_IP_ADDRESS = "duplicate_ip_address"
CHECK_INVALID_IP_ADDRESS = "invalid_ip_address"
CHECK_INVALID_SUBNET_MASK = "invalid_subnet_mask"
CHECK_GATEWAY_OUTSIDE = "gateway_outside_network"
CHECK_ROUTER_WITHOUT_SECURED_ROUTING = "router_without_secured_routing"
CHECK_SECURE_TABLES_TOO_SMALL = "secure_tables_too_small"
CHECK_GROUP_TABLES_TOO_SMALL = "group_tables_too_small"
CHECK_SIZE_MISMATCH = "size_mismatch"
CHECK_MISSING_APPLICATION = "missing_application"
CHECK_DOWNLOAD_PENDING = "download_pending"
CHECK_UNLINKED_OBJECTS = "unlinked_objects"
CHECK_NO_DATAPOINT_TYPE = "no_datapoint_type"
CHECK_NO_VALUE_SOURCE = "no_value_source"
CHECK_SEVERAL_SENDERS = "several_senders"
CHECKS = (
    CHECK_DUPLICATE_ADDRESS,
    CHECK_INVALID_ADDRESS,
    CHECK_COUPLER_WITHOUT_FILTER_TABLE,
    CHECK_DUPLICATE_GROUP_ADDRESS,
    CHECK_INVALID_GROUP_ADDRESS,
    CHECK_INCOMPLETE_IP_SETTINGS,
    CHECK_DUPLICATE_IP_ADDRESS,
    CHECK_INVALID_IP_ADDRESS,
    CHECK_INVALID_SUBNET_MASK,
    CHECK_GATEWAY_OUTSIDE,
    CHECK_ROUTER_WITHOUT_SECURED_ROUTING,
    CHECK_SECURE_TABLES_TOO_SMALL,
    CHECK_GROUP_TABLES_TOO_SMALL,
    CHECK_SIZE_MISMATCH,
    CHECK_NO_ADDRESS,
    CHECK_MISSING_APPLICATION,
    CHECK_DOWNLOAD_PENDING,
    CHECK_UNLINKED_OBJECTS,
    CHECK_NO_DATAPOINT_TYPE,
    CHECK_NO_VALUE_SOURCE,
    CHECK_SEVERAL_SENDERS,
)

# The checks of the individual addresses of the devices, which Topology Check shows too.
INDIVIDUAL_ADDRESS_CHECKS = frozenset(
    {CHECK_NO_ADDRESS, CHECK_DUPLICATE_ADDRESS, CHECK_INVALID_ADDRESS}
)

# The check that reports what is wrong with a fixed IP address; an address no device can have for
# all others.
_CHECK_OF_IP_FAULT = {
    IpFault.NO_ADDRESS: CHECK_INCOMPLETE_IP_SETTINGS,
    IpFault.NO_MASK: CHECK_INCOMPLETE_IP_SETTINGS,
    IpFault.INVALID_MASK: CHECK_INVALID_SUBNET_MASK,
    IpFault.GATEWAY_OUTSIDE: CHECK_GATEWAY_OUTSIDE,
}

# The size of each main datapoint type, spelled as a group object's size. Types of variable length
# (24, 28) are left out.
_MAIN_TYPES_BY_SIZE = {
    "1 Bit": (1,),
    "2 Bit": (2, 23),
    "4 Bit": (3,),
    "1 Byte": (4, 5, 6, 17, 18, 20, 21, 25, 26, 236, 238),
    "2 Bytes": (7, 8, 9, 22, 207, 217, 234, 237, 244, 246),
    "3 Bytes": (10, 11, 30, 206, 225, 232, 240, 250, 254),
    "4 Bytes": (12, 13, 14, 15, 27, 241, 253),
    "5 Bytes": (248, 252),
    "6 Bytes": (219, 222, 229, 235, 242, 245, 249, 251),
    "7 Bytes": (272,),
    "8 Bytes": (19, 29, 230, 243, 255, 273, 275),
    "12 Bytes": (247,),
    "14 Bytes": (16,),
}
_SIZE_OF_MAIN_TYPE = {
    main: size for size, mains in _MAIN_TYPES_BY_SIZE.items() for main in mains
}

# The settings file of the hidden checks: {"hidden_checks": {project guid: [check, …]}}.
_SETTINGS = "health"
# Grows with every change of the hidden checks, so every HealthService of the program (the
# panel's, the MCP tools') reads them again.
_hidden_version = 0


def check_names() -> Mapping[str, str]:
    """Group headers in the current UI language."""
    return MappingProxyType(
        {
            CHECK_DUPLICATE_ADDRESS: S.CHECK_DUPLICATE_ADDRESS,
            CHECK_INVALID_ADDRESS: S.CHECK_INVALID_ADDRESS,
            CHECK_COUPLER_WITHOUT_FILTER_TABLE: S.CHECK_COUPLER_WITHOUT_FILTER_TABLE,
            CHECK_DUPLICATE_GROUP_ADDRESS: S.CHECK_DUPLICATE_GROUP_ADDRESS,
            CHECK_INVALID_GROUP_ADDRESS: S.CHECK_INVALID_GROUP_ADDRESS,
            CHECK_INCOMPLETE_IP_SETTINGS: S.CHECK_INCOMPLETE_IP_SETTINGS,
            CHECK_DUPLICATE_IP_ADDRESS: S.CHECK_DUPLICATE_IP_ADDRESS,
            CHECK_INVALID_IP_ADDRESS: S.CHECK_INVALID_IP_ADDRESS,
            CHECK_INVALID_SUBNET_MASK: S.CHECK_INVALID_SUBNET_MASK,
            CHECK_GATEWAY_OUTSIDE: S.CHECK_GATEWAY_OUTSIDE,
            CHECK_ROUTER_WITHOUT_SECURED_ROUTING: S.CHECK_ROUTER_WITHOUT_SECURED_ROUTING,
            CHECK_SECURE_TABLES_TOO_SMALL: S.CHECK_SECURE_TABLES_TOO_SMALL,
            CHECK_GROUP_TABLES_TOO_SMALL: S.CHECK_GROUP_TABLES_TOO_SMALL,
            CHECK_SIZE_MISMATCH: S.CHECK_SIZE_MISMATCH,
            CHECK_NO_ADDRESS: S.CHECK_NO_ADDRESS,
            CHECK_MISSING_APPLICATION: S.CHECK_MISSING_APPLICATION,
            CHECK_DOWNLOAD_PENDING: S.CHECK_DOWNLOAD_PENDING,
            CHECK_UNLINKED_OBJECTS: S.CHECK_UNLINKED_OBJECTS,
            CHECK_NO_DATAPOINT_TYPE: S.CHECK_NO_DATAPOINT_TYPE,
            CHECK_NO_VALUE_SOURCE: S.CHECK_NO_VALUE_SOURCE,
            CHECK_SEVERAL_SENDERS: S.CHECK_SEVERAL_SENDERS,
        }
    )


def check_name(check: str) -> str:
    """The name of a check, as the header of its group shows it."""
    return check_names().get(check, check)


def check_description(check: str) -> str:
    """What a check counts, as the tooltip of its group says it, for a check whose name does not
    tell it all ("" for the others)."""
    if check == CHECK_UNLINKED_OBJECTS:
        return S.CHECK_UNLINKED_OBJECTS_HINT
    if check == CHECK_NO_VALUE_SOURCE:
        return S.CHECK_NO_VALUE_SOURCE_HINT
    if check == CHECK_SECURE_TABLES_TOO_SMALL:
        return S.CHECK_SECURE_TABLES_TOO_SMALL_HINT
    if check == CHECK_GROUP_TABLES_TOO_SMALL:
        return S.CHECK_GROUP_TABLES_TOO_SMALL_HINT
    return ""


def severity_text(severity: Severity) -> str:
    """One finding's kind, as the export names it."""
    return {
        Severity.ERROR: S.HEALTH_SEVERITY_ERROR,
        Severity.WARNING: S.HEALTH_SEVERITY_WARNING,
        Severity.INFO: S.HEALTH_SEVERITY_HINT,
    }[severity]


@dataclass(frozen=True)
class Finding:
    severity: Severity
    category: str
    message: str
    device_node_id: int | None = None  # navigation target (select this device) when set
    ga_id: int | None = None  # navigation target (select this group address) when set
    check: str = ""  # one of CHECKS


@dataclass(frozen=True)
class FindingGroup:
    """The findings of one check, and the most severe kind among them."""

    check: str
    name: str
    severity: Severity
    findings: list[Finding]


def group_findings(
    findings: Iterable[Finding], *, names: Mapping[str, str] | None = None
) -> list[FindingGroup]:
    """``findings`` grouped by their check, the groups by name; within a group the most severe
    findings first, else in their order."""
    if names is None:
        names = check_names()
    rank = {severity: i for i, severity in enumerate(SEVERITY_ORDER)}
    by_check: dict[str, list[Finding]] = {}
    for finding in sorted(findings, key=lambda f: rank[f.severity]):
        by_check.setdefault(finding.check, []).append(finding)
    groups = [
        FindingGroup(
            check,
            names.get(check, check),
            min((f.severity for f in found), key=lambda s: rank[s]),
            found,
        )
        for check, found in by_check.items()
    ]
    groups.sort(key=lambda g: g.name.casefold())
    return groups


@dataclass(frozen=True)
class ExportLabels:
    """All text needed to write Health CSV without consulting the project or UI."""

    header: tuple[str, ...]
    names: Mapping[str, str]
    severities: Mapping[Severity, str]
    devices: Mapping[int, str]
    addresses: Mapping[int, str]

    def to_csv(self, findings: Iterable[Finding], delimiter: str | None = None) -> str:
        """``findings`` as CSV text; ``delimiter`` None: the one of the user's region."""
        return csv_text(self.header, map(self._row, findings), delimiter)

    def _row(self, f: Finding) -> tuple[str, ...]:
        device = "" if f.device_node_id is None else self.devices.get(f.device_node_id)
        address = "" if f.ga_id is None else self.addresses.get(f.ga_id)
        return (
            self.severities[f.severity],
            self.names.get(f.check, f.check),
            f.category,
            f.message,
            (device or "").replace("  ", " "),
            address or "",
        )


def datapoint_type_size(main: int) -> str | None:
    """The size of the main datapoint type ``main`` as a group object's size is spelled
    ("1 Bit", "2 Bytes"), or None when it is unknown or variable."""
    return _SIZE_OF_MAIN_TYPE.get(main)


def _is_individual_address(text: str) -> bool:
    try:
        parse_ia(text)
    except ValueError:
        return False
    return True


# How many devices a finding about a shared address names: an import can leave hundreds at one.
_NAMED_USERS = 5


def _address_user(device: Device | UnloadedDevice, index: int) -> str:
    """A device that uses an individual address, with the ``index`` of its additional address
    when it is one (0 for the device's own address)."""
    if not index:
        return device.display_name
    return S.HEALTH_ADDITIONAL_ADDRESS.format(device=device.display_name, index=index)


def _ip_fault_message(device: str, fault: IpFault, config: Mapping[str, str]) -> str:
    address, mask = config.get("IPAddress", ""), config.get("SubnetMask", "")
    reason = ip_fault_text(fault, mask if fault is IpFault.INVALID_MASK else address)
    if reason is not None:
        return S.HEALTH_IP_REASON.format(device=device, reason=reason)
    template = {
        IpFault.NO_ADDRESS: S.HEALTH_IP_NO_ADDRESS,
        IpFault.NO_MASK: S.HEALTH_IP_NO_MASK,
        IpFault.NETWORK_ADDRESS: S.HEALTH_IP_NETWORK_ADDRESS,
        IpFault.NETWORK_BROADCAST: S.HEALTH_IP_NETWORK_BROADCAST,
        IpFault.GATEWAY_OUTSIDE: S.HEALTH_IP_GATEWAY_OUTSIDE,
    }.get(fault, S.HEALTH_IP_UNREADABLE)
    return template.format(
        device=device,
        address=address,
        mask=mask,
        gateway=config.get("DefaultGateway", ""),
    )


def _individual_address(text: str) -> int | None:
    try:
        return IndividualAddress(text).raw
    except (CouldNotParseAddress, ValueError):
        return None


def _stored_hidden() -> dict[str, list[str]]:
    """The hidden checks of every project, as the settings file holds them; what is not a list
    of texts is left out."""
    stored = load_settings(_SETTINGS).get("hidden_checks")
    if not isinstance(stored, dict):
        return {}
    out: dict[str, list[str]] = {}
    for project, checks in cast("dict[Any, Any]", stored).items():
        if isinstance(checks, list):
            out[str(project)] = [str(c) for c in cast("list[Any]", checks)]
    return out


def _no_writers() -> tuple[int, Mapping[int, AbstractSet[int]]]:
    return 0, {}


class HealthService:
    def __init__(self, project: ProjectService) -> None:
        self._project = project
        self._cache: list[Finding] | None = None
        self._cache_key: tuple[Any, ...] | None = None
        # The group addresses (raw) another program sends to, e.g. Home Assistant: they have a
        # sender without a device of the project. Set by the app.
        self.external_senders: Callable[[], frozenset[int]] = frozenset
        # Who wrote to which group address in the Group Monitor (see
        # MonitorService.group_writers): a group address written from an individual address
        # that is no device of the project has a sender. Set by the app.
        self.bus_writers: Callable[[], tuple[int, Mapping[int, AbstractSet[int]]]] = (
            _no_writers
        )
        # Whether the findings may follow an edit now; until they may, the last ones stay (see
        # LateViews). Set by the plugin.
        self.may_follow: Callable[[], bool] = lambda: True
        # The project and the language the last findings are of.
        self._cache_of: tuple[object, str] | None = None
        # Those of the individual addresses among the findings, and the list they were taken from.
        self._address_findings: tuple[list[Finding], list[Finding]] | None = None
        self._hidden: frozenset[str] = frozenset()
        self._hidden_key: tuple[Any, ...] | None = None
        self._project_key: str | None = None
        self._project_key_at: tuple[Any, ...] | None = None

    def findings(self, *, late: bool = False) -> list[Finding]:
        """Current health findings, recomputed only when the project or the language changed; with
        ``late`` after an edit only once ``may_follow`` says so, for a view.

        While a background task holds the project (opening it, a language switch rebuilding the
        devices) its reads are empty placeholders, so the last findings stay until it is done. The
        lock is held for all reads, so that no task starts between two of them: what is wrong
        would be missing from the list until the next edit."""
        lock = self._project.io_lock
        if not lock.acquire(blocking=False):
            return self._cache or []
        try:
            key = (
                self._project.revision,
                id(self._project.devices),
                get_locale(),
                self.external_senders(),
                self.bus_writers()[0],
            )
            if self._cache is None or self._cache_key != key:
                of = (getattr(self._project, "generation", None), get_locale())
                if (
                    late
                    and self._cache is not None
                    and self._cache_of == of
                    and not self.may_follow()
                ):
                    return self._cache
                self._cache = self.snapshot().findings()
                self._cache_key, self._cache_of = key, of
            return self._cache
        finally:
            lock.release()

    def individual_address_findings(
        self, *, late: bool = False
    ) -> list[Finding] | None:
        """The findings about missing, invalid and duplicate individual addresses, also of a check
        that is hidden; ``late`` as for :meth:`findings`. None while a background task holds the
        project and nothing is known of it yet, as while it is opened: an empty list says that
        nothing is wrong."""
        lock = self._project.io_lock
        if lock.acquire(blocking=False):
            try:
                findings = self.findings(late=late)
            finally:
                lock.release()
        else:
            generation = getattr(self._project, "generation", None)
            if (
                self._cache is None
                or self._cache_of is None
                or self._cache_of[0] != generation
            ):
                return None
            findings = self._cache
        kept = self._address_findings
        if kept is None or kept[0] is not findings:
            found = [f for f in findings if f.check in INDIVIDUAL_ADDRESS_CHECKS]
            kept = self._address_findings = (findings, found)
        return kept[1]

    # --- hidden checks ----------------------------------------------------

    def project_key(self) -> str | None:
        """The identity the hidden checks are kept under: the open project's GUID, else its id;
        None without a project."""
        if not self._project.is_open or self._project.loading:
            return None
        at = (getattr(self._project, "generation", None), self._project.revision)
        if self._project_key_at != at:
            meta = self._project.get_project_metadata()
            self._project_key = None if meta is None else (meta.guid or meta.id)
            self._project_key_at = at
        return self._project_key

    def hidden_checks(self) -> frozenset[str]:
        """The checks hidden for the open project (none without a project)."""
        project = self.project_key()
        key = (project, _hidden_version)
        if self._hidden_key != key:
            listed = _stored_hidden().get(project or "", [])
            self._hidden = frozenset(str(check) for check in listed)
            self._hidden_key = key
        return self._hidden

    def set_checks_hidden(self, checks: Iterable[str], hidden: bool) -> None:
        """Hide or show ``checks`` for the open project; remembered across sessions. Unknown
        checks raise ``ValueError``; without a project nothing changes."""
        wanted = set(checks)
        if unknown := wanted - set(CHECKS):
            raise ValueError(f"unknown checks {sorted(unknown)}; use any of {CHECKS}")
        current = self.hidden_checks()
        self._store_hidden(current | wanted if hidden else current - wanted)

    def show_all_checks(self) -> None:
        """Show every check again for the open project."""
        self._store_hidden(frozenset())

    def _store_hidden(self, checks: AbstractSet[str]) -> None:
        global _hidden_version
        project = self.project_key()
        if project is None or checks == self.hidden_checks():
            return
        by_project = _stored_hidden()
        if checks:
            by_project[project] = sorted(checks)
        else:
            by_project.pop(project, None)
        data = load_settings(_SETTINGS)
        data["hidden_checks"] = by_project
        save_settings(_SETTINGS, data)
        _hidden_version += 1

    # --- export -----------------------------------------------------------

    def export_csv(self, findings: Iterable[Finding]) -> str:
        """``findings`` as CSV text for a spreadsheet in the user's region (see
        :mod:`xknxeditor.app.csv_file`): a header row, then one row per finding with its kind, check,
        category, message, device (individual address and name) and group address (address and
        name)."""
        rows = tuple(findings)
        return self.export_labels(rows).to_csv(rows)

    def export_labels(self, findings: Iterable[Finding] | None = None) -> ExportLabels:
        """Resolve translations and project references before handing rows to a worker.

        With no findings supplied (None), label every device and group address
        because the worker has yet to determine which ones have findings.
        """
        device_ids: set[int] = set()
        ga_ids: set[int] = set()
        for f in findings or ():
            if f.device_node_id is not None:
                device_ids.add(f.device_node_id)
            if f.ga_id is not None:
                ga_ids.add(f.ga_id)
        devices = {
            d.node_id: device_label(d)
            for d in [*self._project.devices, *self._project.unloaded_devices]
            if findings is None or d.node_id in device_ids
        }
        addresses = {
            ga.id: f"{ga.address} {ga.name}".strip()
            for ga in self._project.group_addresses
            if findings is None or ga.id in ga_ids
        }
        return ExportLabels(
            header=(
                S.EXPORT_SEVERITY,
                S.EXPORT_CHECK,
                S.EXPORT_CATEGORY,
                S.EXPORT_MESSAGE,
                S.EXPORT_DEVICE,
                S.EXPORT_GROUP_ADDRESS,
            ),
            names=check_names(),
            severities=MappingProxyType({s: severity_text(s) for s in Severity}),
            devices=MappingProxyType(devices),
            addresses=MappingProxyType(addresses),
        )

    # --- the checks -------------------------------------------------------

    def snapshot(self) -> HealthSnapshot:
        """Capture one request while the project is locked. No project state is read back."""
        if self._project.loading or not self._project.is_open:
            return HealthSnapshot((), (), (), {}, frozenset(), get_locale())
        devices = self._project.devices
        active_objects = self._active_objects(devices)
        # Every link of the project in one read: one per group object and group address would be
        # thousands of queries after each edit.
        links = self._project.device_links()
        return HealthSnapshot(
            tuple(self._device_findings(devices, links, active_objects)),
            tuple(
                (
                    ga.id,
                    ga.address,
                    ga.name,
                    bool(ga.datapoint_type),
                    ga.raw,
                    ga.has_another_program_sender,
                )
                for ga in sorted(
                    self._project.group_addresses, key=lambda ga: (ga.raw, ga.id)
                )
            ),
            tuple(links),
            MappingProxyType(active_objects),
            self.external_senders() | self._written_from_outside(),
            get_locale(),
        )

    def device_findings(self) -> list[Finding]:
        """Checks for the device overview, without those of the group addresses."""
        if self._project.loading or not self._project.is_open:
            return []
        devices = self._project.devices
        return self._device_findings(
            devices, self._project.device_links(), self._active_objects(devices)
        )

    def _device_findings(
        self,
        devices: list[Device],
        links: list[DeviceLinkInfo],
        active_objects: dict[int, bool],
    ) -> list[Finding]:
        # First, as it is what the overview tells of such a device before anything else.
        out = self._check_missing_apps()
        out.extend(self._check_addresses([*devices, *self._project.unloaded_devices]))
        out.extend(self._check_couplers(devices))
        out.extend(self._check_ip_settings([*devices, *self._project.unloaded_devices]))
        out.extend(
            self._check_secured_routing([*devices, *self._project.unloaded_devices])
        )
        out.extend(self._check_secure_tables())
        out.extend(self._check_group_tables())
        out.extend(self._check_sizes(devices, links, active_objects))
        pending = self._project.pending_downloads()
        for device in [*devices, *self._project.unloaded_devices]:
            if device.node_id in pending:
                out.append(
                    Finding(
                        Severity.WARNING,
                        "download-pending",
                        f"{device_label(device)}: {self._project.pending_download_text(device.node_id)}",
                        device.node_id,
                        check=CHECK_DOWNLOAD_PENDING,
                    )
                )
        out.extend(
            self._check_com_objects(devices, {link.com_object_id for link in links})
        )
        return out

    @staticmethod
    def _active_objects(devices: list[Device]) -> dict[int, bool]:
        """Whether each group object of ``devices`` (by its ``db_id``) is active."""
        active_objects = {
            co.db_id: False
            for device in devices
            for co in device.com_objects
            if co.db_id is not None
        }
        for device in devices:
            for co in device.get_visible_com_objects():
                if co.db_id is not None:
                    active_objects[co.db_id] = True
        return active_objects

    def _check_addresses(self, devices: list[Device | UnloadedDevice]) -> list[Finding]:
        """Devices without an individual address, with an invalid one, and every device of those
        that share one, be it their own or an additional one (of a tunnel). A product without an
        application program (a power supply) needs no address: it is never downloaded."""
        out: list[Finding] = []
        additional = self._project.additional_addresses_in_use()
        # Who uses each address: the device, and which of its additional addresses it is (0 for
        # the device's own).
        used: defaultdict[str, list[tuple[Device | UnloadedDevice, int]]] = defaultdict(
            list
        )
        for d in devices:
            if d.individual_address:
                used[d.individual_address].append((d, 0))
            for index, address in additional.get(d.node_id, {}).items():
                used[address].append((d, index))
        for d in devices:
            ia = d.individual_address or ""
            if not ia:
                if isinstance(d, UnloadedDevice) or d.has_application:
                    out.append(
                        Finding(
                            Severity.WARNING,
                            "address",
                            S.HEALTH_NO_ADDRESS.format(device=device_label(d)),
                            d.node_id,
                            check=CHECK_NO_ADDRESS,
                        )
                    )
            elif not _is_individual_address(ia):
                out.append(
                    Finding(
                        Severity.ERROR,
                        "address",
                        S.HEALTH_INVALID_ADDRESS.format(
                            address=ia, device=d.display_name
                        ),
                        d.node_id,
                        check=CHECK_INVALID_ADDRESS,
                    )
                )
            # Once for each address, also when two of the device's own are the same.
            for address in dict.fromkeys([ia, *additional.get(d.node_id, {}).values()]):
                users = used.get(address, [])
                if len(users) < 2:
                    continue
                # The device the finding leads to comes first.
                users = sorted(users, key=lambda user: user[0].node_id != d.node_id)
                out.append(
                    Finding(
                        Severity.ERROR,
                        "address",
                        S.HEALTH_DUPLICATE_ADDRESS.format(
                            address=address,
                            devices=", ".join(
                                [_address_user(*user) for user in users[:_NAMED_USERS]]
                                + ["…"] * (len(users) > _NAMED_USERS)
                            ),
                        ),
                        d.node_id,
                        check=CHECK_DUPLICATE_ADDRESS,
                    )
                )
        return out

    def _check_couplers(self, devices: list[Device]) -> list[Finding]:
        """Couplers of a line or area that are not at its coupler address: they get no filter
        table, which a full download needs."""
        labels = {d.node_id: device_label(d) for d in devices}
        out: list[Finding] = []
        for coupler in self._project.couplers_without_filter_table():
            label = labels.get(coupler.node_id)
            if label is None:
                continue
            if coupler.used_by is None:
                message = S.HEALTH_COUPLER_ADDRESS.format(
                    device=label, address=coupler.address
                )
            else:
                message = S.HEALTH_COUPLER_ADDRESS_USED.format(
                    device=label, address=coupler.address, other=coupler.used_by
                )
            if coupler.may_repeat:
                message = S.HEALTH_COUPLER_OR_REPEATER.format(message=message)
            out.append(
                Finding(
                    Severity.WARNING,
                    "address",
                    message,
                    coupler.node_id,
                    check=CHECK_COUPLER_WITHOUT_FILTER_TABLE,
                )
            )
        return out

    def _check_ip_settings(
        self, devices: list[Device | UnloadedDevice]
    ) -> list[Finding]:
        """What is wrong with the fixed IP addresses a download writes. An error leaves the device
        unreachable, or at the address it had before. With a default gateway it cannot reach it
        still answers in its own network: a warning."""
        configs = self._project.fixed_ip_configs()
        used = Counter(
            address
            for config in configs.values()
            if (address := config.get("IPAddress")) and address_fault(address) is None
        )
        out: list[Finding] = []
        for d in devices:
            config = configs.get(d.node_id)
            if config is None:
                continue
            for fault in fixed_address_faults(config):
                out.append(
                    Finding(
                        Severity.WARNING
                        if fault is IpFault.GATEWAY_OUTSIDE
                        else Severity.ERROR,
                        "ip-settings",
                        _ip_fault_message(device_label(d), fault, config),
                        d.node_id,
                        check=_CHECK_OF_IP_FAULT.get(fault, CHECK_INVALID_IP_ADDRESS),
                    )
                )
            address = config.get("IPAddress", "")
            if used[address] > 1:
                out.append(
                    Finding(
                        Severity.ERROR,
                        "ip-settings",
                        S.HEALTH_IP_DUPLICATE.format(
                            device=device_label(d), address=address
                        ),
                        d.node_id,
                        check=CHECK_DUPLICATE_IP_ADDRESS,
                    )
                )
        return out

    def _check_secured_routing(
        self, devices: list[Device | UnloadedDevice]
    ) -> list[Finding]:
        """KNXnet/IP routers cut off from the others, whose routing a download secures."""
        labels = {d.node_id: device_label(d) for d in devices}
        return [
            Finding(
                Severity.WARNING,
                "ip-settings",
                (
                    S.HEALTH_ROUTER_NOT_SECURED
                    if router.supports_it
                    else S.HEALTH_ROUTER_CANNOT_BE_SECURED
                ).format(device=labels[router.node_id]),
                router.node_id,
                check=CHECK_ROUTER_WITHOUT_SECURED_ROUTING,
            )
            for router in self._project.routers_without_secured_routing()
            if router.node_id in labels
        ]

    def _check_secure_tables(self) -> list[Finding]:
        """Devices whose KNX Secure tables have too few places, one finding per table: a download
        refuses either before it writes anything."""
        return [
            Finding(
                Severity.ERROR,
                "security",
                line,
                tables.device.node_id,
                check=CHECK_SECURE_TABLES_TOO_SMALL,
            )
            for tables in self._project.outgrown_security_tables()
            for line in tables.lines()
        ]

    def _check_group_tables(self) -> list[Finding]:
        """Devices with more group addresses or links than their application allows, one finding
        for each of the two: a download refuses either before it writes anything."""
        return [
            Finding(
                Severity.ERROR,
                "com-object",
                text.format(
                    device=device_label(tables.device), places=places, needed=needed
                ),
                tables.device.node_id,
                check=CHECK_GROUP_TABLES_TOO_SMALL,
            )
            for tables in self._project.outgrown_group_tables()
            for text, too_many, places, needed in (
                (
                    S.HEALTH_GROUP_ADDRESS_PLACES,
                    tables.too_many_addresses,
                    tables.address_places,
                    tables.addresses,
                ),
                (
                    S.HEALTH_LINK_PLACES,
                    tables.too_many_links,
                    tables.link_places,
                    tables.links,
                ),
            )
            if too_many
        ]

    def _check_sizes(
        self,
        devices: list[Device],
        links: list[DeviceLinkInfo],
        active_objects: dict[int, bool],
    ) -> list[Finding]:
        """Active group objects linked to a group address whose datapoint type has another size.
        Nothing is reported where one of the two sizes is unknown or variable."""
        objects = {
            co.db_id: (d, co)
            for d in devices
            for co in d.com_objects
            if co.db_id is not None and active_objects.get(co.db_id)
        }
        addresses = {ga.id: ga for ga in self._project.group_addresses}
        out: list[Finding] = []
        for link in links:
            found = objects.get(link.com_object_id)
            ga = addresses.get(link.group_address_id)
            if found is None or ga is None:
                continue
            device, co = found
            dpt = dpt_from_token(ga.datapoint_type)
            size = datapoint_type_size(dpt.major)
            if (
                size is None
                or not co.object_size.endswith(("Bit", "Byte", "Bytes"))
                or co.object_size == size
            ):
                continue
            out.append(
                Finding(
                    Severity.ERROR,
                    "com-object",
                    S.HEALTH_SIZE_MISMATCH.format(
                        device=device_label(device),
                        object=f"{co.number} {co.name}",
                        size=co.object_size,
                        address=ga.address,
                        name=ga.name,
                        type=dpt.code if dpt.has_subtype else f"{dpt.major}.xxx",
                        type_size=size,
                    ),
                    device.node_id,
                    ga_id=ga.id,
                    check=CHECK_SIZE_MISMATCH,
                )
            )
        return out

    def _check_missing_apps(self) -> list[Finding]:
        """Every device whose product data is missing or damaged, as the trees mark it."""
        return [
            Finding(
                Severity.WARNING,
                "catalog",
                S.HEALTH_NO_PRODUCT_DATA.format(device=device_label(d)),
                d.node_id,
                check=CHECK_MISSING_APPLICATION,
            )
            for d in self._project.unloaded_devices
        ]

    def _check_com_objects(
        self, devices: list[Device], linked: set[int]
    ) -> list[Finding]:
        """Devices with group objects that communicate but have no group address; ``linked`` are
        the group objects (their ``db_id``) that have one."""
        out: list[Finding] = []
        for d in devices:
            unlinked = 0
            for co in d.get_visible_com_objects():
                if not co.flags.communication or co.db_id is None:
                    continue
                if co.db_id not in linked:
                    unlinked += 1
            if unlinked:
                out.append(
                    Finding(
                        Severity.INFO,
                        "com-object",
                        S.HEALTH_UNLINKED(unlinked).format(
                            device=device_label(d), count=unlinked
                        ),
                        d.node_id,
                        check=CHECK_UNLINKED_OBJECTS,
                    )
                )
        return out

    def _written_from_outside(self) -> set[int]:
        """The group addresses (raw) the Group Monitor saw written from an individual address
        that is no device of the project (Home Assistant's tunnel, a visualisation)."""
        _version, writers = self.bus_writers()
        if not writers:
            return set()
        own = {
            raw
            for d in [*self._project.devices, *self._project.unloaded_devices]
            if d.individual_address
            and (raw := _individual_address(d.individual_address)) is not None
        }
        return {ga for ga, sources in writers.items() if not sources <= own}


# id, printed address, name, has DPT, raw address, marked external
type _Address = tuple[int, str, str, bool, int, bool]


@dataclass(frozen=True)
class HealthSnapshot:
    """Request-local values only. A late result never updates the panel's cache."""

    device_findings: tuple[Finding, ...]
    addresses: tuple[_Address, ...]
    links: tuple[DeviceLinkInfo, ...]
    active_objects: Mapping[int, bool]
    external: frozenset[int]
    locale: str

    def findings(self) -> list[Finding]:
        out = list(self.device_findings)
        with in_locale(self.locale):
            out.extend(self._check_group_address_values())
            out.extend(self._check_group_addresses())
        return out

    def _check_group_address_values(self) -> list[Finding]:
        """Group addresses outside the valid range, and every one of those with the same value:
        the editor refuses to enter them, but a project can bring them along."""
        out: list[Finding] = []
        used = Counter(raw for _, _, _, _, raw, _ in self.addresses)
        for ga_id, address, name, _, raw, _ in self.addresses:
            if not is_group_address(raw):
                out.append(
                    Finding(
                        Severity.ERROR,
                        "group-address",
                        S.HEALTH_INVALID_GROUP_ADDRESS.format(
                            address=address, name=name
                        ),
                        ga_id=ga_id,
                        check=CHECK_INVALID_GROUP_ADDRESS,
                    )
                )
            if used[raw] > 1:
                out.append(
                    Finding(
                        Severity.ERROR,
                        "group-address",
                        S.HEALTH_DUPLICATE_GROUP_ADDRESS.format(
                            address=address, name=name
                        ),
                        ga_id=ga_id,
                        check=CHECK_DUPLICATE_GROUP_ADDRESS,
                    )
                )
        return out

    def _check_group_addresses(self) -> list[Finding]:
        """Check active value senders and whether any known source can supply a value.

        Read responders can supply values without transmitting changes. An unresolved object
        may also supply values, so it cannot prove that a group address has no source. Neither
        has a group address without one: that Home Assistant sends to, that is marked as written
        by another program, or that the Group Monitor saw written from outside the project.
        """
        assigned: set[int] = set()
        sources: set[int] = set()
        senders_of: dict[int, set[int]] = {}
        for link in self.links:
            active = self.active_objects.get(link.com_object_id)
            if active is False:
                continue
            assigned.add(link.group_address_id)
            if not link.is_sending:
                continue
            if active is None:
                sources.add(link.group_address_id)
                continue
            if link.communication is True and link.transmit is True:
                senders_of.setdefault(link.group_address_id, set()).add(
                    link.com_object_id
                )
            if link.communication is not False and (
                link.transmit is not False or link.read is not False
            ):
                sources.add(link.group_address_id)
        out: list[Finding] = []
        no_dpt = S.HEALTH_NO_DPT
        no_sender = S.HEALTH_NO_SENDER
        for ga_id, address, name, has_dpt, raw, marked in self.addresses:
            if not has_dpt:
                out.append(
                    Finding(
                        Severity.WARNING,
                        "group-address",
                        no_dpt.format(address=address, name=name),
                        ga_id=ga_id,
                        check=CHECK_NO_DATAPOINT_TYPE,
                    )
                )
            if ga_id in assigned:
                senders = len(senders_of.get(ga_id, ()))
                if ga_id not in sources and raw not in self.external and not marked:
                    out.append(
                        Finding(
                            Severity.WARNING,
                            "group-address",
                            no_sender.format(address=address, name=name),
                            ga_id=ga_id,
                            check=CHECK_NO_VALUE_SOURCE,
                        )
                    )
                elif senders > 1:
                    # A prompt to check the assignment (shared controls may be intended), not
                    # a fault: a hint.
                    out.append(
                        Finding(
                            Severity.INFO,
                            "group-address",
                            S.HEALTH_SENDERS(senders).format(
                                address=address, name=name, count=senders
                            ),
                            ga_id=ga_id,
                            check=CHECK_SEVERAL_SENDERS,
                        )
                    )
        return out
