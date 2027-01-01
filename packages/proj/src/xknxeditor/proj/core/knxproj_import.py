"""Import a ``.knxproj`` archive into a fresh project SQLite document.

Parsing is delegated to the ``xknxproject`` library. A ``.knxproj`` bundles its application
program XMLs, so ``xknxproject`` resolves every device's com-object/parameter/module refs and its
group-address links straight from the archive — the catalog is *not* needed. That keeps this
importer inside ``xknxeditor-proj`` (which depends only on ``xknxeditor-namespaces``) without pulling in the
catalog/product layers.

The public ``parse()`` dict drops the .knxproj reference ids (``product_ref`` / ``hardware_program_ref``)
that a project :class:`~xknxeditor.proj.models.Device` requires, so we drive the internal
``XMLParser`` and read its populated ``devices`` / ``areas`` / ``group_ranges`` /
``group_addresses`` attributes instead, without building that dict (:class:`_ProjectParser`).

The whole project is written in one commit (like
:func:`~xknxeditor.proj.core.skeleton.seed_new_project`): an import is initial state, not a sequence
of undoable edits, so it produces a valid zero-event project — far faster than one event per row for
a large installation, and it preserves the original group-range names.
"""

from __future__ import annotations

import base64
import hashlib
import io
import logging
import re
import threading
import zipfile
import zlib
from collections.abc import Callable, Generator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import IO, Any, Protocol, cast, override
from uuid import uuid4
from xml.etree import ElementTree as ET
from zipfile import BadZipFile

from sqlalchemy import insert
from sqlalchemy.orm import Session
from xknxproject.exceptions import (
    InvalidPasswordException,
    InvalidProjectArchive,
    ProjectNotFoundException,
    UnexpectedFileContent,
)
from xknxproject.models.knxproject import DPTType, KNXProject
from xknxproject.models.models import (
    ComObjectInstanceRef,
    DeviceInstance,
    XMLArea,
    XMLGroupRange,
    XMLLine,
    XMLSpace,
)
from xknxproject.xml import XMLParser
from xknxproject.zip.extractor import extract

from xknxeditor.namespaces import VersionError, detect_version
from xknxeditor.proj.core import schema_attributes
from xknxeditor.proj.core.addressing import GroupAddressStyle, is_group_address
from xknxeditor.proj.core.application_flags import only_flags_read
from xknxeditor.proj.core.broken_buildings import (
    BrokenBuildings,
    broken_buildings_read,
)
from xknxeditor.proj.core.damaged_files import damaged_files, damaged_members
from xknxeditor.proj.core.fdsk import InvalidFdskError, parse_certificate
from xknxeditor.proj.core.group_range_search import GroupRangeSearch
from xknxeditor.proj.core.import_counts import (
    DEVICES,
    LINKS,
    count_in_file,
    count_stored,
    links_of_device,
    unexplained,
)
from xknxeditor.proj.core.import_notes import (
    DAMAGED_PRODUCT_FILES,
    DROPPED_DUPLICATE_LINES,
    INCOMPLETE_DEVICES,
    MISSING_LINK_ADDRESSES,
    MULTI_SEGMENT,
    MULTIPLE_INSTALLATIONS,
    NEWER_PRODUCT_SCHEMA,
    NEWER_PROJECT_SCHEMA,
    NEWEST_SCHEMA,
    SKIPPED_DEVICES,
    SKIPPED_INSTALLATIONS,
    UNASSIGNED_DEVICES,
    UNUSABLE_CERTIFICATES,
    ImportLoss,
    dumps,
)
from xknxeditor.proj.core.knxproj_protect import is_password_protected
from xknxeditor.proj.core.member_names import safe_members
from xknxeditor.proj.core.origin import store_origin
from xknxeditor.proj.core.project_secrets import (
    ProjectCipher,
    ProjectPasswordRequired,
    has_secure_data,
    new_salt,
    recrypt,
)
from xknxeditor.proj.core.zip_copy import copy_members
from xknxeditor.proj.db import make_engine, url_for
from xknxeditor.proj.models import (
    COMPLETION_STATUSES,
    UNDEFINED_STATUS,
    Area,
    ComObject,
    ComObjectLink,
    Device,
    DeviceAdditionalAddress,
    DeviceBinaryData,
    Function,
    FunctionGroupAddress,
    GroupAddress,
    GroupRange,
    Installation,
    Line,
    ModuleInstance,
    Parameter,
    Project,
    ProjectTrace,
    Segment,
    Space,
    Trade,
    TradeDevice,
)
from xknxeditor.proj.space_usage import LOCATION_USAGES, usage_id

logger = logging.getLogger(__name__)

# DeviceInstance attributes the export emits from dedicated columns. Everything else on the element
# is captured verbatim into Device.extra_attributes and re-emitted, so attributes we don't model
# (CheckSums, LoadedImage, IsActivityCalculated, LastUsedAPDULength, and any future additions)
# survive a round-trip instead of being dropped. Keep in sync with the DeviceInstance attributes
# written in knxproj_export (_build_device_instance).
_DEVICE_MANAGED_ATTRS = frozenset(
    {
        "Id",
        "Address",
        "Name",
        "ProductRefId",
        "Hardware2ProgramRefId",
        "Description",
        "Comment",
        "CompletionStatus",
        "InstallationHints",
        "LastModified",
        "SerialNumber",
        "LastDownload",
        "IndividualAddressLoaded",
        "ApplicationProgramLoaded",
        "CommunicationPartLoaded",
        "MediumConfigLoaded",
        "ParametersLoaded",
        "Puid",
    }
)

_INSTALLATION_INDEX = 0


class NoProjectInFile(UnexpectedFileContent):
    """The file is an archive, but not one of an ETS project."""


class SourceUnreadable(OSError):
    """The system does not let the file be read that is imported."""


class SourceMissing(SourceUnreadable, FileNotFoundError):
    """The file that is imported is gone."""


def _best_effort[T](label: str, fn: Callable[[], T], default: T) -> T:
    """Run an optional raw-XML reader, degrading to ``default`` (with a visible warning) on any
    failure instead of aborting the whole import.

    The raw-XML readers only *enrich* the import (binary data, module args, comments, coupler
    routing, project metadata, loss detection). The topology, group addresses and devices are built
    independently of them, so a single malformed element must never take the whole import down and
    leave the user with an empty project (see issue #17)."""
    try:
        return fn()
    except Exception as e:
        logger.warning(
            "could not read '%s' from the raw project XML; import continues without it: %s: %s",
            label,
            type(e).__name__,
            e,
        )
        return default


def import_knxproj(
    source: Path | str,
    dest: Path | str,
    *,
    password: str | None = None,
    project_password: str | None = None,
    language: str | None = None,
    project_id: str | None = None,
) -> str:
    """Parse ``source`` (a ``.knxproj``) and write it as a new project at ``dest``.

    ``password`` is the project password (for encrypted archives); ``language`` picks the
    translation (e.g. ``"de-DE"``), falling back to the project default. Returns the project id.

    A protected archive's password protects the new project, else ``project_password`` (if any):
    the project's secrets are stored encrypted with it (see :mod:`project_secrets`). An archive with
    KNX Secure data but neither password raises :class:`ProjectPasswordRequired`, before ``dest``
    is written.

    Raises :class:`~xknxproject.exceptions.InvalidPasswordException` when the archive is protected
    and no/a wrong password was given (standard-zip encryption reports a wrong password only as a
    decompression error, so any failure to read a protected archive with a password is treated as a
    wrong password), and :class:`~xknxproject.exceptions.UnexpectedFileContent` when the file is not
    a readable ``.knxproj`` archive, whether or not a password was given.
    An existing ``dest`` is overwritten (an import is a fresh project).
    """
    logger.debug(
        "knxproj import entry",
        extra={
            "source": str(source),
            "dest": str(dest),
            "encrypted": password is not None,
        },
    )
    parser, extras = _parse_checked(source, password, language)
    # Capture the archive's own product data (signed master + manufacturer members) so a later export
    # can re-emit it verbatim; ETS re-issues product ids on import, so the catalog cannot resolve them.
    master_xml, product_members, damaged = _capture_product_provenance(source)
    if damaged:
        extras.losses.append(_damaged_files_note(damaged))
    # A random one when the file is gone meanwhile: then it is taken for no other state.
    origin = _best_effort("source digest", lambda: _file_digest(source), str(uuid4()))
    # Project IDs are "P-" + 4 hex digits (spec Project Scheme §4.2.3, e.g. "P-02D7"); a longer
    # id yields a non-conformant P-XXXXXXXX folder that the importer can refuse to import.
    pid = project_id or f"P-{uuid4().hex[:4].upper()}"
    logger.debug(
        "import_knxproj: source=%s dest=%s pid=%s language=%s encrypted=%s",
        source,
        dest,
        pid,
        language,
        password is not None,
    )
    # An import always produces a new project; start from a clean file so re-importing over an
    # existing target does not clash with its rows. Done only after a successful parse, so a failed
    # import (e.g. wrong password) never destroys an existing project.
    protecting = (
        password if password and is_password_protected(source) else project_password
    )
    dest_path = Path(dest)
    dest_path.unlink(missing_ok=True)
    engine = make_engine(url_for(dest_path))
    try:
        with Session(engine) as session:
            _build(session, parser, pid, extras)
            session.flush()
            store_origin(session, pid, origin)
            project = session.query(Project).one()
            if protecting:
                # Encrypt the secrets in the same transaction, so none reaches the file in the clear.
                salt = new_salt()
                cipher = ProjectCipher.derive(protecting, salt)
                recrypt(session, None, cipher)
                project.password_salt = salt
                project.password_check = cipher.check_value()
            elif has_secure_data(session):
                session.rollback()
                raise ProjectPasswordRequired(
                    "a project with KNX Secure data needs a password"
                )
            # Last, in the only write of the row that has them: SQLite writes the whole row for every
            # change of it, and the place of the earlier one stays in the file as empty space.
            project.knx_master_xml = master_xml
            project.imported_product_members = product_members
            project.imported_project_files = extras.project_files
            session.commit()
    except ProjectPasswordRequired:
        engine.dispose()
        dest_path.unlink(missing_ok=True)
        raise
    finally:
        engine.dispose()
    logger.debug("import_knxproj done: pid=%s -> %s", pid, dest)
    return pid


def _file_digest(path: Path | str) -> str:
    with Path(path).open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def is_readable(source: Path | str, password: str | None) -> bool:
    """Whether ``source`` is a ``.knxproj`` whose project can be read with ``password`` (``None``:
    without one). A quick look at its smallest file: :func:`import_knxproj` tells what is wrong."""
    try:
        with (
            extract(Path(source), password) as contents,
            contents.open_project_meta() as file,
        ):
            return bool(file.read(1))
    except Exception:
        return False


def _parse_checked(
    source: Path | str, password: str | None, language: str | None
) -> tuple[XMLParser, _RawExtras]:
    """Parse, normalising the assorted low-level failure modes into a clear, typed error."""
    try:
        return _parse(source, password, language)
    except InvalidPasswordException:
        raise  # protected + no password (extractor reports this eagerly)
    except (BadZipFile, zlib.error, RuntimeError, InvalidProjectArchive) as e:
        # Standard-zip encryption has only a one-byte password check: a wrong password may
        # fail the header check (RuntimeError) or slip through and fail decompression later
        # (zlib.error, which xknxproject reports as InvalidProjectArchive). So treat any such
        # failure of a protected archive as a wrong password. In an unprotected one, or a file
        # that is no whole archive, the password plays no part: the file is damaged.
        if password is not None and is_password_protected(source):
            raise InvalidPasswordException("Invalid password.") from e
        raise UnexpectedFileContent(f"Not a readable .knxproj archive: {e}") from e
    except ProjectNotFoundException as e:
        raise NoProjectInFile("The file contains no ETS project.") from e
    except (KeyError, FileNotFoundError, ET.ParseError) as e:
        if not Path(source).is_file():
            raise SourceMissing(f"{source} is missing") from e
        # A file is missing in the archive, or one ends too early.
        raise UnexpectedFileContent(
            f"The project file is damaged or incomplete ({type(e).__name__}: {e})."
        ) from e
    except OSError as e:
        # Told apart from an error of the drive the new project is written to.
        raise SourceUnreadable(str(e)) from e


def _capture_product_provenance(
    source: Path | str,
) -> tuple[bytes | None, bytes | None, list[str]]:
    """Capture the imported archive's verbatim product data for a byte-faithful re-export.

    Returns ``(knx_master_xml, product_members, damaged)``: the archive's signed ``knx_master.xml``
    and a ZIP of its manufacturer members (``M-XXXX/*`` and ``M-XXXX.signature``), both exactly as the
    source carried them, and the names of the members that are damaged there. ETS re-issues product
    ids on import, so resolving them through the catalog on export misses most folders; only these
    original members keep a re-exported project importable. The manufacturer data is never password
    protected, so it reads without the project password. Best-effort: returns ``None`` for the first
    two on a read failure (the export then falls back to the catalog bundle / fetched master).
    """
    damaged: list[str] = []
    try:
        with zipfile.ZipFile(source) as zf:
            names = zf.namelist()
            master = zf.read("knx_master.xml") if "knx_master.xml" in names else None
            member_names = safe_members(
                (
                    name
                    for name in names
                    if not name.endswith("/") and name.split("/", 1)[0].startswith("M-")
                ),
                source,
            )
            if not member_names:
                return master, None, []
            # As they are stored: unpacking and packing them again takes long and holds all of
            # them unpacked (up to a GB) at once.
            members = copy_members(zf, member_names)
            if members is not None:
                # In the copy: what an export will read.
                damaged = damaged_files(members)
            else:
                damaged = damaged_members(zf, member_names)
                buffer = io.BytesIO()
                with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as out:
                    for name in member_names:
                        out.writestr(name, zf.read(name))
                members = buffer.getvalue()
    except (OSError, zipfile.BadZipFile, RuntimeError, zlib.error) as exc:
        logger.warning("could not capture product data from %s (%s)", source, exc)
        return None, None, damaged
    logger.debug(
        "captured product data: master=%s members=%d",
        "yes" if master else "no",
        len(member_names),
    )
    return master, members, damaged


