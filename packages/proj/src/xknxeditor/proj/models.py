"""SQLAlchemy ORM models for a project's SQLite document — one database per project.

The package's *own* models (no IR import), modelled as a slice of the KNX IR
(`xknxeditor.namespaces.intermediate`) so a future `.knxproj` converter stays a plain field mapping.
Rows are keyed by internal autoincrement integers; an imported element keeps its `.knxproj` `Id` and
`Puid` (``source_id``/``puid``) for the export, which reuses them.

Layout: ``Installation → Area → Line → Segment → Device``, with group addresses in their own
recursive ``GroupRange`` tree. ``Event`` holds undo/redo history (see :mod:`.core.event_store`); the
other tables are the live state.
"""

import datetime
from typing import Any, Literal

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    LargeBinary,
    String,
    Text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from xknxeditor.proj.space_usage import SpaceUsageId

# The values of ``CompletionStatus`` (the "Status" of the project, an area, a line, a segment, a
# device, a space or a function), in the order the drop-down lists them; "Undefined" is the default
# and is not written to an export.
COMPLETION_STATUSES = (
    "Undefined",
    "Editing",
    "FinishedDesign",
    "FinishedCommissioning",
    "Tested",
    "Accepted",
    "Locked",
)
UNDEFINED_STATUS = COMPLETION_STATUSES[0]


class Base(DeclarativeBase):
    """Declarative base shared by every project ORM model."""


class _SourcePuid:
    """The element's ``@Puid`` in the imported .knxproj, reused on export so a round trip keeps
    it. None for an element created in the editor."""

    puid: Mapped[int | None] = mapped_column(Integer)


class _SourceIdentity(_SourcePuid):
    """The element's ``@Id`` and ``@Puid`` in the imported .knxproj, reused on export so a round
    trip keeps them. Empty/None for an element created in the editor."""

    source_id: Mapped[str] = mapped_column(String, nullable=False, default="")


class Project(Base):
    """The one metadata row describing this project database."""

    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    group_address_style: Mapped[str] = mapped_column(
        String, nullable=False, default="ThreeLevel"
    )
    # Descriptive metadata carried over from the imported .knxproj (project information).
    guid: Mapped[str] = mapped_column(String, nullable=False, default="")
    created_by: Mapped[str] = mapped_column(Text, nullable=False, default="")
    schema_version: Mapped[str] = mapped_column(String, nullable=False, default="")
    tool_version: Mapped[str] = mapped_column(String, nullable=False, default="")
    # Protection artifacts carried over verbatim from the imported .knxproj so an export is a
    # loadable project again: the signed knx_master.xml, the project's ".validation" file and its
    # "<pid>.certificate". Empty when the source project had none (e.g. a freshly created one).
    # The large blobs (here and below) are loaded only when read: the project row is read often and
    # an imported project's product data alone can be tens of megabytes. They are the table's last
    # columns, because SQLite has to read through them to reach a column behind them.
    knx_master_xml: Mapped[bytes | None] = mapped_column(
        LargeBinary, nullable=True, deferred=True, sort_order=1
    )
    # The imported archive's manufacturer product data (``M-XXXX/*`` and ``M-XXXX.signature``
    # members), stored as a ZIP blob exactly as the source carried it. The authoring tool re-issues
    # product ids on import, so resolving them through the catalog on export misses most folders;
    # re-emitting these original members keeps a re-exported project importable. ``None`` when the
    # project was not imported from a ``.knxproj`` (e.g. created from scratch) or carried no
    # manufacturer data. Written once: it can be large, so what devices need beyond it is stored
    # per hardware program (:class:`ProductData`).
    imported_product_members: Mapped[bytes | None] = mapped_column(
        LargeBinary, nullable=True, deferred=True, sort_order=1
    )
    # The other files of the imported archive's project folder (eg. attached user files or data of
    # device configuration apps), stored as a ZIP blob and written back on export. Excludes what the
    # export generates itself: project.xml, the installation files and BinaryData/*.
    imported_project_files: Mapped[bytes | None] = mapped_column(
        LargeBinary, nullable=True, deferred=True, sort_order=1
    )
    knx_validation: Mapped[str] = mapped_column(Text, nullable=False, default="")
    knx_certificate: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # The project id (P-XXXX) in the source .knxproj. The export writes the project under it (the
    # project's own ``id`` stays unique among the open projects); empty for a project created here.
    original_project_id: Mapped[str] = mapped_column(String, nullable=False, default="")
    # The source's ``ProjectInformation/@LastUsedPuid``: the export numbers new elements after it.
    last_used_puid: Mapped[int | None] = mapped_column(Integer)
    # The ProjectInformation free-text comment, carried over so a round-trip preserves it.
    comment: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # ProjectInformation @CompletionStatus, one of ``COMPLETION_STATUSES``. Projects saved before
    # this column existed kept it in ``extra_attributes`` (moved here by the version 3 migration).
    completion_status: Mapped[str] = mapped_column(
        String, nullable=False, default=UNDEFINED_STATUS
    )
    # ProjectInformation attributes xknxproject does not surface
    # (``schema_attributes.PROJECT_INFORMATION``), captured verbatim; the export writes those its
    # target schema defines. ``None`` when the source had none.
    extra_attributes: Mapped[dict[str, str] | None] = mapped_column(JSON)
    # ProjectInformation child collections xknxproject drops, captured verbatim (namespace-stripped
    # XML) and re-emitted: ``{"Tags": ..., "HistoryEntries": ..., "ToDoItems": ...,
    # "DeviceCertificates": ...}``. ``None`` when the source had none. (ProjectTraces are modelled
    # separately; UserFiles are archive files, not carried here.)
    info_subtrees: Mapped[dict[str, str] | None] = mapped_column(JSON)
    # Project-level (not ProjectInformation) child collections xknxproject drops, captured verbatim
    # from project.xml and re-emitted after ProjectInformation: ``{"UserFiles": ..., "AddinData":
    # ...}``. ``None`` when the source had none. ``UserFiles`` carries file references only (the
    # attached file bytes are not round-tripped).
    extra_subtrees: Mapped[dict[str, str] | None] = mapped_column(JSON)
    # Import-loss notes (JSON list, see core.import_notes): data the source .knxproj carried that our
    # store cannot fully represent (merged or skipped installations, a newer schema, unassigned
    # devices, per-instance com-object texts, IP config, multi-segment lines). Echoed at export so
    # the user is reminded. Empty for a freshly created project or a lossless import.
    import_notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # Password protection (see core.project_secrets): the salt of the key derived from the project
    # password and a value encrypted with that key, to detect a wrong password. The password itself
    # is not stored. ``None`` when the project is not protected.
    password_salt: Mapped[str | None] = mapped_column(String)
    password_check: Mapped[str | None] = mapped_column(String)

    # ETS project-log entries (ProjectInformation/ProjectTraces), carried over verbatim so a
    # round-trip export preserves the project history. The ``comment`` is stored exactly as it
    # appears in the source (stored encrypted; we neither decrypt nor re-encrypt in this phase).
    traces: Mapped[list["ProjectTrace"]] = relationship(
        back_populates="project",
        cascade="all, delete-orphan",
        order_by="ProjectTrace.id",
    )

    times: Mapped["ProjectTimes | None"] = relationship(
        cascade="all, delete-orphan", lazy="joined"
    )

    @property
    def last_modified(self) -> str:
        """When the project was last changed (see :mod:`.core.modified`), empty when unknown."""
        return self.times.last_modified if self.times is not None else ""

    @last_modified.setter
    def last_modified(self, value: str) -> None:
        if self.times is None:
            self.times = ProjectTimes(last_modified=value)
        else:
            self.times.last_modified = value


