# The @mcp.tool decorator registers each tool via its side effect, not a direct call.
# pyright: reportUnusedFunction=false
"""DALI tools (BUS): the commissioning of a DALI gateway's bus as its DALI tabs do it.

MDT, Theben and related gateways: scan a DALI channel, identify an ECG or a group, run a new or a
post installation, and program the ECG numbers, groups, scenes and time control; a programmed channel is saved into the device's
backup data in the project, as the tab does. Siemens KNX/DALI Gateway plus N 141/03: a read-only
scan and programming the DALI device data the project holds for it.

The Schneider MTN6725-0004 is written with application version 4.0 only; with any other version,
and on the Schneider MTN6725-0003 (application versions 1.1 and 4.0), Theben S64/S128 KNX V2
(application version 2.1), Schneider MTN6725-0101, IPAS 4101-145-11/-21, Ekinex
EK-BF1-TP-D1/-D2, Johnson Controls GRDALI-TW01/-TW02/-TW13-KNX, Eelectron IC01D01DAL and
IC01D03DAL and Intesis INKNXDAL0640300, everything that writes is refused.

As in the tab, programming ECG numbers and groups needs a scan first. Only requested ECGs enter the plan;
the commissioner reads the other assignments immediately before writing.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, cast

from fastmcp.exceptions import ToolError

from editor_mcp.context import HostPath, McpContext, make_tool, no_connection
from editor_mcp.tools.connection import (
    await_operation,
    not_started,
    run_queued_action,
)
from editor_mcp.tools.project import require_device
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.dali.profiles import is_read_only

if TYPE_CHECKING:
    from fastmcp import FastMCP

    from xknxeditor.app.device import Device
    from xknxeditor.app.programming_dali import GatewayTables
    from xknxeditor.dali import DaliBusState, EcgAssignment, Scene
    from xknxeditor.dali.siemens import SiemensN141BusState

IdentifyAction = Literal["blink", "stop_blink", "on", "off"]
Installation = Literal["new", "post"]
GroupChoice = int | Literal["single", "unassigned"]


@dataclass
class _Channel:
    """The last scan of one DALI channel, with the application the gateway had then and the
    version of the lamps' numbers (``LampNumbers``)."""

    scan: DaliBusState
    app_id: str | None
    version: int


def _group_value(group_index: int) -> int | str | None:
    from xknxeditor.dali.model import GROUP_SINGLE, GROUP_UNASSIGNED, MAX_GROUP

    if 0 <= group_index < MAX_GROUP:
        return group_index
    if group_index == GROUP_SINGLE:
        return "single"
    if group_index == GROUP_UNASSIGNED:
        return "unassigned"
    return None


def _group_index(choice: Any) -> int:
    from xknxeditor.dali.model import GROUP_SINGLE, GROUP_UNASSIGNED, MAX_GROUP

    if choice == "single":
        return GROUP_SINGLE
    if choice == "unassigned":
        return GROUP_UNASSIGNED
    if isinstance(choice, int) and 0 <= choice < MAX_GROUP:
        return choice
    raise ToolError(
        f"group must be 0-{MAX_GROUP - 1}, 'single' or 'unassigned', not {choice!r}"
    )


def scan_dict(node_id: int, channel: int, scan: DaliBusState) -> dict[str, Any]:
    """A scan as the tools return it."""
    from xknxeditor.dali.model import SHORT_ADDR_UNASSIGNED

    return {
        "node_id": node_id,
        "channel": channel,
        "firmware": ".".join(map(str, scan.firmware)) if scan.firmware else None,
        "ecgs": [
            {
                "slot": e.slot,
                "ecg_number": (
                    None
                    if e.ets_ecg_index == SHORT_ADDR_UNASSIGNED
                    else e.ets_ecg_index
                ),
                "group": _group_value(e.group_index),
                "type": e.ecg_type,
                "sub_type": e.sub_type,
                "long_address": e.long_address,
                "min_value": e.min_value,
                "alarm": e.alarm,
            }
            for e in scan.present_ecgs
        ],
        "groups": [
            {
                "index": g.index,
                "ecg_count": g.ecg_count,
                "lamp_failures": g.lamp_failures,
                "ecg_failures": g.ecg_failures,
                "run_hours": g.run_hours,
            }
            for g in scan.groups
        ],
    }


def _ecg_index(number: Any) -> int:
    from xknxeditor.dali.model import MAX_ECG, SHORT_ADDR_UNASSIGNED

    if number is None:
        return SHORT_ADDR_UNASSIGNED
    if (
        isinstance(number, int)
        and not isinstance(number, bool)
        and 0 <= number < MAX_ECG
    ):
        return number
    raise ToolError(f"ecg_number must be 0-{MAX_ECG - 1} or null, not {number!r}")


def siemens_scan_dict(node_id: int, scan: SiemensN141BusState) -> dict[str, Any]:
    return {
        "node_id": node_id,
        "line": scan.line,
        "ecgs": [
            {
                "slot": e.slot,
                "short_address": e.short_address,
                "random_address": e.random_address,
                "type": e.type,
                "min_physical_level": e.min_phys_dim_value,
            }
            for e in scan.present_ecgs
        ],
    }


