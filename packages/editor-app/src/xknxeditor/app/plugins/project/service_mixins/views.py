from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, NamedTuple

from xknxeditor.app.plugins.project.service_mixins.carry_over import (
    ObjectSettings,
)
from xknxeditor.app.plugins.project.service_mixins.plugin_copy import (
    CopiedParameters,
    PluginData,
)

if TYPE_CHECKING:
    from xknxeditor.catalog import ProductSummary
    from xknxeditor.proj.core.import_notes import ImportLoss
    from xknxeditor.proj.core.service import (
        ForcedSecurity,
        SpaceDeviceInfo,
        SpaceInfo,
        TradeInfo,
        WrittenByAnotherProgramFrom,
    )

__all__ = [
    "AddedDevices",
    "Assignment",
    "BuildingsView",
    "BusInterfaceInfo",
    "ChannelEdit",
    "ChannelsOfDevicesEdit",
    "CouplerFilterTable",
    "CouplerRouting",
    "CouplerWithoutFilterTable",
    "DeviceConfigClipboard",
    "DeviceProduct",
    "ElementDetails",
    "FilterTableEntry",
    "FunctionOfGroupAddress",
    "GroupAddressInfo",
    "MissingLinks",
    "ProjectInfo",
    "ProjectTrace",
    "RemovedLink",
    "RemovesLinks",
    "RouteCoupler",
    "SuggestedGroupAddresses",
]


@dataclass(frozen=True)
class RemovedLink:
    """A group address link a parameter change removed with its group object, as shown."""

    group_object: str  # as the history names it, e.g. "1.1.5 #1 Step"
    group_address: str  # e.g. "0/0/1 Light"


@dataclass(frozen=True)
class MissingLinks:
    """What a group object did not get of the links pasted onto it, as their group addresses were
    deleted after copying."""

    group_object: str  # as the history names it, e.g. "1.1.5 #1 Step"
    # As they were when copied, e.g. "5/0/1 Garage door".
    group_addresses: tuple[str, ...]
    # None of the copied ones is left: the object keeps the links it has.
    kept: bool = False
    # The group address it sends on now, when the one it was to send on is missing.
    sends_on: str = ""


class RemovesLinks(ValueError):
    """A parameter change was refused, as it would remove ``links`` (see
    :meth:`ProjectService.refuse_removed_links`)."""

    def __init__(self, links: list[RemovedLink]) -> None:
        super().__init__(
            ", ".join(f"{link.group_object}: {link.group_address}" for link in links)
        )
        self.links = links


@dataclass(frozen=True)
class ChannelEdit[PrimaryResult]:
    """What "Apply changes to all channels" did, besides the edit of the parameter itself."""

    result: PrimaryResult
    applied: list[str]  # the same parameter in the other channels that took the value
    skipped: list[str]  # names of the channels that have no such parameter to edit now
    rejected: list[tuple[str, str, str]]  # (parameter, name of its channel, message)
    # The links the edits of the other channels removed, as in ``Device.last_lost_links``.
    lost_links: list[dict[str, Any]] = field(default_factory=list[dict[str, Any]])

    @property
    def left_out(self) -> list[str]:
        """The names of the channels that keep their value."""
        return [*self.skipped, *(name for _, name, _ in self.rejected)]


@dataclass(frozen=True)
class ChannelsOfDevicesEdit:
    """What an edit in all channels of all identical devices did."""

    # By the node id of each device that took the value.
    changed: dict[int, ChannelEdit[None]]
    # The node ids of the devices where no channel took it.
    left_out: list[int]

    @property
    def channels(self) -> int:
        """In how many channels the value was set (0: the parameter belongs to no channel)."""
        edits = self.changed.values()
        if not any(edit.applied or edit.left_out for edit in edits):
            return 0
        return sum(1 + len(edit.applied) for edit in edits)


@dataclass
class DeviceConfigClipboard:
    """A copied device configuration for pasting onto another device of the same application.

    ``params`` are (ref_id, value) parameter overrides. ``links`` are
    (com_object_number, com_object_size, group_address_id, is_sending) tuples, re-attached to a
    target's com-objects matched by number (guarded by object size). Their group addresses are
    ids of the project copied from: they are only linked in its ``session``
    (:attr:`ProjectService.download_generation`). ``objects`` are the flags of the group
    objects, matched like the links: their texts, priority and datapoint type are the target's
    own. ``addresses`` are the texts of the group addresses of ``links`` by their ids, to name
    those that are deleted before pasting. Of a Carel gateway ``params`` are all of the configuration, and ``carel_types`` the
    datapoint types of its objects, which belong to its datapoints. ``copied`` tells what of the
    parameters is not among ``params``. ``dali_lines`` are the DALI lines of a Gira / Insta gateway
    whose lamps and sensors are among them (see :func:`~xknxeditor.app.gira_dali.lines_with_device_data`)."""

    app_id: str
    source_label: str
    params: list[tuple[str, str]]
    links: list[tuple[int, str, int, bool]]
    session: int
    addin_data: tuple[tuple[str, str, bytes, str], ...] = ()
    objects: tuple[ObjectSettings, ...] = ()
    plugin_data: PluginData = field(default_factory=PluginData)
    carel_types: tuple[ObjectSettings, ...] = ()
    addresses: dict[int, str] = field(default_factory=dict[int, str])
    copied: CopiedParameters = field(default_factory=CopiedParameters)
    dali_lines: frozenset[int] = frozenset()