# How many of the damaged product files are named.
_NAMED_FILES = 10


def _damaged_files_note(damaged: list[str]) -> ImportLoss:
    """The note for the product files ``damaged`` in the archive, which are also logged."""
    logger.warning(
        "%d product files are damaged in the imported file: %s",
        len(damaged),
        ", ".join(damaged),
    )
    named = damaged[:_NAMED_FILES]
    return ImportLoss(
        DAMAGED_PRODUCT_FILES,
        len(damaged),
        ", ".join(named),
        more=len(damaged) - len(named),
    )


@dataclass(frozen=True, slots=True)
class _BinaryEntry:
    """A DeviceInstance ``<BinaryData>``: metadata + the raw payload from its ``.dat`` file."""

    name: str
    data: bytes
    ref_id: str = ""
    do_not_copy: bool = False


@dataclass(frozen=True, slots=True)
class _TraceEntry:
    """A ``ProjectInformation/ProjectTraces/ProjectTrace`` entry, captured verbatim.

    ``comment`` is stored exactly as written by ETS (encrypted); we neither decrypt nor re-encrypt.
    """

    date: str
    user_name: str
    comment: str


@dataclass(frozen=True, slots=True)
class _AddrEntry:
    """A DeviceInstance ``<AdditionalAddresses>/<Address>``: an extra individual address a coupler or
    interface reserves. ``address`` is the 1-255 octet (``None`` only for the schema-optional case)."""

    address: int | None
    name: str = ""
    description: str = ""
    comment: str = ""


# An element's ``@Id`` and ``@Puid`` in the source project ("" / None when absent).
type _Identity = tuple[str, int | None]


def _identity(elem: ET.Element) -> _Identity:
    return elem.get("Id", ""), _int_attr(elem, "Puid")


@dataclass(frozen=True, slots=True)
class _SegmentDesc:
    """A raw ``<Segment>`` (project/22+23) of a line: its ``Number``, ``MediumTypeRefId``,
    ``DomainAddress``, ``<BusAccess>`` and the ``@Id`` of every ``DeviceInstance`` nested under it. Used to rebuild
    one ``Segment`` per raw segment (xknxproject collapses them, reassigning devices and losing the
    per-segment domain)."""

    number: int
    medium_type_ref: str | None
    domain_address: int | None
    device_ids: tuple[str, ...]
    additional_group_addresses: tuple[int, ...] = ()
    master_salt: str | None = None
    bus_access: dict[str, str] | None = None
    identity: _Identity = ("", None)
    name: str = ""
    description: str = ""
    comment: str = ""


@dataclass(frozen=True, slots=True)
class _LoadedParts:
    """What a ``DeviceInstance`` says is loaded in the device (its ``@…Loaded`` attributes)."""

    individual_address: bool
    application_program: bool
    communication_part: bool
    medium_config: bool
    parameters: bool


def _read_loaded_parts(device: ET.Element) -> _LoadedParts:
    return _LoadedParts(
        individual_address=_is_true(device.get("IndividualAddressLoaded")),
        application_program=_is_true(device.get("ApplicationProgramLoaded")),
        communication_part=_is_true(device.get("CommunicationPartLoaded")),
        medium_config=_is_true(device.get("MediumConfigLoaded")),
        parameters=_is_true(device.get("ParametersLoaded")),
    )


def _loaded_parts_of(xdevice: DeviceInstance | _AddresslessDevice) -> _LoadedParts:
    """What xknxproject read (getattr with defaults: only present on newer xknxproject)."""
    return _LoadedParts(
        individual_address=getattr(xdevice, "individual_address_loaded", False),
        application_program=getattr(xdevice, "application_program_loaded", False),
        communication_part=getattr(xdevice, "communication_part_loaded", False),
        medium_config=getattr(xdevice, "medium_config_loaded", False),
        parameters=getattr(xdevice, "parameters_loaded", False),
    )


@dataclass(slots=True)
class _AddresslessDevice:
    """A ``DeviceInstance`` on a line without an individual address (power supply, choke, ...).

    xknxproject skips these, so they are read from the raw XML. The fields mirror the parts of
    xknxproject's ``DeviceInstance`` that ``_build_device`` reads; such a device has no
    application, parameters or group objects.
    """

    identifier: str
    name: str
    product_ref: str
    hardware_program_ref: str
    description: str
    last_modified: str | None
    serial_number: str
    last_download: str | None
    individual_address_loaded: bool
    application_program_loaded: bool
    communication_part_loaded: bool
    medium_config_loaded: bool
    parameters_loaded: bool
    address: None = None
    individual_address: str = ""
    project_uid: int | None = None
    application_program_ref: None = None
    order_number: str = ""
    hardware_name: str = ""
    product_name: str = ""
    manufacturer_name: str = ""
    com_object_instance_refs: tuple[()] = ()
    parameter_instance_refs: dict[str, Any] = field(default_factory=dict[str, Any])
    module_instances: tuple[()] = ()


def _addressless_device(element: ET.Element) -> _AddresslessDevice | None:
    if element.get("Address") is not None or not (identifier := element.get("Id")):
        return None
    loaded = _read_loaded_parts(element)
    return _AddresslessDevice(
        identifier=identifier,
        name=element.get("Name", ""),
        product_ref=element.get("ProductRefId", ""),
        hardware_program_ref=element.get("Hardware2ProgramRefId", ""),
        description=element.get("Description", ""),
        last_modified=element.get("LastModified"),
        serial_number=element.get("SerialNumber", ""),
        last_download=element.get("LastDownload"),
        individual_address_loaded=loaded.individual_address,
        application_program_loaded=loaded.application_program,
        communication_part_loaded=loaded.communication_part,
        medium_config_loaded=loaded.medium_config,
        parameters_loaded=loaded.parameters,
        project_uid=_int_attr(element, "Puid"),
    )


@dataclass(frozen=True, slots=True)
class _TradeEntry:
    """A ``Trades/Trade`` node (Gewerke), captured verbatim. ``device_ids`` are the referenced
    DeviceInstance ``@Id``s (``DeviceInstanceRef/@RefId``); ``children`` are the nested trades."""

    name: str
    number: str
    comment: str
    description: str
    completion_status: str
    context: str
    device_ids: list[str]
    children: list[_TradeEntry]
    puid: int | None = None
    identifier: str = ""


# Per-device data read straight from the raw project XML because xknxproject drops it. Keyed by
# DeviceInstance @Id (== xknxproject's ``DeviceInstance.identifier``).
BinaryDataMap = dict[str, list[_BinaryEntry]]
# instance_id -> (RepeatIndex, [{"ref_id", "value"}]) for that ModuleInstance's <Arguments>.
ModuleArgs = dict[str, tuple[str, list[dict[str, str]]]]
ModuleArgsMap = dict[str, ModuleArgs]


class _ProjectContents(Protocol):
    """The slice of xknxproject's ``KNXProjContents`` the raw-XML readers need."""

    # The archive itself: the master data and the manufacturer folders, never encrypted.
    root: zipfile.ZipFile
    # The project folder (in the root archive, or the root of a protected project's archive).
    project_path: Traversable

    def open_project_0(self) -> IO[bytes]: ...


class _RawExtras:
    """Per-device data captured from the raw project XML (not surfaced by xknxproject)."""

    def __init__(self) -> None:
        # DeviceInstance @Id -> [(BinaryData Name, decoded bytes)]
        self.binary_data: BinaryDataMap = {}
        # DeviceInstance @Id -> {ModuleInstance @Id -> (RepeatIndex, argument list)}
        self.module_args: ModuleArgsMap = {}
        # ETS project-log entries, in document order (captured verbatim; comment stays encrypted).
        self.traces: list[_TraceEntry] = []
        # DeviceInstance @Id -> the device's <GroupObjectTree> as a namespace-stripped XML string.
        self.group_object_trees: dict[str, str] = {}
        # DeviceInstance @Id -> the device's <IPConfig> attributes (IP interface/router config).
        self.ip_config: dict[str, dict[str, str]] = {}
        # <Topology>/<UnassignedDevices> devices as namespace-stripped <DeviceInstance> XML strings,
        # in document order (empty when the source had no such container); only those xknxproject
        # could not read once parsing is done (see _keep_unread_unassigned).
        self.unassigned_devices: list[str] = []
        # The DeviceInstance @Ids of the devices on no line xknxproject read: devices on no line.
        self.unassigned_ids: set[str] = set()
        # DeviceInstance @Id -> the placeholder address a device without one was read with (the
        # building parts name their devices by it).
        self.placeholder_addresses: dict[str, str] = {}
        # The project folder's other files as a ZIP blob (see _capture_project_files).
        self.project_files: bytes | None = None
        # The <Installation> @Name (xknxproject surfaces only the project name, not the installation's).
        self.installation_name: str = ""
        # The installation's ``@DefaultLine`` (a line ``@Id``); "" when it has none.
        self.installation_default_line = ""
        # <Installation> attributes xknxproject drops (see _INSTALLATION_EXTRA_ATTRS).
        self.installation_extra_attributes: dict[str, str] = {}
        # The installation's <P2PLinks> subtree as a namespace-stripped XML string ("" if absent).
        self.installation_p2p_links: str = ""
        # Per-instance ComObjectInstanceRef overrides (flags/DPT/texts), per device: device id ->
        # {(RefId, ChannelId): override}. Read from the raw XML because xknxproject backfills texts
        # and resolves flags from the app default post-parse, so the parsed object can no longer tell
        # an instance override from an inherited default. Keyed by (RefId, ChannelId) because ETS 6
        # omits the optional @Id, and a channel object repeats the same RefId once per ChannelId.
        self.com_object_text_overrides: dict[
            str, dict[tuple[str, str | None], _CoirOverride]
        ] = {}
        # --- coupler data xknxproject does not surface (read straight from the raw XML) ---
        # (Area @Address, Line @Address) -> coupler pass-through group addresses
        # (``AdditionalGroupAddresses``; on the Segment in project/22+23, on the Line in 14+20).
        self.line_pass_through: dict[tuple[int, int], list[int]] = {}
        # (Area @Address, Line @Address) -> RF/PL ``DomainAddress`` (Line in 14+20, Segment in 22+23).
        self.domain_address: dict[tuple[int, int], int] = {}
        # (Area @Address, Line @Address) -> the line's ``<BusAccess>`` attributes (the bus access last
        # used for it; on the Line in 14+20, on the Segment in 22+23, see _SegmentDesc).
        self.line_bus_access: dict[tuple[int, int], dict[str, str]] = {}
        # The ``@Id``/``@Puid`` of the topology and group-range elements xknxproject does not
        # identify, kept so an export reuses them: areas by address, lines by (area, line) address,
        # group ranges by (start, end) in document order.
        self.area_identity: dict[int, _Identity] = {}
        self.line_identity: dict[tuple[int, int], _Identity] = {}
        self.grouprange_identity: dict[tuple[int, int], list[_Identity]] = {}
        # The source project's ``Project/@Id`` and ``ProjectInformation/@LastUsedPuid``.
        self.source_project_id = ""
        self.last_used_puid: int | None = None
        # (Area @Address, Line @Address) -> the line's raw ``<Segment>`` descriptors (project/22+23),
        # in document order. Empty for project/14+20 (devices sit directly under the Line).
        self.segments: dict[tuple[int, int], list[_SegmentDesc]] = {}
        # (Area @Address, Line @Address) -> the line's devices without an individual address, in
        # document order (xknxproject skips them).
        self.addressless_devices: dict[tuple[int, int], list[_AddresslessDevice]] = {}
        # Raw group-address values whose <GroupAddress> carries ``Unfiltered="true"``.
        self.unfiltered_ga: set[int] = set()
        # (RangeStart, RangeEnd) of every <GroupRange> carrying ``Unfiltered="true"``.
        self.unfiltered_ranges: set[tuple[int, int]] = set()
        # (RangeStart, RangeEnd) -> the <GroupRange>'s ``@Security``, when it has one.
        self.grouprange_security: dict[tuple[int, int], str] = {}
        # DeviceInstance @Id -> extra individual addresses (``AdditionalAddresses/Address``).
        self.additional_addresses: dict[str, list[_AddrEntry]] = {}
        # DeviceInstance @Id -> {ParameterInstanceRef @RefId -> {CustomizedText, GrantUseByCustomer}}.
        self.param_instance_overrides: dict[str, dict[str, dict[str, str]]] = {}
        # DeviceInstance @Id -> {subtree localname -> namespace-stripped XML} for ChannelInstances,
        # Security (the device's tool key, authentication code, sequence number), BusInterfaces and
        # RfFastAckSlots (xknxproject drops them); re-emitted verbatim on export.
        self.device_subtrees: dict[str, dict[str, str]] = {}
        # DeviceInstance @Id -> DeviceInstance attributes xknxproject drops but that are valid in
        # both project/20 and /23 (UniqueId, InstallationHints, IsRFRetransmitter, Context), captured
        # verbatim and re-emitted on export.
        self.device_extra_attributes: dict[str, dict[str, str]] = {}
        # --- descriptive metadata xknxproject does not surface (read from the raw XML) ---
        # The ProjectInformation @Comment (project.xml).
        self.project_comment: str = ""
        # ProjectInformation attributes xknxproject drops (see _PROJECT_EXTRA_ATTRS).
        self.project_extra_attributes: dict[str, str] = {}
        # ProjectInformation child collections xknxproject drops (see _PROJECT_INFO_SUBTREES).
        self.project_info_subtrees: dict[str, str] = {}
        # Project-level child collections xknxproject drops (see _PROJECT_SUBTREES).
        self.project_subtrees: dict[str, str] = {}
        # Area @Address -> Area @Comment.
        self.area_comment: dict[int, str] = {}
        # (Area @Address, Line @Address) -> Line @Comment.
        self.line_comment: dict[tuple[int, int], str] = {}
        # (RangeStart, RangeEnd) -> GroupRange @Description.
        self.grouprange_description: dict[tuple[int, int], str] = {}
        # (RangeStart, RangeEnd) -> GroupRange @Comment, as stored (xknxproject strips the RTF).
        self.grouprange_comment: dict[tuple[int, int], str] = {}
        # GroupAddress raw address -> @Comment, as stored (xknxproject strips the RTF).
        self.ga_comment: dict[int, str] = {}
        # Raw group-address values whose <GroupAddress> carries ``Central="true"``.
        self.central_ga: set[int] = set()
        # Raw group-address values whose <GroupAddress> carries ``Global="true"``.
        self.global_ga: set[int] = set()
        # GroupAddress raw address -> {Security, Key, Context} (xknxproject reduces these to a bool).
        self.ga_security: dict[int, dict[str, str]] = {}
        # DeviceInstance @Id -> what is loaded in the device (xknxproject takes only "true" for
        # yes, but ETS 4 writes "1").
        self.loaded_parts: dict[str, _LoadedParts] = {}
        # DeviceInstance @Id -> DeviceInstance @Comment.
        self.device_comment: dict[str, str] = {}
        # DeviceInstance @Id -> DeviceInstance @InstallationHints.
        self.device_installation_hints: dict[str, str] = {}
        # Space @Id -> Space @Comment.
        self.space_comment: dict[str, str] = {}
        # Space @Id -> non-displayed Space attributes xknxproject drops (DefaultLine, Context).
        self.space_extra: dict[str, dict[str, str]] = {}
        # Function @Id -> (Comment, Description).
        self.function_meta: dict[str, tuple[str, str]] = {}
        # stripped Function id -> non-displayed Function attributes (Implements, Number,
        # DefaultGroupRange, Context).
        self.function_extra: dict[str, dict[str, str]] = {}
        # GroupAddressRef @Id of a Function -> its @Context (xknxproject drops it).
        self.function_ga_context: dict[str, str] = {}
        # Installation <Trades> tree (Gewerke), captured verbatim.
        self.trades: list[_TradeEntry] = []
        # @Id of an Area, Line, Segment, DeviceInstance, Space or Function -> its @CompletionStatus
        # (only where the element carries one; projects leave out the default "Undefined").
        self.completion_status: dict[str, str] = {}
        # Import-loss notes detected from the raw XML (see core.import_notes). Build-time losses
        # (dropped duplicate lines) are appended during topology construction.
        self.losses: list[ImportLoss] = []
        # @Id of the devices some of these extras could not be read of.
        self.incomplete_devices: list[str] = []
        # How many of each kind the file has (see core.import_counts); empty when not counted.
        self.counts: dict[str, int] = {}