class ProjectTimes(Base):
    """The project's "Last Modified". Every change of the project writes it, and SQLite writes a
    changed row as a whole: next to the project's product data (see
    :attr:`Project.imported_product_members`) that would be tens of megabytes per change."""

    __tablename__ = "project_times"

    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True
    )
    last_modified: Mapped[str] = mapped_column(String, nullable=False, default="")


class ProjectOrigin(Base):
    """Which state the project's history starts from. An import has no history, so without this
    two imported states of one project look the same (see ``ProjectService.ensure_origin``).
    Created by its first write (see ``created_on_write``), so a write-protected project of an
    earlier version still opens."""

    __tablename__ = "project_origins"
    __table_args__ = {"info": {"created_on_write": True}}  # noqa: RUF012

    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), primary_key=True
    )
    # The SHA-256 of the imported file, else a random value.
    origin: Mapped[str] = mapped_column(String, nullable=False)


class ProjectTrace(Base):
    """One ETS project-log entry (``ProjectInformation/ProjectTraces/ProjectTrace``).

    ``date`` and ``user_name`` are plaintext; ``comment`` is stored verbatim as in the source
    ``.knxproj`` (stored encrypted). We preserve it byte-for-byte for a lossless re-export and do
    not decrypt it here (that needs the ETS key material — a separate phase).
    """

    __tablename__ = "project_traces"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    project_id: Mapped[str] = mapped_column(
        ForeignKey("projects.id"), nullable=False, index=True
    )
    date: Mapped[str] = mapped_column(String, nullable=False, default="")
    user_name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    comment: Mapped[str] = mapped_column(Text, nullable=False, default="")

    project: Mapped["Project"] = relationship(back_populates="traces")


class Installation(Base):
    """An installation (= IR ``installation_id``, one ``N.xml`` in the .knxproj); ``index`` is user-facing."""

    __tablename__ = "installations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    index: Mapped[int] = mapped_column(Integer, nullable=False, unique=True)
    name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # Installation attributes xknxproject does not surface (``schema_attributes.INSTALLATION``),
    # captured verbatim as an attribute dict; the export writes those its target schema defines.
    # ``None`` when the source had none.
    extra_attributes: Mapped[dict[str, str] | None] = mapped_column(JSON)
    # The installation's ``<P2PLinks>`` subtree (point-to-point links incl. their keys/endpoint
    # security), captured verbatim (namespace-stripped XML) and re-emitted. Empty when absent.
    p2p_links_xml: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # The source's ``@DefaultLine`` (a line ``@Id``), written back on export: "" when an imported
    # installation had none (so none is written), None when unknown (created in the editor or
    # imported before this was kept), for which the export picks a line holding devices.
    default_line: Mapped[str | None] = mapped_column(String)

    areas: Mapped[list["Area"]] = relationship(
        back_populates="installation", cascade="all, delete-orphan"
    )
    group_ranges: Mapped[list["GroupRange"]] = relationship(
        back_populates="installation", cascade="all, delete-orphan"
    )
    spaces: Mapped[list["Space"]] = relationship(
        back_populates="installation", cascade="all, delete-orphan"
    )
    trades: Mapped[list["Trade"]] = relationship(
        back_populates="installation", cascade="all, delete-orphan"
    )
    # Devices under ``<Topology>/<UnassignedDevices>`` (not yet placed on a line), captured
    # verbatim from the raw ``.knxproj`` as namespace-stripped ``<DeviceInstance>`` XML strings (one
    # per device, document order) and re-emitted on export. They have no line/segment, so they are
    # not modelled as ``Device`` rows (which require a segment); kept here as opaque provenance the
    # editor does not touch. ``None`` when the source had no such container.
    unassigned_devices_xml: Mapped[list[str] | None] = mapped_column(JSON)