def register(mcp: FastMCP, ctx: McpContext) -> None:
    tool = make_tool(mcp, ctx)
    service = ctx.api.connection
    channels: dict[tuple[int, int], _Channel] = {}
    channel_generation: int | None = None

    @tool("read")
    def project_insta_dgwd_read(
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, str]:
        """Export complete offline DALI parameters as .dgwd XML with a SHA256 revision.
        Select node_id OR device_address. Returns xml and revision for project_insta_dgwd_import.
        Includes hidden fields, defaults and module instances; no bus access.
        Supported applications: Gira, Jung, Steinel and Feller C030/C031 v21 and v22, Hager
        E80A/E809 v21 and v22, Elsner 10CB/10CA v10 and v11, Insta and Stiliger C030/C031 v2A,
        Blumotix C030 v22, and Casambi C030/C031 v22.
        The exchange does not contain KNX group-address links.
        """
        import hashlib

        def read() -> dict[str, str]:
            project = ctx.api.project
            device = require_device(project, node_id, device_address)
            data = project.export_insta_dgwd(device)
            return {
                "xml": data.decode("utf-8"),
                "revision": hashlib.sha256(data).hexdigest(),
            }

        return ctx.run_locked(read)

    @tool("write", edits_project=True)
    def project_insta_dgwd_import(
        revision: str,
        node_id: int | None = None,
        device_address: str | None = None,
        xml: str | None = None,
        path: HostPath | None = None,
    ) -> dict[str, str]:
        """Import .dgwd parameters as one offline undo step after validating every value.
        Select node_id OR device_address and supply the revision from project_insta_dgwd_read.
        Supply exactly one of inline xml or path on the editor host (browser uploads use web_files).
        Application and module identities must match; compatible older versions follow the
        application's ReplacesVersions declaration. Older data-format imports reset defaults
        before applying saved values. KNX group-address links are not part of this format;
        links of objects removed by a parameter change are reconciled and included in undo.
        Returns the new revision. No bus access; does not program the gateway.
        """
        from pathlib import Path

        def change() -> dict[str, str]:
            if (xml is None) == (path is None):
                raise ValueError("Supply exactly one of path or xml")
            project = ctx.api.project
            device = require_device(project, node_id, device_address)
            data = (
                Path(path).read_bytes()
                if path is not None
                else (xml or "").encode("utf-8")
            )
            return {"revision": project.import_insta_dgwd(device, revision, data)}

        return ctx.run_locked(change)

    @tool("read")
    def project_e64pro_read(
        node_id: int | None = None,
        device_address: str | None = None,
        as_export: bool = False,
        channel: int = 0,
    ) -> dict[str, Any]:
        """Read the offline e64 Pro backup as XML plus its revision for project_e64pro_edit.
        Supply either a node ID or individual address. Slot and target indexes are the stored
        zero-based XML indexes. Row numbers are zero-based within the selected slot.
        Set as_export for the same standalone device XML as the DCA export button.
        editable: false for a gateway that is only read (Schneider MTN6725-0101, Eelectron
        IC01D03DAL, Johnson Controls GRDALI-TW13-KNX, Intesis INKNXDAL0640300): the tools that
        edit or import its saved data refuse it.

        Also reads the saved data of gateways that keep one backup per DALI channel (MDT
        SCN-DA641.04 / SCN-DA642.04, Eelectron, Schneider MTN6725-0003 / -0004, Theben S64/S128,
        IPAS 4101-145, Ekinex, Johnson Controls). channel (from 0) chooses it; as_export is not
        available. Further results for them:
        channels: the channels that can be read here. saved: false while the project has no data
        of the channel yet. xml is then what planning starts with (no scenes, no time control),
        and the first project_e64pro_edit with its revision saves it with the change. What the
        gateway already holds is not in it, and programming the plan later replaces it.
        group_colours: per group index the colour spaces project_e64pro_edit takes for it in a
        scene, by the group's parameters (1 xyY, 2 Kelvin, 4 RGB, 8 RGBW, 16 HSV, 32 HSVW);
        an empty list: none.
        template_functions: per template index the func values its commands can be given; a colour
        that no member of the template can show by its parameters is left out (RGB, RGBW and HSV go
        together). CallScene and ColourHSVW are never given anew, but stay where they are.
        """
        from xml.etree import ElementTree as ET

        from xknxeditor.app.plugin_blob_readers.dali_backup import e64pro

        def read() -> dict[str, Any]:
            project = ctx.api.project
            device = require_device(project, node_id, device_address)
            entry = project.dali_channel_data(device, channel)
            if entry is None:
                raise ValueError(S.E64_INVALID_CONFIGURATION)
            editable = not is_read_only(device.app.id if device.app else None)
            if entry[2] is not e64pro.E64PRO:
                if as_export:
                    raise ValueError(S.E64_UNSUPPORTED_OPERATION)
                root = e64pro.document(entry[1], entry[2])
                types = project.dali_color_types(device, channel)
                return {
                    "revision": e64pro.revision(entry[1]),
                    "xml": ET.tostring(root, encoding="unicode"),
                    "saved": entry[3],
                    "channels": project.dali_channels(device),
                    "editable": editable,
                    "group_colours": {
                        index: list(e64pro.group_colours(root, index, entry[2], types))
                        for group in root.findall("groups/*")
                        if (index := group.get("index")) is not None
                    },
                    "template_functions": {
                        index: list(
                            e64pro.template_functions(root, template, entry[2], types)
                        )
                        for template in root.findall("templates/Tpl")
                        if (index := template.get("index")) is not None
                    },
                }
            return {
                "revision": e64pro.revision(entry[1]),
                "editable": editable,
                "xml": (
                    project.export_e64pro(device).decode("utf-8")
                    if as_export
                    else ET.tostring(e64pro.document(entry[1]), encoding="unicode")
                ),
            }

        return ctx.run_locked(read)

    @tool("write", edits_project=True)
    def project_e64pro_import(
        xml: str | None = None,
        revision: str = "",
        node_id: int | None = None,
        device_address: str | None = None,
        path: HostPath | None = None,
    ) -> str:
        """Import a complete e64 Pro device XML as one offline undo step.
        Supply exactly one of path (a file on the editor host) or xml (inline XML).
        Supply the current revision from project_e64pro_read, or leave it empty
        if the device has no saved configuration. Returns the new SHA256 revision.
        """

        from xknxeditor.app.plugin_blob_readers.dali_backup import e64pro

        def change() -> str:
            project = ctx.api.project
            device = require_device(project, node_id, device_address)
            entry = e64pro.backup(device)
            expected = entry[1] if entry else None
            actual = e64pro.revision(expected)
            if actual != revision:
                raise ValueError("DALI revision changed")
            if (path is None) == (xml is None):
                raise ValueError("Supply exactly one of path or xml")
            from pathlib import Path

            payload = (
                Path(path).read_bytes()
                if path is not None
                else (xml or "").encode("utf-8")
            )
            data = project.import_e64pro(device, expected, payload)
            return e64pro.revision(data)

        return ctx.run_locked(change)

    @tool("write", edits_project=True)
    def project_e64pro_edit(
        revision: str,
        section: Literal[
            "scenes", "effects", "templates", "groups", "ecgs", "mds", "pbs", "gis"
        ],
        slot: str,
        action: Literal[
            "header",
            "set",
            "add",
            "remove",
            "copy",
            "up",
            "down",
            "member",
            "colour",
            "assign",
            "description",
            "import_descriptions",
            "clear_descriptions",
            "insert",
            "sort_time",
            "sort_function",
            "clear",
        ],
        row: int = -1,
        field: str = "",
        value: str = "",
        target: str = "",
        index: str = "",
        node_id: int | None = None,
        device_address: str | None = None,
        channel: int = 0,
    ) -> str:
        """Change one project backup field or row, as one undo step. Returns the new SHA256 revision.
        Pass revision from project_e64pro_read. header/set take an XML field and value (including
        keepValue/keepColor as True/False). add takes target groups/ecgs and target index for a scene
        or effect, or inserts a default template command. member sets a template target True/False.
        Template weekdays is seven binary digits, Sunday to Monday from left to right:
        0000001 = Monday, 1000000 = Sunday, 0011111 = Monday to Friday.
        Template func also supports CallScene/CallEffect: value is the zero-based target (0-15).
        CallEffect scaleMode is ScaleNoneEffectStart or ScaleNoneEffectStop (default stop).
        Template header mode is Disabled, Enabled or Controlled; it updates the KNX parameter too.
        SetMaxOnValue uses 1-100, default 100. Effect delay allows 0-10 and 20-200 in steps of 10.
        colour sets a supported colour space (field) and its encoded value together.
        remove/copy/up/down address a zero-based row. description sets the slot description
        (groups/ecgs/mds/pbs/gis/scenes/effects/templates). assign links an existing logical
        input row in mds/pbs/gis to physical instance index, or unlinks with index="".
        Read available logical and physical instances from project_e64pro_read XML.
        For multiple edits in one undo step use project_batch edit_e64pro. No bus connection.
        For templates, insert adds a default command before row, sort_time/sort_function
        order commands by time/function (then the other key), and clear removes all commands,
        keeping members and settings. clear_descriptions clears only the selected category.
        import_descriptions takes field=xml/txt and the file content in value, with slot="";
        categories groups/ecgs/mds/pbs/gis use GRP_TEXT/ECG_TEXT/MD_TEXT/PB_TEXT/GI_TEXT
        XML roots and one-based text@index. TXT lines map to successive slots, '' clears a slot.
        Entries omitted from an import remain unchanged. Invalid input is rejected atomically.

        For a gateway with one backup per DALI channel (see project_e64pro_read), channel (from 0)
        chooses the one to change; the others stay as they are. Only its scenes and
        templates can be changed here. Both: description (a new name has at most 20 characters).
        Scenes: header (knxScene, fadeTime), add (target groups only), remove, set (value, color)
        and colour, with a colour space of group_colours. Templates: header (mode, isOverwritable),
        member (ecgs only while the ECG is in no group), add, insert, copy, set (func out of
        template_functions, value, fadeIn, time, weekdays), remove, sort_time, sort_function and
        clear; there are no effects, resetOnMidnight and scaleMode. Decimals may have a point or a
        comma.
        """

        from xknxeditor.app.plugin_blob_readers.dali_backup import e64pro

        def change() -> str:
            device = require_device(ctx.api.project, node_id, device_address)
            entry = ctx.api.project.dali_channel_data(device, channel)
            if entry is None or e64pro.revision(entry[1]) != revision:
                raise ValueError("DALI revision changed")
            data = ctx.api.project.edit_e64pro(
                device,
                entry[1],
                e64pro.Edit(section, slot, action, row, field, value, target, index),
                channel,
            )
            return e64pro.revision(data)

        return ctx.run_locked(change)

    @tool("read")
    def project_e64pro_export_descriptions(
        section: Literal["groups", "ecgs", "mds", "pbs", "gis"],
        format: Literal["xml", "txt"] = "xml",
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> str:
        """Export a category's saved descriptions as XML or UTF-8 text, without bus access.

        XML uses one-based text@index and description attributes. TXT has one line per slot;
        '' represents an empty description. Text that TXT cannot preserve requires XML.
        Import with project_e64pro_edit import_descriptions, or project_batch edit_e64pro.
        """
        from xknxeditor.app.plugin_blob_readers.dali_backup import e64pro
        from xknxeditor.app.plugin_blob_readers.dali_backup.e64pro_descriptions import (
            export_descriptions,
        )

        def read() -> str:
            device = require_device(ctx.api.project, node_id, device_address)
            entry = e64pro.backup(device)
            if entry is None:
                raise ValueError("No DALI backup available")
            return export_descriptions(entry[1], section, format).decode("utf-8-sig")

        return ctx.run_locked(read)

    @tool("read")
    def project_e64pro_export_slot(
        section: Literal["scenes", "effects", "templates"],
        slot: str,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> str:
        """Export one saved scene, effect or time template as standalone XML. Slot is its zero-based index. No bus access."""
        from xknxeditor.app.plugin_blob_readers.dali_backup import e64pro

        def read() -> str:
            device = require_device(ctx.api.project, node_id, device_address)
            entry = e64pro.backup(device)
            if entry is None:
                raise ValueError(S.E64_INVALID_CONFIGURATION)
            return e64pro.export_slot(entry[1], section, slot).decode("utf-8")

        return ctx.run_locked(read)

    @tool("write", edits_project=True)
    def project_e64pro_import_slot(
        section: Literal["scenes", "effects", "templates"],
        slot: str,
        revision: str,
        path: HostPath,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> str:
        """Replace one saved slot from a Scene, Effect or Tpl XML file on the editor host.
        Pass revision from project_e64pro_read. One undo step, no bus access.
        Importing a scene/effect with a different index retains the destination description
        and KNX scene number/effect mode. Other slots are preserved. Returns the new revision.
        """
        from pathlib import Path
        from xml.etree import ElementTree as ET

        from xknxeditor.app.plugin_blob_readers.dali_backup import e64pro

        def change() -> str:
            device = require_device(ctx.api.project, node_id, device_address)
            entry = e64pro.backup(device)
            if entry is None or e64pro.revision(entry[1]) != revision:
                raise ValueError(S.E64_CONFIGURATION_CHANGED)
            parser = ET.XMLParser(
                target=ET.TreeBuilder(insert_comments=True, insert_pis=True)
            )
            xml = ET.tostring(
                ET.fromstring(Path(path).read_bytes(), parser=parser),
                encoding="unicode",
            )
            data = ctx.api.project.edit_e64pro(
                device, entry[1], e64pro.Edit(section, slot, "import", value=xml)
            )
            return e64pro.revision(data)

        return ctx.run_locked(change)

    @tool("read", open_world=True, queued=True)
    def connection_dali_report(
        node_id: int | None = None,
        device_address: str | None = None,
        channel: int = 0,
        refresh: bool = True,
        timeout: float = 120.0,
    ) -> dict[str, Any]:
        """Read IPAS e64 Pro/Theben P64 V2/MDT Pro64 diagnostics, also of their siblings of
        Schneider, Eelectron, Johnson Controls and Intesis: lamp/ECG/converter counts, error counts,
        failure percentages and saved emergency-light test results, including individual failure
        flags and converter state. Reads gateway properties only; starts no tests.
        refresh=false returns the last report shared with the GUI without bus access.
        Returns node_id, channel, read_at, summary, tests and exportable XML; no saved report returns {}.
        """
        from dataclasses import asdict

        from xknxeditor.app.plugin_blob_readers.dali_backup import e64pro

        device = _gateway(node_id, device_address, channel)
        if not e64pro.supports(device):
            raise ValueError(S.E64_INVALID_SELECTION)
        project = ctx.api.project
        if refresh:
            generation = ctx.run_locked(lambda: project.generation)
            from xknxeditor.dali import MdtDaliCommissioner
            from xknxeditor.dali.report import DiagnosticReport

            async def read(commissioner: MdtDaliCommissioner) -> DiagnosticReport:
                return await commissioner.read_report()

            fresh = _run(
                device,
                read,
                channel,
                timeout,
                S.E64_READ_REPORT,
                writes=False,
            )
            ctx.run_locked(
                lambda: project.store_dali_report(device, channel, generation, fresh)
            )
        report = ctx.run_locked(lambda: project.dali_report(device, channel))
        if report is None:
            return {}
        return {
            "node_id": device.node_id,
            "channel": channel,
            **asdict(report),
            "xml": report.to_xml(
                ctx.run_locked(lambda: e64pro.ecg_names(device))
            ).decode("utf-8"),
        }

    def _keep_scan(
        device: Device, channel: int, scan: DaliBusState, version: int
    ) -> None:
        channels[device.node_id, channel] = _Channel(
            scan, device.app.id if device.app is not None else None, version
        )

    def _last_scan(device: Device, channel: int) -> DaliBusState | None:
        """The channel's scan, unless the gateway got another application since or its lamps may
        have got other numbers, here or in the window."""
        state = channels.get((device.node_id, channel))
        app_id = device.app.id if device.app is not None else None
        version = ctx.api.project.dali_lamps.version(device.node_id, channel)
        if state is None or (state.app_id, state.version) != (app_id, version):
            return None
        return state.scan

    def _scanning[T](
        device: Device,
        channel: int,
        op: Callable[[Any], Awaitable[T]],
        *,
        renumbers: bool = False,
    ) -> Callable[[Any], Awaitable[tuple[T, int]]]:
        """``op``, whose result has a scan, with the version of the lamps' numbers the scan is
        for. ``renumbers``: ``op`` may give the lamps other numbers, so older scans no longer
        count, also when it fails or is canceled midway."""
        lamps = ctx.api.project.dali_lamps
        line = device.node_id, channel

        async def run(commissioner: Any) -> tuple[T, int]:
            version = lamps.changed(*line) if renumbers else lamps.version(*line)
            return await op(commissioner), version

        return run

    def _from_scan[T](
        device: Device, channel: int, op: Callable[[Any], Awaitable[T]]
    ) -> Callable[[Any], Awaitable[T]]:
        """``op``, planned from the last scan: refused when the lamps may have got other numbers
        while it waited in the queue."""
        line = device.node_id, channel
        return ctx.api.project.dali_lamps.expecting(*line, channels[line].version, op)

    def _ensure_connected() -> None:
        # Without an open connection the editor connects for the operation (see connection.py).
        if not service.can_reach_bus():
            raise no_connection(
                service,
                "no KNX connection; connect first with connection_connect (configured gateway) "
                "or connection_scan + connection_connect_gateway / connection_connect_usb",
            )

    def _gateway(
        node_id: int | None, device_address: str | None, channel: int
    ) -> Device:
        """The MDT/Theben DALI gateway (by ``node_id`` OR ``device_address``) with a channel
        ``channel``."""
        from xknxeditor.app.programming_dali import dali_channel_count
        from xknxeditor.dali.profiles import is_dali_dca_app

        def _read() -> tuple[Device, int]:
            device = require_device(ctx.api.project, node_id, device_address)
            info = ctx.api.project.get_device_info(device.node_id)
            order = getattr(info, "order_number", "") if info is not None else ""
            return device, dali_channel_count(
                order if isinstance(order, str) else "",
                app_id=device.app.id if device.app is not None else None,
            )

        nonlocal channel_generation
        generation = ctx.run_locked(lambda: ctx.api.project.generation)
        if generation != channel_generation:
            channels.clear()
            channel_generation = generation
        device, count = ctx.run_locked(_read)
        if device.app is None or not is_dali_dca_app(device.app.id):
            raise ToolError(
                f"device {device.node_id} is not a DALI gateway these tools commission"
            )
        if not device.individual_address:
            raise ToolError(f"device {device.node_id} has no individual address")
        if not 0 <= channel < count:
            raise ToolError(f"the gateway has DALI channel 0 to {count - 1}")
        return device

    def _run(
        device: Device,
        op: Any,
        channel: int,
        timeout: float,
        text: str,
        *,
        writes: bool = True,
    ) -> Any:
        """Run ``op`` in the Operations queue, named ``text`` there as the tab's button;
        ``writes``: whether it changes something (all but a scan)."""
        _ensure_connected()
        generation = ctx.run_locked(lambda: ctx.api.project.generation)
        ended = run_queued_action(
            ctx,
            device.node_id,
            "dali",
            timeout,
            op=op,
            channel=channel,
            text=text,
            writes=writes,
        )
        if ended is not None:
            result = ended.result
        else:
            future = ctx.run_locked(
                lambda: service.run_dali(device, op, channel=channel, writes=writes)
            )
            if future is None:
                raise not_started(service, "the DALI operation")
            result = await_operation(service, future, timeout, "the DALI operation")
        if ctx.run_locked(lambda: ctx.api.project.generation) != generation:
            raise ToolError(
                "the project changed during the DALI operation; its result was not saved"
            )
        return result

    @tool("destructive", open_world=True, queued=True)
    def connection_dali_program_configuration(
        revision: str,
        channel: int = 0,
        node_id: int | None = None,
        device_address: str | None = None,
        timeout: float = 900,
    ) -> dict[str, Any]:
        """Program the saved DCA state: mapped ECGs, full colour scenes and schedules,
        plus effects and input assignments on IPAS/Theben/MDT Pro64 gateways. All tables are validated
        before connecting. Replaces all scenes (with their KNX scene numbers and fade times) and
        the whole time control of the channel: what is empty in the project is deleted in the
        gateway. Compare first with connection_dali_read_scenes and connection_dali_read_templates.
        Pass the current backup revision from project_dali_replacement_state
        or project_e64pro_read. This changes hardware; project undo cannot undo the bus writes. A failure can leave
        earlier tables applied. Returns the fresh scan and clears saved dirty flags after
        successful programming and project synchronization. If the project or backup changed
        during programming, reports an error and preserves those newer edits; the hardware
        may already contain the programmed revision.
        """
        from xknxeditor.app.plugin_blob_readers.dali_backup.e64pro import (
            revision as backup_revision,
        )
        from xknxeditor.app.programming_dali import (
            GuardedDaliOperation,
            complete_dali_configuration,
            prepare_dali_configuration,
        )
        from xknxeditor.dali import MdtDaliCommissioner

        device = _gateway(node_id, device_address, channel)
        generation = ctx.run_locked(lambda: ctx.api.project.generation)
        plan = ctx.run_locked(lambda: prepare_dali_configuration(device, channel))
        if backup_revision(plan.expected) != revision:
            raise ValueError("DALI revision changed")

        async def program(commissioner: MdtDaliCommissioner) -> DaliBusState:
            return await commissioner.write_configuration(plan.configuration)

        result, version = _run(
            device,
            GuardedDaliOperation(
                ctx.api.project,
                device,
                plan.expected,
                generation,
                # It also gives the lamps the ECG numbers the project has for them.
                _scanning(device, channel, program, renumbers=True),
                channel,
            ),
            channel,
            timeout,
            S.PLUGIN_PARAMS_PROGRAM_DCA,
        )
        ctx.run_locked(
            lambda: complete_dali_configuration(
                ctx.api.project, device, plan, generation, channel
            )
        )
        _keep_scan(device, channel, result, version)
        return scan_dict(device.node_id, channel, result)

    def _workspace_operation(
        device: Device,
        revision: str,
        action: str,
        section: str,
        index: int,
        row: int,
        value: int,
        secondary: int,
        bank: int,
        lock: bool,
        timeout: float,
        test_group: int | None = None,
    ) -> dict[str, Any]:
        from xknxeditor.app.plugin_blob_readers.dali_backup.e64pro import (
            revision as backup_revision,
        )
        from xknxeditor.app.programming_dali import (
            GuardedDaliOperation,
            finish_workspace_operation,
            prepare_workspace_operation,
        )

        generation = ctx.run_locked(lambda: ctx.api.project.generation)
        plan = ctx.run_locked(
            lambda: prepare_workspace_operation(
                device,
                action,
                section,
                index,
                row,
                value,
                secondary,
                bank,
                lock,
                test_group=test_group,
            )
        )
        if backup_revision(plan.expected) != revision:
            raise ToolError("DALI revision changed")
        execute = (
            ctx.api.project.dali_lamps.renumbering(device.node_id, 0, plan.execute)
            if action == "restore"
            else plan.execute
        )
        operation = GuardedDaliOperation(
            ctx.api.project,
            device,
            plan.expected,
            generation,
            execute,
            identifies=plan.identifies,
        )
        result = _run(
            device, operation, 0, timeout, S.EDITOR_TAB_DALI, writes=plan.writes
        )
        return ctx.run_locked(
            lambda: finish_workspace_operation(
                ctx.api.project,
                device,
                plan,
                generation,
                result,
            )
        )

    @tool("destructive", open_world=True, queued=True)
    def connection_dali_workspace(
        revision: str,
        action: str,
        section: str = "scenes",
        index: int = 0,
        row: int = 0,
        value: int = 0,
        secondary: int = 0,
        bank: int = 2,
        lock: bool = False,
        node_id: int | None = None,
        device_address: str | None = None,
        timeout: float = 900,
        test_group: int | None = None,
    ) -> dict[str, Any]:
        """Run a saved IPAS/Theben/MDT Pro64 DCA workspace operation using its current backup revision.
        A gateway that is only read (editable false in project_e64pro_read) takes read of inputs,
        read_names, read_motion and read_calibration; the values are returned, not saved.

        read/write: all slots of section scenes/effects/templates/inputs. Reading replaces that
        project section in one undo step; writing verifies readback before clearing dirty flags.
        test: scene index 0..15, or template index and zero-based command row. For a template,
        test_group selects one group 0..15 instead of its saved members, without changing the
        member table. Scene/effect calls cannot target a group. Omit for the saved members.
        start/stop: effect
        index. discover: address newly found inputs; identify/stop_identify: input address 0..63.
        function/duration/battery: emergency test on physical ECG index 0..63.
        read_calibration/set_calibration/save_calibration: motion controller index 0..7; value is
        percent (10..25 or 70..100, step5), secondary is measured lux for save.
        read_memory/write_memory: motion index, bank 2..199, secondary byte address 0..255,
        value byte to write, lock enables the device's write-lock command option.
        read_names/write_names: section ecgs/groups/mds; write uses saved descriptions (max20
        UTF-8 bytes). read_motion: all motion diagnostics. inhibit: converter inhibit command.
        Returns operation-specific values, devices, controllers or names. Project changes use
        atomic undo; hardware writes cannot be undone by project undo. Call project_e64pro_read
        again for the new revision. Replacement uses connection_dali_replace instead.
        """
        if action in ("replace", "restore"):
            raise ToolError("use connection_dali_replace or connection_dali_restore")
        device = _gateway(node_id, device_address, 0)
        return _workspace_operation(
            device,
            revision,
            action,
            section,
            index,
            row,
            value,
            secondary,
            bank,
            lock,
            timeout,
            test_group,
        )

    @tool("read")
    def project_dali_replacement_state(
        node_id: int | None = None,
        device_address: str | None = None,
        channel: int = 0,
    ) -> dict[str, Any]:
        """Read the backup revision needed by connection_dali_replace without bus access.
        Address an MDT, IPAS, Theben or Schneider (application 4.0) gateway by node ID or individual
        address and zero-based DALI channel. Returns revision and whether a saved backup exists. An
        absent MDT or Schneider backup has an empty revision; IPAS/Theben/MDT Pro64 require an existing backup.
        """
        from xknxeditor.app.plugin_blob_readers.dali_backup.e64pro import (
            revision as backup_revision,
        )
        from xknxeditor.app.programming_dali import prepare_dali_replacement

        device = _gateway(node_id, device_address, channel)
        plan = ctx.run_locked(lambda: prepare_dali_replacement(device, channel))
        return {
            "revision": backup_revision(plan.expected),
            "has_backup": plan.expected is not None,
        }

    @tool("destructive", open_world=True, queued=True)
    def connection_dali_replace(
        revision: str,
        node_id: int | None = None,
        device_address: str | None = None,
        timeout: float = 180,
        channel: int = 0,
    ) -> dict[str, Any]:
        """Start automatic ECG replacement on a channel of an MDT, IPAS, Theben or Schneider
        (application 4.0) gateway.
        This changes physical DALI assignments and cannot be undone through project undo.
        Requires the current revision from project_dali_replacement_state (also accepts
        project_e64pro_read revision). Returns a fresh scan and updates physical inventory
        in one project undo step,
        retaining saved descriptions, scenes and schedules. Concurrent edits reject saving.
        """
        from xknxeditor.app.plugin_blob_readers.dali_backup.e64pro import (
            revision as backup_revision,
        )
        from xknxeditor.app.programming_dali import (
            GuardedDaliOperation,
            finish_dali_replacement,
            prepare_dali_replacement,
        )

        device = _gateway(node_id, device_address, channel)
        generation = ctx.run_locked(lambda: ctx.api.project.generation)
        plan = ctx.run_locked(lambda: prepare_dali_replacement(device, channel))
        if backup_revision(plan.expected) != revision:
            raise ToolError("DALI revision changed")
        (scan, data), version = _run(
            device,
            GuardedDaliOperation(
                ctx.api.project,
                device,
                plan.expected,
                generation,
                _scanning(device, channel, plan.execute, renumbers=True),
                channel,
            ),
            channel,
            timeout,
            S.E64_BUS_ACTIONS["replace"],
        )
        ctx.run_locked(
            lambda: finish_dali_replacement(
                ctx.api.project, device, plan, generation, data
            )
        )
        _keep_scan(device, channel, scan, version)
        return scan_dict(device.node_id, channel, scan)

    @tool("destructive", open_world=True, queued=True)
    def connection_dali_restore(
        revision: str,
        node_id: int | None = None,
        device_address: str | None = None,
        timeout: float = 900,
    ) -> dict[str, Any]:
        """Restore an IPAS/Theben/MDT Pro64 gateway from the current DCA backup's physical inventory.
        Requires CanRestore=True and no pending assignments. Validates all tables before
        connecting; restores ECG properties, input inventory, GTIN, calibration, assignments,
        scenes, effects and templates, verifies readback and restarts the gateway.
        This overwrites physical DALI state; project undo cannot reverse hardware changes.
        Partial failure may leave preceding tables applied. Pass project_e64pro_read revision.
        Returns an empty object after successful completion; re-read the project for its revision.
        """
        device = _gateway(node_id, device_address, 0)
        return _workspace_operation(
            device, revision, "restore", "ecgs", 0, 0, 0, 0, 2, False, timeout
        )

    def _persist(
        device: Device,
        channel: int,
        assignments: list[EcgAssignment],
        scenes: list[Scene],
        gateway: GatewayTables,
    ) -> bool:
        """Save the channel's state into the project's backup data, as the tab does after a
        groups or scenes write; False without a scan to save. ``gateway``: filled by
        :func:`_reading_gateway_tables` when the project has no blob yet."""
        from xknxeditor.app.programming_dali import persist_dali_backup

        scan = _last_scan(device, channel)
        if scan is None:
            return False

        def _save() -> bool:
            if ctx.api.project.generation != channel_generation:
                return False
            return persist_dali_backup(
                ctx.api.project,
                device,
                scan,
                assignments,
                scenes,
                channel,
                label=S.DALI_PERSIST_LABEL,
                gateway=gateway,
            )

        return ctx.run_locked(_save)

    def _reading_gateway_tables(
        device: Device, channel: int, op: Any, sink: GatewayTables
    ) -> Any:
        """``op``, followed by a read of the gateway's scenes and time control into ``sink`` when
        the project has no backup data for the channel yet and a scan to save (as the tab does)."""
        from xknxeditor.app.programming_dali import reading_gateway_tables

        if _last_scan(device, channel) is None:
            return op
        return ctx.run_locked(
            lambda: reading_gateway_tables(ctx.api.project, device, channel, op, sink)
        )

    @tool("read")
    def project_dali_planned_ecgs(
        node_id: int | None = None,
        device_address: str | None = None,
        channel: int = 0,
    ) -> dict[str, Any]:
        """Read the ECGs the project plans for a DALI channel of an MDT, Theben, IPAS, Eelectron,
        Ekinex, Johnson Controls, Schneider or Intesis gateway (by ``node_id`` OR ``device_address``;
        ``channel`` 0, or 1 on a 2x64 gateway), without bus access. Returns {node_id, channel, ecgs}: each of the 64 ECGs has
        {ecg_number (0-63; the window shows it counted from 1), name, group (0-15, "single" or
        null without one)}. connection_dali_program_groups assigns a lamp found to such a
        number."""
        from xknxeditor.app.dali_assignment import planned_ecgs

        device = _gateway(node_id, device_address, channel)
        planned = ctx.run_locked(lambda: planned_ecgs(device, channel))
        return {
            "node_id": device.node_id,
            "channel": channel,
            "ecgs": [
                {
                    "ecg_number": number,
                    "name": ecg.name,
                    "group": None if ecg.group is None else _group_value(ecg.group),
                }
                for number, ecg in planned.items()
            ],
        }

    @tool("read", open_world=True, queued=True)
    def connection_dali_scan(
        node_id: int | None = None,
        device_address: str | None = None,
        channel: int = 0,
        timeout: float = 120.0,
    ) -> dict[str, Any]:
        """Read the state of a DALI channel of an MDT, Theben, IPAS, Eelectron, Ekinex, Johnson
        Controls, Schneider or Intesis DALI gateway (by ``node_id`` OR ``device_address``, its
        individual address like "1.0.30"; ``channel`` 0, or 1 on a 2x64 gateway) over the bus; changes nothing. Returns {node_id, channel, firmware, ecgs,
        groups}: each present ECG has {slot (its DALI short address 0-63), ecg_number, group
        (0-15, "single", "unassigned" or null), type, sub_type, long_address, min_value, alarm};
        each group {index, ecg_count, lamp_failures, ecg_failures, run_hours}.
        The tools that change a gateway refuse a Schneider MTN6725-0004 unless it has application
        version 4.0, as well as the read-only Schneider MTN6725-0003 (v1.1/v4.0), Theben
        S64/S128 KNX V2 (v2.1), Schneider MTN6725-0101, IPAS 4101-145-11/-21, Ekinex
        EK-BF1-TP-D1/-D2, Johnson Controls GRDALI-TW01/-TW02/-TW13-KNX, Eelectron
        IC01D01DAL/IC01D03DAL and Intesis INKNXDAL0640300."""
        device = _gateway(node_id, device_address, channel)

        def op(c: Any) -> Any:
            return c.scan()

        scan, version = _run(
            device,
            _scanning(device, channel, op),
            channel,
            timeout,
            S.DALI_SCAN,
            writes=False,
        )
        _keep_scan(device, channel, scan, version)
        return scan_dict(device.node_id, channel, scan)

    @tool("read", open_world=True, queued=True)
    def connection_dali_read_scenes(
        node_id: int | None = None,
        device_address: str | None = None,
        channel: int = 0,
        timeout: float = 120.0,
    ) -> dict[str, Any]:
        """Read the scene tables of a DALI channel of an MDT, Theben, IPAS, Eelectron, Ekinex,
        Johnson Controls, Schneider or Intesis gateway (by ``node_id`` OR ``device_address``;
        ``channel`` 0, or 1 on a 2x64 gateway) over the bus;
        changes nothing. Returns {node_id, channel, knx_mapping, scenes}: ``knx_mapping`` is whether
        the gateway has a KNX scene map; each of the 16 scenes has {scene (0-15), knx_scene
        (1-64, 0 unmapped, null without a map), fade_time, values}, and each value {group
        (0-15) or ecg (its logical ECG number), level (0-255), colour (the 4 colour bytes in
        hex), flags}. A scene without values is listed with an empty ``values``."""
        from xknxeditor.dali.model import MAX_GROUP

        device = _gateway(node_id, device_address, channel)

        def op(c: Any) -> Any:
            return c.read_scenes()

        scenes = _run(device, op, channel, timeout, S.DALI_SCENES, writes=False)
        mapped = all(s.knx_mapping_available for s in scenes)

        # A target below MAX_GROUP is a group, any other one an ECG by its logical number
        # (target - MAX_GROUP), as the gateway's scene value table stores them.
        def value(v: Any) -> dict[str, Any]:
            target = (
                {"group": v.target_index}
                if v.target_index < MAX_GROUP
                else {"ecg": v.target_index - MAX_GROUP}
            )
            return {
                **target,
                "level": v.level,
                "colour": v.color.hex(),
                "flags": v.flags,
            }

        return {
            "node_id": device.node_id,
            "channel": channel,
            "knx_mapping": mapped,
            "scenes": [
                {
                    "scene": s.index,
                    "knx_scene": s.knx_scene if mapped else None,
                    "fade_time": s.fade_time,
                    "values": [value(v) for v in s.values],
                }
                for s in scenes
            ],
        }

    @tool("read", open_world=True, queued=True)
    def connection_dali_read_templates(
        node_id: int | None = None,
        device_address: str | None = None,
        channel: int = 0,
        timeout: float = 120.0,
    ) -> dict[str, Any]:
        """Read the time control templates (timed brightness and colour, e.g. human centric
        lighting) of a DALI channel of an MDT, Theben, IPAS, Eelectron, Ekinex, Johnson
        Controls, Schneider or Intesis gateway (by ``node_id`` OR ``device_address``; ``channel`` 0, or 1
        on a 2x64 gateway) over the bus and compare them with those its app saved in the project; changes nothing, in the gateway
        or the project. Returns {node_id, channel, compared, comparison_error, templates}.
        ``compared`` is false without saved data, or when it cannot be read
        (``comparison_error``). Each template used in the gateway or the project has {template
        (0-15), name (from the project), mode ("Disabled", "Enabled", "Controlled": started by
        its activation object; null when the gateway has no command), overwritable,
        reset_on_midnight, groups (0-15), ecgs (logical ECG numbers 0-63), commands} as the
        gateway has them, and when compared also same and project {mode, overwritable,
        reset_on_midnight, groups, ecgs}. Each command has {time, function (the app's name:
        SetValue, SetMinValue, SetMaxValue, SetMaxOnValue, ColourTemp, ...), value (a text:
        percent for the Set... functions, Kelvin for ColourTemp, the zero-based scene for
        CallScene, the zero-based effect with "start" or "stop" for CallEffect, e.g. "3 start",
        the components separated by semicolons for the other Colour... functions), fade
        ("90 s", or "#5" for a fade code the app does not use), weekdays (seven digits, Sunday
        to Monday from left to right)} and when compared in ("both", "gateway", "project": where
        it is). It does not tell whether a "Controlled" template is running at the moment."""
        from xknxeditor.app.programming_dali import compare_gateway_templates
        from xknxeditor.dali.configuration import MODES

        device = _gateway(node_id, device_address, channel)

        def op(c: Any) -> Any:
            return c.read_templates()

        read = _run(device, op, channel, timeout, S.DALI_READ_TEMPLATES, writes=False)
        # The device as the project holds it now, not as it was before the bus was read.
        result = ctx.run_locked(
            lambda: compare_gateway_templates(
                require_device(ctx.api.project, device.node_id), channel, read
            )
        )
        modes = {number: name for name, number in MODES.items()}

        def settings(template: Any) -> dict[str, Any]:
            return {
                "mode": modes.get(template.mode) if template.commands else None,
                "overwritable": template.overwritable,
                "reset_on_midnight": template.reset_on_midnight,
                "groups": sorted(template.groups),
                "ecgs": sorted(template.ecgs),
            }

        templates: list[dict[str, Any]] = []
        for entry in result.templates:
            data: dict[str, Any] = {
                "template": entry.gateway.index,
                "name": result.names.get(entry.gateway.index, ""),
                **settings(entry.gateway),
                "commands": [
                    {
                        "time": text.time,
                        "function": text.function,
                        "value": text.value,
                        "fade": text.fade,
                        "weekdays": f"{text.weekdays:07b}",
                        **({"in": origin} if result.compared else {}),
                    }
                    for text, origin in entry.commands
                ],
            }
            if entry.project is not None:
                data["same"] = entry.same
                data["project"] = settings(entry.project)
            templates.append(data)
        return {
            "node_id": device.node_id,
            "channel": channel,
            "compared": result.compared,
            "comparison_error": result.error or None,
            "templates": templates,
        }

    @tool("destructive", open_world=True, queued=True)
    def connection_dali_identify(
        action: IdentifyAction,
        node_id: int | None = None,
        device_address: str | None = None,
        slot: int | None = None,
        group: int | None = None,
        channel: int = 0,
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        """Find a light on a DALI channel of an MDT, Theben, Eelectron or Schneider (application
        4.0) gateway (by ``node_id`` OR ``device_address``): ``action`` blink / stop_blink / on / off for the ECG at ``slot``
        (0-63) or for the group ``group`` (0-15); without either, on / off switches every light
        of the channel (broadcast). Returns {node_id, channel, action, slot, group}."""
        if slot is not None and group is not None:
            raise ToolError("pass slot or group, not both")
        if slot is not None and not 0 <= slot < 64:
            raise ToolError("slot must be 0-63")
        if group is not None and not 0 <= group < 16:
            raise ToolError("group must be 0-15")
        from xknxeditor.app.identifying import IdentifyingOperation
        from xknxeditor.app.programming_dali import blink_identifies

        device = _gateway(node_id, device_address, channel)
        start = action in ("blink", "on")
        if slot is not None:
            if action in ("blink", "stop_blink"):

                def op(c: Any) -> Any:
                    return c.blink_ecg(slot, start)
            else:

                def op(c: Any) -> Any:
                    return c.switch_ecg(slot, start)
        elif group is not None:
            if action in ("blink", "stop_blink"):

                def op(c: Any) -> Any:
                    return c.blink_group(group, start)
            else:

                def op(c: Any) -> Any:
                    return c.switch_group(group, start)
        else:
            if action not in ("on", "off"):
                raise ToolError("blink needs a slot or a group")

            def op(c: Any) -> Any:
                return c.broadcast(start)

        run: Any = op
        if action in ("blink", "stop_blink"):
            run = IdentifyingOperation(
                op,
                blink_identifies("ecg", slot, start)
                if slot is not None
                else blink_identifies("group", cast(int, group), start),
            )
            text = S.DALI_BLINK if start else S.DALI_STOP
        elif slot is None and group is None:
            text = S.DALI_ALL_ON if start else S.DALI_ALL_OFF
        else:
            text = S.DALI_SWITCH_ON if start else S.DALI_SWITCH_OFF
        _run(device, run, channel, timeout, text)
        return {
            "node_id": device.node_id,
            "channel": channel,
            "action": action,
            "slot": slot,
            "group": group,
        }

    @tool("destructive", open_world=True, queued=True)
    def connection_dali_installation(
        installation: Installation,
        node_id: int | None = None,
        device_address: str | None = None,
        channel: int = 0,
        timeout: float = 900.0,
    ) -> dict[str, Any]:
        """CHANGES THE DALI BUS: run a new installation (``installation="new"``: every ECG of
        the channel gets a new short address) or a post installation ("post": only ECGs without
        one are added) on an MDT, Theben, Eelectron or Schneider (application 4.0) gateway (by
        ``node_id`` OR ``device_address``), then
        read the channel. Run it only when the user asked for it. Returns what
        connection_dali_scan returns. When it fails or is canceled midway, the lamps may have
        other addresses: scan the channel again before programming groups. The editor's window
        asks for a scan as well, and keeps its changes not programmed yet.
        Before a post installation, all lamps must have power: a lamp without power can lose its
        assignment, so ask the user to check this first."""
        device = _gateway(node_id, device_address, channel)
        if installation == "new":

            def op(c: Any) -> Any:
                return c.new_installation(on_progress=None)
        else:

            def op(c: Any) -> Any:
                return c.post_installation(on_progress=None)

        text = (
            S.DALI_NEW_INSTALLATION
            if installation == "new"
            else S.DALI_POST_INSTALLATION
        )
        scan, version = _run(
            device,
            _scanning(device, channel, op, renumbers=True),
            channel,
            timeout,
            text,
        )
        _keep_scan(device, channel, scan, version)
        return scan_dict(device.node_id, channel, scan)

    @tool("destructive", open_world=True, queued=True)
    def connection_dali_program_groups(
        groups: list[dict[str, Any]],
        node_id: int | None = None,
        device_address: str | None = None,
        channel: int = 0,
        timeout: float = 300.0,
    ) -> dict[str, Any]:
        """CHANGES THE DALI BUS: program the group and the ECG number of lamps of a channel of an
        MDT, Theben, Eelectron or Schneider (application 4.0) gateway (by ``node_id`` OR ``device_address``). Needs a connection_dali_scan of the channel first,
        and another one after an installation, replacement, restore or programmed assignment in
        the editor's window, or after a call with ecg_number that failed. ``groups`` is a nonempty list of {slot, group, ecg_number} with group
        0-15, "single" or "unassigned"; give one of group and ecg_number, or both. ``ecg_number``
        (0-63, see project_dali_planned_ecgs; null for none) says which ECG of the project the
        lamp found in this slot is. Without ``group`` a lamp with a new number gets the group of
        the lamp that has this number in the gateway, else the one the project plans for it, else
        it keeps its own; with null it loses its group too. A lamp that had the number and is not listed
        with an ecg_number gets the number and group that became free (the two change places). Without
        ``ecg_number`` a lamp keeps its number.
        New backup data leaves out the scene values of ECGs that are in a group.
        All other assignments are read from
        the device immediately before writing. Completed edits are saved in the project's
        backup data (one undo step); when the project has none for the channel yet, the
        gateway's scenes and time control are read after the write and saved with it. When they
        cannot be read, nothing is saved. Returns {node_id, channel, programmed (the number of
        lamps), assignments (each lamp changed: slot, ecg_number, group), saved}."""
        from xknxeditor.app.dali_assignment import (
            LampEdits,
            apply_assignments,
            planned_ecgs,
            renumbers,
        )
        from xknxeditor.app.programming_dali import GatewayTables
        from xknxeditor.dali.model import SHORT_ADDR_UNASSIGNED

        device = _gateway(node_id, device_address, channel)
        scan = _last_scan(device, channel)
        if scan is None:
            raise ToolError("scan the channel first with connection_dali_scan")
        present = {e.slot for e in scan.present_ecgs}
        changes: dict[int, int] = {}
        numbers: dict[int, int] = {}
        listed: set[int] = set()
        for entry in groups:
            slot = entry.get("slot")
            if not isinstance(slot, int) or slot not in present:
                raise ToolError(f"no ECG at slot {slot!r} in the last scan")
            if slot in listed:
                raise ToolError(f"slot {slot} is listed twice")
            listed.add(slot)
            if "ecg_number" in entry:
                number = _ecg_index(entry["ecg_number"])
                if number in numbers.values() and number != SHORT_ADDR_UNASSIGNED:
                    raise ToolError(f"ecg_number {number} is listed twice")
                numbers[slot] = number
            if "group" in entry or "ecg_number" not in entry:
                changes[slot] = _group_index(entry.get("group"))
        if not listed:
            raise ToolError("no changes to program")
        edits = LampEdits()
        if numbers:
            planned = ctx.run_locked(
                lambda: planned_ecgs(
                    require_device(ctx.api.project, device.node_id), channel
                )
            )
            edits.assign(scan, numbers, planned)
        edits.groups.update(changes)
        # A lamp listed as it is already is programmed again, as asked for.
        assignments = edits.assignments(scan, always=listed)

        def op(c: Any) -> Any:
            return c.commission(assignments)

        lamps = ctx.api.project.dali_lamps
        line = device.node_id, channel
        own: list[int] = []
        gateway = GatewayTables()
        tables = _reading_gateway_tables(device, channel, op, gateway)

        async def run(commissioner: Any) -> Any:
            # The window's scan has the old numbers and groups, and would write them back.
            own.append(lamps.changed(*line))
            return await tables(commissioner)

        try:
            _run(
                device,
                _from_scan(device, channel, run),
                channel,
                timeout,
                S.DALI_PROGRAM_ASSIGNMENT,
            )
        except Exception:
            if own and not renumbers(scan, assignments):
                _keep_scan(device, channel, scan, own[-1])
            raise
        apply_assignments(scan, assignments)
        _keep_scan(device, channel, scan, own[-1])
        saved = _persist(device, channel, assignments, [], gateway)
        return {
            "node_id": device.node_id,
            "channel": channel,
            "programmed": len(assignments),
            "assignments": [
                {
                    "slot": a.slot,
                    "ecg_number": None
                    if a.ets_index == SHORT_ADDR_UNASSIGNED
                    else a.ets_index,
                    "group": _group_value(a.group_index),
                }
                for a in assignments
            ],
            "saved": saved,
        }

    @tool("destructive", open_world=True, queued=True)
    def connection_dali_program_templates(
        revision: str,
        node_id: int | None = None,
        device_address: str | None = None,
        channel: int = 0,
        timeout: float = 300.0,
    ) -> dict[str, Any]:
        """CHANGES THE GATEWAY: program the time control (all 16 templates) the project has saved
        for a DALI channel of an MDT, Theben, IPAS, Eelectron or Schneider (application 4.0)
        gateway (by ``node_id`` OR ``device_address``; ``channel`` 0, or 1 on a 2x64 gateway).
        Replaces the whole time control of the channel in the gateway, also templates that are
        only there; with an empty one in the project (``used`` 0) it deletes them. Compare both
        first with connection_dali_read_templates. Project undo cannot undo it. Pass the current
        backup ``revision`` from project_dali_replacement_state. The gateway is read back and must
        match. Returns {node_id, channel, used (templates with commands or members), commands}."""
        from xknxeditor.app.dali_time_control import (
            complete_time_control,
            prepare_time_control,
        )
        from xknxeditor.app.plugin_blob_readers.dali_backup.e64pro import (
            revision as backup_revision,
        )
        from xknxeditor.app.programming_dali import GuardedDaliOperation

        device = _gateway(node_id, device_address, channel)
        generation = ctx.run_locked(lambda: ctx.api.project.generation)
        plan = ctx.run_locked(lambda: prepare_time_control(device, channel))
        if backup_revision(plan.expected) != revision:
            raise ToolError("DALI revision changed")
        _run(
            device,
            GuardedDaliOperation(
                ctx.api.project,
                device,
                plan.expected,
                generation,
                plan.program([]),
                channel,
            ),
            channel,
            timeout,
            S.DALI_PROGRAM_TEMPLATES,
        )
        ctx.run_locked(
            lambda: complete_time_control(
                ctx.api.project, device, plan, generation, channel
            )
        )
        return {
            "node_id": device.node_id,
            "channel": channel,
            "used": plan.used,
            "commands": sum(len(t.commands) for t in plan.templates),
        }

    @tool("destructive", open_world=True, queued=True)
    def connection_dali_program_saved_scenes(
        revision: str,
        delete: list[int] | None = None,
        node_id: int | None = None,
        device_address: str | None = None,
        channel: int = 0,
        timeout: float = 300.0,
    ) -> dict[str, Any]:
        """CHANGES THE GATEWAY: program the scenes the project has saved for a DALI channel of an
        MDT, Theben, IPAS, Eelectron or Schneider (application 4.0) gateway (by ``node_id`` OR
        ``device_address``; ``channel`` 0, or 1 on a 2x64 gateway). Every scene with values in the
        project gets exactly its targets, colours, fade time and KNX scene; targets that only the
        gateway has in such a scene are removed. ``delete`` lists scenes (0-15) that are empty in
        the project and are to be emptied in the gateway, too. All other scenes stay as they are.
        connection_dali_program_scenes sets only levels instead. Compare first with
        connection_dali_read_scenes. Project undo cannot undo it. Pass the current backup
        ``revision`` from project_dali_replacement_state. The gateway is read back and must match.
        Returns {node_id, channel, replaced (scenes), deleted (scenes), emptied (scenes that are
        empty and marked as changed in the project, and were not deleted)}."""
        from xknxeditor.app.dali_saved_scenes import (
            complete_saved_scenes,
            prepare_saved_scenes,
        )
        from xknxeditor.app.plugin_blob_readers.dali_backup.e64pro import (
            revision as backup_revision,
        )
        from xknxeditor.app.programming_dali import GuardedDaliOperation

        device = _gateway(node_id, device_address, channel)
        generation = ctx.run_locked(lambda: ctx.api.project.generation)
        plan = ctx.run_locked(lambda: prepare_saved_scenes(device, channel))
        if backup_revision(plan.expected) != revision:
            raise ToolError("DALI revision changed")
        empty = {s.index for s in plan.scenes if not s.values}
        deleted = sorted(set(delete or []))
        if wrong := [index for index in deleted if index not in empty]:
            raise ToolError(f"scene {wrong[0]} is not an empty scene of the project")
        if not plan.sent(deleted):
            raise ToolError(S.DALI_NO_SAVED_SCENES)
        _run(
            device,
            GuardedDaliOperation(
                ctx.api.project,
                device,
                plan.expected,
                generation,
                lambda c: plan.program(c, deleted),
                channel,
            ),
            channel,
            timeout,
            S.DALI_PROGRAM_SAVED_SCENES,
        )
        ctx.run_locked(
            lambda: complete_saved_scenes(
                ctx.api.project, device, plan, generation, channel, deleted
            )
        )
        return {
            "node_id": device.node_id,
            "channel": channel,
            "replaced": plan.replaced,
            "deleted": deleted,
            "emptied": [index for index in plan.emptied if index not in deleted],
        }

    @tool("destructive", open_world=True, queued=True)
    def connection_dali_program_scenes(
        scenes: list[dict[str, Any]],
        node_id: int | None = None,
        device_address: str | None = None,
        channel: int = 0,
        timeout: float = 300.0,
    ) -> dict[str, Any]:
        """CHANGES THE DALI BUS: program scenes on a channel of an MDT, Theben, Eelectron or
        Schneider (application 4.0) gateway (by ``node_id`` OR ``device_address``). ``scenes`` is a list of {scene (0-15), levels: [{group (0-15), level (0-255)}]}; each scene
        keeps its KNX mapping, fade time, other targets and colours.
        New backup data leaves out the scene values of ECGs that are in a group. After a connection_dali_scan of the channel, these edits are saved
        into the device's backup data in the project (one undo step); when the project has
        none for the channel yet, all scenes and the time control are read from the gateway
        after the write and saved with it. When they cannot be read, nothing is saved. Returns
        {node_id, channel, programmed, saved}."""
        from xknxeditor.app.programming_dali import GatewayTables
        from xknxeditor.dali.model import MAX_GROUP, MAX_SCENES, Scene, SceneValue

        device = _gateway(node_id, device_address, channel)
        planned: list[Scene] = []
        for entry in scenes:
            index = entry.get("scene")
            if not isinstance(index, int) or not 0 <= index < MAX_SCENES:
                raise ToolError(f"scene must be 0-{MAX_SCENES - 1}, not {index!r}")
            if any(s.index == index for s in planned):
                raise ToolError(f"scene {index} is listed twice")
            values: list[SceneValue] = []
            levels: list[dict[str, Any]] = entry.get("levels") or []
            for level_entry in levels:
                group = level_entry.get("group")
                level = level_entry.get("level")
                if not isinstance(group, int) or not 0 <= group < MAX_GROUP:
                    raise ToolError(f"group must be 0-{MAX_GROUP - 1}, not {group!r}")
                if not isinstance(level, int) or not 0 <= level <= 255:
                    raise ToolError(f"level must be 0-255, not {level!r}")
                if any(v.target_index == group for v in values):
                    raise ToolError(f"group {group} is listed twice in scene {index}")
                values.append(SceneValue(scene=index, target_index=group, level=level))
            if values:
                planned.append(
                    Scene(
                        index=index,
                        knx_scene=index + 1,
                        values=sorted(values, key=lambda v: v.target_index),
                    )
                )
        if not planned:
            raise ToolError("pass at least one scene with a level")
        planned.sort(key=lambda s: s.index)

        def op(c: Any) -> Any:
            return c.write_scenes(planned, levels_only=True)

        gateway = GatewayTables()
        _run(
            device,
            _reading_gateway_tables(device, channel, op, gateway),
            channel,
            timeout,
            S.DALI_PROGRAM_SCENES,
        )
        saved = _persist(device, channel, [], planned, gateway)
        return {
            "node_id": device.node_id,
            "channel": channel,
            "programmed": len(planned),
            "saved": saved,
        }

    def _siemens_gateway(node_id: int | None, device_address: str | None) -> Device:
        from xknxeditor.app.plugin_blob_readers.siemens_dali.layout import line_count

        device = ctx.run_locked(
            lambda: require_device(ctx.api.project, node_id, device_address)
        )
        if device.app is None or not line_count(device.app.id):
            raise ToolError(
                f"device {device.node_id} is not a supported classic Siemens DALI gateway"
            )
        if not device.individual_address:
            raise ToolError(f"device {device.node_id} has no individual address")
        return device

    @tool("read", open_world=True, queued=True)
    def connection_siemens_dali_scan(
        node_id: int | None = None,
        device_address: str | None = None,
        timeout: float = 120.0,
        line: int = 0,
    ) -> dict[str, Any]:
        """Read a DALI line of a Siemens N 141/03 or N 141/21 (by ``node_id`` OR
        ``device_address``, its individual address like "1.0.30") over the bus; changes nothing.
        ``line`` is zero-based: 0 for single-line gateways, 0 or 1 for twin gateways.
        Returns {node_id, line, ecgs}; each present ECG has {slot, short_address, random_address,
        type, min_physical_level}."""
        from xknxeditor.app.plugin_blob_readers.siemens_dali.layout import line_count
        from xknxeditor.dali.siemens import scan_n141_03

        device = _siemens_gateway(node_id, device_address)
        if type(line) is not int or not 0 <= line < line_count(
            device.app.id if device.app else ""
        ):
            raise ToolError("Invalid Siemens DALI line")
        _ensure_connected()

        def op(p: Any) -> Any:
            return scan_n141_03(p, line=line)

        ended = run_queued_action(
            ctx,
            device.node_id,
            "siemens_dali",
            timeout,
            op=op,
            text=S.SIEMENS_DALI_SCAN_BUS,
        )
        if ended is not None:
            return siemens_scan_dict(device.node_id, ended.result)
        future = ctx.run_locked(lambda: service.run_siemens_dali(device, op))
        if future is None:
            raise not_started(service, "the DALI scan")
        return siemens_scan_dict(
            device.node_id, await_operation(service, future, timeout, "the DALI scan")
        )

    @tool("destructive", open_world=True, queued=True)
    def connection_siemens_dali_program(
        node_id: int | None = None,
        device_address: str | None = None,
        timeout: float = 1200.0,
    ) -> dict[str, Any]:
        """CHANGES THE DEVICE: program the DALI device data the project holds for a Siemens
        N 141/03 or N 141/21 (by ``node_id`` OR ``device_address``; its plugin data)
        onto the device, as the Program button of its plugin parameters does. Returns {node_id,
        writes}: the number of configuration arrays written. Includes scenes (unless overwrite
        is disabled), effects, control gear, sensors and time control, then waits for their
        configuration update and gateway completion. Requires the matching KNX application."""
        device = _siemens_gateway(node_id, device_address)
        entry = next(
            (
                e
                for e in getattr(device, "binary_data", []) or []
                if e.data and e.name == "BLOB_PARA"
            ),
            None,
        )
        if entry is None:
            raise ToolError(
                f"device {device.node_id} has no DALI device data in the project"
            )
        _ensure_connected()
        data = entry.data
        ended = run_queued_action(
            ctx, device.node_id, "siemens_dca", timeout, data=data
        )
        if ended is not None:
            return {"node_id": device.node_id, "writes": ended.result}
        future = ctx.run_locked(lambda: service.run_siemens_dca_program(device, data))
        if future is None:
            raise not_started(service, "programming")
        writes = await_operation(service, future, timeout, "programming")
        return {"node_id": device.node_id, "writes": writes}