# Placeholder addresses of the devices without one while xknxproject reads them, far outside the
# range of real device addresses.
_PLACEHOLDER_ADDRESS = 1_000_000
# The placeholder area the devices on no line are read in (removed again after reading).
_PLACEHOLDER_AREA = 1_000_000
_placeholder_lock = threading.Lock()


@contextmanager
def _read_devices_without_address(
    found: set[str], unassigned: set[str]
) -> Generator[None]:
    """Let xknxproject read the devices without an individual address like the others (it skips
    them, with their parameters, group objects and module instances): each one has a placeholder
    address while it is read, and its id is added to ``found``. The devices on no line
    (``<UnassignedDevices>``) are read so too, on a placeholder line of a placeholder area
    (:data:`_PLACEHOLDER_AREA`); their ids go to ``unassigned`` as well."""
    from xknxproject.loader.project_loader import (
        _TopologyLoader,  # pyright: ignore[reportPrivateUsage]
    )

    original = _TopologyLoader._create_device  # pyright: ignore[reportPrivateUsage]
    original_load = _TopologyLoader.load

    def create(
        self: _TopologyLoader, device_element: ET.Element, line: XMLLine
    ) -> DeviceInstance | None:
        if device_element.get("Address") is not None or not device_element.get("Id"):
            return original(self, device_element, line)
        device_element.set("Address", str(_PLACEHOLDER_ADDRESS + len(found)))
        try:
            device = original(self, device_element, line)
        finally:
            del device_element.attrib["Address"]
        if device is not None:
            found.add(device.identifier)
        return device

    def load(self: _TopologyLoader, topology_element: ET.Element) -> list[XMLArea]:
        areas = original_load(self, topology_element)
        container = topology_element.find("{*}UnassignedDevices")
        if container is None:
            return areas
        area = XMLArea(_PLACEHOLDER_AREA, "", None, [])
        line = XMLLine(0, None, "", "", [], area)
        area.lines.append(line)
        for element in container.findall("{*}DeviceInstance"):
            if element.get("Address") is not None:
                continue
            device = create(self, element, line)
            if device is not None:
                line.devices.append(device)
                unassigned.add(device.identifier)
        if line.devices:
            areas.append(area)
        return areas

    with _placeholder_lock:
        _TopologyLoader._create_device = create  # pyright: ignore[reportPrivateUsage]
        _TopologyLoader.load = load
        try:
            yield
        finally:
            _TopologyLoader._create_device = original  # pyright: ignore[reportPrivateUsage]
            _TopologyLoader.load = original_load


@dataclass
class _WithoutAddress:
    """What :func:`_parse_project` read of the devices without an individual address: their ids
    (``found``), those of them on no line (``unassigned``) and the placeholder address each was
    read with, by id (the building parts name their devices by it)."""

    found: set[str] = field(default_factory=set[str])
    unassigned: set[str] = field(default_factory=set[str])
    placeholders: dict[str, str] = field(default_factory=dict[str, str])


class _ProjectParser(XMLParser):
    """xknxproject's parser without its last step, the project data ``parse()`` returns: the import
    reads the parser's attributes, and building that data takes time with the number of group
    addresses times that of the linked group objects."""

    @override
    def _transform(self) -> KNXProject:
        return cast("KNXProject", {})


def _parse_project(
    contents: Any, language: str | None
) -> tuple[XMLParser, _WithoutAddress, BrokenBuildings]:
    """Parse with xknxproject, the devices without an individual address and those on no line
    included (see :class:`_WithoutAddress`); when that fails, without them, which then come from
    the raw XML only. Of the application programs only the flags are read that the project needs
    (see :mod:`application_flags`). What was broken in the buildings comes with the result (see
    :mod:`broken_buildings`)."""
    read = _WithoutAddress()
    parser = _ProjectParser(contents)
    try:
        with (
            only_flags_read(),
            broken_buildings_read() as broken,
            _read_devices_without_address(read.found, read.unassigned),
        ):
            parser.parse(language)
    except Exception as e:
        if not read.found:
            raise
        logger.warning(
            "could not read the devices without individual address, imported without their "
            "configuration: %s: %s",
            type(e).__name__,
            e,
        )
        parser = _ProjectParser(contents)
        with only_flags_read(), broken_buildings_read() as broken:
            parser.parse(language)
        return parser, _WithoutAddress(), broken
    parser.areas = [a for a in parser.areas if a.address != _PLACEHOLDER_AREA]
    for device in parser.devices:
        if device.identifier in read.found:
            read.placeholders[device.identifier] = device.individual_address
            unaddressed = cast("Any", device)
            unaddressed.address = None
            unaddressed.individual_address = ""
    return parser, read, broken


def _parse(
    source: Path | str, password: str | None, language: str | None
) -> tuple[XMLParser, _RawExtras]:
    with extract(Path(source), password) as contents:
        # populates parser.*
        parser, without_address, broken = _parse_project(contents, language)
        read_without_address = without_address.found
        # xknxproject exposes neither per-device <BinaryData> (where DCAs persist state, e.g. the MDT
        # DALI "DaliGC16-Backup-Store") nor the <ModuleInstances> Arguments/RepeatIndex needed to
        # re-emit module-based devices on export, so read both from the raw installation XML while the
        # archive is still open.
        extras = _read_device_extras(contents)
        # What is missing comes before the details.
        extras.losses[:0] = _best_effort(
            "missing data", lambda: _detect_missing_data(contents), []
        )
        extras.losses.extend(broken.losses())
        _populate_project_metadata(contents, extras)
        extras.project_files = _best_effort(
            "project files", lambda: _capture_project_files(contents), None
        )
        # Those xknxproject read are devices like the others now.
        extras.addressless_devices = {
            key: kept
            for key, devices in extras.addressless_devices.items()
            if (
                kept := [d for d in devices if d.identifier not in read_without_address]
            )
        }
        if extras.addressless_devices:
            _best_effort(
                "products of devices without address",
                lambda: _name_addressless_devices(contents, parser, extras),
                None,
            )
        _best_effort("room uses", lambda: _name_space_usages(contents, parser), None)
        # The devices on no line xknxproject read are devices on no line now; only those it could
        # not read stay captured verbatim.
        extras.unassigned_ids = without_address.unassigned
        extras.placeholder_addresses = without_address.placeholders
        _keep_unread_unassigned(extras)
    logger.info(
        "parsed knxproj '%s': %d devices, %d group addresses, %d w/ binary data, %d w/ modules, %d traces",
        parser.project_info.name,
        len(parser.devices),
        len(parser.group_addresses),
        len(extras.binary_data),
        len(extras.module_args),
        len(extras.traces),
    )
    return parser, extras


def _name_space_usages(contents: Any, parser: XMLParser) -> None:
    """Fill the texts of the room uses ETS 6.4 writes, whose tags xknxproject does not know (see
    :mod:`xknxeditor.proj.space_usage`)."""

    def tagged(spaces: list[XMLSpace]) -> Iterator[XMLSpace]:
        for space in spaces:
            if space.usage_id in LOCATION_USAGES and not space.usage_text:
                yield space
            yield from tagged(space.spaces)

    spaces = list(tagged(parser.spaces))
    if not spaces:
        return
    from xknxproject.loader import KNXMasterLoader

    master, _language = KNXMasterLoader.load(
        knx_proj_contents=contents,
        knx_master_file=contents.root_path / "knx_master.xml",
        language=parser.language_code,
    )
    for space in spaces:
        space.usage_text = master.get_space_usage_name(usage_id(space.usage_id or ""))


def _name_addressless_devices(
    contents: Any, parser: XMLParser, extras: _RawExtras
) -> None:
    """Fill the product and manufacturer names of the devices without an individual address
    from the project's hardware data, as xknxproject does for the other devices."""
    from xknxproject.loader.hardware_loader import HardwareLoader

    products: dict[str, Any] = {}
    for hardware_file in HardwareLoader.get_hardware_files(project_contents=contents):
        found, _programs = HardwareLoader.load(
            hardware_file=hardware_file, language_code=parser.language_code
        )
        products.update(found)
    manufacturers = {
        d.manufacturer: d.manufacturer_name for d in parser.devices if d.manufacturer
    }
    for devices in extras.addressless_devices.values():
        for device in devices:
            device.manufacturer_name = manufacturers.get(
                device.product_ref.split("_", 1)[0], ""
            )
            product = products.get(device.product_ref)
            if product is not None:
                device.product_name = product.text
                device.hardware_name = product.hardware_name
                device.order_number = product.order_number


def _read_device_extras(contents: _ProjectContents) -> _RawExtras:
    """Extract from the raw ``0.xml`` what xknxproject drops: per-device ``<BinaryData>``,
    ``<ModuleInstances>``, ``<GroupObjectTree>`` and ``<AdditionalAddresses>``, plus the coupler
    routing data (``AdditionalGroupAddresses`` pass-through and ``Unfiltered`` flags on the
    group-address tree).

    ``contents`` is xknxproject's ``KNXProjContents``; ``open_project_0`` yields the installation
    XML. Best-effort: any parse failure leaves the result empty rather than aborting the import.
    """
    extras = _RawExtras()
    try:
        with contents.open_project_0() as handle:
            root = ET.parse(handle).getroot()
    except Exception as e:  # these extras are optional; never fail the import for them
        logger.debug("could not read raw 0.xml for device extras: %s", e)
        return extras
    # Namespace-agnostic: match on the local tag name so we don't depend on the schema version.
    device_count = 0
    for device in root.iter():
        if _localname(device.tag) != "DeviceInstance":
            continue
        device_id = device.get("Id")
        if not device_id:
            continue
        device_count += 1
        # Best-effort per device: a single malformed device's optional extras must not abort the
        # whole import (which would leave an empty project); the device itself is still built from
        # the parser's data.
        try:
            _read_one_device_extras(device, device_id, contents, extras)
        except Exception as e:
            extras.incomplete_devices.append(device_id)
            logger.warning(
                "could not read raw extras for device %s; import continues without them: %s: %s",
                device_id,
                type(e).__name__,
                e,
            )
    extras.counts = _best_effort("numbers", lambda: count_in_file(root), {})
    extras.unassigned_devices = _best_effort(
        "unassigned devices", lambda: _read_unassigned_devices(root), []
    )
    installation = next(
        (e for e in root.iter() if _localname(e.tag) == "Installation"), None
    )
    if installation is not None:
        extras.installation_name = installation.get("Name") or ""
        extras.installation_default_line = installation.get("DefaultLine") or ""
        extras.installation_extra_attributes = {
            name: value
            for name in schema_attributes.INSTALLATION
            if (value := installation.get(name)) is not None
        }
        extras.installation_p2p_links = _read_named_subtree(installation, "P2PLinks")
    _best_effort("coupler extras", lambda: _read_coupler_extras(root, extras), None)
    _best_effort("locations extras", lambda: _read_locations_extras(root, extras), None)
    extras.trades = _best_effort("trades", lambda: _read_trades(root), [])
    extras.completion_status = _best_effort(
        "completion status", lambda: _read_completion_status(root), {}
    )
    extras.losses = _best_effort(
        "import losses", lambda: _detect_import_losses(root, extras), []
    )
    logger.debug("read raw device extras for %d device instances", device_count)
    return extras