class Area(_SourceIdentity, Base):
    """A topology area (address bits 12-15)."""

    __tablename__ = "areas"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    installation_id: Mapped[int] = mapped_column(
        ForeignKey("installations.id"), nullable=False, index=True
    )
    address: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # Descriptive metadata carried over from the imported .knxproj.
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    comment: Mapped[str] = mapped_column(Text, nullable=False, default="")
    completion_status: Mapped[str] = mapped_column(
        String, nullable=False, default=UNDEFINED_STATUS
    )

    installation: Mapped["Installation"] = relationship(back_populates="areas")
    lines: Mapped[list["Line"]] = relationship(
        back_populates="area", cascade="all, delete-orphan"
    )


class Line(_SourceIdentity, Base):
    """A topology line (address bits 8-11); individual addresses are unique per line."""

    __tablename__ = "lines"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    area_id: Mapped[int] = mapped_column(
        ForeignKey("areas.id"), nullable=False, index=True
    )
    address: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # Coupler "route regardless" pass-through addresses (``AdditionalGroupAddresses``), stored as
    # comma-separated raw integer addresses. Empty when none. (KNX PR #651 project-side field.)
    additional_group_addresses: Mapped[str] = mapped_column(
        Text, nullable=False, default=""
    )
    # Descriptive metadata carried over from the imported .knxproj.
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    comment: Mapped[str] = mapped_column(Text, nullable=False, default="")
    completion_status: Mapped[str] = mapped_column(
        String, nullable=False, default=UNDEFINED_STATUS
    )

    area: Mapped["Area"] = relationship(back_populates="lines")
    segments: Mapped[list["Segment"]] = relationship(
        back_populates="line", cascade="all, delete-orphan"
    )