@dataclass(frozen=True)
class DeviceProduct:
    """Display fields of a device's product, stored on the device like an imported one has them."""

    product_name: str = ""
    hardware_name: str = ""
    order_number: str = ""
    manufacturer_name: str = ""

    @classmethod
    def of(
        cls, product: "ProductSummary", product_name: str | None = None
    ) -> "DeviceProduct":
        """The fields of catalog product ``product``; ``product_name`` in place of its own name
        (its name in the product language)."""
        return cls(
            product_name=product_name or product.name or "",
            hardware_name=product.hardware_name or "",
            order_number=product.order_number or "",
            manufacturer_name=product.manufacturer_name or "",
        )


@dataclass(frozen=True)
class AddedDevices:
    """What :meth:`ProjectService.add_same_devices` added, and what kept it from adding more."""

    node_ids: list[int]
    # The line has no free individual address left.
    line_full: bool = False
    # Why the next device was refused, as the user is told; "" when none was.
    refused: str = ""


@dataclass(frozen=True)
class FunctionOfGroupAddress:
    """A building function a group address is in: what it is for there (``role``, "" for none)
    and the building parts the function is in, from the top."""

    function_id: int
    name: str
    function_type: str
    role: str
    space_id: int
    places: tuple[str, ...]


@dataclass(frozen=True)
class ElementDetails:
    """What the details of a selected area, line, segment, group range, group address or
    building function show. ``title_kind`` names it in the tab ("area", "line", "segment",
    "main_group", "middle_group", "group_range", "group_address", "function"); a line's address
    shows after its area's (``prefix`` "1."), a middle group's after its main group's ("1/").
    ``status`` is the element's "Status" for the kinds that have one, else None; a segment and a
    function have no address (``has_address``). A line and a segment have a ``medium``, an RF or
    PL one its ``domain_address`` as shown ("" for none). A group address and a main or middle
    group have their own ``security`` ("Auto", "On" or "Off"), with the group above them that
    forces one (``forced_by``); a group address is ``central`` or not."""

    kind: str
    element_id: int
    title_kind: str
    name: str
    description: str
    prefix: str
    address: str
    editable: bool = True
    status: str | None = None
    has_address: bool = True
    medium: str | None = None
    # The media its "Medium" offers but the rules refuse for it, with the reason (a segment on a
    # line that is not IP cannot be IoT).
    refused_media: dict[str, str] = field(default_factory=dict[str, str])
    domain_address: str = ""
    security: str | None = None
    forced_by: "ForcedSecurity | None" = None
    central: bool | None = None
    # A group address's or a main or middle group's own "Written by Another Program" mark (None
    # for other elements), and the group above it that marks it so (None for none).
    written_by_another_program: bool | None = None
    written_by_another_program_from: "WrittenByAnotherProgramFrom | None" = None
    # A group address's data point type ("DPST-16-1", "" for none); None for other elements.
    datapoint_type: str | None = None
    # A trade's number (a free text); None for other elements.
    number: str | None = None
    # The backbone's IP routing: network latency (ms), multicast address, its security ("Auto",
    # "On" or "Off"), and its bus connection: the ``Parameter`` of its ``<BusAccess>`` ("" for
    # "Automatic") and as shown.
    latency: int | None = None
    multicast_address: str = ""
    backbone_security: str | None = None
    bus_access: str = ""
    bus_connection: str = ""


@dataclass(frozen=True)
class BuildingsView:
    """The three sections of the Buildings panel at one project revision."""

    spaces: list["SpaceInfo"] = field(default_factory=list["SpaceInfo"])
    trades: list["TradeInfo"] = field(default_factory=list["TradeInfo"])
    unassigned: list["SpaceDeviceInfo"] = field(default_factory=list["SpaceDeviceInfo"])