def _device_extra_attributes(device: ET.Element) -> dict[str, str]:
    """Every ``<DeviceInstance>`` attribute the export does not emit from a dedicated column,
    captured verbatim. Keeping the unmodelled attributes (e.g. ``CheckSums``, ``LoadedImage``,
    ``IsActivityCalculated``, ``LastUsedAPDULength``) lets them survive a round-trip instead of
    being dropped. ``@Comment`` is excluded here (captured separately as the device comment)."""
    return {k: v for k, v in device.attrib.items() if k not in _DEVICE_MANAGED_ATTRS}


def _read_one_device_extras(
    device: ET.Element, device_id: str, contents: _ProjectContents, extras: _RawExtras
) -> None:
    """Collect one ``<DeviceInstance>``'s optional raw-XML extras into ``extras`` (keyed by id).

    Every field here is enrichment xknxproject drops; wrapped per device by the caller so one bad
    device never aborts the import.
    """
    extras.loaded_parts[device_id] = _read_loaded_parts(device)
    binary = _read_binary_data(device, device_id, contents)
    if binary:
        extras.binary_data[device_id] = binary
    modules = _read_module_args(device)
    if modules:
        extras.module_args[device_id] = modules
    tree = _read_group_object_tree(device)
    if tree:
        extras.group_object_trees[device_id] = tree
    ip_config = _read_ip_config(device)
    if ip_config is not None:
        extras.ip_config[device_id] = ip_config
    additional = _read_additional_addresses(device)
    if additional:
        extras.additional_addresses[device_id] = additional
    comment = device.get("Comment")
    if comment:
        extras.device_comment[device_id] = comment
    if hints := device.get("InstallationHints"):
        extras.device_installation_hints[device_id] = hints
    extra = _device_extra_attributes(device)
    if extra:
        extras.device_extra_attributes[device_id] = extra
    coir_overrides = _read_com_object_text_overrides(device)
    if coir_overrides:
        by_key: dict[tuple[str, str | None], _CoirOverride] = {}
        for key, text_override in coir_overrides:
            if key in by_key:
                logger.warning(
                    "duplicate ComObjectInstanceRef %s on device %s; keeping the last override",
                    key,
                    device_id,
                )
            by_key[key] = text_override
        extras.com_object_text_overrides[device_id] = by_key
    param_overrides = {
        rid: attrs
        for pir in device.iter()
        if _localname(pir.tag) == "ParameterInstanceRef" and (rid := pir.get("RefId"))
        if (
            attrs := {
                k: v
                for k in ("CustomizedText", "GrantUseByCustomer")
                if (v := pir.get(k)) is not None
            }
        )
    }
    if param_overrides:
        extras.param_instance_overrides[device_id] = param_overrides
    subtrees = {
        name: xml
        for name in ("ChannelInstances", "Security", "BusInterfaces", "RfFastAckSlots")
        if (xml := _read_named_subtree(device, name))
    }
    if subtrees:
        extras.device_subtrees[device_id] = subtrees


def _int_attr(elem: ET.Element, name: str) -> int | None:
    """The named attribute parsed as an int, or ``None`` when absent or non-numeric."""
    value = elem.get(name)
    if value is None:
        return None
    try:
        return int(value)
    except ValueError:
        return None


def _is_true(value: str | None) -> bool:
    """XML-schema boolean truthiness (``"true"``/``"1"``)."""
    return value is not None and value.strip().lower() in ("true", "1")


def _read_additional_addresses(device: ET.Element) -> list[_AddrEntry]:
    """The device's ``<AdditionalAddresses>/<Address>`` entries (extra individual addresses).

    The octet is ``@Address`` when present (project/12+), else the element's text (project/10
    and /11); an entry without a valid number stays address-less.
    """
    for child in device:
        if _localname(child.tag) != "AdditionalAddresses":
            continue
        return [
            _AddrEntry(
                address=_additional_address(addr),
                name=addr.get("Name", "") or "",
                description=addr.get("Description", "") or "",
                comment=addr.get("Comment", "") or "",
            )
            for addr in child
            if _localname(addr.tag) == "Address"
        ]
    return []


def _additional_address(addr: ET.Element) -> int | None:
    """The octet of an ``<Address>`` entry: ``@Address`` if present, else its text."""
    try:
        return int(addr.get("Address", addr.text or ""))
    except ValueError:
        return None


def _read_ip_config(device: ET.Element) -> dict[str, str] | None:
    """The device's ``<IPConfig>`` attributes (IP interface/router config), or ``None`` if absent.

    ``IPConfig_t`` carries only attributes (Assign, IPAddress, SubnetMask, DefaultGateway,
    MACAddress) and no children, so the local-name attribute dict is a lossless capture that the
    exporter re-emits verbatim. xknxproject does not surface it.
    """
    for child in device:
        if _localname(child.tag) == "IPConfig":
            return {_localname(k): v for k, v in child.attrib.items()}
    return None


def _read_aga_addresses(parent: ET.Element) -> list[int]:
    """The ``<AdditionalGroupAddresses>/<GroupAddress @Address>`` values directly under ``parent``."""
    out: list[int] = []
    for child in parent:
        if _localname(child.tag) != "AdditionalGroupAddresses":
            continue
        for ga in child:
            if _localname(ga.tag) != "GroupAddress":
                continue
            addr = _int_attr(ga, "Address")
            if addr is not None:
                out.append(addr)
    return out


def _bus_access(container: ET.Element) -> dict[str, str] | None:
    """The attributes of ``container``'s own ``<BusAccess>`` child (the bus access last used for a
    line or segment), or None when it has none."""
    for child in container:
        if _localname(child.tag) == "BusAccess":
            return dict(child.attrib)
    return None


def _read_coupler_extras(root: ET.Element, extras: _RawExtras) -> None:
    """Read the topology data xknxproject drops from ``root``: per-line ``AdditionalGroupAddresses``
    pass-through (on the Segment in project/22+23, on the Line in 14+20), the ``Unfiltered`` flags on
    the group-address tree, plus the descriptive metadata it also omits — Area/Line ``@Comment``,
    GroupRange ``@Description`` and the group-address ``Central`` flag."""
    for area in root.iter():
        if _localname(area.tag) != "Area":
            continue
        a_addr = _int_attr(area, "Address")
        if a_addr is not None:
            extras.area_identity.setdefault(a_addr, _identity(area))
        if a_addr is not None and (a_comment := area.get("Comment")):
            extras.area_comment[a_addr] = a_comment
        for line in area:
            if _localname(line.tag) != "Line":
                continue
            l_addr = _int_attr(line, "Address")
            if a_addr is not None and l_addr is not None:
                extras.line_identity.setdefault((a_addr, l_addr), _identity(line))
            if (
                a_addr is not None
                and l_addr is not None
                and (l_comment := line.get("Comment"))
            ):
                extras.line_comment[(a_addr, l_addr)] = l_comment
            addrs = _read_aga_addresses(line)
            # ``DomainAddress`` (RF/PL) sits on the Line in project/14+20 and on the Segment in
            # project/22+23; xknxproject drops it either way. Prefer the Segment value when present.
            domain = _int_attr(line, "DomainAddress")
            line_bus_access = _bus_access(line)
            if line_bus_access and a_addr is not None and l_addr is not None:
                extras.line_bus_access[(a_addr, l_addr)] = line_bus_access
            seg_descs: list[_SegmentDesc] = []
            for seg in line:
                if _localname(seg.tag) == "Segment":
                    seg_addrs = _read_aga_addresses(seg)
                    addrs.extend(seg_addrs)  # per-line union for the download consumer
                    seg_domain = _int_attr(seg, "DomainAddress")
                    if seg_domain is not None:
                        domain = seg_domain
                    device_ids = tuple(
                        did
                        for d in seg.iter()
                        if _localname(d.tag) == "DeviceInstance"
                        and (did := d.get("Id"))
                    )
                    seg_descs.append(
                        _SegmentDesc(
                            number=_int_attr(seg, "Number") or 0,
                            medium_type_ref=seg.get("MediumTypeRefId"),
                            domain_address=seg_domain,
                            device_ids=device_ids,
                            additional_group_addresses=tuple(seg_addrs),
                            master_salt=seg.get("MasterSalt"),
                            bus_access=_bus_access(seg),
                            identity=_identity(seg),
                            name=seg.get("Name") or "",
                            description=seg.get("Description") or "",
                            comment=seg.get("Comment") or "",
                        )
                    )
            if seg_descs and a_addr is not None and l_addr is not None:
                extras.segments[(a_addr, l_addr)] = seg_descs
            addressless = [
                device
                for d in line.iter()
                if _localname(d.tag) == "DeviceInstance"
                and (device := _addressless_device(d)) is not None
            ]
            if addressless and a_addr is not None and l_addr is not None:
                extras.addressless_devices[(a_addr, l_addr)] = addressless
            if domain is not None and a_addr is not None and l_addr is not None:
                extras.domain_address[(a_addr, l_addr)] = domain
            if addrs and a_addr is not None and l_addr is not None:
                extras.line_pass_through[(a_addr, l_addr)] = addrs
    for elem in root.iter():
        name = _localname(elem.tag)
        if name == "GroupRange":
            start, end = _int_attr(elem, "RangeStart"), _int_attr(elem, "RangeEnd")
            if start is not None and end is not None:
                extras.grouprange_identity.setdefault((start, end), []).append(
                    _identity(elem)
                )
                if _is_true(elem.get("Unfiltered")):
                    extras.unfiltered_ranges.add((start, end))
                if security := elem.get("Security"):
                    extras.grouprange_security[(start, end)] = security
                if description := elem.get("Description"):
                    extras.grouprange_description[(start, end)] = description
                if comment := elem.get("Comment"):
                    extras.grouprange_comment[(start, end)] = comment
        elif name == "GroupAddress":
            addr = _int_attr(elem, "Address")
            if addr is not None:
                if _is_true(elem.get("Unfiltered")):
                    extras.unfiltered_ga.add(addr)
                if _is_true(elem.get("Central")):
                    extras.central_ga.add(addr)
                if _is_true(elem.get("Global")):
                    extras.global_ga.add(addr)
                if comment := elem.get("Comment"):
                    extras.ga_comment[addr] = comment
                security = {
                    k: v
                    for k in ("Security", "Key", "Context")
                    if (v := elem.get(k)) is not None
                }
                if security:
                    extras.ga_security[addr] = security


def _detect_import_losses(root: ET.Element, extras: _RawExtras) -> list[ImportLoss]:
    """Detect, from the raw ``0.xml``, data classes ETS carries that our store cannot fully
    represent, so the user can be told what a round-trip export will merge or drop. Best-effort and
    read-only; the dropped-duplicate-line loss is added later during topology construction."""
    losses: list[ImportLoss] = []

    installations = [e for e in root.iter() if _localname(e.tag) == "Installation"]
    if len(installations) > 1:
        losses.append(ImportLoss(MULTIPLE_INSTALLATIONS, len(installations), detail=""))

    # <UnassignedDevices> (devices not placed on a line) are preserved verbatim through import/export
    # (see Installation.unassigned_devices_xml), but the editor cannot yet show or edit them, so note
    # their presence for the user. Per-device <IPConfig> round-trips verbatim (Device.ip_config) and
    # is not reported.
    if extras.unassigned_devices:
        losses.append(
            ImportLoss(UNASSIGNED_DEVICES, len(extras.unassigned_devices), detail="")
        )

    # Per-instance com-object overrides (@Text/@FunctionText/@Description) are now preserved through
    # import/export (see _build_com_object), so they are no longer a loss and not reported here.

    multi_segment_lines = sum(1 for segs in extras.segments.values() if len(segs) > 1)
    if multi_segment_lines:
        losses.append(ImportLoss(MULTI_SEGMENT, multi_segment_lines, detail=""))

    return losses


# The XML files of an archive the catalog reads a manufacturer's products from.
_PRODUCT_XML = re.compile(r"M-[^/]+/(Hardware|Catalog|M-[^/]+_A-[^/]+)\.xml")


def _newer_schema(stream: IO[bytes]) -> int | None:
    """The project schema of the XML document ``stream`` when it is newer than the editor knows,
    else None. Reads only the start of the document."""
    with stream:
        try:
            schema = int(detect_version(stream.read(2000)))
        except VersionError:
            return None
    return schema if schema > NEWEST_SCHEMA else None


def _detect_missing_data(contents: _ProjectContents) -> list[ImportLoss]:
    """Whole parts of the archive the import cannot read: a project or product data in a newer
    schema than the editor knows, and further installations in files of their own."""
    losses: list[ImportLoss] = []
    root = contents.root
    master = _newer_schema(root.open("knx_master.xml"))
    project = max(master or 0, _newer_schema(contents.open_project_0()) or 0)
    if project:
        losses.append(ImportLoss(NEWER_PROJECT_SCHEMA, 1, detail=str(project)))

    names = [name for name in root.namelist() if _PRODUCT_XML.fullmatch(name)]
    schemas = [schema for name in names if (schema := _newer_schema(root.open(name)))]
    if names and master:
        # The catalog reads the master data with the products: without it, it takes none of them.
        schemas.append(master)
    if schemas:
        losses.append(
            ImportLoss(NEWER_PRODUCT_SCHEMA, len(schemas), detail=str(max(schemas)))
        )

    installations = sorted(
        (
            file.name
            for file in contents.project_path.iterdir()
            if _INSTALLATION_FILE.fullmatch(file.name) and file.name.lower() != "0.xml"
        ),
        key=lambda name: int(name.split(".")[0]),
    )
    if installations:
        losses.append(
            ImportLoss(
                SKIPPED_INSTALLATIONS,
                len(installations),
                detail=", ".join(installations),
            )
        )
    return losses


# The element of a building part: ``BuildingPart`` up to project/13 (before ETS 5.6).
_SPACE_ELEMENTS = frozenset({"Space", "BuildingPart"})