class Segment(_SourceIdentity, Base):
    """A media segment of a line, holding the medium type (e.g. ``MT-0`` TP / ``MT-5`` IP). The
    segment numbered 0 is the line's main segment; the line's medium is its."""

    __tablename__ = "segments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    line_id: Mapped[int] = mapped_column(
        ForeignKey("lines.id"), nullable=False, index=True
    )
    number: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    medium_type: Mapped[str] = mapped_column(String, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    comment: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # RF/PL ``DomainAddress`` (project/22+23 Segment attr, project/14+20 Line attr). None for TP/IP.
    domain_address: Mapped[int | None] = mapped_column(Integer)
    # This segment's own ``AdditionalGroupAddresses`` (project/22+23, where they sit on the Segment),
    # comma-separated raw integer addresses. Empty when none. The Line keeps the per-line union for
    # the download/filter-table consumer; this preserves the per-segment split for a faithful export.
    additional_group_addresses: Mapped[str] = mapped_column(
        Text, nullable=False, default=""
    )
    # The segment's security ``MasterSalt`` (project/23 Segment attr), kept verbatim. None if absent.
    master_salt: Mapped[str | None] = mapped_column(String)
    # The ``<BusAccess>`` attributes (``Name``, ``Parameter``): the bus access last used for this
    # segment (project/22+23 Segment, project/14+20 Line child), kept verbatim. None if absent.
    bus_access: Mapped[dict[str, str] | None] = mapped_column(JSON)
    # The Segment @CompletionStatus (project/21+); the main segment's is kept for the export, the
    # editor shows the line's.
    completion_status: Mapped[str] = mapped_column(
        String, nullable=False, default=UNDEFINED_STATUS
    )

    line: Mapped["Line"] = relationship(back_populates="segments")
    devices: Mapped[list["Device"]] = relationship(
        back_populates="segment", cascade="all, delete-orphan"
    )


class Device(_SourcePuid, Base):
    """A device instance. ``address`` is the 0-255 individual-address octet, unique per line.

    ``product_ref_id`` is the purchased catalog product; ``hardware2program_ref_id`` is the loaded
    ``HP-…`` program (= catalog ``HardwareProgram.id``) that resolves the application and hence its
    parameter/com-object definitions.
    """

    __tablename__ = "devices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # None for a device on no line (unassigned, "Unlink" in the topology): it has no individual
    # address then.
    segment_id: Mapped[int | None] = mapped_column(
        ForeignKey("segments.id"), nullable=True, index=True
    )
    address: Mapped[int | None] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    product_ref_id: Mapped[str] = mapped_column(String, nullable=False)
    hardware2program_ref_id: Mapped[str | None] = mapped_column(String)
    # The device's application-program ref (``M-XXXX_A-...``), captured from the .knxproj. Used as a
    # fallback to resolve the application when the hardware-program id is not in the catalog (old /
    # reissued product ids): the application itself may still be present under its own id.
    application_program_ref_id: Mapped[str | None] = mapped_column(String)
    # The building/room (Space) the device is placed in, if any.
    space_id: Mapped[int | None] = mapped_column(ForeignKey("spaces.id"), index=True)
    # The DeviceInstance ``<GroupObjectTree>`` (channel/folder grouping of the device's group
    # objects), captured verbatim from the raw ``.knxproj`` as a namespace-stripped XML string and
    # re-emitted on export. xknxproject keeps only the nodes listing objects, without the objects
    # directly under the device and the nodes' other attributes, so it is preserved here as opaque
    # provenance metadata (the editor does not edit the tree). Empty when the source device had
    # none.
    group_object_tree: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # The DeviceInstance ``<IPConfig>`` (IP interface/router config: assign method, static IP/subnet/
    # gateway/MAC), captured verbatim from the raw ``.knxproj`` as its attribute dict and re-emitted
    # on export. xknxproject does not surface it, so it is preserved as opaque provenance (the editor
    # does not edit it). ``None`` when the source device had no ``<IPConfig>``.
    ip_config: Mapped[dict[str, str] | None] = mapped_column(JSON)
    # DeviceInstance attributes without a column of their own (UniqueId, IsRFRetransmitter, …),
    # captured verbatim as an attribute dict; the export writes those its target schema defines
    # (``schema_attributes.DEVICE``). ``None`` when the source device had none.
    extra_attributes: Mapped[dict[str, str] | None] = mapped_column(JSON)
    # DeviceInstance subtrees xknxproject drops, captured verbatim (namespace-stripped XML) and
    # re-emitted: ``{"ChannelInstances": ..., "BusInterfaces": ..., "RfFastAckSlots": ...}`` (channel
    # instance names, bus-interface endpoints incl. their secure config, RF fast-ack slots). ``None``
    # when the device had none.
    extra_subtrees: Mapped[dict[str, str] | None] = mapped_column(JSON)
    # The DeviceInstance @Id from the imported .knxproj (e.g. ``P-04BB-0_DI-7``), kept so
    # point-to-point links (stored by that id on the installation) resolve to this device, also on
    # export. Empty for a device created in the editor.
    source_id: Mapped[str] = mapped_column(String, nullable=False, default="")
    # Descriptive metadata carried over from the imported .knxproj (for display without a catalog).
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    comment: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # The DeviceInstance ``InstallationHints`` (RTF, like ``comment``). Projects saved before this
    # column existed keep it in ``extra_attributes``; read it with ``installation_hints()``.
    installation_hints: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # The DeviceInstance @CompletionStatus. Projects saved before this column existed kept it in
    # ``extra_attributes`` (moved here by the version 3 migration).
    completion_status: Mapped[str] = mapped_column(
        String, nullable=False, default=UNDEFINED_STATUS
    )
    # The DeviceInstance ``LastModified`` timestamp, carried over verbatim (nullable, like
    # ``last_download``). Emitted as-is on export.
    last_modified: Mapped[str | None] = mapped_column(String)
    order_number: Mapped[str] = mapped_column(String, nullable=False, default="")
    hardware_name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    product_name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    manufacturer_name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # Commissioning state (per-device "loaded" ticks + serial / last download), carried on the
    # DeviceInstance in a .knxproj. Round-tripped on import/export and updated after programming.
    serial_number: Mapped[str] = mapped_column(String, nullable=False, default="")
    last_download: Mapped[str | None] = mapped_column(String)
    individual_address_loaded: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    application_program_loaded: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    communication_part_loaded: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    medium_config_loaded: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    parameters_loaded: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    # Counts what changed the device or its loaded state for good (a download, an unload, a
    # reset): undo marks a part as loaded again only while it is what it was at the edit.
    # With ``last_download`` it tells which load a device holds. Restoring a backup takes both over
    # from the project before, with a higher count (see :mod:`.core.carry_loaded`).
    # The default in the database is for editors up to 0.18.0, which add a device without it.
    loaded_revision: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    # A digest of the filter table a coupler was last loaded with. Its table follows from the
    # links of all the other devices, so no change of the coupler itself tells that it is outdated.
    # None while it is not known (loaded by an earlier version), empty when only that it is
    # outdated is known. Not part of a .knxproj.
    filter_table_digest: Mapped[str | None] = mapped_column(String)

    segment: Mapped["Segment | None"] = relationship(back_populates="devices")
    space: Mapped["Space | None"] = relationship(back_populates="devices")
    module_instances: Mapped[list["ModuleInstance"]] = relationship(
        back_populates="device", cascade="all, delete-orphan"
    )
    parameters: Mapped[list["Parameter"]] = relationship(
        back_populates="device", cascade="all, delete-orphan"
    )
    com_objects: Mapped[list["ComObject"]] = relationship(
        back_populates="device", cascade="all, delete-orphan"
    )
    binary_data: Mapped[list["DeviceBinaryData"]] = relationship(
        back_populates="device", cascade="all, delete-orphan"
    )
    addin_data: Mapped[list["DeviceAddinData"]] = relationship(
        back_populates="device", cascade="all, delete-orphan"
    )
    additional_addresses: Mapped[list["DeviceAdditionalAddress"]] = relationship(
        back_populates="device",
        cascade="all, delete-orphan",
        order_by="DeviceAdditionalAddress.id",
    )
    # Trade memberships pointing at this device. Read-only here (Trade owns the association via
    # delete-orphan); the FK is ON DELETE CASCADE, so deleting a device drops these rows at the DB
    # level. Exposed so the undo snapshot can capture them and restore the memberships on undo.
    trade_links: Mapped[list["TradeDevice"]] = relationship(
        back_populates="device",
        viewonly=True,
    )


def installation_hints(device: Device) -> str:
    """The device's installation hints (RTF), also from a project saved before they had their own
    column."""
    return device.installation_hints or (device.extra_attributes or {}).get(
        "InstallationHints", ""
    )


class DeviceAdditionalAddress(Base):
    """An extra individual address a DeviceInstance reserves (``AdditionalAddresses/Address``).

    Line/backbone couplers and IP interfaces claim additional individual addresses (e.g. the tunnel
    addresses an IP interface hands out). ``xknxproject`` drops these on import, so they are captured
    from the raw project XML and re-emitted verbatim on export. ``address`` is the 1-255 octet;
    ``name``/``description``/``comment`` are the optional labels.
    """

    __tablename__ = "device_additional_addresses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[int] = mapped_column(
        ForeignKey("devices.id"), nullable=False, index=True
    )
    address: Mapped[int | None] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    comment: Mapped[str] = mapped_column(Text, nullable=False, default="")

    device: Mapped["Device"] = relationship(back_populates="additional_addresses")