@dataclass
class ProjectInfo:
    id: str
    name: str
    group_address_style: str
    guid: str
    created_by: str
    last_modified: str
    schema_version: str
    tool_version: str
    # The installation's own name (an ETS project can hold several named installations); captured
    # from the raw XML on import. Empty for a single, unnamed installation.
    installation_name: str = ""
    # Protection artifacts carried over from the imported .knxproj (shown as presence/size,
    # not raw dumps): the source project id the certificate is bound to, the signed master data,
    # the ".validation" file and the "<pid>.certificate".
    original_project_id: str = ""
    master_data_size: int = 0
    validation_size: int = 0
    certificate_size: int = 0
    # The project is password protected: its exports carry the project folder encrypted.
    password_protected: bool = False
    # The project's CodePage (None: the system language), see ProjectService.project_code_page.
    code_page: str | None = None
    # What the import of the project could not take over (see get_import_notes).
    import_notes: "tuple[ImportLoss, ...]" = ()
    # The numbers ETS keeps with a project, as imported ("" without them); the editor only shows
    # them. The project's comment is read with ProjectService.comment("project", 0).
    project_number: str = ""
    contract_number: str = ""


@dataclass
class ProjectTrace:
    """One project-log entry. ``comment`` is verbatim from the source (it is encrypted on disk);
    ``comment_plain`` is the decrypted text when a trace key is installed, else ``None``."""

    date: str
    user_name: str
    comment: str
    comment_plain: str | None = None
    # The comment is stored encrypted and cannot be read (no trace key installed).
    encrypted: bool = False


class RouteCoupler(NamedTuple):
    """A coupler of the project on the routes to devices (see
    :meth:`ProjectService.route_couplers`): its individual address, the medium of its primary
    and of its secondary side (``MT-…``), whether a download makes it block point-to-point and
    broadcast messages; whether it routes system broadcasts onto IP (a KNXnet/IP router whose
    application supports it), passes secured system broadcasts (its application is secure
    enabled), and speaks KNX RF Multi (a TP1/RF Media Coupler)."""

    address: str
    primary: str
    secondary: str
    blocking: bool
    ip_system_broadcast: bool = False
    secure_system_broadcast: bool = False
    rf_multi: bool = False


@dataclass
class GroupAddressInfo:
    id: int
    address: str
    name: str
    datapoint_type: str | None = None
    description: str = ""
    comment: str = ""
    data_secure: bool = False
    raw: int = 0  # raw 16-bit group-address value (style-independent; matches xknx GroupAddress.raw)
    # Its own Security mode (None = default, Auto), the group above it that forces one, and
    # whether it is marked central.
    security_mode: str | None = None
    forced_by: "ForcedSecurity | None" = None
    central: bool = False
    # Marked as written by another program itself, and the main or middle group above it that
    # marks everything below it so (None for none).
    written_by_another_program: bool = False
    written_by_another_program_from: "WrittenByAnotherProgramFrom | None" = None

    @property
    def has_another_program_sender(self) -> bool:
        """Written by another program, marked on itself or on a group above it."""
        return (
            self.written_by_another_program
            or self.written_by_another_program_from is not None
        )


@dataclass(frozen=True)
class FilterTableEntry:
    """One routed group address of a coupler's filter table."""

    raw: int  # raw 16-bit group-address value
    address: str  # the style-formatted address ("1/2/3")
    name: str
    datapoint_type: str | None


class CouplerWithoutFilterTable(NamedTuple):
    """A coupler that gets no filter table where it is, the individual address it needs, the name
    of the device that has it (None: free), and whether it can also be a repeater, which needs no
    other address."""

    node_id: int
    address: str
    used_by: str | None
    may_repeat: bool


@dataclass(frozen=True)
class CouplerFilterTable:
    """A coupler's computed group-address filter table: the addresses it routes."""

    device_address: str
    device_name: str
    entries: list[FilterTableEntry]  # sorted by raw value


@dataclass(frozen=True)
class BusInterfaceInfo:
    """A bus interface of an IP device (a tunnel, its USB port) with the group addresses assigned
    to it: what a visualisation connected through it uses. ``address`` is the individual address
    it uses, the device's own (``index`` 0) or its additional address ``index``; ``None`` while
    that is not set, the interface is not in use then."""

    ref_id: str
    access: str  # "Tunneling", "USB", "Routing" or "Internal"
    index: int
    address: str | None
    name: str  # of the additional address
    group_addresses: list[GroupAddressInfo]


@dataclass(frozen=True)
class CouplerRouting:
    """How many group addresses a coupler routes, now and after a change that is not made yet."""

    node_id: int
    address: str
    name: str
    before: int
    after: int


@dataclass(frozen=True)
class SuggestedGroupAddresses:
    """The group addresses a program connected through a tunnel uses that are not assigned to the
    tunnel yet: by id, with the names of what uses each there. ``not_in_project`` counts those
    it uses that the project does not have."""

    users: Mapping[int, tuple[str, ...]]
    not_in_project: int = 0


@dataclass
class Assignment:
    id: int
    com_object_id: int
    group_address_id: int
    is_sending: bool