def _read_locations_extras(root: ET.Element, extras: _RawExtras) -> None:
    """Read the descriptive metadata xknxproject drops from the Locations tree: each ``Space``
    ``@Comment`` (keyed by ``@Id``) and each ``Function`` ``@Comment``/``@Description``, with
    the ``@Context`` of its group addresses.

    Space metadata keys by the raw ``@Id`` because xknxproject exposes ``XMLSpace.identifier``
    verbatim. Function metadata must key by the *stripped* identifier: xknxproject derives
    ``XMLFunction.identifier`` as ``Id.split("_", 1)[1]`` (dropping the leading project-prefix
    segment), and the builder looks these up by that identifier, so a full-``@Id`` key would never
    match and the comment/description would be silently lost on import."""
    for elem in root.iter():
        name = _localname(elem.tag)
        if name in _SPACE_ELEMENTS:
            sid = elem.get("Id")
            if sid and (comment := elem.get("Comment")):
                extras.space_comment[sid] = comment
            scalars = {k: v for k in ("DefaultLine", "Context") if (v := elem.get(k))}
            if sid and scalars:
                extras.space_extra[sid] = scalars
        elif name == "Function":
            fid = elem.get("Id")
            comment = elem.get("Comment") or ""
            description = elem.get("Description") or ""
            if not fid:
                continue
            key = fid.split("_", 1)[1] if "_" in fid else fid
            if comment or description:
                extras.function_meta[key] = (comment, description)
            scalars = {
                k: v
                for k in ("Implements", "Number", "DefaultGroupRange", "Context")
                if (v := elem.get(k))
            }
            if scalars:
                extras.function_extra[key] = scalars
            # By the reference's own @Id, which xknxproject keeps as it is: a function can refer
            # to the same group address more than once.
            extras.function_ga_context.update(
                (ref_id, context)
                for ref in elem.iter()
                if _localname(ref.tag) == "GroupAddressRef"
                and (ref_id := ref.get("Id"))
                and (context := ref.get("Context"))
            )


_STATUS_ELEMENTS = _SPACE_ELEMENTS | {
    "Area",
    "Line",
    "Segment",
    "DeviceInstance",
    "Function",
}


def _read_completion_status(root: ET.Element) -> dict[str, str]:
    """The ``@CompletionStatus`` ("Status") of every topology and building element that has one,
    keyed by its ``@Id`` (xknxproject drops it); a function by its id without the project prefix,
    as xknxproject identifies it (see :func:`_read_locations_extras`). Trades read theirs with the
    trade tree, the project information its own."""
    found: dict[str, str] = {}
    for elem in root.iter():
        name = _localname(elem.tag)
        element_id = elem.get("Id")
        status = elem.get("CompletionStatus")
        if name not in _STATUS_ELEMENTS or not element_id or status is None:
            continue
        if status not in COMPLETION_STATUSES:
            continue
        if name == "Function" and "_" in element_id:
            element_id = element_id.split("_", 1)[1]
        found[element_id] = status
    return found


def _read_trades(root: ET.Element) -> list[_TradeEntry]:
    """Read the Installation ``<Trades>`` tree (Gewerke) from the raw XML: xknxproject's trades
    lack the comment, completion status and context and the references to devices it did not
    read (those on no line).

    Only the first ``<Trades>`` container is read; each ``Trade`` keeps its nested trades and the
    ``@RefId`` of every ``DeviceInstanceRef`` so the tree round-trips on export."""
    container = next((e for e in root.iter() if _localname(e.tag) == "Trades"), None)
    if container is None:
        return []
    return [
        _read_trade(child) for child in container if _localname(child.tag) == "Trade"
    ]


def _read_trade(elem: ET.Element) -> _TradeEntry:
    device_ids = [
        ref
        for child in elem
        if _localname(child.tag) == "DeviceInstanceRef" and (ref := child.get("RefId"))
    ]
    children = [
        _read_trade(child) for child in elem if _localname(child.tag) == "Trade"
    ]
    return _TradeEntry(
        name=elem.get("Name") or "",
        number=elem.get("Number") or "",
        comment=elem.get("Comment") or "",
        description=elem.get("Description") or "",
        completion_status=elem.get("CompletionStatus") or "",
        context=elem.get("Context") or "",
        device_ids=device_ids,
        children=children,
        puid=_int_attr(elem, "Puid"),
        identifier=elem.get("Id") or "",
    )


def _strip_ns(elem: ET.Element) -> ET.Element:
    """A deep copy of ``elem`` with every tag and attribute reduced to its local name.

    The raw ``.knxproj`` carries the schema namespace on every element; storing the local-name-only
    form keeps the captured tree independent of the source schema so the exporter can re-emit it
    under whatever target namespace it writes.
    """
    out = ET.Element(_localname(elem.tag))
    for key, value in elem.attrib.items():
        out.set(_localname(key), value)
    for child in elem:
        out.append(_strip_ns(child))
    return out


def _read_group_object_tree(device: ET.Element) -> str:
    """The device's ``<GroupObjectTree>`` as a namespace-stripped XML string, or ``""`` if absent.

    xknxproject keeps only the nodes listing objects, with neither the objects listed directly
    under the device nor attributes other than the type, id, text and objects (see issue #14), so
    capture the whole subtree verbatim for a lossless re-export. The
    referenced ids (com-object instance refs, channel ids, module-instance segments) round-trip
    unchanged, so the exporter can re-emit the tree as-is.
    """
    return _read_named_subtree(device, "GroupObjectTree")


def _read_named_subtree(device: ET.Element, localname: str) -> str:
    """A device's first ``<localname>`` child as a namespace-stripped XML string, or ``""``."""
    for child in device:
        if _localname(child.tag) == localname:
            return ET.tostring(_strip_ns(child), encoding="unicode")
    return ""


def _keep_unread_unassigned(extras: _RawExtras) -> None:
    """Keep only the devices on no line xknxproject could not read as captured XML (the others
    are imported as devices on no line), and count only those in the import notes."""
    kept: list[str] = []
    for raw in extras.unassigned_devices:
        try:
            identifier = ET.fromstring(raw).get("Id", "")
        except ET.ParseError:
            identifier = ""
        if identifier not in extras.unassigned_ids:
            kept.append(raw)
    extras.unassigned_devices = kept
    extras.losses = [
        loss for loss in extras.losses if loss.code != UNASSIGNED_DEVICES
    ] + ([ImportLoss(UNASSIGNED_DEVICES, len(kept), detail="")] if kept else [])


def _read_unassigned_devices(root: ET.Element) -> list[str]:
    """The ``<Topology>/<UnassignedDevices>`` devices as namespace-stripped ``<DeviceInstance>`` XML
    strings, in document order (empty when there is no such container).

    Devices that are not yet placed on a line are kept here. xknxproject does not expose them (they
    are absent from ``parser.areas``), and they have no line/segment to attach to, so the whole
    subtree is captured verbatim for a lossless re-export as opaque provenance.
    """
    container = next(
        (e for e in root.iter() if _localname(e.tag) == "UnassignedDevices"), None
    )
    if container is None:
        return []
    return [
        ET.tostring(_strip_ns(child), encoding="unicode")
        for child in container
        if _localname(child.tag) == "DeviceInstance"
    ]


@dataclass
class _CoirOverride:
    """Per-instance ComObjectInstanceRef overrides captured from the raw XML (``None`` = inherit)."""

    text: str | None = None
    function_text: str | None = None
    description: str | None = None
    priority: str | None = None
    datapoint_type: str | None = None
    acknowledges: str | None = None
    # Raw per-instance flag OVERRIDES (``None`` = inherit the application default). Distinct from the
    # effective flags xknxproject resolves (those stay on ComObject for the device download); these
    # drive a faithful, override-only export.
    read_flag: bool | None = None
    write_flag: bool | None = None
    communication_flag: bool | None = None
    transmit_flag: bool | None = None
    update_flag: bool | None = None
    read_on_init_flag: bool | None = None


def _read_com_object_text_overrides(
    device: ET.Element,
) -> list[tuple[tuple[str, str | None], _CoirOverride]]:
    """Per-instance overrides from each ``<ComObjectInstanceRef>``, keyed by ``(RefId, ChannelId)``.

    xknxproject backfills ``@Text``/``@FunctionText`` (and resolves flags) from the application-program
    default after parsing, so the raw XML is the only place the genuine user override survives. The
    non-text instance attributes ``@Priority``/``@DatapointType``/``@Acknowledges`` are not surfaced at
    all. Up to project/14 the acknowledgement marks sit on the ``<Send>`` and ``<Receive>`` links of
    the direct ``<Connectors>`` child; they are stored as ``@Acknowledges`` is from project/20 on.
    Yields only refs carrying at least one of the captured attributes; an absent attribute stays
    ``None`` (inherit the app default).

    Keyed by ``(@RefId, @ChannelId)``, not the optional ``@Id``: ETS 6 omits ``@Id`` entirely, and a
    channel-replicated object carries the same ``@RefId`` once per ``@ChannelId``."""
    result: list[tuple[tuple[str, str | None], _CoirOverride]] = []
    for elem in device.iter():
        if _localname(elem.tag) != "ComObjectInstanceRef":
            continue
        ref_id = elem.get("RefId")
        if not ref_id:
            continue
        acknowledges = elem.get("Acknowledges")
        if acknowledges is None:
            acknowledges = _connector_acknowledges(elem)
        override = _CoirOverride(
            text=elem.get("Text"),
            function_text=elem.get("FunctionText"),
            description=elem.get("Description"),
            priority=elem.get("Priority"),
            datapoint_type=elem.get("DatapointType"),
            acknowledges=acknowledges,
            read_flag=_enable_flag(elem.get("ReadFlag")),
            write_flag=_enable_flag(elem.get("WriteFlag")),
            communication_flag=_enable_flag(elem.get("CommunicationFlag")),
            transmit_flag=_enable_flag(elem.get("TransmitFlag")),
            update_flag=_enable_flag(elem.get("UpdateFlag")),
            read_on_init_flag=_enable_flag(elem.get("ReadOnInitFlag")),
        )
        if override != _CoirOverride():
            result.append(((ref_id, elem.get("ChannelId")), override))
    return result


def _connector_acknowledges(elem: ET.Element) -> str | None:
    """Acknowledged group-address tokens of the direct ``<Connectors>`` child (project/14)."""
    return (
        " ".join(
            ref_id.rsplit("_", 1)[-1]
            for connectors in elem
            if _localname(connectors.tag) == "Connectors"
            for child in connectors
            if _localname(child.tag) in ("Send", "Receive")
            if _is_true(child.get("Acknowledge"))
            if (ref_id := child.get("GroupAddressRefId"))
        )
        or None
    )


def _enable_flag(value: str | None) -> bool | None:
    """Parse a raw ``Enable_t`` attribute (``"Enabled"``/``"Disabled"``) to bool; ``None`` if absent."""
    if value is None:
        return None
    return value == "Enabled"


# ProjectInformation child collections xknxproject drops, round-tripped verbatim. ProjectTraces is
# modelled separately.
_PROJECT_INFO_SUBTREES = ("Tags", "HistoryEntries", "ToDoItems", "DeviceCertificates")
# Project-level (not ProjectInformation) child collections xknxproject drops, round-tripped verbatim
# from project.xml. ``UserFiles`` references attached files by name; the element is re-emitted as-is.
_PROJECT_SUBTREES = ("UserFiles", "AddinData")


def _populate_project_metadata(contents: _ProjectContents, extras: _RawExtras) -> None:
    project_root = _best_effort(
        "project metadata XML", lambda: _read_project_xml(contents), None
    )
    (
        extras.project_comment,
        extras.traces,
        extras.project_extra_attributes,
        extras.project_info_subtrees,
        extras.project_subtrees,
    ) = _best_effort(
        "project metadata",
        lambda: _read_project_meta(project_root),
        ("", [], {}, {}, {}),
    )
    extras.losses.extend(
        _best_effort(
            "device certificates",
            lambda: _unusable_certificates(
                extras.project_info_subtrees.get("DeviceCertificates")
            ),
            [],
        )
    )
    extras.source_project_id, extras.last_used_puid = _best_effort(
        "project identity", lambda: _read_project_identity(project_root), ("", None)
    )


def _unusable_certificates(raw: str | None) -> list[ImportLoss]:
    """A note with the serial numbers of the device certificates that cannot be used."""
    if not raw:
        return []
    serials: list[str] = []
    for entry in ET.fromstring(raw).iter("DeviceCertificate"):
        serial = entry.get("SerialNumber", "")
        try:
            parse_certificate(serial, entry.get("FDSK", ""))
        except InvalidFdskError:
            serials.append(_serial_number_text(serial))
    if not serials:
        return []
    return [ImportLoss(UNUSABLE_CERTIFICATES, len(serials), ", ".join(serials))]


def _serial_number_text(stored: str) -> str:
    """A stored serial number as devices show it, ``MMMM:SSSSSSSS``. One that is not valid is told
    as it is stored, but "?" when it is long enough to be a key in the wrong place."""
    try:
        data = base64.b64decode(stored, validate=True)
    except ValueError:
        data = b""
    if len(data) == 6:
        text = data.hex().upper()
        return f"{text[:4]}:{text[4:]}"
    return stored if 0 < len(stored) <= 12 else "?"


def _read_project_xml(contents: _ProjectContents) -> ET.Element | None:
    raw = _read_project_file(contents, "project.xml")
    if raw is None:  # ETS 4 (up to project/11) names it so
        raw = _read_project_file(contents, "Project.xml")
    return ET.fromstring(raw) if raw is not None else None


def _read_project_identity(root: ET.Element | None) -> tuple[str, int | None]:
    """The source project's ``Project/@Id`` and ``ProjectInformation/@LastUsedPuid`` from the raw
    ``project.xml``, so an export keeps the project's id and numbers new elements after its last
    Puid. ``("", None)`` when absent."""
    if root is None:
        return "", None
    project_id = ""
    last_used: int | None = None
    for elem in root.iter():
        name = _localname(elem.tag)
        if name == "Project" and not project_id:
            project_id = elem.get("Id", "")
        elif name == "ProjectInformation":
            last_used = _int_attr(elem, "LastUsedPuid")
            break
    return project_id, last_used