class ModuleInstance(Base):
    """A module instance: ``instance_id`` is the eval-time key (e.g. ``M-100_MI-1``) and ``ref_id`` the
    module definition ref (e.g. ``M-100``). Only top-level instances are kept.

    ``repeat_index`` and ``arguments`` carry the on-disk ``<ModuleInstance>`` structure so it can be
    re-emitted on export: allocator-driven ``<Argument RefId=… Value=…>`` entries (stored as a list
    of ``{"ref_id", "value"}``) and the ``RepeatIndex`` string. ``xknxproject`` does not surface
    these, so they are captured from the raw project XML on import. The on-disk ``@RefId``
    (e.g. ``MD-1_M-2``) is the ``instance_id`` with its trailing ``_MI-<n>`` removed.
    """

    __tablename__ = "module_instances"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[int] = mapped_column(
        ForeignKey("devices.id"), nullable=False, index=True
    )
    instance_id: Mapped[str] = mapped_column(String, nullable=False)
    ref_id: Mapped[str] = mapped_column(String, nullable=False)
    repeat_index: Mapped[str] = mapped_column(String, nullable=False, default="")
    arguments: Mapped[list[dict[str, str]]] = mapped_column(
        JSON, nullable=False, default=list
    )

    device: Mapped["Device"] = relationship(back_populates="module_instances")


class Parameter(Base):
    """A parameter instance: ``ref_id`` indexes an application parameter ref, ``value`` is its setting."""

    __tablename__ = "parameters"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[int] = mapped_column(
        ForeignKey("devices.id"), nullable=False, index=True
    )
    ref_id: Mapped[str] = mapped_column(String, nullable=False)
    value: Mapped[str] = mapped_column(String, nullable=False, default="")
    # ParameterInstanceRef attributes xknxproject drops, round-tripped verbatim (``@CustomizedText``
    # a user-set custom label, ``@GrantUseByCustomer`` an end-customer-edit flag). ``None`` when absent.
    customized_text: Mapped[str | None] = mapped_column(String)
    grant_use_by_customer: Mapped[str | None] = mapped_column(String)

    device: Mapped["Device"] = relationship(back_populates="parameters")


class DeviceBinaryData(Base):
    """Opaque per-device ``BinaryData`` carried on the DeviceInstance in a .knxproj.

    ETS device-configuration add-ins (DCAs) persist their state here — e.g. the MDT DALI gateway
    stores its channel config as ``DaliGC16-Backup-Store`` (UTF-16 XML). ``xknxproject`` drops these
    on import, so they are captured from the raw project XML and re-emitted verbatim on export.

    ETS stores the payload as a raw file ``P-XXXX/BinaryData/{Id}.dat`` (no inline ``<Data>``); the
    ``0.xml`` element carries only ``Id``/``Name``/``RefId``/``DoNotCopy``. ``name`` is the ``Name``,
    ``data`` the raw file bytes (empty for a ``ref_id``-only entry that borrows its content from the
    application program's ``ApplicationBinaryData``), ``ref_id`` that optional reference, and
    ``do_not_copy`` the copy-protection flag.
    """

    __tablename__ = "device_binary_data"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[int] = mapped_column(
        ForeignKey("devices.id"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String, nullable=False)
    data: Mapped[bytes] = mapped_column(LargeBinary, nullable=False, default=b"")
    ref_id: Mapped[str] = mapped_column(String, nullable=False, default="")
    do_not_copy: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    device: Mapped["Device"] = relationship(back_populates="binary_data")


class DeviceAddinData(Base):
    """An app attachment whose exported name follows the device's address."""

    __tablename__ = "device_addin_data"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[int] = mapped_column(
        ForeignKey("devices.id"), nullable=False, index=True
    )
    app_id: Mapped[str] = mapped_column(String, nullable=False)
    suffix: Mapped[str] = mapped_column(String, nullable=False)
    data: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    metadata_xml: Mapped[str] = mapped_column(Text, nullable=False, default="")

    device: Mapped["Device"] = relationship(back_populates="addin_data")


class ComObject(Base):
    """A com-object instance ref: ``ref_id`` indexes the application's com-object refs.

    ``channel_id`` names the ApplicationProgramChannel it sits in (``None`` for the
    channel-independent block). The flags are *overrides* — ``None`` inherits the product/application
    definition, a value pins ``Enabled``/``Disabled``. Defaults and lock state stay on the product.
    """

    __tablename__ = "com_objects"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[int] = mapped_column(
        ForeignKey("devices.id"), nullable=False, index=True
    )
    ref_id: Mapped[str] = mapped_column(String, nullable=False)
    # The instance's own @RefId as it appeared in the .knxproj, e.g.
    # ``MD-1_M-1_MI-2_O-2-0_R-0``. For a module-based application this is the ONLY thing that says
    # which module instance the object belongs to: ``ref_id`` above is the application-program
    # definition id, which is deliberately module-instance-stripped and is therefore shared by every
    # instance of the same module (106 objects collapse onto 7 definitions on a real Atios bridge).
    # Export must re-emit this, or the refs no longer resolve. Empty for objects created in the
    # editor rather than imported, in which case ``ref_id`` is the best available id.
    instance_ref_id: Mapped[str] = mapped_column(String, nullable=False, default="")
    channel_id: Mapped[str | None] = mapped_column(String)

    read_flag: Mapped[bool | None] = mapped_column(Boolean)
    write_flag: Mapped[bool | None] = mapped_column(Boolean)
    communication_flag: Mapped[bool | None] = mapped_column(Boolean)
    transmit_flag: Mapped[bool | None] = mapped_column(Boolean)
    update_flag: Mapped[bool | None] = mapped_column(Boolean)
    read_on_init_flag: Mapped[bool | None] = mapped_column(Boolean)
    # The flags above are the EFFECTIVE values (xknxproject resolves inherit->default); the device
    # download programs them, so they must stay resolved. These ``*_override`` flags are the raw
    # per-instance overrides actually present in the source (``None`` = inherit); the export emits
    # these so a round-trip stays override-only (not all six resolved).
    read_flag_override: Mapped[bool | None] = mapped_column(Boolean)
    write_flag_override: Mapped[bool | None] = mapped_column(Boolean)
    communication_flag_override: Mapped[bool | None] = mapped_column(Boolean)
    transmit_flag_override: Mapped[bool | None] = mapped_column(Boolean)
    update_flag_override: Mapped[bool | None] = mapped_column(Boolean)
    read_on_init_flag_override: Mapped[bool | None] = mapped_column(Boolean)

    # Per-instance text overrides (``@Text``/``@FunctionText``/``@Description`` on the
    # ComObjectInstanceRef). Like the flags, ``None`` inherits the application/product default; a value
    # pins the custom text the user set. Preserved through import/display/export so a renamed
    # group object (and its free-text description) survives.
    text_override: Mapped[str | None] = mapped_column(String)
    function_text_override: Mapped[str | None] = mapped_column(String)
    description_override: Mapped[str | None] = mapped_column(String)
    # Further per-instance overrides from the ComObjectInstanceRef, captured from the raw XML and
    # re-emitted verbatim (``None`` inherits the application/product default): ``@Priority`` (comms
    # priority), ``@DatapointType`` (an instance DPT pin) and ``@Acknowledges`` (RELIDREFS).
    priority: Mapped[str | None] = mapped_column(String)
    datapoint_type_override: Mapped[str | None] = mapped_column(String)
    acknowledges: Mapped[str | None] = mapped_column(String)

    device: Mapped["Device"] = relationship(back_populates="com_objects")
    links: Mapped[list["ComObjectLink"]] = relationship(
        back_populates="com_object", cascade="all, delete-orphan"
    )


class GroupRange(_SourceIdentity, Base):
    """A node in the recursive group-address range tree (main → middle under ThreeLevel)."""

    __tablename__ = "group_ranges"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    installation_id: Mapped[int] = mapped_column(
        ForeignKey("installations.id"), nullable=False, index=True
    )
    parent_id: Mapped[int | None] = mapped_column(
        ForeignKey("group_ranges.id"), index=True
    )
    range_start: Mapped[int] = mapped_column(Integer, nullable=False)
    range_end: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # Descriptive metadata carried over from the imported .knxproj.
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    comment: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # Pass through line/backbone couplers unconditionally (``Unfiltered``). (KNX PR #651.)
    unfiltered: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # The range's ``@Security``: "On" or "Off" forces it on every group address and range below,
    # "Auto" (or None) leaves them their own (see :mod:`.core.ga_security`).
    security_mode: Mapped[str | None] = mapped_column(String)
    # Editor data, not exported: another program (a visualisation, Home Assistant) writes the group
    # addresses below this range, so they have a value source without a device of the project.
    written_by_another_program: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )

    installation: Mapped["Installation"] = relationship(back_populates="group_ranges")
    parent: Mapped["GroupRange | None"] = relationship(
        back_populates="children", remote_side="GroupRange.id"
    )
    children: Mapped[list["GroupRange"]] = relationship(
        back_populates="parent", cascade="all, delete-orphan"
    )
    group_addresses: Mapped[list["GroupAddress"]] = relationship(
        back_populates="group_range", cascade="all, delete-orphan"
    )