def _read_project_meta(
    root: ET.Element | None,
) -> tuple[str, list[_TraceEntry], dict[str, str], dict[str, str], dict[str, str]]:
    """The ``ProjectInformation`` ``@Comment`` (+ extra attributes), every
    ``ProjectTraces/ProjectTrace`` and the verbatim child collections from the raw ``project.xml``.

    Returns ``(comment, traces, info_attributes, info_subtrees, project_subtrees)``. xknxproject
    surfaces none of these, so read them from the raw project metadata while the archive is open.
    Best-effort: any failure yields all-empty rather than aborting the import. The trace ``Comment``
    is kept verbatim (stored encrypted); order follows the document.
    """
    if root is None:
        return "", [], {}, {}, {}
    comment = ""
    extra: dict[str, str] = {}
    subtrees: dict[str, str] = {}
    for elem in root.iter():
        if _localname(elem.tag) == "ProjectInformation":
            comment = elem.get("Comment") or ""
            extra = {
                k: v
                for k in schema_attributes.PROJECT_INFORMATION
                if (v := elem.get(k)) is not None
            }
            subtrees = {
                name: xml
                for name in _PROJECT_INFO_SUBTREES
                if (xml := _read_named_subtree(elem, name))
            }
            break
    project_subtrees: dict[str, str] = {}
    for elem in root.iter():
        if _localname(elem.tag) == "Project":
            project_subtrees = {
                name: xml
                for name in _PROJECT_SUBTREES
                if (xml := _read_named_subtree(elem, name))
            }
            break
    traces: list[_TraceEntry] = []
    for elem in root.iter():
        if _localname(elem.tag) != "ProjectTrace":
            continue
        traces.append(
            _TraceEntry(
                date=elem.get("Date") or "",
                user_name=elem.get("UserName") or "",
                comment=elem.get("Comment") or "",
            )
        )
    return comment, traces, extra, subtrees, project_subtrees


def _read_binary_data(
    device: ET.Element, device_id: str, contents: _ProjectContents
) -> list[_BinaryEntry]:
    """Every ``<BinaryData>`` entry on ``device`` with its payload.

    ETS stores the payload in ``P-XXXX/BinaryData/{Id}.dat`` (raw bytes), with the ``0.xml`` element
    carrying only metadata. Older/other writers may inline it as ``<Data>`` base64 — read that too.
    """
    entries: list[_BinaryEntry] = []
    for elem in device.iter():
        if _localname(elem.tag) != "BinaryData":
            continue
        name = elem.get("Name")
        entry_id = elem.get("Id")
        if name is None and entry_id is None:
            continue  # the wrapper element carries neither; only the entries do
        data = _binary_payload(elem, entry_id, contents)
        entries.append(
            _BinaryEntry(
                name=name or "",
                data=data,
                ref_id=elem.get("RefId") or "",
                # Copy flag: "DoNotCopy" (project/23) or "AutoCopy" (project/20; same meaning).
                do_not_copy=_is_true(elem.get("DoNotCopy") or elem.get("AutoCopy")),
            )
        )
    return entries


def _binary_payload(
    elem: ET.Element, entry_id: str | None, contents: _ProjectContents
) -> bytes:
    """The raw bytes for a ``<BinaryData>``: its external ``.dat`` file (authoritative in ETS 6.4),
    falling back to an inline ``<Data>`` (legacy/other writers)."""
    if entry_id:
        raw = _read_project_file(contents, f"BinaryData/{entry_id}.dat")
        if raw is not None:
            return raw
    data_elem = next((c for c in elem if _localname(c.tag) == "Data"), None)
    if data_elem is not None and data_elem.text:
        try:
            return base64.b64decode(data_elem.text)
        except (ValueError, TypeError):
            logger.debug("skipping malformed inline BinaryData Data on %s", entry_id)
    return b""  # a RefId-only entry (content borrowed from the application program) has no file


# The files of the installations in the project folder; only ``0.xml`` is read.
_INSTALLATION_FILE = re.compile(r"(?i)\d+\.xml")
# Project folder files the export writes itself.
_GENERATED_PROJECT_FILE = re.compile(rf"{_INSTALLATION_FILE.pattern}|project\.xml")


def _project_folder_files(folder: Traversable, prefix: str = "") -> Iterator[str]:
    """The relative paths of the files in ``folder`` and its subfolders, in archive order per
    folder. The top-level ``BinaryData`` folder (in any case; the export writes it) is skipped."""
    for child in folder.iterdir():
        rel = f"{prefix}{child.name}"
        if child.is_file():
            yield rel
        elif rel.lower() != "binarydata":
            yield from _project_folder_files(child, f"{rel}/")


def _capture_project_files(contents: _ProjectContents) -> bytes | None:
    """The project folder's files the export does not generate, as a ZIP blob; None if none."""
    folder = contents.project_path
    files = [
        (rel, (folder / rel).read_bytes())
        for rel in safe_members(_project_folder_files(folder), "the project folder")
        if not _GENERATED_PROJECT_FILE.fullmatch(rel)
    ]
    if not files:
        return None
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as out:
        for rel, data in files:
            out.writestr(rel, data)
    return buffer.getvalue()


def _read_project_file(contents: _ProjectContents, relpath: str) -> bytes | None:
    """Read a file from the project folder of the (possibly encrypted) archive; None if absent.

    Uses xknxproject's project folder of the already-opened archive, so encrypted projects work
    too. Best-effort: any failure returns None rather than aborting the import.
    """
    try:
        return (contents.project_path / relpath).read_bytes()
    except (KeyError, OSError, RuntimeError):
        return None


def _read_module_args(device: ET.Element) -> ModuleArgs:
    """The ``RepeatIndex`` + ``<Arguments>`` of every ``<ModuleInstance>``, keyed by its ``@Id``."""
    result: ModuleArgs = {}
    for mi in device.iter():
        if _localname(mi.tag) != "ModuleInstance":
            continue
        mi_id = mi.get("Id")
        if not mi_id:
            continue
        args = [
            {"ref_id": ref, "value": arg.get("Value", "")}
            for arg in mi.iter()
            if _localname(arg.tag) == "Argument" and (ref := arg.get("RefId"))
        ]
        result[mi_id] = (mi.get("RepeatIndex", ""), args)
    return result


def _localname(tag: str) -> str:
    """The local part of a possibly namespaced ElementTree tag (``{ns}Name`` -> ``Name``)."""
    return tag.rsplit("}", 1)[-1]


def _build(
    session: Session,
    parser: XMLParser,
    pid: str,
    extras: _RawExtras,
) -> None:
    """Add the project to ``session``, without the large files of the archive: the caller stores them
    after the last other change of the project's row."""
    # Raw parser inventory at INFO (not DEBUG) so a default remote log shows what xknxproject
    # handed us. parser.devices is the flat concatenation of every line's devices across all areas
    # (topology-derived: it excludes <UnassignedDevices> and any device xknxproject itself dropped,
    # e.g. one without an individual address). Comparing it to the built device count below isolates
    # losses our importer adds (duplicate-line drops, per-device build failures) from what xknxproject
    # delivered. A 0 here means xknxproject placed no device on any line, which can be an empty
    # topology, an all-unassigned project, or an upstream parse issue, not necessarily an empty file.
    logger.info(
        "import parsed archive: %d devices, %d areas, %d group addresses, %d spaces, %d functions",
        len(parser.devices),
        len(parser.areas),
        len(parser.group_addresses),
        len(parser.spaces),
        len(parser.functions),
    )
    info = parser.project_info
    # The status has its own column; the other ProjectInformation attributes stay verbatim.
    info_attributes = dict(extras.project_extra_attributes)
    project_status = info_attributes.pop("CompletionStatus", UNDEFINED_STATUS)
    project = Project(
        id=pid,
        name=info.name,
        group_address_style=_style(info.group_address_style.value),
        guid=info.guid,
        created_by=info.created_by,
        last_modified=info.last_modified or "",
        schema_version=info.schema_version,
        tool_version=info.tool_version,
        comment=extras.project_comment,
        completion_status=project_status
        if project_status in COMPLETION_STATUSES
        else UNDEFINED_STATUS,
        extra_attributes=info_attributes or None,
        info_subtrees=extras.project_info_subtrees or None,
        extra_subtrees=extras.project_subtrees or None,
        original_project_id=extras.source_project_id,
        last_used_puid=extras.last_used_puid,
        traces=[
            ProjectTrace(
                project_id=pid,
                date=t.date,
                user_name=t.user_name,
                comment=t.comment,
            )
            for t in extras.traces
        ],
    )
    session.add(project)
    logger.debug(
        "build: project row added (name=%r style=%s schema=%s traces=%d comment=%s)",
        info.name,
        project.group_address_style,
        info.schema_version,
        len(extras.traces),
        bool(extras.project_comment),
    )

    installation = Installation(
        index=_INSTALLATION_INDEX, name=extras.installation_name
    )
    installation.extra_attributes = extras.installation_extra_attributes or None
    installation.p2p_links_xml = extras.installation_p2p_links
    installation.default_line = extras.installation_default_line
    session.add(installation)

    state = _ImportState(extras)
    logger.debug("build: topology (%d areas)", len(parser.areas))
    _build_topology(installation, parser, state)
    # <UnassignedDevices>: the devices xknxproject read are devices on no line; any it could not
    # read stay verbatim as opaque provenance.
    for xdevice in parser.devices:
        if xdevice.identifier in extras.unassigned_ids:
            try:
                session.add(_build_device(xdevice, state))
            except Exception as e:  # a malformed device must not abort the import
                state.skipped_devices.append(xdevice)
                logger.warning(
                    "skipping malformed unassigned device %s: %s: %s",
                    xdevice.identifier,
                    type(e).__name__,
                    e,
                )
    installation.unassigned_devices_xml = extras.unassigned_devices or None
    areas = len(installation.areas)
    lines = sum(len(a.lines) for a in installation.areas)
    segments = sum(len(line.segments) for a in installation.areas for line in a.lines)
    devices = sum(
        len(s.devices)
        for a in installation.areas
        for line in a.lines
        for s in line.segments
    )
    logger.debug(
        "build: topology done (%d areas, %d lines, %d segments, %d devices, %d unassigned)",
        areas,
        lines,
        segments,
        devices,
        len(extras.unassigned_devices),
    )
    logger.debug("build: group addresses (%d)", len(parser.group_addresses))
    _build_group_addresses(installation, parser, state)
    logger.debug(
        "build: group addresses done (%d ranges, %d addresses)",
        len(installation.group_ranges),
        len(state.group_addresses),
    )
    _build_spaces(installation, parser, state)
    logger.debug("build: spaces done (%d spaces)", len(installation.spaces))
    _build_trades(installation, state)
    logger.debug("build: trades done (%d)", len(extras.trades))
    _note_device_losses(parser, state)
    _insert_links(session, state)
    logger.debug("build: links done")
    _note_missing_links(state)
    _best_effort(
        "numbers of the project", lambda: _note_different_counts(session, state), None
    )
    # Import-loss notes (raw-XML detection + what was left out while building), echoed at export.
    project.import_notes = dumps(state.extras.losses)
    logger.info(
        "built project %s: %d/%d devices placed (%d skipped), %d areas, %d lines, "
        "%d group addresses, %d unassigned, %d losses",
        pid,
        devices,
        len(parser.devices),
        len(state.skipped_devices),
        areas,
        lines,
        len(state.group_addresses),
        len(extras.unassigned_devices),
        len(state.extras.losses),
    )


def _device_label(device: DeviceInstance | _AddresslessDevice) -> str:
    """The address and name of a device in the source, by which the user finds it there."""
    address = getattr(device, "individual_address", "")
    return " ".join(filter(None, (address, device.name))) or device.identifier


def _note_device_losses(parser: XMLParser, state: _ImportState) -> None:
    """Note every device that is not in the project, or without some of its data."""
    extras = state.extras
    skipped = {device.identifier for device in state.skipped_devices}
    known: dict[str, DeviceInstance | _AddresslessDevice] = {
        device.identifier: device
        for devices in (parser.devices, *extras.addressless_devices.values())
        for device in devices
    }
    incomplete = [
        _device_label(known[identifier]) if identifier in known else identifier
        for identifier in extras.incomplete_devices
        if identifier not in skipped
    ]
    for code, devices in (
        (SKIPPED_DEVICES, [_device_label(d) for d in state.skipped_devices]),
        (INCOMPLETE_DEVICES, incomplete),
    ):
        if devices:
            extras.losses.append(ImportLoss(code, len(devices), ", ".join(devices)))


# How many of the group objects without some of their links are named.
_NAMED_OBJECTS = 10


def _note_missing_links(state: _ImportState) -> None:
    """Note the group objects whose links to group addresses that are not in the project were
    left out."""
    if not state.missing_links:
        return
    named = [
        f"{_device_label(device)} / {_object_label(coir)} ({', '.join(missing)})"
        for device, coir, missing in state.missing_links[:_NAMED_OBJECTS]
    ]
    count = len(state.missing_links)
    logger.warning(
        "%d group objects are linked to group addresses that are not in the project: %s",
        count,
        ", ".join(named),
    )
    state.extras.losses.append(
        ImportLoss(
            MISSING_LINK_ADDRESSES, count, ", ".join(named), more=count - len(named)
        )
    )


# A parameter value in the text of a group object: ``{{0}}``, or with a default ``{{0:Channel A}}``.
_TEXT_PARAMETER = re.compile(r"\{\{[^{}:]*:?([^{}]*)\}\}")


def _object_label(coir: ComObjectInstanceRef) -> str:
    """The number and text of a group object, by which the user finds it."""
    number = coir.number
    text = " ".join(_TEXT_PARAMETER.sub(r"\1", coir.text or "").split())
    return (
        " ".join(filter(None, (None if number is None else str(number), text)))
        or coir.ref_id
    )


def _note_different_counts(session: Session, state: _ImportState) -> None:
    """Note each kind of which the project has another number than the file, unless the other
    notes say what is missing."""
    extras = state.extras
    if not extras.counts:
        return
    links = [
        *(
            len(list(filter(None, coir.links or [])))
            for device in state.skipped_devices
            for coir in device.com_object_instance_refs
        ),
        *(links_of_device(ET.fromstring(raw)) for raw in extras.unassigned_devices),
        *(len(missing) for _device, _coir, missing in state.missing_links),
    ]
    explained = {
        DEVICES: len(state.skipped_devices) + len(extras.unassigned_devices),
        LINKS: sum(links),
    }
    differences = unexplained(extras.counts, count_stored(session), explained)
    for difference in differences:
        logger.warning(
            "the project has another number than the file (kind, file, project): %s",
            difference.detail,
        )
    extras.losses.extend(differences)


def _style(value: str) -> GroupAddressStyle:
    try:
        return GroupAddressStyle(value)
    except ValueError:
        return GroupAddressStyle.THREE_LEVEL


# --- topology + devices ---------------------------------------------------


def _build_topology(
    installation: Installation, parser: XMLParser, state: _ImportState
) -> None:
    # xknxproject flattens every <Installation>/Topology into one areas list, discarding the
    # installation boundary, so two installations that each define area 1 arrive as two XMLArea
    # objects with the same address. Merge by address (reuse the existing Area/Line) so we never
    # create duplicate topology rows; a colliding line is dropped and counted as an import loss.
    areas_by_addr: dict[int, Area] = {}
    lines_by_area: dict[int, dict[int, Line]] = {}
    dropped_lines = 0
    for xarea in parser.areas:
        area = areas_by_addr.get(xarea.address)
        if area is None:
            area_id, area_puid = state.extras.area_identity.get(
                xarea.address, ("", None)
            )
            area = Area(
                address=xarea.address,
                source_id=area_id,
                puid=area_puid,
                name=xarea.name,
                description=getattr(xarea, "description", "") or "",
                comment=state.extras.area_comment.get(xarea.address, ""),
                completion_status=_status(state, area_id),
            )
            installation.areas.append(area)
            areas_by_addr[xarea.address] = area
            lines_by_area[xarea.address] = {}
        area_lines = lines_by_area[xarea.address]
        for xline in xarea.lines:
            if xline.address in area_lines:
                dropped_lines += 1
                state.skipped_devices.extend(xline.devices)
                continue
            line_id, line_puid = state.extras.line_identity.get(
                (xarea.address, xline.address), ("", None)
            )
            line = Line(
                address=xline.address,
                source_id=line_id,
                puid=line_puid,
                name=xline.name,
                description=getattr(xline, "description", "") or "",
                comment=state.extras.line_comment.get(
                    (xarea.address, xline.address), ""
                ),
                completion_status=_status(state, line_id),
                # Coupler pass-through addresses (``AdditionalGroupAddresses``) read from the raw XML
                # (keyed by area/line address), stored comma-separated. Empty when the line has none.
                additional_group_addresses=",".join(
                    str(a)
                    for a in state.extras.line_pass_through.get(
                        (xarea.address, xline.address), []
                    )
                ),
            )
            area.lines.append(line)
            area_lines[xline.address] = line
            if line_id:
                state.line_by_identifier[line_id] = line
            _build_line_segments(line, xarea.address, xline, state)
    if dropped_lines:
        state.extras.losses.append(
            ImportLoss(DROPPED_DUPLICATE_LINES, dropped_lines, detail="")
        )


def _status(state: _ImportState, element_id: str) -> str:
    """The ``CompletionStatus`` the element ``element_id`` (its raw ``@Id``) carried."""
    return state.extras.completion_status.get(element_id, UNDEFINED_STATUS)


def _build_line_segments(
    line: Line, area_address: int, xline: XMLLine, state: _ImportState
) -> None:
    """Rebuild the line's segments. project/14+20 lines have no ``<Segment>`` (one default segment
    holding all devices); project/22+23 lines carry one ``<Segment>`` per descriptor, and devices
    are placed on their own segment by ``@Id`` membership so multi-segment lines survive intact."""
    key = (area_address, xline.address)
    descs = state.extras.segments.get(key, [])
    default_domain = state.extras.domain_address.get(key)
    addressless = state.extras.addressless_devices.get(key, [])
    # A line-level BusAccess (project/14+20) belongs to the line's only segment.
    line_bus_access = state.extras.line_bus_access.get(key)
    if not descs:
        segment = Segment(
            number=0,
            medium_type=xline.medium_type,
            domain_address=default_domain,
            bus_access=line_bus_access,
        )
        line.segments.append(segment)
        for xdevice in [*xline.devices, *addressless]:
            _append_device(segment, xdevice, state)
        return

    device_by_id: dict[str, DeviceInstance | _AddresslessDevice] = {
        xd.identifier: xd for xd in [*xline.devices, *addressless]
    }
    placed: set[str] = set()
    segments: list[Segment] = []
    for desc in descs:
        segment = Segment(
            number=desc.number,
            source_id=desc.identity[0],
            puid=desc.identity[1],
            medium_type=desc.medium_type_ref or xline.medium_type,
            domain_address=(
                desc.domain_address
                if desc.domain_address is not None or len(descs) > 1
                else default_domain
            ),
            additional_group_addresses=",".join(
                str(a) for a in desc.additional_group_addresses
            ),
            master_salt=desc.master_salt,
            bus_access=desc.bus_access or (line_bus_access if not segments else None),
            completion_status=_status(state, desc.identity[0]),
            name=desc.name,
            description=desc.description,
            comment=desc.comment,
        )
        line.segments.append(segment)
        segments.append(segment)
        for did in desc.device_ids:
            xdevice = device_by_id.get(did)
            if xdevice is not None:
                _append_device(segment, xdevice, state)
                placed.add(did)
    # Devices of the line not matched to any raw segment fall back to the first segment rather
    # than being dropped.
    for xdevice in [*xline.devices, *addressless]:
        if xdevice.identifier not in placed:
            _append_device(segments[0], xdevice, state)


def _append_device(
    segment: Segment,
    xdevice: DeviceInstance | _AddresslessDevice,
    state: _ImportState,
) -> None:
    try:
        segment.devices.append(_build_device(xdevice, state))
        # Verbose per-device trace so the import is not a silent gap.
        logger.debug(
            "imported device %s (id=%s)",
            getattr(xdevice, "individual_address", "?"),
            xdevice.identifier,
        )
    except Exception as e:
        # Partial load: a single malformed device must not abort the whole import.
        state.skipped_devices.append(xdevice)
        logger.warning(
            "skipping malformed device on import (address=%s id=%s): %s: %s",
            getattr(xdevice, "individual_address", "?"),
            xdevice.identifier,
            type(e).__name__,
            e,
        )
        logger.debug("device import error detail", exc_info=e)


def _build_device(
    xdevice: DeviceInstance | _AddresslessDevice, state: _ImportState
) -> Device:
    module_args = state.extras.module_args.get(xdevice.identifier, {})
    coir_overrides = state.extras.com_object_text_overrides.get(xdevice.identifier, {})
    com_objects: list[ComObject] = []
    for coir in xdevice.com_object_instance_refs:
        ref_id = getattr(coir, "ref_id", None)
        override = (
            coir_overrides.get((ref_id, getattr(coir, "channel", None)))
            if ref_id
            else None
        )
        row = _build_com_object(coir, override)
        com_objects.append(row)
        state.register_com_object(xdevice, coir, row)
    group_object_tree = state.extras.group_object_trees.get(xdevice.identifier, "")
    com_objects.extend(
        _unlinked_com_objects_from_tree(
            group_object_tree,
            {co.instance_ref_id for co in com_objects},
            getattr(xdevice, "application_program_ref", None) or "",
        )
    )
    param_overrides = state.extras.param_instance_overrides.get(xdevice.identifier, {})
    loaded = state.extras.loaded_parts.get(xdevice.identifier) or _loaded_parts_of(
        xdevice
    )
    device = Device(
        address=xdevice.address,
        name=xdevice.name,
        product_ref_id=xdevice.product_ref,
        hardware2program_ref_id=xdevice.hardware_program_ref,
        application_program_ref_id=getattr(xdevice, "application_program_ref", None)
        or None,
        description=xdevice.description,
        comment=state.extras.device_comment.get(xdevice.identifier, ""),
        installation_hints=state.extras.device_installation_hints.get(
            xdevice.identifier, ""
        ),
        completion_status=_status(state, xdevice.identifier),
        last_modified=getattr(xdevice, "last_modified", None),
        source_id=xdevice.identifier,
        puid=getattr(xdevice, "project_uid", None),
        order_number=xdevice.order_number,
        hardware_name=xdevice.hardware_name,
        product_name=xdevice.product_name,
        manufacturer_name=xdevice.manufacturer_name,
        # Commissioning state (getattr with defaults: only present on newer xknxproject; a missing
        # attribute must not fail the whole device import).
        serial_number=getattr(xdevice, "serial_number", "") or "",
        last_download=getattr(xdevice, "last_download", None),
        individual_address_loaded=loaded.individual_address,
        application_program_loaded=loaded.application_program,
        communication_part_loaded=loaded.communication_part,
        medium_config_loaded=loaded.medium_config,
        parameters_loaded=loaded.parameters,
        com_objects=com_objects,
        parameters=[
            Parameter(
                ref_id=ref,
                value=p.value or "",
                customized_text=param_overrides.get(ref, {}).get("CustomizedText"),
                grant_use_by_customer=param_overrides.get(ref, {}).get(
                    "GrantUseByCustomer"
                ),
            )
            for ref, p in xdevice.parameter_instance_refs.items()
        ],
        module_instances=[
            _build_module_instance(mi, module_args) for mi in xdevice.module_instances
        ],
        # Per-device <BinaryData> captured from the raw XML (keyed by DeviceInstance @Id), e.g. a
        # DCA's persisted state. Preserved verbatim so import -> export does not drop it.
        binary_data=[
            DeviceBinaryData(
                name=e.name,
                data=e.data,
                ref_id=e.ref_id,
                do_not_copy=e.do_not_copy,
            )
            for e in state.extras.binary_data.get(xdevice.identifier, [])
        ],
        # The <GroupObjectTree> (channel/folder grouping), captured verbatim from the raw XML and
        # re-emitted on export; xknxproject gives only a part of it (issue #14).
        group_object_tree=group_object_tree,
        # The <IPConfig> (IP interface/router config), captured verbatim from the raw XML and
        # re-emitted on export; xknxproject does not surface it. None when the device had none.
        ip_config=state.extras.ip_config.get(xdevice.identifier),
        # DeviceInstance attributes xknxproject drops (UniqueId/InstallationHints/IsRFRetransmitter/
        # Context), captured verbatim and re-emitted. None when the device had none.
        extra_attributes=state.extras.device_extra_attributes.get(xdevice.identifier)
        or None,
        extra_subtrees=state.extras.device_subtrees.get(xdevice.identifier) or None,
        # Extra individual addresses a coupler/interface reserves (<AdditionalAddresses>), read from
        # the raw XML (xknxproject drops them) and re-emitted verbatim on export.
        additional_addresses=[
            DeviceAdditionalAddress(
                address=e.address,
                name=e.name,
                description=e.description,
                comment=e.comment,
            )
            for e in state.extras.additional_addresses.get(xdevice.identifier, [])
        ],
    )
    state.register_device(xdevice.individual_address, xdevice.identifier, device)
    # A device read with a placeholder address is named by it in the building parts.
    if placeholder := state.extras.placeholder_addresses.get(xdevice.identifier):
        state.device_by_ia[placeholder] = device
    return device


def _build_module_instance(mi: object, module_args: ModuleArgs) -> ModuleInstance:
    """Build a ModuleInstance row, enriching it with the raw ``RepeatIndex``/``<Arguments>``.

    ``xknxproject`` gives the arguments with their ids completed by the application and no repeat
    index; the arguments as stored and the repeat index come from ``module_args`` (captured from
    the raw XML, keyed by the on-disk ``@Id`` which equals ``identifier``), so a module-based
    device survives export.
    """
    identifier = str(mi.identifier)  # type: ignore[attr-defined]
    module_def_id = str(mi.module_def_id)  # type: ignore[attr-defined]
    repeat_index, arguments = module_args.get(identifier, ("", []))
    parts = identifier.split("_")
    if len(parts) > 2 and parts[0].startswith("M-") and parts[1].startswith("A-"):
        # Written with the application id by earlier versions: kept relative, as everywhere else.
        identifier = "_".join(parts[2:])
        module_def_id = parts[2]
    return ModuleInstance(
        instance_id=identifier,
        ref_id=module_def_id,
        repeat_index=repeat_index,
        arguments=arguments,
    )


def _unlinked_com_objects_from_tree(
    tree_xml: str, known_instance_ref_ids: set[str], application_program_ref: str
) -> list[ComObject]:
    """Com-object rows for instances the device activated but ETS did not write out.

    ETS only emits a ``<ComObjectInstanceRef>`` for objects carrying links or overrides; the
    authoritative active set is ``<GroupObjectTree>/Node/@GroupObjectInstances``. Without these
    rows an active-but-unlinked channel (a free rocker, a spare actuator channel) is pruned from
    the UI together with its parameters. Flags/overrides stay ``None`` (= application default).
    """
    if not tree_xml:
        return []
    from xknxproject.util import strip_module_instance

    try:
        root = ET.fromstring(tree_xml)
    except ET.ParseError:
        logger.warning(
            "skipping malformed GroupObjectTree while materialising unlinked com-objects"
        )
        return []

    prefix = f"{application_program_ref}_" if application_program_ref else ""
    rows: list[ComObject] = []

    def child_nodes(elem: ET.Element) -> list[ET.Element]:
        # Direct ``<Node>`` children, descending through the optional ``<Nodes>`` wrapper.
        out: list[ET.Element] = []
        for child in elem:
            tag = _localname(child.tag)
            if tag == "Node":
                out.append(child)
            elif tag == "Nodes":
                out.extend(child_nodes(child))
        return out

    def visit(node: ET.Element, channel: str | None) -> None:
        for inst in (node.get("GroupObjectInstances") or "").split():
            if inst in known_instance_ref_ids:
                continue
            known_instance_ref_ids.add(inst)
            # ``prefix`` carries the trailing underscore so a different application id that merely
            # shares the prefix is not mistaken for an already-qualified instance.
            if prefix and not inst.startswith(prefix):
                ref_id = f"{prefix}{strip_module_instance(inst, 'O')}"
            else:
                ref_id = inst  # ETS4: already fully prefixed
            rows.append(
                ComObject(ref_id=ref_id, instance_ref_id=inst, channel_id=channel)
            )
        for child in child_nodes(node):
            # A folder inherits its enclosing channel; a channel node sets it.
            child_channel = (
                child.get("RefId") if child.get("Type") == "Channel" else channel
            )
            visit(child, child_channel)

    visit(root, None)
    return rows