class GroupAddress(_SourcePuid, Base):
    """A group address held in a leaf group range."""

    __tablename__ = "group_addresses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    group_range_id: Mapped[int] = mapped_column(
        ForeignKey("group_ranges.id"), nullable=False, index=True
    )
    address: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    datapoint_type: Mapped[str | None] = mapped_column(String)
    # Descriptive metadata carried over from the imported .knxproj.
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    comment: Mapped[str] = mapped_column(Text, nullable=False, default="")
    data_secure: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Marked as a central/"main" group address (``Central``), carried over for round-trip.
    central: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Pass through line/backbone couplers unconditionally (``Unfiltered``). (KNX PR #651.)
    unfiltered: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Marked as a global/broadcast group address (``Global``), carried over for round-trip.
    is_global: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Editor data, not exported: another program (a visualisation, Home Assistant) writes this
    # group address, so it has a value source without a device of the project.
    written_by_another_program: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )
    # Group-address security that xknxproject reduces to the ``data_secure`` bool, captured verbatim
    # for a faithful round-trip: ``@Security`` (mode), ``@Key`` (the AES key) and ``@Context``.
    # ``None`` when absent.
    security_mode: Mapped[str | None] = mapped_column(String)
    security_key: Mapped[str | None] = mapped_column(String)
    context: Mapped[str | None] = mapped_column(String)
    # The GroupAddress @Id from the imported .knxproj (e.g. ``P-04BB-0_GA-7``), kept so stored
    # references to it (a bus interface's ``Connector``) resolve on export. Empty for a group
    # address created in the editor.
    source_id: Mapped[str] = mapped_column(String, nullable=False, default="")

    group_range: Mapped["GroupRange"] = relationship(back_populates="group_addresses")
    links: Mapped[list["ComObjectLink"]] = relationship(
        back_populates="group_address", cascade="all, delete-orphan"
    )
    function_links: Mapped[list["FunctionGroupAddress"]] = relationship(
        back_populates="group_address", cascade="all, delete-orphan"
    )


class ComObjectLink(Base):
    """A link from a com-object instance to a group address. ``is_sending`` marks the one group
    address the object transmits to; the others are receive-only. (The IR encodes this by position
    as the first ``Links`` entry; here the bit is stored directly.)"""

    __tablename__ = "com_object_links"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    com_object_id: Mapped[int] = mapped_column(
        ForeignKey("com_objects.id"), nullable=False, index=True
    )
    group_address_id: Mapped[int] = mapped_column(
        ForeignKey("group_addresses.id"), nullable=False, index=True
    )
    is_sending: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    com_object: Mapped["ComObject"] = relationship(back_populates="links")
    group_address: Mapped["GroupAddress"] = relationship(back_populates="links")