def _build_com_object(
    coir: ComObjectInstanceRef,
    override: _CoirOverride | None = None,
) -> ComObject:
    # ``com_object_ref_id`` is xknxproject's resolved *definition* id: it runs the ref through
    # strip_module_instance(), so every instance of a module shares one value. Keep the instance's
    # own ``ref_id`` alongside it, or the export cannot tell the instances apart again.
    ov = override or _CoirOverride()
    return ComObject(
        ref_id=coir.com_object_ref_id or coir.ref_id,
        instance_ref_id=coir.ref_id or "",
        channel_id=coir.channel,
        read_flag=coir.read_flag,
        write_flag=coir.write_flag,
        communication_flag=coir.communication_flag,
        transmit_flag=coir.transmit_flag,
        update_flag=coir.update_flag,
        read_on_init_flag=coir.read_on_init_flag,
        read_flag_override=ov.read_flag,
        write_flag_override=ov.write_flag,
        communication_flag_override=ov.communication_flag,
        transmit_flag_override=ov.transmit_flag,
        update_flag_override=ov.update_flag,
        read_on_init_flag_override=ov.read_on_init_flag,
        text_override=ov.text,
        function_text_override=ov.function_text,
        description_override=ov.description,
        priority=ov.priority,
        datapoint_type_override=ov.datapoint_type,
        acknowledges=ov.acknowledges,
    )


# --- group ranges + addresses + links -------------------------------------


def _build_group_addresses(
    installation: Installation, parser: XMLParser, state: _ImportState
) -> None:
    ranges: list[GroupRange] = []
    listed_in: dict[int, GroupRange] = {}
    _build_ranges(installation, parser.group_ranges, None, ranges, state, listed_in)

    free = (
        _style(parser.project_info.group_address_style.value) is GroupAddressStyle.FREE
    )
    search = GroupRangeSearch(ranges)
    for xga in parser.group_addresses:
        listed = (
            listed_in.get(xga.raw_address)
            if is_group_address(xga.raw_address)
            else None
        )
        group_range = (
            (listed or search.find(xga.raw_address))
            if free
            else (search.find(xga.raw_address) or listed)
        )
        if group_range is None:
            # A group address outside every range and not listed in any group would violate
            # the schema; skip it.
            continue
        ga = GroupAddress(
            address=xga.raw_address,
            name=xga.name,
            datapoint_type=_dpt(xga.dpt),
            description=xga.description,
            # Read from the raw XML: xknxproject drops the formatting (RTF) of comments.
            comment=state.extras.ga_comment.get(xga.raw_address, xga.comment),
            data_secure=bool(xga.data_secure_key),
            # ``Central`` read from the raw XML by address (xknxproject does not surface it).
            central=xga.raw_address in state.extras.central_ga,
            # ``Global`` read from the raw XML by address (xknxproject does not surface it).
            is_global=xga.raw_address in state.extras.global_ga,
            # ``Unfiltered`` (route through couplers unconditionally) read from the raw XML by
            # address, since xknxproject does not surface it.
            unfiltered=xga.raw_address in state.extras.unfiltered_ga,
            security_mode=state.extras.ga_security.get(xga.raw_address, {}).get(
                "Security"
            ),
            security_key=state.extras.ga_security.get(xga.raw_address, {}).get("Key"),
            context=state.extras.ga_security.get(xga.raw_address, {}).get("Context"),
            source_id=xga.identifier,
            puid=getattr(xga, "project_uid", None),
        )
        group_range.group_addresses.append(ga)
        state.register_group_address(xga.identifier, ga)


def _build_ranges(
    installation: Installation,
    xranges: list[XMLGroupRange],
    parent: GroupRange | None,
    collected: list[GroupRange],
    state: _ImportState,
    listed_in: dict[int, GroupRange],
) -> None:
    for xr in xranges:
        # Each range takes the next identity read for its (start, end), in document order.
        identities = state.extras.grouprange_identity.get(
            (xr.range_start, xr.range_end), []
        )
        source_id, puid = identities.pop(0) if identities else ("", None)
        gr = GroupRange(
            source_id=source_id,
            puid=puid,
            range_start=xr.range_start,
            range_end=xr.range_end,
            name=xr.name,
            # Read from the raw XML: xknxproject drops the formatting (RTF) of comments.
            comment=state.extras.grouprange_comment.get(
                (xr.range_start, xr.range_end), getattr(xr, "comment", "") or ""
            ),
            # ``Description`` read from the raw XML by (start, end); xknxproject does not surface it.
            description=state.extras.grouprange_description.get(
                (xr.range_start, xr.range_end), ""
            ),
            parent=parent,
            # ``Unfiltered`` read from the raw XML by (start, end); xknxproject does not surface it.
            unfiltered=(xr.range_start, xr.range_end) in state.extras.unfiltered_ranges,
            security_mode=state.extras.grouprange_security.get(
                (xr.range_start, xr.range_end)
            ),
        )
        installation.group_ranges.append(gr)
        collected.append(gr)
        for address in getattr(xr, "group_addresses", ()):
            listed_in[address] = gr
        _build_ranges(installation, xr.group_ranges, gr, collected, state, listed_in)


def _insert_links(session: Session, state: _ImportState) -> None:
    # Assign the generated parent IDs in the import transaction before writing links.
    session.flush()
    rows: list[dict[str, int | bool]] = []
    for xdevice, coir, com_object in state.com_objects:
        if com_object not in session:
            continue  # registered while building a device that was subsequently skipped
        missing: list[str] = []
        # Use the original slot, even when an unresolved target is skipped.
        for i, link in enumerate(coir.links or []):
            ga = state.group_addresses.get(link)
            if ga is None:
                # Not in the project; ``Links`` with an extra space has an empty one.
                if link:
                    missing.append(link)
                continue
            rows.append(
                {
                    "com_object_id": com_object.id,
                    "group_address_id": ga.id,
                    "is_sending": i == 0,
                }
            )
        if missing:
            state.missing_links.append((xdevice, coir, missing))
    # Neither import nor its security pass uses the ORM link collections.
    if rows:
        session.connection().execute(insert(ComObjectLink), rows)


# --- spaces (buildings/rooms) + functions ---------------------------------


def _build_spaces(
    installation: Installation, parser: XMLParser, state: _ImportState
) -> None:
    space_by_identifier: dict[str, Space] = {}
    # Devices parsed by xknxproject carry space_id (which may be None when unassigned);
    # keep the IA lookup only for legacy/fake objects without that attribute.
    by_id: set[int] = set()
    for xdevice in parser.devices:
        if hasattr(xdevice, "space_id"):
            device = state.device_by_identifier.get(xdevice.identifier)
            if device is not None:
                by_id.add(id(device))
    for order, xspace in enumerate(parser.spaces):
        _build_space(
            installation, xspace, None, order, state, space_by_identifier, by_id
        )
    for xdevice in parser.devices:
        if not hasattr(xdevice, "space_id"):
            continue
        device = state.device_by_identifier.get(xdevice.identifier)
        if device is not None and xdevice.space_id is not None:
            device.space = space_by_identifier.get(xdevice.space_id)

    for order, func in enumerate(parser.functions):
        space = space_by_identifier.get(func.space_id)
        if space is None:
            continue  # function references a space that was not present
        comment, description = state.extras.function_meta.get(func.identifier, ("", ""))
        extra = state.extras.function_extra.get(func.identifier, {})
        function = Function(
            source_id=getattr(func, "identifier", "") or "",
            puid=getattr(func, "project_uid", None),
            function_type=func.function_type,
            name=func.name,
            usage_text=func.usage_text,
            comment=comment,
            description=description,
            completion_status=_status(state, func.identifier),
            implements=extra.get("Implements", ""),
            number=extra.get("Number", ""),
            default_group_range=extra.get("DefaultGroupRange", ""),
            context=extra.get("Context", ""),
            order=order,
        )
        for ref in func.group_addresses:
            ga = state.group_addresses.get(ref.ref_id)
            if ga is not None:
                ref_id = getattr(ref, "identifier", "") or ""
                function.group_addresses.append(
                    FunctionGroupAddress(
                        source_id=ref_id,
                        puid=getattr(ref, "project_uid", None),
                        group_address=ga,
                        role=ref.role,
                        name=getattr(ref, "name", "") or "",
                        context=state.extras.function_ga_context.get(ref_id, ""),
                    )
                )
        space.functions.append(function)


def _build_space(
    installation: Installation,
    xspace: XMLSpace,
    parent: Space | None,
    order: int,
    state: _ImportState,
    space_by_identifier: dict[str, Space],
    by_id: set[int],
) -> None:
    space = Space(
        source_id=xspace.identifier,
        puid=getattr(xspace, "project_uid", None),
        space_type=xspace.space_type.value,
        name=xspace.name,
        number=xspace.number,
        usage=getattr(xspace, "usage_id", None) or "",
        usage_text=xspace.usage_text,
        description=getattr(xspace, "description", "") or "",
        comment=state.extras.space_comment.get(xspace.identifier, ""),
        completion_status=_status(state, xspace.identifier),
        default_line=state.line_by_identifier.get(
            state.extras.space_extra.get(xspace.identifier, {}).get("DefaultLine", "")
        ),
        context=state.extras.space_extra.get(xspace.identifier, {}).get("Context", ""),
        order=order,
        parent=parent,
    )
    installation.spaces.append(space)
    space_by_identifier[xspace.identifier] = space
    for ia in xspace.devices:
        device = state.device_by_ia.get(ia)
        if device is not None and id(device) not in by_id:
            device.space = space
    for child_order, child in enumerate(xspace.spaces):
        _build_space(
            installation, child, space, child_order, state, space_by_identifier, by_id
        )


def _build_trades(installation: Installation, state: _ImportState) -> None:
    """Rebuild the Installation ``<Trades>`` tree (Gewerke) from the captured entries, resolving each
    ``DeviceInstanceRef`` back to its :class:`Device` row via the on-disk ``@Id``."""
    for order, entry in enumerate(state.extras.trades):
        _build_trade(installation, entry, None, order, state)


def _build_trade(
    installation: Installation,
    entry: _TradeEntry,
    parent: Trade | None,
    order: int,
    state: _ImportState,
) -> None:
    trade = Trade(
        name=entry.name,
        number=entry.number,
        comment=entry.comment,
        description=entry.description,
        completion_status=entry.completion_status,
        context=entry.context,
        order=order,
        parent=parent,
        puid=entry.puid,
        source_id=entry.identifier,
    )
    installation.trades.append(trade)
    unresolved: list[str] = []
    for dev_order, device_id in enumerate(entry.device_ids):
        device = state.device_by_identifier.get(device_id)
        if device is not None:
            trade.devices.append(TradeDevice(device=device, order=dev_order))
        else:
            # A ref to an unassigned device (kept only as verbatim XML, so not resolvable here):
            # preserve the raw @RefId so the trade's membership is not silently dropped on export.
            unresolved.append(device_id)
    trade.unresolved_device_refs = unresolved or None
    for child_order, child in enumerate(entry.children):
        _build_trade(installation, child, trade, child_order, state)


def _dpt(dpt: DPTType | None) -> str | None:
    if dpt is None:
        return None
    main = dpt["main"]
    sub = dpt["sub"]
    return f"DPST-{main}-{sub}" if sub is not None else f"DPT-{main}"


class _ImportState:
    """Cross-references built while walking devices, used to wire links once addresses exist."""

    def __init__(self, extras: _RawExtras | None = None) -> None:
        self.com_objects: list[
            tuple[DeviceInstance | _AddresslessDevice, ComObjectInstanceRef, ComObject]
        ] = []
        # The group objects with the ids of the group addresses they are linked to that are not in
        # the project.
        self.missing_links: list[
            tuple[DeviceInstance | _AddresslessDevice, ComObjectInstanceRef, list[str]]
        ] = []
        self.group_addresses: dict[str, GroupAddress] = {}
        self.device_by_ia: dict[str, Device] = {}
        self.device_by_identifier: dict[str, Device] = {}
        # Line @Id -> its row, for the spaces' Current Line.
        self.line_by_identifier: dict[str, Line] = {}
        # Per-device BinaryData / module Arguments captured from the raw project XML.
        self.extras: _RawExtras = extras or _RawExtras()
        # Devices xknxproject parsed but that failed to build (see _append_device); surfaced in the
        # import summary so a remote log shows whether devices were dropped rather than never parsed.
        # Devices of the source that are not in the project.
        self.skipped_devices: list[DeviceInstance | _AddresslessDevice] = []

    def register_com_object(
        self,
        xdevice: DeviceInstance | _AddresslessDevice,
        coir: ComObjectInstanceRef,
        row: ComObject,
    ) -> None:
        self.com_objects.append((xdevice, coir, row))

    def register_group_address(self, identifier: str, row: GroupAddress) -> None:
        self.group_addresses[identifier] = row

    def register_device(
        self, individual_address: str, identifier: str, row: Device
    ) -> None:
        if individual_address:
            self.device_by_ia[individual_address] = row
        self.device_by_identifier[identifier] = row