class Space(_SourceIdentity, Base):
    """A node in the building/location tree (recursive: building -> floor -> room -> ...), imported
    from the .knxproj project's locations. ``space_type`` is the project type string (e.g. ``Building``,
    ``Floor``, ``Room``). ``order`` preserves the project's original sibling order."""

    __tablename__ = "spaces"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    installation_id: Mapped[int] = mapped_column(
        ForeignKey("installations.id"), nullable=False, index=True
    )
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("spaces.id"), index=True)
    space_type: Mapped[str] = mapped_column(String, nullable=False, default="")
    name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    number: Mapped[str] = mapped_column(String, nullable=False, default="")
    # ``@Usage`` as an id of the master data (``SU-<int>``); ``usage_text`` is its translation.
    usage: Mapped[str] = mapped_column(SpaceUsageId, nullable=False, default="")
    usage_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    comment: Mapped[str] = mapped_column(Text, nullable=False, default="")
    completion_status: Mapped[str] = mapped_column(
        String, nullable=False, default=UNDEFINED_STATUS
    )
    # The space's "Current Line" (``@DefaultLine``): a device added to the space, or to a space below
    # it that has none of its own, is placed on this line. None when the space has none.
    default_line_id: Mapped[int | None] = mapped_column(
        ForeignKey("lines.id"), index=True
    )
    # The ``@Context`` xknxproject drops, round-tripped verbatim. Empty when the source had none.
    context: Mapped[str] = mapped_column(String, nullable=False, default="")
    order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    installation: Mapped["Installation"] = relationship(back_populates="spaces")
    parent: Mapped["Space | None"] = relationship(
        back_populates="children", remote_side="Space.id"
    )
    children: Mapped[list["Space"]] = relationship(
        back_populates="parent", cascade="all, delete-orphan"
    )
    devices: Mapped[list["Device"]] = relationship(back_populates="space")
    functions: Mapped[list["Function"]] = relationship(
        back_populates="space", cascade="all, delete-orphan"
    )
    default_line: Mapped["Line | None"] = relationship()


class Function(_SourceIdentity, Base):
    """A function assigned to a space (``Function``): a named grouping of group addresses by
    role (e.g. a light's switch/status/dimming addresses)."""

    __tablename__ = "functions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    space_id: Mapped[int] = mapped_column(
        ForeignKey("spaces.id"), nullable=False, index=True
    )
    function_type: Mapped[str] = mapped_column(String, nullable=False, default="")
    name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    usage_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # Descriptive metadata carried over from the imported .knxproj.
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    comment: Mapped[str] = mapped_column(Text, nullable=False, default="")
    completion_status: Mapped[str] = mapped_column(
        String, nullable=False, default=UNDEFINED_STATUS
    )
    # Non-displayed Function attributes xknxproject drops, round-tripped verbatim (``@Implements``,
    # ``@Number``, ``@DefaultGroupRange`` id, ``@Context``). Empty when the source had none.
    implements: Mapped[str] = mapped_column(String, nullable=False, default="")
    number: Mapped[str] = mapped_column(String, nullable=False, default="")
    default_group_range: Mapped[str] = mapped_column(String, nullable=False, default="")
    context: Mapped[str] = mapped_column(String, nullable=False, default="")
    order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    space: Mapped["Space"] = relationship(back_populates="functions")
    group_addresses: Mapped[list["FunctionGroupAddress"]] = relationship(
        back_populates="function", cascade="all, delete-orphan"
    )


class FunctionGroupAddress(_SourceIdentity, Base):
    """A group address referenced by a function, with its ``role`` within that function."""

    __tablename__ = "function_group_addresses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    function_id: Mapped[int] = mapped_column(
        ForeignKey("functions.id"), nullable=False, index=True
    )
    group_address_id: Mapped[int] = mapped_column(
        ForeignKey("group_addresses.id"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(String, nullable=False, default="")
    # The GroupAddressRef's own ``@Name`` and ``@Context``, round-tripped verbatim. Empty when
    # absent.
    name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    context: Mapped[str] = mapped_column(String, nullable=False, default="")

    function: Mapped["Function"] = relationship(back_populates="group_addresses")
    group_address: Mapped["GroupAddress"] = relationship(
        back_populates="function_links"
    )


class Trade(_SourceIdentity, Base):
    """A trade (Gewerke): a named grouping of devices by discipline, in a recursive tree, imported
    from the .knxproj Installation ``Trades``. ``order`` preserves the original sibling order.

    The tree is read verbatim from the raw project XML, as ``xknxproject`` gives neither its
    comment, completion status and context nor the references to devices on no line, and
    re-emitted on export (the referenced devices resolve through :class:`TradeDevice`)."""

    __tablename__ = "trades"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    installation_id: Mapped[int] = mapped_column(
        ForeignKey("installations.id"), nullable=False, index=True
    )
    parent_id: Mapped[int | None] = mapped_column(ForeignKey("trades.id"), index=True)
    name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    number: Mapped[str] = mapped_column(String, nullable=False, default="")
    comment: Mapped[str] = mapped_column(Text, nullable=False, default="")
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # Trade_t @CompletionStatus (default "Undefined") and @Context, preserved verbatim on round-trip.
    completion_status: Mapped[str] = mapped_column(String, nullable=False, default="")
    context: Mapped[str] = mapped_column(Text, nullable=False, default="")
    order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Trade/DeviceInstanceRef @RefIds pointing to devices not placed on any line (unassigned), which
    # resolve to no TradeDevice row; kept verbatim so the trade's membership round-trips on export.
    unresolved_device_refs: Mapped[list[str] | None] = mapped_column(JSON)

    installation: Mapped["Installation"] = relationship(back_populates="trades")
    parent: Mapped["Trade | None"] = relationship(
        back_populates="children", remote_side="Trade.id"
    )
    children: Mapped[list["Trade"]] = relationship(
        back_populates="parent", cascade="all, delete-orphan"
    )
    devices: Mapped[list["TradeDevice"]] = relationship(
        back_populates="trade",
        cascade="all, delete-orphan",
        order_by="TradeDevice.order",
    )


class TradeDevice(Base):
    """A device referenced by a trade (``Trade/DeviceInstanceRef``), preserving its order.

    The ``device_id`` FK is ``ON DELETE CASCADE`` so removing a device also drops its trade
    memberships (the association carries no data of its own)."""

    __tablename__ = "trade_devices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    trade_id: Mapped[int] = mapped_column(
        ForeignKey("trades.id"), nullable=False, index=True
    )
    device_id: Mapped[int] = mapped_column(
        ForeignKey("devices.id", ondelete="CASCADE"), nullable=False, index=True
    )
    order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    trade: Mapped["Trade"] = relationship(back_populates="devices")
    device: Mapped["Device"] = relationship(back_populates="trade_links")


class ProductData(Base):
    """The product data of one hardware program the imported product data does not cover (a device
    added in the editor, or given another application program), taken from the product file it came
    from: only its part, as a ZIP of ``M-XXXX/*`` members (a ``Hardware.xml`` with just its hardware
    and the products used with it, its catalog entries, application program and baggages). With the
    imported data, the project carries the product data of every device and opens with them
    editable on any computer. One row per program, so adding one never repacks the others. Not part
    of the undo history."""

    __tablename__ = "product_data"

    hardware2program_ref_id: Mapped[str] = mapped_column(String, primary_key=True)
    # The products of the program's hardware the data has (JSON list): a device with another one
    # needs the row made again.
    product_ref_ids: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list
    )
    data: Mapped[bytes] = mapped_column(LargeBinary, nullable=False, deferred=True)


class DeviceSnapshot(Base):
    """What the editor derived from a device's application when it last evaluated it (its group
    objects), so a project opens without loading every application.

    ``key`` identifies everything the snapshot was derived from; a snapshot whose key no longer
    matches is ignored and replaced. ``data`` is JSON in the editor's own format. Not part of the
    undo history and not exported."""

    __tablename__ = "device_snapshots"

    device_id: Mapped[int] = mapped_column(
        ForeignKey("devices.id", ondelete="CASCADE"), primary_key=True
    )
    key: Mapped[str] = mapped_column(String, nullable=False)
    data: Mapped[str] = mapped_column(Text, nullable=False)


class DeviceExportInputSnapshot(Base):
    """Derived trees and module arguments, independent of the event history. Created by its
    first write (see ``created_on_write``), so reading a project does not change its file."""

    __tablename__ = "device_export_inputs"
    __table_args__ = {"info": {"created_on_write": True}}  # noqa: RUF012

    device_id: Mapped[int] = mapped_column(
        ForeignKey("devices.id", ondelete="CASCADE"), primary_key=True
    )
    key: Mapped[str] = mapped_column(String, nullable=False)
    data: Mapped[str] = mapped_column(Text, nullable=False)


class DeviceLoad(Base):
    """The last load of a device that restoring a backup took out of the project, or left there in
    another state (see :mod:`.core.carry_loaded`). Without it, going back to the later state could
    not tell that nothing was loaded since. Created by its first write (see ``created_on_write``).
    Not part of the undo history and not exported."""

    __tablename__ = "device_loads"
    __table_args__ = {"info": {"created_on_write": True}}  # noqa: RUF012

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # The device's id in the project it was in. No foreign key: it may be in no row here.
    device_id: Mapped[int] = mapped_column(Integer, nullable=False)
    loaded_revision: Mapped[int] = mapped_column(Integer, nullable=False)
    last_download: Mapped[str | None] = mapped_column(String)
    # The individual address it was loaded with (with the installation, empty when that is not
    # known) and its serial number: another device with one of them holds something else since.
    address: Mapped[str] = mapped_column(String, nullable=False, default="")
    serial_number: Mapped[str] = mapped_column(String, nullable=False, default="")
    # The restored project had the device too. It can have loaded it again and forgotten that, so
    # the entry alone does not tell that nothing was loaded since.
    shared: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Only tells that something was loaded at the address: the device was given another one after
    # that, was unloaded, or its download was cut off.
    past: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # No load: a restore counted the device's revision up to this one.
    raised: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class RunningDownload(Base):
    """A download or unload of a device that runs. Its end removes the row, so one found on opening
    the project is of an editor that ended before it could record how the download ended (a crash,
    a power failure). Created by its first write (see ``created_on_write``). Not part of the undo
    history and not exported."""

    __tablename__ = "running_downloads"
    __table_args__ = {"info": {"created_on_write": True}}  # noqa: RUF012

    device_id: Mapped[int] = mapped_column(
        ForeignKey("devices.id", ondelete="CASCADE"), primary_key=True
    )
    # A DownloadScope value.
    scope: Mapped[str] = mapped_column(String, nullable=False)
    # A partial download that loads the medium configuration too.
    medium_config: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


HistoryOrigin = Literal["user", "mcp"]


class Event(Base):
    """The undo/redo history; ``data`` is the serialized command payload including before-values."""

    __tablename__ = "events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    type: Mapped[str] = mapped_column(String, nullable=False)
    data: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    timestamp: Mapped[datetime.datetime] = mapped_column(DateTime, nullable=False)
    reverted: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    origin: Mapped[HistoryOrigin] = mapped_column(
        String, default="user", server_default="user"
    )
