# The @mcp.tool decorator registers each tool via its side effect, not a direct call.
# pyright: reportUnusedFunction=false
"""MCP tools for the actions of the Tools window (extended copy, replace device, shifting
individual and group addresses, comparing projects), the bulk creation of group addresses for a
device's group objects and the Mass Linker. They share the editor's implementations,
so they behave exactly as in the GUI."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastmcp.exceptions import ToolError
from pydantic import StrictInt

from editor_mcp.context import (
    HostPath,
    McpContext,
    make_tool,
    require_project,
    write_file,
)
from editor_mcp.loaded_keys import removed_loaded_keys
from editor_mcp.project_changes import differences
from editor_mcp.tools.project import (
    Name,
    _link_annotations,  # pyright: ignore[reportPrivateUsage]
    com_object_hidden,
    require_device,
    require_group_address_id,
    unsecured_ids,
)
from editor_mcp.tools.structure import new_ip_addresses
from editor_mcp.unknown_names import unknown_names
from xknxeditor.app.device import com_object_display_name
from xknxeditor.app.plugins.project.bulk_edits import BulkEdits
from xknxeditor.app.plugins.project.extended_copy import (
    CopyOptionsError,
    ExtendedCopyOptions,
    General,
    SourceKind,
    copy_options_error_text,
)
from xknxeditor.app.plugins.project.extended_copy import pages as copy_pages
from xknxeditor.app.plugins.project.object_linking import shared_group_addresses
from xknxeditor.app.plugins.project.param_edits import ParamEdits
from xknxeditor.app.plugins.project.project_file_diff import start_project_diff
from xknxeditor.proj.core.addressing import parse_ga
from xknxeditor.proj.core.text_limits import MAX_NAME
from xknxeditor.vendor.mdt.display_text import (
    DISPLAYS,
    fit,
    text_width,
    unknown_characters,
)

if TYPE_CHECKING:
    from fastmcp import FastMCP


# How long writing or reading MDT symbols may take when the client gives no timeout: a fixed part
# for connecting, checking and restarting, and a part per symbol (a symbol takes about 6 s through
# a KNXnet/IP tunnel; slower links need more).
_SYMBOL_BASE_TIMEOUT = 180.0
# What a pair of project_link_com_objects takes.
_OBJECT_PAIR = (
    *(
        f"{side}_{key}"
        for side in ("source", "target")
        for key in ("node_id", "device_address", "com_object_ref_id")
    ),
    "address",
    "name",
)
_SYMBOL_TIMEOUT_PER_SLOT = 10.0


def symbol_timeout(timeout: float | None, symbols: int) -> float:
    """``timeout`` when the client gave one, else the time ``symbols`` symbols may take."""
    if timeout is not None:
        return timeout
    return _SYMBOL_BASE_TIMEOUT + _SYMBOL_TIMEOUT_PER_SLOT * symbols


def register(mcp: FastMCP, ctx: McpContext) -> None:
    tool = make_tool(mcp, ctx)
    project = ctx.api.project

    def _group_address_value(address: str) -> int:
        """The raw value of a printed group address in the project's style."""
        try:
            return parse_ga(address, project.group_address_style)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

    def _result(count: int, errors: list[str], key: str) -> dict[str, Any]:
        return {key: count, "errors": errors}

    @tool("read", open_world=True, queued=True)
    def project_compare_mdt_symbols(
        node_id: int | None = None,
        device_address: str | None = None,
        timeout: float = 120,
    ) -> dict[str, Any]:
        """Read device CRCs and compare all symbols including defaults, without writing or restarting.
        Fails when the device runs another application than in the project.
        Address by node_id OR device_address. Missing default pixels must be available in
        the attached app library; otherwise the operation fails before bus access.
        Returns {equal: {zero-based slot: whether it is}}.
        """
        equal = _run_symbols(
            node_id, device_address, timeout, False, include_defaults=True
        )
        return {"equal": equal}

    @tool("read")
    def mdt_display_text_width(
        text: str, display: str = "glass_push_button_ii_smart"
    ) -> dict[str, Any]:
        """How wide ``text`` is on the display of an MDT push button, measured on the devices, and
        whether it fits each of the display's text fields. The displays cut a text at its width,
        not at its length ("iiiii" is 25 px, "WWWWW" 70 px): what is wider than its field is cut
        off, half on each side. Use it for texts a logic sends to a status or message object
        (DPT 16.001) as well as for function names.

        ``display``: "glass_push_button_ii_smart" (Glass Push Button II Smart; unit px; fields
        "half" = 140, a single button function's tile, and "full" = 280, a button pair or a
        whole line) or "push_button_smart_55" (Push Button Smart 55; unit "1/10 digit", a digit
        is 10; fields "half" = 69.9, a half tile, and "line" = 140, a whole line). The Smart 55
        also shows at most 7 characters in a half tile and 13 on a line, however narrow
        ("Standard" fits by width but shows as "Standar").

        The widths were measured on one device, so they are estimates: within ``margin`` of a
        field's width (either way) a text is "tight", it may be cut off.

        Returns {display, unit, width, chars, unknown, margin, fields}; ``fields`` maps each
        field to {field_width, max_chars, status, fits, over}: ``max_chars`` is the field's
        character limit (null when it has none); ``status`` is "fits", "tight" or "too_wide"
        (clearly wider, or more characters than the field shows); ``fits`` is true only for
        "fits"; ``over`` is how much wider than the field the text is. A text sent to a DPT 16.001 object has at most 14
        characters on the bus.
        ``unknown`` names the characters without a measured width, each counted as the widest
        one (e.g. "§" is not shown, "€" cannot be sent in DPT 16.001)."""
        font = next((d for d in DISPLAYS if d.key == display), None)
        if font is None:
            known = ", ".join(d.key for d in DISPLAYS)
            raise ToolError(f"unknown display {display!r}; pass one of: {known}")
        fields: dict[str, dict[str, Any]] = {}
        for name in font.fields:
            result = fit(text, font, name)
            fields[name] = {
                "field_width": result.field,
                "max_chars": result.max_chars,
                "status": result.status,
                "fits": result.fits,
                "over": result.over,
            }
        return {
            "display": font.key,
            "unit": font.unit,
            "width": text_width(text, font),
            "chars": len(text),
            "unknown": unknown_characters(text, font),
            "margin": font.margin,
            "fields": fields,
        }

    @tool("read")
    def project_get_mdt_firmware(
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Show the last session firmware readout and catalog variants for an MDT product.
        Address by node_id OR device_address. No bus access. Includes ISO read time,
        raw properties, hardware_key, bsl_info_hex and dated catalog_variants grouped
        by hardware_key. Only compatible_releases and latest_compatible_version match
        the read identity and additional product/hardware constraints. Status
        (compatibility_status) is update_available, up_to_date, newer_than_catalog
        (installed_version is newer than latest_compatible_version: the catalog may be
        outdated), installed_version_unknown, no_compatible_release or
        hardware_identity_not_read. Versions compare numerically (4.10 > 4.9).
        other_product is true when the device clearly names another product than the
        project's (product): the address or the project may be wrong. reported_product is
        what it names, the middle part of an order number ("0424R" for AKD-0424R.02), or
        null when its order information names none clearly; then nothing is claimed and
        other_product is false.
        Missing readouts are null; identity_error
        describes a failed identity read. Comparison uses this catalog snapshot,
        not a live update server. hardware_compatibility_verified describes catalog
        matching only, not a tested firmware download.
        catalog_error is null, or says that the project's catalog is damaged and the
        editor's own is used instead (catalog_source).
        bootloader is null or an object with numeric version_code, crc_type_code,
        max_telegram_length (bytes) and encryption_type_code from the identity reply.
        Version and algorithm codes are raw identifiers, not KNX Secure settings.
        compatible_releases includes filename and modified (ISO timestamp) for the UI.
        """
        require_project(ctx)
        return ctx.run_locked(
            lambda: project.mdt_firmware(
                require_device(project, node_id, device_address).node_id
            )
        )

    @tool("read", open_world=True, queued=True)
    def project_read_mdt_firmware(
        node_id: int | None = None,
        device_address: str | None = None,
        timeout: float = 60,
    ) -> dict[str, Any]:
        """Read an MDT device's firmware version and hardware/software identity.
        Address by node_id OR device_address. Does not start the bootloader, write,
        restart, download firmware or change project data/history. Saves a transient
        readout shared with the GUI, discarded for changed device identities. Returns
        the same view as project_get_mdt_firmware. Unsupported properties remain null.
        Requires an address and an MDT application; verifies manufacturer on the bus.
        Uses ordinary properties and the read-only BSL information command (0x11),
        without switching mode or enabling download. Available with Block Bus Writes.
        """
        from editor_mcp.tools.connection import (
            await_operation,
            finished,
            not_started,
            wait_for_operation,
        )
        from xknxeditor.app.plugins.project.program_queue import ORIGIN_MCP

        require_project(ctx)

        def start() -> tuple[Any, Any, Any]:
            device = require_device(project, node_id, device_address)
            target = project.prepare_mdt_firmware_read(device.node_id)
            if ctx.api.queue_action is not None:
                return (
                    target,
                    ctx.api.queue_action(
                        device.node_id, "mdt_firmware", origin=ORIGIN_MCP
                    ),
                    None,
                )
            return target, None, ctx.api.connection.read_mdt_firmware(device)

        target, item, future = ctx.run_locked(start)
        if item is not None:
            return finished(wait_for_operation(ctx, item, timeout)).result
        if future is None:
            raise not_started(ctx.api.connection, "the firmware version read")
        info = await_operation(
            ctx.api.connection, future, timeout, "the firmware version read"
        )
        return ctx.run_locked(lambda: project.apply_mdt_firmware_read(target, info))

    @tool("write", edits_project=True)
    def project_import_mdt_firmware_catalog(path: HostPath) -> dict[str, Any]:
        """Import public firmware metadata and blacklist from an MDT .etsapp or Firmware.zip.
        Path is on the editor host. One undo step, shared by all MDT devices in this
        project. Stores metadata only, without firmware binaries or executable code.
        Does not connect to the bus. Returns source and latest entry date (ISO 8601).
        """
        from xknxeditor.vendor.mdt.firmware import MAX_ARCHIVE_SIZE

        require_project(ctx)
        generation, revision = ctx.run_locked(
            lambda: (project.generation, project.revision)
        )
        with Path(path).open("rb") as stream:
            data = stream.read(MAX_ARCHIVE_SIZE + 1)

        def apply() -> dict[str, Any]:
            if (project.generation, project.revision) != (generation, revision):
                raise ValueError("Project changed while importing the firmware catalog")
            project.import_mdt_firmware_catalog(data, Path(path).name)
            catalog = project.mdt_firmware_catalog()
            return {
                "source": catalog.source,
                "latest_modified": catalog.latest_modified,
            }

        return ctx.run_locked(apply)

    @tool("write", open_world=True, queued=True, edits_project=True)
    def project_read_mdt_symbols(
        node_id: int | None = None,
        device_address: str | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        """Read all MDT device symbol pixels into the project in one undo step.

        Address by node_id OR device_address. Requires no existing symbol library.
        Reads the application identity, every pixel and CRC, never writes to or restarts
        the device. Refused, incomplete or inconsistent reads leave the project unchanged.
        Replaces the selected device's stored symbols; the default library selection is
        unknown after read-back. Retains parameters, links, flags and download status.
        Refuses to apply if the device or its symbols changed during the read. Returns
        the current symbol view. Reading can take several minutes. Call only when the
        user requests it; the GUI asks before starting a read for missing symbols.
        timeout: seconds before the read is canceled; by default 180 s plus 10 s per
        symbol slot of the device.
        """
        from editor_mcp.tools.connection import (
            await_operation,
            finished,
            not_started,
            wait_for_operation,
        )
        from xknxeditor.app.plugins.project.program_queue import ORIGIN_MCP
        from xknxeditor.vendor.mdt import profile_for_application

        require_project(ctx)

        # The queue applies the symbols on a later UI frame, after the bus read.
        apply_symbols = ctx.guard_completion(project.apply_mdt_symbol_read)

        def start() -> tuple[Any, Any, Any]:
            device = require_device(project, node_id, device_address)
            target = project.prepare_mdt_symbol_read(device.node_id)
            if ctx.api.queue_action is not None:
                return (
                    target,
                    ctx.api.queue_action(
                        device.node_id,
                        "read_mdt_symbols",
                        origin=ORIGIN_MCP,
                        apply_symbols=apply_symbols,
                    ),
                    None,
                )
            return target, None, ctx.api.connection.read_mdt_symbols(device)

        target, item, future = ctx.run_locked(start)
        profile = profile_for_application(target.application_id)
        seconds = symbol_timeout(timeout, profile.slots if profile is not None else 0)
        if item is not None:
            finished(wait_for_operation(ctx, item, seconds))
        else:
            if future is None:
                raise not_started(ctx.api.connection, "the symbol read")
            symbols = await_operation(
                ctx.api.connection, future, seconds, "the symbol read"
            )
            ctx.run_locked(lambda: project.apply_mdt_symbol_read(target, symbols))
        return ctx.run_locked(lambda: project.mdt_symbols(target.node_id))

    @tool("destructive", open_world=True, queued=True)
    def project_program_mdt_symbols(
        node_id: int | None = None,
        device_address: str | None = None,
        timeout: float | None = None,
        include_defaults: bool = False,
    ) -> dict[str, Any]:
        """Write every stored custom MDT symbol, verify CRCs, then restart the device.
        Fails before the first write when the device runs another application than in the project.
        Address by node_id OR device_address. Honors Block Bus Writes. Returns {written}: the number of symbols.
        Set include_defaults=true for the entire library, including protected original defaults.
        Requires the attached library for missing slots. Does not program firmware.
        timeout: seconds before the transfer is canceled (the device then keeps what was
        written so far); by default 180 s plus 10 s per symbol written.
        """
        written = _run_symbols(
            node_id, device_address, timeout, True, include_defaults=include_defaults
        )
        return {"written": written}

    @tool("write", open_world=True, queued=True)
    def project_synchronize_mdt_symbols(
        node_id: int | None = None,
        device_address: str | None = None,
        timeout: float = 120,
    ) -> dict[str, Any]:
        """Refresh Smart device CRCs, then compare all custom and default symbols.
        Fails before the first write when the device runs another application than in the project.
        Address by node_id OR device_address. Requires the complete attached library.
        Writes checksum control on Smart, only reads on Central. Honors Block Bus Writes.
        Does not write pixels, restart, or change the project.
        Returns {equal: {zero-based slot: whether it is}}.
        """
        equal = _run_symbols(
            node_id,
            device_address,
            timeout,
            False,
            include_defaults=True,
            synchronize=True,
        )
        return {"equal": equal}

    def _run_symbols(
        node_id: int | None,
        device_address: str | None,
        timeout: float | None,
        writes: bool,
        *,
        include_defaults: bool,
        synchronize: bool = False,
    ) -> Any:
        from editor_mcp.tools.connection import (
            await_operation,
            finished,
            not_started,
            wait_for_operation,
        )
        from xknxeditor.app.plugins.project.program_queue import ORIGIN_MCP

        require_project(ctx)
        service = ctx.api.connection

        def start() -> tuple[Any, Any, int]:
            device = require_device(project, node_id, device_address)
            symbols = project.mdt_symbol_payload(
                device.node_id, include_defaults=include_defaults
            )
            if ctx.api.queue_action is not None:
                return (
                    ctx.api.queue_action(
                        device.node_id,
                        "mdt_symbols",
                        origin=ORIGIN_MCP,
                        symbols=symbols,
                        writes=writes,
                        include_defaults=include_defaults,
                        synchronize=synchronize,
                    ),
                    None,
                    len(symbols),
                )
            return (
                None,
                service.run_mdt_symbols(
                    device, symbols, writes=writes, synchronize=synchronize
                ),
                len(symbols),
            )

        item, future, count = ctx.run_locked(start)
        seconds = symbol_timeout(timeout, count)
        if item is not None:
            return finished(wait_for_operation(ctx, item, seconds)).result
        if future is None:
            raise not_started(service, "the symbol operation")
        return await_operation(service, future, seconds, "the symbol operation")

    @tool("write", edits_project=True)
    def project_load_mdt_default_symbols(
        new_library: bool = False,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Replace all custom symbols with defaults in one undo step, without bus access.
        Address by node_id OR device_address. Smart: new_library=false selects the first
        library, true the second, independently of the device generation. Central has one.
        Requires original pixel resources attached to the project. Program with
        project_program_mdt_symbols(include_defaults=true) to transfer the complete library.
        """
        require_project(ctx)

        def apply() -> dict[str, Any]:
            device = require_device(project, node_id, device_address)
            project.load_mdt_default_symbols(device.node_id, new_library=new_library)
            return project.mdt_symbols(device.node_id)

        return ctx.run_locked(apply)

    @tool("write", edits_project=True)
    def project_import_mdt_default_library(
        path: HostPath,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Add missing MDT default symbols from a local .etsapp or symbol resource ZIP.

        Address by node_id OR device_address. Validates the app identity, supported
        application version and every symbol CRC. Stores only standard pixel resources
        once in the project for all matching devices, without executing app code.
        Retains custom symbols, library selections, links and download status. One undo
        step, no bus access. Returns the selected device's current symbol library.
        """
        require_project(ctx)
        from xknxeditor.vendor.mdt.symbol_resources import MAX_APP_SIZE

        with Path(path).open("rb") as stream:
            archive = stream.read(MAX_APP_SIZE + 1)

        def apply() -> dict[str, Any]:
            device = require_device(project, node_id, device_address)
            project.import_mdt_default_library(device.node_id, archive)
            return project.mdt_symbols(device.node_id)

        return ctx.run_locked(apply)

    @tool("write", edits_project=True)
    def project_import_mdt_symbol_library(
        path: HostPath,
        invert: bool = False,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Import a complete symbol ZIP from a local editor path in one undo step, offline.
        Address by node_id OR device_address. Root-level Symbol_3.bmp..Symbol_36.bmp for
        Smart or Symbol_1.bmp..Symbol_20.bmp for Central, exactly 64x64 pixels, BMP format.
        Replaces every editable slot; protected slots and library selection stay unchanged.
        RGB average below 128 is black; invert reverses all colors before conversion.
        Returns the current library. Use project_program_mdt_symbols to transfer it.
        """
        require_project(ctx)
        archive = Path(path).read_bytes()

        def apply() -> dict[str, Any]:
            device = require_device(project, node_id, device_address)
            project.import_mdt_symbol_library(device.node_id, archive, invert=invert)
            return project.mdt_symbols(device.node_id)

        return ctx.run_locked(apply)

    @tool("destructive")
    def project_export_mdt_symbol_library(
        path: HostPath, node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """Export all editable effective symbols to a ZIP at a local editor path.
        Address by node_id OR device_address. Contains 64x64 black/white BMP files named
        Symbol_3.bmp..Symbol_36.bmp (Smart) or Symbol_1.bmp..Symbol_20.bmp (Central).
        Resolves defaults from the attached app resources; fails if pixels are missing.
        No bus or project changes. Returns path and bytes.
        """
        require_project(ctx)
        data = ctx.run_locked(
            lambda: project.export_mdt_symbol_library(
                require_device(project, node_id, device_address).node_id
            )
        )
        write_file(path, data)
        return {"path": path, "bytes": len(data)}

    @tool("write", edits_project=True)
    def project_import_mdt_visucontrol(
        path: HostPath, node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """Import an .etsvcp into a VisuControl Plus device. Path is local to the editor.
        Address by node_id OR device_address. Validates the complete image before an atomic
        undoable edit. Empty scheduler/scene parts retain their previous values.
        Preserves compatible links and returns lost_links for removed objects.
        """
        require_project(ctx)
        data = Path(path).read_bytes()
        return ctx.run_locked(
            lambda: {
                "lost_links": project.import_mdt_visucontrol(
                    require_device(project, node_id, device_address).node_id, data
                )
            }
        )

    @tool("destructive")
    def project_export_mdt_visucontrol(
        path: HostPath, node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """Export the current VisuControl Plus configuration to .etsvcp at a local editor path.
        Address by node_id OR device_address. Returns path and bytes; no project or bus changes.
        """
        require_project(ctx)
        data = ctx.run_locked(
            lambda: project.export_mdt_visucontrol(
                require_device(project, node_id, device_address).node_id
            )
        )
        write_file(path, data)
        return {"path": path, "bytes": len(data)}

    @tool("read")
    def project_mdt_symbols(
        node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """Read an MDT Smart device's symbol library and custom slots. Address by node_id OR
        device_address. Returns app_id, slots, first_custom_slot, new_library
        (null for a complete read-back without a known default library), slot_info
        and default_libraries (available library selections, false=first, true=second),
        (zero-based slot, localized name, fixed role or null, group, editable), groups
        (functional/normal with localized labels), symbols and defaults from the attached
        library (slot, grayscale_hex: 4096 row-major pixels, data_hex: 514 packed bytes
        including CRC). Protected slots are included for viewing; names are fixed by the
        device family, not editable fields."""
        require_project(ctx)
        return ctx.run_locked(
            lambda: project.mdt_symbols(
                require_device(project, node_id, device_address).node_id
            )
        )

    @tool("read")
    def project_mdt_layout(
        node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """Read GTS page layouts and function choices. Address by node_id OR device_address.
        Returns orientation V/H, display width/height, pages (number, name, orientation,
        status, tiles), functions and status_functions (number, name). Page 0 is standby day,
        -1 standby night, positive numbers regular pages. Tile fields: positive x/y device
        coordinates, kind 0..6, function number, transparency from
        [255,32,29,26,23,20,16,13,10,6,3,0] (255 default), color 0 default, 1/2 individual colors.
        These are the stored pages: changes not saved yet in the editor's window are not included."""
        require_project(ctx)
        return ctx.run_locked(
            lambda: project.mdt_layout(
                require_device(project, node_id, device_address).node_id
            )
        )

    @tool("write", edits_project=True)
    def project_set_mdt_layout(
        page_number: StrictInt,
        name: str,
        orientation: str,
        tiles: list[dict[str, StrictInt]],
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Replace one GTS page layout, at most 12 tiles, in one undo step. Address by node_id
        OR device_address. Use page_number, orientation and tile fields from project_mdt_layout.
        Status pages (0, -1) must be enabled and must use the device's current orientation.
        Writes ordinary device parameters and keeps surviving object links. No bus access."""
        require_project(ctx)

        def apply() -> dict[str, Any]:
            device = require_device(project, node_id, device_address)
            with project.rollback_on_error():
                project.set_mdt_layout(
                    device.node_id, page_number, name, orientation, tiles
                )
                return project.mdt_layout(device.node_id)

        return ctx.run_locked(apply)

    @tool("write", edits_project=True)
    def project_set_mdt_symbol(
        slot: int,
        grayscale_hex: str | None = None,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Set a zero-based MDT custom symbol slot, or remove its override with null.
        Slots start at first_custom_slot from project_mdt_symbols (2 for Smart, 0 for Central).
        grayscale_hex holds 4096 row-major bytes, 64 by 64, black below 128. Address by
        node_id OR device_address. One undo step, no bus access. Returns the current library."""
        require_project(ctx)

        def apply() -> dict[str, Any]:
            device = require_device(project, node_id, device_address)
            project.set_mdt_symbol(device.node_id, slot, grayscale_hex)
            return project.mdt_symbols(device.node_id)

        return ctx.run_locked(apply)

    @tool("write", edits_project=True)
    def project_restore_mdt_symbol(
        slot: int, node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """Restore a zero-based symbol slot from the app library attached to this project.
        Address by node_id OR device_address. Creates a stored symbol in one undo step;
        use project_program_mdt_symbols to transfer it. No DLL is executed.
        """
        require_project(ctx)

        def restore() -> dict[str, Any]:
            device = require_device(project, node_id, device_address)
            project.restore_mdt_symbol(device.node_id, slot)
            return project.mdt_symbols(device.node_id)

        return ctx.run_locked(restore)

    @tool("write", edits_project=True)
    def project_set_mdt_symbol_library(
        new_library: bool, node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """Select the newer or older default symbol library for an MDT Smart device.
        Address by node_id OR device_address. Does not write to the bus or replace custom
        symbols; changes the library selection in one undo step. Returns the current library."""
        require_project(ctx)

        def apply() -> dict[str, Any]:
            device = require_device(project, node_id, device_address)
            project.set_mdt_symbol_library(device.node_id, new_library)
            return project.mdt_symbols(device.node_id)

        return ctx.run_locked(apply)

    @tool("write", edits_project=True)
    def project_import_mdt_symbol(
        path: HostPath,
        slot: int,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Import a PNG/BMP picture or 514-byte .data into a zero-based MDT symbol slot.
        A picture of any size is scaled to fit into 64 by 64 pixels with its proportions
        kept, centered on white; above 4096 x 4096 pixels in total it is refused.
        Transparency becomes white, so a dark symbol is needed. RGB channels are averaged;
        below 128 becomes black on the device, otherwise white. MDT .data must contain one
        packed symbol with a valid checksum. Replaces the selected symbol in the project;
        use project_program_mdt_symbols to transfer to the device.
        Path is local to the running editor. Address by node_id OR device_address.
        One undo step, no bus access; returns the current library, with a "note" when the
        picture shows something but nothing of it is black in the symbol."""
        from xknxeditor.vendor.mdt.symbols import import_symbol_image

        symbol = import_symbol_image(Path(path).read_bytes())
        result = project_set_mdt_symbol(
            slot, symbol.grayscale.hex(), node_id, device_address
        )
        if symbol.all_white:
            # A new dict, as the service keeps the one it returned.
            result = {
                **result,
                "note": "The symbol is all white: nothing in the picture is dark enough to "
                "appear black. Use a picture with a dark symbol.",
            }
        return result

    @tool("destructive")
    def project_export_mdt_symbol(
        path: HostPath,
        slot: int,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, str]:
        """Export a custom or attached default symbol as a 64 by 64 grayscale PNG to a local
        editor path. Preserves imported grayscale values; the device uses a black/white
        threshold of 128. Address by node_id OR device_address; slot is zero-based.
        Fails for a default symbol without pixel data.
        Returns path. Does not change the project or access the bus."""
        from xknxeditor.vendor.mdt.symbols import export_symbol_image

        view = project_mdt_symbols(node_id, device_address)
        symbol = next(
            (s for s in (*view["symbols"], *view["defaults"]) if s["slot"] == slot),
            None,
        )
        if symbol is None:
            raise ToolError("No symbol pixels available in this slot")
        write_file(path, export_symbol_image(bytes.fromhex(symbol["grayscale_hex"])))
        return {"path": path}

    def _line_id(address: str) -> int:
        """The id of the line "area.line"."""
        try:
            area_number, line_number = (int(part) for part in address.split("."))
        except ValueError as exc:
            raise ToolError(f"{address!r} is no line address like '1.1'") from exc
        for area in project.get_areas():
            if area.area_number != area_number:
                continue
            for line in project.get_lines(area.id):
                if line.line_number == line_number:
                    return line.id
        raise ToolError(f"no line {address}; call project_topology")

    def _copy_sources(
        node_ids: list[int] | None,
        device_addresses: list[str] | None,
        given: dict[SourceKind, list[int] | None],
        line_addresses: list[str] | None,
        source_group_addresses: list[str] | None,
    ) -> tuple[SourceKind, list[int]]:
        """The kind of source and its ids from the arguments; exactly one kind."""
        kinds: dict[SourceKind, list[int]] = {}
        if node_ids or device_addresses:
            kinds[SourceKind.DEVICES] = [
                *(node_ids or ()),
                *(
                    require_device(project, device_address=a).node_id
                    for a in device_addresses or ()
                ),
            ]
        for kind, ids in given.items():
            if ids:
                kinds[kind] = list(ids)
        if line_addresses:
            kinds.setdefault(SourceKind.LINES, []).extend(
                _line_id(a) for a in line_addresses
            )
        if source_group_addresses:
            kinds.setdefault(SourceKind.GROUP_ADDRESSES, []).extend(
                require_group_address_id(project, group_address=a)
                for a in source_group_addresses
            )
        if len(kinds) != 1:
            raise ToolError(
                "pass the sources of one kind: node_ids/device_addresses, space_ids, "
                "trade_ids, area_ids, line_ids/line_addresses, segment_ids, "
                "group_range_ids or source_group_address_ids/source_group_addresses"
            )
        ((kind, ids),) = kinds.items()
        if kind is SourceKind.DEVICES:
            for nid in ids:
                require_device(project, nid)
        return kind, ids

    @tool("write", edits_project=True)
    def project_extended_copy(
        node_ids: list[int] | None = None,
        device_addresses: list[str] | None = None,
        space_ids: list[int] | None = None,
        trade_ids: list[int] | None = None,
        area_ids: list[int] | None = None,
        line_ids: list[int] | None = None,
        line_addresses: list[str] | None = None,
        segment_ids: list[int] | None = None,
        group_range_ids: list[int] | None = None,
        source_group_address_ids: list[int] | None = None,
        source_group_addresses: list[str] | None = None,
        count: int | None = None,
        copy_names: list[str] | None = None,
        copy_names_find: str = "",
        target_segment_id: int | None = None,
        target_space_id: int | None = None,
        target_trade_id: int | None = None,
        target_area_id: int | None = None,
        target_line_id: int | None = None,
        target_line_address: str | None = None,
        target_group_range_id: int | None = None,
        areas: dict[str, Any] | None = None,
        lines: dict[str, Any] | None = None,
        segments: dict[str, Any] | None = None,
        devices: dict[str, Any] | None = None,
        associations: str = "keep",
        keep_central: bool = True,
        main_groups: dict[str, Any] | None = None,
        middle_groups: dict[str, Any] | None = None,
        group_addresses: dict[str, Any] | None = None,
        group_ranges: dict[str, Any] | None = None,
        building_parts: dict[str, Any] | None = None,
        functions: dict[str, Any] | None = None,
        function_group_addresses: dict[str, Any] | None = None,
        function_keep_central: bool = True,
        trades: str = "keep",
        preview: bool = False,
        accept_losses: bool = False,
    ) -> dict[str, Any]:
        """The Tools window's Extended Copy: ``count`` copies (1-999, default 1) of the sources with what
        is in them, as one undo step (project_undo takes back all). Pass sources of ONE kind:
        - devices: ``node_ids`` and/or ``device_addresses`` ("1.0.30"); to the segment
          ``target_segment_id`` (a line's main segment or a sub-segment, from
          project_topology; None: each device's own line, placed by the areas/lines/segments
          pages).
        - building parts: ``space_ids`` with the building parts below them, their functions
          and devices; below the building part ``target_space_id`` (None: at the top).
        - trades: ``trade_ids`` with the trades below them and their devices; below the trade
          ``target_trade_id`` (None: at the top).
        - areas: ``area_ids`` with all their lines, segments and devices (into the
          installation).
        - lines: ``line_ids`` and/or ``line_addresses`` ("1.1") with their segments and devices;
          into the area ``target_area_id`` (None: each line's own).
        - segments: ``segment_ids`` with their devices; into the line ``target_line_id`` or
          ``target_line_address`` (None: each segment's own).
        - group ranges: ``group_range_ids`` of one level: main groups (with their middle groups
          and group addresses, into the installation), middle groups (into the main group
          ``target_group_range_id``, None: each one's own) or free-style ranges (with what is
          in them, into the range ``target_group_range_id``, None: at the top).
        - group addresses: ``source_group_address_ids`` and/or ``source_group_addresses``
          (printed); into the group ``target_group_range_id`` (a middle group in three-level,
          a main group in two-level style, any range in free style; None: each one's own).

        ``copy_names`` gives each copy a name of its own (["Kitchen", "Bath", "Hall"]): in all
        names of its copy it takes the place of the text ``copy_names_find`` ("Room 01"; plain
        text, case-sensitive, required with names): building parts, trades, functions and the
        names of their group addresses, devices with their descriptions, new areas, lines,
        segments, groups and group addresses, also those the pages do not rename. A group that
        several copies share and existing elements keep their name. Without ``count`` there are
        as many copies as names; a ``count`` other than the number of names is refused, as is an
        empty name. The "rename" of the pages comes after it. The preview then has
        "building_parts_without_text" when the name of some chosen building part does not contain
        the text (each copy keeps that name).

        ``associations`` says what the copied devices' group objects link: "keep" the same group
        addresses as the source (default), "lose" nothing, "create" new group addresses per copy
        (each copy its own; a group address copied devices link is one new address per copy,
        shared by the devices of that copy). With "create" and ``keep_central`` (default) a group
        address marked central stays shared: every copy links it. A new group address takes the
        source's name (renamed), description, comment, central, global, datapoint type and
        Security, not Unfiltered or its key.

        Pages (objects with optional keys, see below): ``areas``, ``lines``, ``segments`` (where
        the devices of device, building part and trade copies go: "general" "keep" their own,
        "create" a new one per copy; a new area makes new lines, a new line new segments; for
        area/line/segment copies always "create"), ``devices``, ``main_groups`` (not in free
        style), ``middle_groups`` (three-level only), ``group_addresses``, ``group_ranges``
        (free-style range copies: where they go; "value" a start address or an offset),
        ``building_parts`` ("keep" a device copy goes into its source's building part,
        "create" into a new copy of it per copy, "lose" none; building part copies are always
        created), ``functions`` (building part copies: "create" or "lose" the functions),
        ``function_group_addresses`` ("create": the copied functions link the new group
        addresses of their copy with associations "create", the source's with "keep" and
        devices, else new ones of their own in the source's group, central ones kept with
        ``function_keep_central``; "lose": none). ``trades`` is "keep" (device copies go into
        their source's trade) or "lose". Page keys:
        - "general": "keep", "create" or "lose" as the page offers (one it does not offer for
          the kind of source takes its first: keep, else create).
        - "address": "fill_up" (lowest free, then the next free), "append" (after the highest
          used), "start_with" (first free from "value"), "fixed" ("value" itself; areas, lines,
          main/middle groups only) or "offset" (default: the number the same source got in the
          previous copy, the source's own for the first, plus "value"; a taken or out-of-range
          number falls back to the first free one).
        - "value": int, default 0 (an offset may be negative; ignored for free-style group
          addresses, which are numbered from their range's start).
        - "reuse": bool (main/middle groups): take over an existing group the number names.
        - "rename": object with "renaming" ("none", "replace": plain text, "regex": regular
          expression with $1-style groups), "find", "replace", "extension" ("none", "prefix",
          "suffix"), "automatic" (bool: a counter instead of "text"), "text", "numbering"
          ("alphabetical" A, B…; "numeric" 1, 2…; "numeric_dot" 1., 2.…), "start_value"
          (string, e.g. "1" or "A"), "restart" (bool, default true: the counter starts over in
          every area / line / main group / middle group / group range / building part /
          function). The counter advances per renamed element in address order. The devices
          page renames name and description; function group addresses rename the functions'
          references.
        Defaults: devices "offset" 0 (= the first free device number when the source's is
        taken); group addresses "offset" 0 (= the first free address in the source's group).

        ``preview`` changes nothing and returns {preview: {areas, lines, segments,
        building_parts, trades, functions, devices, group_ranges, group_addresses,
        kept_group_addresses}} as the dialog's preview shows it: each entry with copy (from
        1), its source, new address (None: not created) and name, fallback (the address asked
        for was not free) and created. kept_group_addresses lists the group addresses (as printed)
        the copied devices and functions share with the source, so that a telegram to one reaches
        the source and every copy. With ``associations`` "keep" these are all the source links
        (none for functions copied without any device, which get new ones); with "create" only
        the central ones (``keep_central``); with "lose" only central ones of copied functions
        (``function_keep_central``). Tell the user when it is not empty with "keep": "create"
        gives each copy its own. Without ``accept_losses`` a copy that cannot give every
        new area, line, segment, device or group address a place is refused (errors says so);
        with it those are dropped (with what is in them) and the copies do not link them. So is a
        device whose product data is missing ("lost": "product_data"). A device that does not
        support the medium of the line or segment, or a coupler that may not go there, is created
        on no line (no_address). A line whose medium the area does not allow refuses the whole
        copy, also the preview.
        Nothing is copied when a KNX Secure table of a device would outgrow what its application
        allows (errors names the device).
        Returns {copied, ids, node_ids, kept_group_addresses, new_ip_addresses, errors}: ids of
        the copies of the sources, node_ids of all new devices, kept_group_addresses as in the
        preview. Device copies have the data of configuration plug-ins, the IP settings
        (with a new address for a fixed one), the channel names and the texts of additional
        addresses too, as project_copy_device tells; when they lack some of it, errors names it
        although the copies were made."""
        require_project(ctx)
        edits = BulkEdits(ctx.api)
        if target_line_address is not None:
            if target_line_id is not None:
                raise ToolError("pass target_line_id or target_line_address, not both")
            target_line_id = _line_id(target_line_address)
        targets = [
            t
            for t in (
                target_segment_id,
                target_space_id,
                target_trade_id,
                target_area_id,
                target_line_id,
                target_group_range_id,
            )
            if t is not None
        ]
        if len(targets) > 1:
            raise ToolError("pass one target")
        pages = {
            "areas": areas,
            "lines": lines,
            "segments": segments,
            "devices": {"general": "create", **(devices or {})},
            "main_groups": main_groups,
            "middle_groups": middle_groups,
            "group_addresses": group_addresses,
            "group_ranges": group_ranges,
            "building_parts": building_parts,
            "functions": functions,
            "function_group_addresses": function_group_addresses,
        }
        try:
            options = ExtendedCopyOptions.from_dict(
                {
                    "count": len(copy_names or ()) or 1 if count is None else count,
                    "copy_names": copy_names or [],
                    "copy_names_find": copy_names_find,
                    "target_id": targets[0] if targets else None,
                    "associations": associations,
                    "keep_central": keep_central,
                    "function_keep_central": function_keep_central,
                    "trades": trades,
                    **{name: page for name, page in pages.items() if page is not None},
                }
            ).validated()
        except CopyOptionsError as exc:
            raise ToolError(copy_options_error_text(exc)) from exc

        def _copy() -> dict[str, Any]:
            kind, ids = _copy_sources(
                node_ids,
                device_addresses,
                {
                    SourceKind.BUILDING_PARTS: space_ids,
                    SourceKind.TRADES: trade_ids,
                    SourceKind.AREAS: area_ids,
                    SourceKind.LINES: line_ids,
                    SourceKind.SEGMENTS: segment_ids,
                    SourceKind.GROUP_RANGES: group_range_ids,
                    SourceKind.GROUP_ADDRESSES: source_group_address_ids,
                },
                line_addresses,
                source_group_addresses,
            )
            wanted = {
                SourceKind.DEVICES: target_segment_id,
                SourceKind.BUILDING_PARTS: target_space_id,
                SourceKind.TRADES: target_trade_id,
                SourceKind.LINES: target_area_id,
                SourceKind.SEGMENTS: target_line_id,
                SourceKind.GROUP_RANGES: target_group_range_id,
                SourceKind.GROUP_ADDRESSES: target_group_range_id,
            }.get(kind)
            if targets and wanted is None:
                raise ToolError(f"that target does not fit {kind.value}")
            chosen = replace(options, source=kind)
            if preview:
                summary, errors = edits.tools_extended_copy_preview(ids, chosen)
                if summary is None:
                    raise ToolError("; ".join(errors))
                return {"preview": summary}
            before = {d.node_id for d in project.devices}
            copied, errors = edits.tools_extended_copy(ids, chosen, accept_losses)
            new_ids = list(edits.extended_copy_ids)
            new_devices = sorted(
                d.node_id for d in project.devices if d.node_id not in before
            )
            return {
                "copied": copied,
                "ids": new_ids,
                "node_ids": new_devices,
                "kept_group_addresses": list(edits.extended_copy_shared),
                "new_ip_addresses": new_ip_addresses(project, before),
                "errors": errors,
            }

        return ctx.run_locked(_copy, timeout=600.0)

    @tool("read")
    def project_get_extended_copy_options(source: str = "devices") -> dict[str, Any]:
        """The options the Tools window's Extended Copy starts with for copying ``source``
        ("devices", "building_parts", "trades", "areas", "lines", "segments", "group_ranges",
        "group_addresses") in the open project's group address style (those of the last copy
        of that kind made there in the window, else the defaults), in the form
        project_extended_copy takes them, with "pages": the pages that kind of copy has."""
        require_project(ctx)
        edits = BulkEdits(ctx.api)
        try:
            kind = SourceKind(source)
        except ValueError as exc:
            raise ToolError(f"unknown source {source!r}") from exc

        def read() -> dict[str, Any]:
            options = edits.extended_copy_options(kind)
            return {
                **options.remembered(),
                "pages": copy_pages(
                    kind,
                    project.group_address_style,
                    associations=General.CREATE,
                ),
            }

        return ctx.run_locked(read)

    @tool("destructive", edits_project=True)
    def project_replace_device(
        node_id: int | None = None,
        device_address: str | None = None,
        template_node_id: int | None = None,
        template_device_address: str | None = None,
    ) -> dict[str, Any]:
        """The Tools window's replace device: replace a device by a copy of a template device.
        Identify the replaced device by ``node_id`` OR ``device_address`` (an individual address
        like "1.0.30"), the template by ``template_node_id`` OR ``template_device_address``; one
        of each pair. The copy has the parameters and the plug-in data of the template. It gets
        what belongs to the place of the replaced device: name, description, comment,
        installation hints, completion status, room, trade, individual address, additional
        addresses and IP settings; and its group objects get the group address links and the
        settings (flags, priority, datapoint type, texts) of the replaced device's objects with
        the same number and size. When a plug-in configured the replaced device, or it is a Carel
        gateway, only settings changed besides those of the configuration count. They go to an
        object that is the same one in the configuration of both devices, else errors names the
        object, unless the new one has the same values. The serial
        number, the MAC address and what was downloaded are not taken over: the new device has to
        be programmed. Undoable with project_undo (one step). Returns {replaced, mapped, errors,
        differing_links, devices_with_loaded_key}:
        replaced is false when nothing was changed, e.g. because KNX Secure does not allow one
        of the links (errors then names the group object, the group address and the reason) or a
        KNX Secure table of a device would outgrow what its application allows (errors then names
        the full device);
        mapped counts the objects whose links moved. When it was replaced, errors lists what was
        not taken over: linked or changed objects without a match, and e.g. channel names,
        additional addresses the new device does not have, the saved DALI data of the replaced
        gateway (it has that of the template, if any), or the plug-in data of the template
        that is not copied (e.g. the DALI devices found on the template's line).
        differing_links is [{old_object, new_object, group_addresses, differences}]: the links that
        were moved, but to an object that is something else in its product, so they may act on the
        wrong function. differences has "datapoint_type", "direction" (one only sends, the other
        only receives) and/or "channel" (other numbers in name and function). It is a hint: some
        listed objects may be right, and an object not listed can mean something else too.
        devices_with_loaded_key is [{node_id, name, individual_address}] of the replaced device
        when it was downloaded with KNX Secure: its key was deleted with it, and without the key
        it can only be used again after a reset by hand (see project_remove_device)."""
        require_project(ctx)
        edits = BulkEdits(ctx.api)
        if (template_node_id is None) == (template_device_address is None):
            raise ToolError(
                "pass exactly one of template_node_id or template_device_address"
            )

        def _replace() -> dict[str, Any]:
            nid = require_device(project, node_id, device_address).node_id
            template = require_device(
                project, template_node_id, template_device_address
            ).node_id
            if nid == template:
                raise ToolError("a device cannot replace itself")
            result: dict[str, Any] = {}

            def run() -> None:
                result.update(
                    _result(*edits.tools_replace_device(nid, template), key="mapped")
                )

            keys = removed_loaded_keys(project, run)
            # Refused or taken back: the device is still there, as it was.
            replaced = project.find_device_by_node_id(nid) is None
            return {
                "replaced": replaced,
                **result,
                "differing_links": [
                    {
                        "old_object": moved.old_object,
                        "new_object": moved.new_object,
                        "group_addresses": list(moved.group_addresses),
                        "differences": [str(found) for found in moved.differences],
                    }
                    for moved in (edits.replaced_differing if replaced else ())
                ],
                "devices_with_loaded_key": keys,
            }

        return ctx.run_locked(_replace, timeout=300.0)

    @tool("write", edits_project=True)
    def project_shift_individual_addresses(
        offset: int,
        node_ids: list[int] | None = None,
        device_addresses: list[str] | None = None,
    ) -> dict[str, Any]:
        """The Tools window's address shift: add ``offset`` to the device number of the
        individual address of each device, given by ``node_ids`` and/or ``device_addresses``
        (their individual addresses like "1.0.30"). All or nothing: when an address would leave
        its line or collide with another device, nothing changes and errors says why. Undoable
        with project_undo. Returns {changed, errors}."""
        require_project(ctx)
        edits = BulkEdits(ctx.api)
        if not node_ids and not device_addresses:
            raise ToolError("pass node_ids or device_addresses")

        def _shift() -> dict[str, Any]:
            nids = [
                *(require_device(project, n).node_id for n in node_ids or ()),
                *(
                    require_device(project, device_address=a).node_id
                    for a in device_addresses or ()
                ),
            ]
            return _result(*edits.tools_shift_addresses(nids, offset), key="changed")

        return ctx.run_locked(_shift)

    @tool("write", edits_project=True)
    def project_shift_group_addresses(
        offset: int,
        group_address_ids: list[int] | None = None,
        group_addresses: list[str] | None = None,
    ) -> dict[str, Any]:
        """The Tools window's group address shift: add ``offset`` to each group address, given by
        ``group_address_ids`` (from project_list_group_addresses) and/or ``group_addresses``
        (printed addresses like "10/1/2" in the project's style); its links move with it. All or
        nothing: when an address would leave the valid range, collide with another group
        address or come below a group whose forced Security does not allow its links, nothing
        changes and errors says why. Undoable with project_undo. Returns {changed, errors}."""
        require_project(ctx)
        edits = BulkEdits(ctx.api)
        if not group_address_ids and not group_addresses:
            raise ToolError("pass group_address_ids or group_addresses")

        def _shift() -> dict[str, Any]:
            ids = [
                *(
                    require_group_address_id(project, i)
                    for i in group_address_ids or ()
                ),
                *(
                    require_group_address_id(project, group_address=a)
                    for a in group_addresses or ()
                ),
            ]
            return _result(
                *edits.tools_shift_group_addresses(ids, offset), key="changed"
            )

        return ctx.run_locked(_shift)

    @tool("read")
    def project_compare_projects(
        path: HostPath, password: str | None = None, timeout: float = 300.0
    ) -> dict[str, Any]:
        """The Tools window's project comparison: compare the open project with the project at
        ``path`` (an .xknx or .knxproj file on the editor's machine, opened read-only; the open
        project is not changed), ``password`` for a protected one. Returns {devices,
        group_addresses, project, group_ranges, spaces, functions, topology, trades}, each a list
        of {key, kind, only_in, id, name, detail} with kind added, removed or changed (key: the
        individual or group address, "-" for a device without one; the others see below; id: that
        of the element in the open project, as the other tools take it (a device's node_id,
        group_address_id, group_range_id, space_id, function_id, trade_id, or the element_id of an
        area, line or segment, the area 0 for the backbone), null for one that is only in the other
        project and for the project itself; name: the element's, "" where key has it); or {error,
        needs_password} when the other project cannot be opened (needs_password: it needs a
        (different) password).

        ``kind`` tells how the other project differs from the open one, not what happened first:
        added is only in the other project, removed only in the open one, changed is in both.
        ``only_in`` names that side: "other_project", "open_project", or null for changed.
        Values read "<open project> -> <other project>". So against a backup or another older
        file, what was created since is "removed" (only_in "open_project"), what was deleted
        since is "added" (only_in "other_project"), and a new value stands before the "->".

        Devices are matched as the same device, not only by address: by the id of the project
        file they were imported from, then (two files of the same project) by their id, then by
        individual address (those without one by name, product, application and location). An id
        given again to a device added after another one was deleted does not count: the history of
        the two files tells, and the two are two entries unless they have the same address. So a
        device with another address is one changed device ("address '1.1.5' -> '1.1.7'" in its
        detail). The detail of a changed device names its differing address, name, product, order
        number, application, location (building > ... > room), description, comment, status,
        serial number and secure commissioning (yes or no). "stored settings differ" means
        a setting no parameter or group object shows. What follows from the application (group
        object channels, default flags, module arguments) is no difference where only one project
        has it stored, so a project equals its own export.
        A changed device also has ``parameters`` and ``group_objects``: the differing ones as
        {label, kind, only_in, current, other} (their values in the open and in the other
        project, "" where absent; a group object's value sums up DPT, flags, priority and linked group addresses). A
        parameter has its stored values there and also current_text and other_text, the values as
        the window shows them (see a_text of project_compare_devices).

        Everything else is matched the same way: by the id from the project file, then by the id in
        the project (not one given again to a new element), then by its place (a number, or the
        name below the same item). So one that was renamed or got another number or place is one
        changed entry, and what is only linked with it or in it is no difference. The detail of a changed group address names its differing
        address, name, DPT, description, comment ("formatting of the comment differs" for the same text),
        security (Auto, On or Off, as a main or middle group may force it), central and
        unfiltered (yes or no), each with the value in the open and in the other project. Of a
        security key it only says "security key differs", never the key, and only where both
        projects have one.

        project: one entry when the project's name, comment, status or group address style
        differs. group_ranges: main and middle groups (key: their number, in the Free style their
        range) with name, description, comment, security and unfiltered. spaces: rooms and the
        other parts of the building (key: "building > ... > room", type: "Room", "Floor", ...) with
        name, type, number, use (a SpaceUsage id), description, comment, status and current line.
        functions (key: "building > ... > function", type: "FT-1", ...) with name, type,
        description, comment and status; a changed one also has ``group_addresses``, the ones that
        differ as {label, kind, only_in, current, other}, a value being "1/1/1 (role)". topology:
        type "area", "line" or "segment" (key "1", "1.1" or "1.1 (name)") with address, name,
        description, comment and status, a segment also medium and domain address; the segments of
        an added or removed line are not listed. An entry of type "backbone" (key "0") has the IP
        routing of the backbone: multicast address, network latency in ms and security (Auto, On or
        Off), a value that is not set counting as its default, and "security key differs" for
        another backbone key or one only one project has. trades (key: "trade > sub-trade") with name,
        number, description, comment and status; a changed one also has ``devices`` that differ. One
        that was moved names its location.

        Not compared: IP settings, additional addresses, installation hints and plug-in data of
        devices, the couplers' pass-through group addresses of a line, the order of rooms,
        functions and trades, the project log, and "Written by Another Program", which is not
        exported.

        It runs in the background like in the Tools window; ``timeout`` in seconds, after which
        it is stopped."""
        require_project(ctx)
        job = ctx.run_locked(lambda: start_project_diff(ctx.api, path, password))
        try:
            outcome = job.future.result(timeout=timeout)
        except TimeoutError as exc:
            job.cancel()
            raise ToolError(
                f"the comparison did not finish within {timeout} s and was stopped"
            ) from exc
        if outcome.canceled:
            raise ToolError("the comparison was stopped")
        if outcome.result is None:
            return {"error": outcome.error, "needs_password": outcome.needs_password}

        return differences(outcome.result)

    @tool("write", edits_project=True)
    def project_create_group_addresses_for_com_objects(
        com_object_ref_ids: list[str] | None = None,
        node_id: int | None = None,
        device_address: str | None = None,
        start_address: str = "",
        name_template: Name | None = None,
    ) -> dict[str, Any]:
        """Create a group address for each of a device's group objects and link it (as the
        sending address when the object has none yet), like Create Group Addresses in the Group
        Objects tab. Identify the device by node_id OR device_address; com_object_ref_ids (ref_id
        from project_list_com_objects) limits it to those objects, else every visible one.
        ``start_address`` numbers them from that address on, else each gets the next free one; one
        that is no group address or runs into one in use is refused and creates nothing; the
        message names the group address in use, with its id. An object that cannot be linked
        (KNX Secure required, security table full, device being programmed, no free group address
        left) gets no group address and takes no number; the others are still created.
        ``name_template`` names them (placeholders as in the GUI, e.g. {object}, {room}, {device},
        {n}); omitted, the program-wide template is used. One undo step (project_undo), none when
        all are refused. Returns {created, group_address_ids, refused}; refused lists the
        objects without a group address: {com_object_ref_id, number, name, reason}."""
        require_project(ctx)
        edits = BulkEdits(ctx.api)

        def _create() -> dict[str, Any]:
            device = require_device(project, node_id, device_address)
            objects = list(device.get_visible_com_objects())
            if com_object_ref_ids is not None:
                wanted = set(com_object_ref_ids)
                objects = [co for co in objects if co.id in wanted]
                missing = wanted - {co.id for co in objects}
                if missing:
                    raise ToolError(
                        f"no visible group objects {sorted(missing)} on device "
                        f"{device.node_id}"
                    )
            if start_address.strip():
                _group_address_value(start_address)
            before = {g.id for g in project.group_addresses}
            result = edits.auto_create_gas(
                device,
                objects,
                start_address.strip(),
                name_template
                if name_template is not None
                else edits.ga_name_template(),
            )
            created = sorted(
                g.id for g in project.group_addresses if g.id not in before
            )
            return {
                "created": len(created),
                "group_address_ids": created,
                "refused": [
                    {
                        "com_object_ref_id": co.id,
                        "number": co.number,
                        "name": com_object_display_name(co),
                        "reason": reason,
                    }
                    for co, reason in result.refused
                ],
            }

        return ctx.run_locked(_create, timeout=300.0)

    @tool("write", edits_project=True)
    def project_link_com_objects(pairs: list[dict[str, Any]]) -> dict[str, Any]:
        """The Mass Linker's object-to-object links: for each pair create a group address and
        link both group objects to it, the source sending and the target receiving. Each pair is
        {source_node_id | source_device_address, source_com_object_ref_id, target_node_id |
        target_device_address, target_com_object_ref_id, address?, name?}: each device by its
        node_id OR its individual address (like "1.0.30"), address (in the project's style) or
        empty for the next free one, name or empty for the source object's name. An unknown key
        in any pair refuses the whole call and names the pair's index. An address that
        is no group address refuses the whole call; a pair whose address is in use is left out, and
        its error names the group address that has it, and address_in_use tells its index in
        ``pairs`` and the group_address_ids that have the address. A pair whose objects shared a
        group address before the call is linked through another one all the same, and reported in
        already_linked: its index in ``pairs`` and the group_address_ids both were linked to,
        whichever of them sends. To leave such pairs out, check project_list_links first. The
        call is one undo step for project_undo.
        Optional warnings give the zero-based pair index, hidden: true with hidden_sides
        (source and/or target) for objects hidden by parameters, and/or dpt_mismatch
        {com_object, group_address} when the target differs from the source's DPT on
        the new address. These warnings do not prevent linking.
        Returns {linked, errors, already_linked: [{index, group_address_ids}]}, and
        unsecured_group_address_ids when links put group addresses in the clear that were
        secured automatically."""
        require_project(ctx)
        edits = BulkEdits(ctx.api)

        for index, pair in enumerate(pairs):
            if issue := unknown_names("keys", pair, _OBJECT_PAIR):
                raise ToolError(f"pair {index}: {issue}")

        def _link() -> dict[str, Any]:
            specs: list[tuple[Any, Any, str, str]] = []
            warnings: list[dict[str, Any]] = []
            for index, pair in enumerate(pairs):
                hidden: list[str] = []
                objects: list[Any] = []
                for side in ("source", "target"):
                    node = pair.get(f"{side}_node_id")
                    address = pair.get(f"{side}_device_address")
                    ref = pair.get(f"{side}_com_object_ref_id")
                    if (
                        not isinstance(node, int | None)
                        or not isinstance(address, str | None)
                        or (node is None) == (address is None)
                        or not isinstance(ref, str)
                    ):
                        raise ToolError(
                            f"every pair needs {side}_node_id or {side}_device_address, "
                            f"and {side}_com_object_ref_id"
                        )
                    device = require_device(project, node, address)
                    co = device.find_com_object(ref)
                    if co is None:
                        raise ToolError(
                            f"no group object {ref!r} on device {device.node_id}"
                        )
                    objects.append(co)
                    if com_object_hidden(device, ref):
                        hidden.append(side)
                source, target = objects
                annotations = _link_annotations(
                    target.dpt.token, target.dpt.code, source.dpt.token
                )
                if hidden:
                    annotations.update(hidden=True, hidden_sides=hidden)
                if annotations:
                    warnings.append({"index": index, **annotations})
                address = str(pair.get("address") or "").strip()
                if address:
                    _group_address_value(address)
                name = str(pair.get("name") or "")
                if len(name) > MAX_NAME:
                    raise ToolError(f"a name has at most {MAX_NAME} characters")
                specs.append((source, target, address, name))
            already_linked = [
                {"index": index, "group_address_ids": shared}
                for index, (source, target, _address, _name) in enumerate(specs)
                if (
                    shared := shared_group_addresses(
                        project.get_links_for_com_object, source, target
                    )
                )
            ]
            in_use: list[dict[str, Any]] = []

            def refused(index: int, _reason: str) -> None:
                # Asked at once: one refused for another reason has given its address back, which
                # a later pair can take.
                address = specs[index][2]
                if address and (ids := project.group_address_ids(address)):
                    in_use.append({"index": index, "group_address_ids": ids})

            with project.noticing_unsecured() as unsecured:
                result = _result(*edits.mass_link_objects(specs, refused), key="linked")
            return {
                **result,
                "already_linked": already_linked,
                **({"address_in_use": in_use} if in_use else {}),
                **({"warnings": warnings} if warnings else {}),
                **unsecured_ids(unsecured),
            }

        return ctx.run_locked(_link, timeout=300.0)

    # --- plugin parameters ------------------------------------------------------

    def _plugin_sections(device: Any) -> tuple[Any, list[Any]]:
        mapping = project.plugin_mapping(device)
        if mapping is None:
            raise ToolError(
                f"device {device.node_id} has no plugin parameters the editor can show"
            )
        try:
            return mapping, project.plugin_sections(device, mapping)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

    def _parameter_dict(parameter: Any, in_collection: bool) -> dict[str, Any]:
        from xknxeditor.app.plugin_params import collection_item_id

        data: dict[str, Any] = {
            "ref_id": parameter.ref_id,
            "label": parameter.label,
            "value": parameter.value,
            "default_value": parameter.default_value,
            "writable": parameter.writable,
        }
        # The item a row belongs to (e.g. "[2] Group 'Sauna'"): the label alone is just the field
        # name, so the item name lives here. Exposed and searched so a client can still find a row
        # by its item name.
        if parameter.group:
            data["group"] = parameter.group
        if parameter.raw_value is not None:
            data["raw_value"] = parameter.raw_value
        if parameter.choices:
            data["choices"] = [
                {"value": value, "label": label} for value, label in parameter.choices
            ]
        if in_collection:
            data["item_id"] = collection_item_id(parameter.label)
        return data

    def _section_dict(section: Any) -> dict[str, Any]:
        binding = section.collection
        data: dict[str, Any] = {
            "section": section.section,
            "parameters": [
                _parameter_dict(p, binding is not None) for p in section.parameters
            ],
        }
        if binding is not None:
            data["collection"] = {
                "label": binding.display_label,
                "item_types": [
                    {"id": type_id, "label": label}
                    for type_id, label in binding.item_types
                ],
                "needs_name": binding.needs_name,
            }
        if section.collapsed:
            data["collapsed"] = True
        if section.key:
            data["key"] = section.key
            data["parent_key"] = section.parent_key
        if section.actions:
            data["actions"] = [_action_dict(action) for action in section.actions]
        return data

    def _action_dict(action: Any) -> dict[str, Any]:
        data: dict[str, Any] = {"label": action.label, "edit": dict(action.edit)}
        if action.open_filters:
            data["needs_file"] = True
        if action.save is not None:
            data["saves"] = action.save[0]
        return data

    @tool("read")
    def project_plugin_parameters(
        node_id: int | None = None,
        device_address: str | None = None,
        search: str | None = None,
    ) -> dict[str, Any]:
        """The parameters a device's manufacturer plugin manages, as its Plugin Parameters tab
        shows them (devices with such a tab only, e.g. the Siemens KNX/DALI Gateway plus
        N 141/03). Identify the device by node_id OR device_address; ``search`` keeps the
        sections or parameters whose name or item name contains it. Returns {title, sections}:
        each section has {section, parameters, collapsed?} and, for a list the user can add items to,
        {collection: {label, item_types, needs_name}}; sections of a tree have {key, parent_key}
        and their buttons {actions: [{label, edit, needs_file?, saves?}]} (the edit to send with
        the provider's edit tool, e.g. project_gira_smartsensor_edit; needs_file: the edit also
        takes a file, its content base64 as "data" and its name as "file"; saves: the button
        saves this file instead of an edit, e.g. project_gira_smartsensor_picture_export);
        each parameter has {ref_id, label, value,
        default_value, writable, group?, choices?, item_id?, raw_value?} (group: the item the row belongs to,
        e.g. "[2] Group 'Sauna'"; item_id: for project_remove_plugin_item).
        Saved configurations are selected automatically when supported. Internal values remain
        available in initially collapsed sections. Siemens time and percentage fields expose
        their editable display value; raw_value is the stored number for inspection only.
        PowerTool default_value includes translated text suggestions; value and raw_value
        retain the configured device text when the language changes.
        Reading never persists a conversion."""
        require_project(ctx)

        def _read() -> dict[str, Any]:
            device = require_device(project, node_id, device_address)
            mapping, sections = _plugin_sections(device)
            needle = (search or "").lower().strip()
            shown: list[dict[str, Any]] = []
            for section in sections:
                data = _section_dict(section)
                if needle and needle not in section.section.lower():
                    data["parameters"] = [
                        value
                        for parameter, value in zip(
                            section.parameters, data["parameters"], strict=True
                        )
                        if any(
                            needle in text.lower()
                            for text in (
                                parameter.name,
                                parameter.label,
                                parameter.value,
                                parameter.group,
                            )
                        )
                    ]
                    if not data["parameters"] and "collection" not in data:
                        continue
                shown.append(data)
            return {"title": mapping.title, "sections": shown}

        return ctx.run_locked(_read)

    @tool("read")
    def project_generic_plugin_parameters(
        node_id: int | None = None,
        device_address: str | None = None,
        search: str | None = None,
        only_mismatches: bool = False,
        show_unfitted: bool = False,
    ) -> dict[str, Any]:
        """The settings the Siemens Generic Plug-in stored for a device, as Configuration
        Comparison in Plugin Config shows them (devices whose product data carries the plug-in's XML
        description, e.g. the N 512/11 switching actuator). Identify the device by node_id OR
        device_address; ``search`` keeps the pages or rows whose title, label or value contains
        it; ``only_mismatches`` keeps the rows whose value the stored memory image does not hold;
        ``show_unfitted`` adds the settings of extension modules that are not fitted (as the
        section's "Show settings for modules not fitted" tick box; never checked against the image).
        Returns {application, stored_application, application_matches, last_download,
        has_image, image_layout_known, counts: {match, mismatch, not_in_memory, unchecked} (of
        fitted modules), unfitted_count, pages}: each page has {title (empty for settings
        outside a block), channel (0 for channel-independent pages), fitted (false: a module
        not fitted), parameters}; each parameter has {ref_id, parameter, label, value
        (symbolic; the raw number for a "Percent" setting), value_text (the meaning; a
        "Percent" setting scaled to its full scale, e.g. "40 %"; a time whose name gives its
        format in that format with the raw time, e.g. "15:00 (900 s)"), scaled (true for the
        percentages), clock (true for those times),
        default_value, stored (false: the default), assigned (set by a rule of the
        description), fitted, memory ("match", "mismatch", "not_in_memory" or "unchecked"),
        address?, memory_value?, memory_value_text?}; a separator line has {separator: true,
        label}. After connection_read_plugin_memory, memory checks use that session's
        device read instead of the stored image; memory_source identifies "device" or
        "stored". Read only: nothing can be changed or downloaded."""
        require_project(ctx)

        def _read() -> dict[str, Any]:
            from xknxeditor.vendor.siemens_generic import MemoryCheck

            device = require_device(project, node_id, device_address)
            view = ctx.api.generic_views.view(device, show_unfitted=show_unfitted)
            if view is None:
                raise ToolError(
                    f"device {device.node_id} has no Generic Plug-in settings the editor "
                    "can show"
                )
            needle = (search or "").lower().strip()
            pages: list[dict[str, Any]] = []
            for page in view.pages:
                title_hit = bool(needle) and needle in page.title.lower()
                rows: list[dict[str, Any]] = []
                for row in page.rows:
                    if only_mismatches and row.memory is not MemoryCheck.MISMATCH:
                        continue
                    if (
                        needle
                        and not title_hit
                        and needle not in row.label.lower()
                        and needle not in row.value_text.lower()
                        and needle not in row.value.lower()
                    ):
                        continue
                    if row.separator:
                        rows.append({"separator": True, "label": row.label})
                        continue
                    data: dict[str, Any] = {
                        "ref_id": row.ref_id,
                        "parameter": row.parameter,
                        "label": row.label,
                        "value": row.value,
                        "value_text": row.value_text,
                        "default_value": row.default_value,
                        "scaled": row.scaled,
                        "clock": row.clock,
                        "stored": row.stored,
                        "assigned": row.assigned,
                        "fitted": row.fitted,
                        "memory": row.memory.value,
                    }
                    if row.address is not None:
                        data["address"] = row.address
                    if row.memory_value:
                        data["memory_value"] = row.memory_value
                        data["memory_value_text"] = row.memory_value_text
                    rows.append(data)
                if any("ref_id" in r for r in rows):
                    pages.append(
                        {
                            "title": page.title,
                            "channel": page.channel,
                            "fitted": page.fitted,
                            "parameters": rows,
                        }
                    )
            return {
                "application": view.application_id,
                "stored_application": view.stored_application_id,
                "application_matches": view.application_matches,
                "last_download": view.last_download,
                "memory_source": "device"
                if ctx.api.generic_views.memory_result(device) is not None
                else "stored",
                "has_image": view.has_image,
                "image_layout_known": view.image_layout_known,
                "counts": {check.value: view.count(check) for check in MemoryCheck},
                "unfitted_count": view.unfitted_count,
                "pages": pages,
            }

        return ctx.run_locked(_read)

    @tool("read")
    def project_generic_plugin_compare(
        node_id: int | None = None,
        device_address: str | None = None,
        compare_node_id: int | None = None,
        compare_device_address: str | None = None,
        only_differences: bool = True,
        show_unfitted: bool = False,
    ) -> dict[str, Any]:
        """Two devices' Siemens Generic Plug-in settings side by side, as Configuration
        Comparison in Plugin Config shows them with "Compare With" (both devices must have the same
        application). Identify the first device by node_id OR device_address and the second by
        compare_node_id OR compare_device_address. ``only_differences`` (default true) keeps
        the settings whose values differ; ``show_unfitted`` includes the settings of extension
        modules that are not fitted. Returns {first, second (individual addresses),
        differences (count), compared (settings compared), pages}: each page has {title,
        channel, fitted, parameters}; each parameter has {ref_id, label, differs, first,
        second}, where first/second are {value, value_text, scaled, clock, stored, memory} or null when
        that device does not show the setting (another branch is active there). Read only."""
        require_project(ctx)

        def _read() -> dict[str, Any]:
            from xknxeditor.vendor.siemens_generic import (
                GenericView,
                Row,
                compare_views,
            )

            first = require_device(project, node_id, device_address)
            if compare_node_id is None and compare_device_address is None:
                raise ToolError(
                    "pass the second device as compare_node_id or compare_device_address"
                )
            second = require_device(project, compare_node_id, compare_device_address)
            if first.node_id == second.node_id:
                raise ToolError("the two devices are the same device")
            views: list[GenericView] = []
            for device in (first, second):
                view = ctx.api.generic_views.view(device, show_unfitted=show_unfitted)
                if view is None:
                    raise ToolError(
                        f"device {device.node_id} has no Generic Plug-in settings the editor "
                        "can show"
                    )
                views.append(view)
            comparison = compare_views(views[0], views[1])
            if not comparison.same_application:
                raise ToolError("the two devices have different applications")

            def side(row: Row | None) -> dict[str, Any] | None:
                if row is None:
                    return None
                return {
                    "value": row.value,
                    "value_text": row.value_text,
                    "scaled": row.scaled,
                    "clock": row.clock,
                    "stored": row.stored,
                    "memory": row.memory.value,
                }

            pages: list[dict[str, Any]] = []
            compared = 0
            for page in comparison.pages:
                rows: list[dict[str, Any]] = []
                for entry in page.rows:
                    compared += 1
                    if only_differences and not entry.differs:
                        continue
                    rows.append(
                        {
                            "ref_id": entry.row.ref_id,
                            "label": entry.row.label,
                            "differs": entry.differs,
                            "first": side(entry.first),
                            "second": side(entry.second),
                        }
                    )
                if rows:
                    pages.append(
                        {
                            "title": page.title,
                            "channel": page.channel,
                            "fitted": page.fitted,
                            "parameters": rows,
                        }
                    )
            return {
                "first": first.individual_address,
                "second": second.individual_address,
                "differences": comparison.differences,
                "compared": compared,
                "pages": pages,
            }

        return ctx.run_locked(_read)

    def _find_section(device: Any, section_name: str) -> Any:
        _mapping, sections = _plugin_sections(device)
        found = next((s for s in sections if s.section == section_name), None)
        if found is None:
            raise ToolError(f"no plugin parameter section {section_name!r}")
        return found

    @tool("write", edits_project=True)
    def project_set_plugin_parameter(
        ref_id: str,
        value: str,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Set a plugin parameter (ref_id from project_plugin_parameters, writable ones only) as
        the Plugin Parameters tab does; for a parameter with choices pass a choice's value.
        Otherwise use the displayed unit/format, including Siemens percentages and clock times,
        not raw_value. Configuration JSON import/export continues to use stored raw values.
        Identify the device by node_id OR device_address. Returns {ref_id, value, changed}:
        value as the device holds it afterwards (a row the change replaces, e.g. a renamed
        picture's name, reports the value given); changed: whether the project changed."""
        require_project(ctx)

        def _set() -> dict[str, Any]:
            device = require_device(project, node_id, device_address)
            _mapping, sections = _plugin_sections(device)
            parameter = next(
                (p for s in sections for p in s.parameters if p.ref_id == ref_id), None
            )
            if parameter is None:
                raise ToolError(
                    f"no plugin parameter {ref_id!r} on device {device.node_id}"
                )
            if not parameter.writable:
                raise ToolError(f"plugin parameter {ref_id!r} cannot be changed")
            from xknxeditor.app.plugin_providers import handles_parameter

            if handles_parameter(device, ref_id):
                revision = project.revision
                try:
                    lost = project.edit_plugin_parameter(device, ref_id, value)
                except ValueError as exc:
                    raise ToolError(str(exc)) from exc
                _mapping, after = _plugin_sections(
                    require_device(project, device.node_id)
                )
                current = next(
                    (p for s in after for p in s.parameters if p.ref_id == ref_id),
                    None,
                )
                return {
                    "ref_id": ref_id,
                    "value": value if current is None else current.value,
                    "changed": project.revision != revision,
                    "lost_links": lost,
                }
            edits = ParamEdits(ctx.api)
            try:
                edits.handle_param_change(device, ref_id, value, raise_on_error=True)
            except ValueError as exc:
                raise ToolError(str(exc)) from exc
            # A parameter edit can rebuild the device: read the value back from the new one.
            _mapping, after = _plugin_sections(require_device(project, device.node_id))
            now = next(
                (p.value for s in after for p in s.parameters if p.ref_id == ref_id),
                parameter.value,
            )
            return {"ref_id": ref_id, "value": now, "changed": now != parameter.value}

        return ctx.run_locked(_set)

    @tool("read")
    def project_plugin_capabilities(
        node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """Return the mapped native provider, setup state, supported-profile status,
        read-only preflight availability, allowed download_scopes and programming error
        (null when programming is available). readable identifies
        configurations the parameter view can inspect; stored_configuration means the original
        saved blob is selected without a persisted native conversion. reason is the hint
        Plugin Config shows, e.g. which product data is missing; product_data_url, when not
        empty, is where the provider's product data can be downloaded (import it with
        rcp_product_data_import), product_data_folder_hint where an installed tool keeps it.
        plugin_config_files is false where the provider exchanges its configuration only
        through its project file (project_file_extension).
        Identification of a plugin family does not imply that its device profile is supported.
        """
        from dataclasses import asdict

        from xknxeditor.app.plugin_providers import require_provider

        require_project(ctx)

        def run() -> dict[str, Any]:
            device = require_device(project, node_id, device_address)
            try:
                provider = require_provider(device)
                capabilities = project.plugin_capabilities(device)
                assert capabilities is not None
                return {
                    "provider": provider.id,
                    **asdict(capabilities),
                    "download_scopes": [s.name for s in capabilities.download_scopes],
                }
            except ValueError as exc:
                raise ToolError(str(exc)) from exc

        return ctx.run_locked(run)

    @tool("write", edits_project=True)
    def project_setup_plugin(
        node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """Explicitly initialize the device's mapped native configuration as one undo step.
        Requires a supported product profile. Updates the stored plugin blob. Links
        without proven native roles are removed and returned as lost_links.
        """
        require_project(ctx)

        def run() -> dict[str, Any]:
            device = require_device(project, node_id, device_address)
            try:
                return {"lost_links": project.setup_plugin(device)}
            except ValueError as exc:
                raise ToolError(str(exc)) from exc

        return ctx.run_locked(run)

    @tool("write", edits_project=True)
    def project_import_stored_plugin_config(
        node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """Convert the original plugin blob already stored on this device to native parameters.
        Requires importable_blob in project_plugin_capabilities. Preserves original bytes;
        applies configuration and object roles in one undo step. Unproven group links are
        removed and reported as lost_links. Never programs a device.
        """
        require_project(ctx)

        def run() -> dict[str, Any]:
            device = require_device(project, node_id, device_address)
            try:
                return {"lost_links": project.import_stored_plugin_config(device)}
            except ValueError as exc:
                raise ToolError(str(exc)) from exc

        return ctx.run_locked(run)

    @tool("write", edits_project=True)
    def project_import_plugin_config(
        config_json: str, node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """Import configuration JSON using the device's mapped provider. Configuration,
        object bindings, compatible links and download status change in one undo step.
        Returns lost_links for incompatible or removed roles, with group addresses.
        SMARTtouch RCP accepts only project_import_stored_plugin_config, not JSON imports.
        """
        require_project(ctx)

        def run() -> dict[str, Any]:
            device = require_device(project, node_id, device_address)
            try:
                return {
                    "lost_links": project.import_plugin_config(
                        device, config_json.encode()
                    )
                }
            except ValueError as exc:
                raise ToolError(str(exc)) from exc

        return ctx.run_locked(run)

    @tool("read")
    def project_export_plugin_config(
        node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """Return config_json from the device's mapped native provider. Includes the
        application identity and its configuration values; object bindings are validated
        against the product. Does not modify the stored manufacturer blob.
        For SMARTtouch RCP this is an inspection report with start_page, counts and functions
        (the channel structure of project_rcp_panel with settings); it cannot be reimported.
        """
        require_project(ctx)

        def run() -> dict[str, Any]:
            device = require_device(project, node_id, device_address)
            try:
                return {"config_json": project.export_plugin_config(device).decode()}
            except ValueError as exc:
                raise ToolError(str(exc)) from exc

        return ctx.run_locked(run)

    @tool("read")
    def project_rcp_panel(
        node_id: int | None = None,
        device_address: str | None = None,
        settings: bool = False,
    ) -> dict[str, Any]:
        """Return the configuration of a Busch-Jaeger/ABB SMARTtouch (RCP) (6136/100C, application
        6136 "Switch/Value/1" 2.x, configured with ABB's RCP tool), read-only, as Plugin Config
        shows it, from the device's original SystemBDownload data.
        Identify the device by node_id OR device_address.

        settings: also return each channel's settings (key, label, value as the tool shows it, raw stored value,
        kind text/choice/number/time/symbol/group/table, visible, nested settings).

        Returns {start_page, counts {pages, active_pages, controls, active_controls, objects,
        links, group_addresses}, functions [{key, name, channels}], device_links}. A channel
        (a page, a control on a page, a time program, …) is {key, name, text (what the user
        typed), kind (the function chosen for it), active, visible (false: the tool does not
        show it and neither does Plugin Config; its objects still count), symbols [{label,
        number}], objects, channels (its controls / sub-channels)[, settings]}; the counts of
        pages and controls take only visible ones; the pages are the channels of the
        function "Prod_HomepageButtons". An object is {number (in the panel's tables), key,
        name, size, dpt, flags (letters C R W T U I, "-" when off), links [{group_address,
        name, sending, internal (a panel-internal address, never on the bus)}]}.
        device_links compares, per object size, the group addresses of the panel's objects with
        those linked to the device's group objects of that size (sizes linked on neither side
        left out): [{size, panel, device (counts), missing (on the panel, not linked on the
        device), extra}]. Linked objects with unknown size have size=null and an additional
        objects list containing their panel object numbers; their addresses appear in missing.
        Nothing is changed and the bus is not used."""
        from xknxeditor.app.plugin_providers import busch_jaeger_rcp as rcp

        require_project(ctx)

        def run() -> dict[str, Any]:
            device = require_device(project, node_id, device_address)
            try:
                value = project.rcp_panel(device)
                links = project.rcp_link_check(device)
            except ValueError as exc:
                raise ToolError(str(exc)) from exc
            return {
                "start_page": value.start_page,
                "counts": rcp.counts(value),
                "functions": [
                    {
                        "key": function.key,
                        "name": function.name,
                        "channels": [
                            rcp.channel_dict(channel, settings)
                            for channel in function.channels
                        ],
                    }
                    for function in value.functions
                ],
                "device_links": links,
            }

        return ctx.run_locked(run)

    @tool("read")
    def project_preview_plugin(
        node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """Return the provider's complete offline load plan: resource bytes/masks,
        properties, controls, allowed scopes and programming gate. No bus access.
        Each resource reports its payload size and separate allocation_size in bytes.
        The memory list contains absolute addresses, bytes and write masks.
        """
        require_project(ctx)

        def run() -> dict[str, Any]:
            device = require_device(project, node_id, device_address)
            try:
                return project.preview_plugin(device, ctx.api.connection.master)
            except ValueError as exc:
                raise ToolError(str(exc)) from exc

        return ctx.run_locked(run)

    @tool("write", edits_project=True)
    def project_setup_triton_display(
        node_id: int | None = None,
        device_address: str | None = None,
        device_type: str = "",
    ) -> dict[str, Any]:
        """Create a default Busch-Jaeger triton LCD display configuration on a display device.

        Needed once before the display lines can be read/edited via project_plugin_parameters /
        project_set_plugin_parameter (every line starts unused). The configuration is saved in the
        project only, a download does not send it to the display: write it to a file for the
        manufacturer's program with project_export_triton_prj. Identify the device by node_id OR
        device_address. Requires a triton LCD plugin mapping. The display type is guessed from the
        application id, then the device's naming; pass ``device_type``
        (one of "6136UP", "triton-6323", "triton-6325") to set it explicitly or when the guess
        fails. No-op when a valid configuration already exists. Returns {ready, device_type, lines}
        from the stored configuration, including on a no-op."""
        require_project(ctx)

        def _setup() -> dict[str, Any]:
            from xknxeditor.app.plugin_blob_readers.triton_lcd import BLOB_NAME
            from xknxeditor.vendor.triton import DeviceType, from_json_bytes

            device = require_device(project, node_id, device_address)
            chosen: DeviceType | None = None
            if device_type:
                try:
                    chosen = DeviceType(device_type)
                except ValueError as exc:
                    allowed = ", ".join(d.value for d in DeviceType)
                    raise ToolError(
                        f"unknown device_type {device_type!r}; one of: {allowed}"
                    ) from exc
            mapping, _sections = _plugin_sections(device)
            if mapping.blob_reader != "triton_lcd":
                raise ToolError(
                    f"device {device.node_id} has no plugin parameters the editor can show"
                )
            try:
                blob = project.setup_triton_display(
                    device, BLOB_NAME, device_type=chosen
                )
            except ValueError as exc:
                raise ToolError(str(exc)) from exc
            if blob is None:
                raise ToolError(
                    "device is not a recognised triton LCD display; pass device_type to force"
                )
            config = from_json_bytes(blob)
            return {
                "ready": True,
                "device_type": config.device_type.value,
                "lines": len(config.lines),
            }

        return ctx.run_locked(_setup)

    @tool("write", edits_project=True)
    def project_import_triton_prj(path: HostPath) -> dict[str, Any]:
        """Import a Busch-Jaeger LVS 2 ".prj" project file onto the matching project devices.

        Reads the ".prj" file at ``path`` (on the editor's machine) and writes each display's
        configuration onto the project device whose individual address equals the display's
        physical address, as the Plugin Parameters tab would show and edit it afterwards. A display
        with no device at its address is skipped. Each imported display is one undo step (undoable
        with project_undo). Returns {imported, skipped}: ``imported`` is the list of individual
        addresses written, ``skipped`` a list of {address, reason} for missing or ambiguous devices.
        Duplicate source addresses use the last record. Byte-identical configurations are omitted;
        all configurations are validated before any write."""
        require_project(ctx)

        def _import() -> dict[str, Any]:
            from xknxeditor.vendor.triton import PrjError

            try:
                data = Path(path).read_bytes()
            except (OSError, ValueError) as exc:
                raise ToolError(f"cannot read {path!r}: {exc}") from exc
            try:
                return project.import_triton_prj(data)
            except PrjError as exc:
                raise ToolError(f"not a valid LVS 2 '.prj' file: {exc}") from exc

        return ctx.run_locked(_import)

    @tool("destructive")
    def project_export_triton_prj(
        path: HostPath,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Export a device's triton LCD display configuration to a Busch-Jaeger LVS 2 ".prj" file.

        Writes a ".prj" to ``path`` (on the editor's machine) from the stored configuration of the
        device identified by node_id OR device_address. The file re-reads to the same configuration;
        the bytes the format analysis left unresolved are zero, so it is not a byte-copy of a file
        the LVS program itself saved. Returns {path, bytes}. Fails when the device has no triton LCD
        configuration (create one first with project_setup_triton_display or project_import_triton_prj)."""
        require_project(ctx)

        def _export() -> dict[str, Any]:
            device = require_device(project, node_id, device_address)
            data = project.export_triton_prj(device)
            if data is None:
                raise ToolError(
                    f"device {device.node_id} has no triton LCD configuration to export"
                )
            write_file(path, data)
            return {"path": path, "bytes": len(data)}

        return ctx.run_locked(_export)

    @tool("write", edits_project=True)
    def project_add_plugin_item(
        section: str,
        name: str = "",
        item_type: str = "",
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Add an item to a plugin parameter list (a section with ``collection`` in
        project_plugin_parameters), as its Add button does: ``item_type`` is one of the
        collection's item_types ids when it has any, ``name`` is needed when needs_name is true.
        Returns {section, added, count}; count is the number of items afterwards."""
        require_project(ctx)
        edits = ParamEdits(ctx.api)

        def _add() -> dict[str, Any]:
            device = require_device(project, node_id, device_address)
            found = _find_section(device, section)
            binding = found.collection
            if binding is None:
                raise ToolError(f"section {section!r} is not a list")
            types = {type_id for type_id, _label in binding.item_types}
            if types and item_type not in types:
                raise ToolError("item_type must be one of: " + ", ".join(sorted(types)))
            before = len(found.parameters)
            try:
                edits.add_plugin_collection_item(
                    device, binding, item_type, name, raise_on_error=True
                )
            except ValueError as exc:
                raise ToolError(str(exc)) from exc
            count = len(
                _find_section(
                    require_device(project, device.node_id), section
                ).parameters
            )
            return {"section": section, "added": count > before, "count": count}

        return ctx.run_locked(_add)

    @tool("destructive", edits_project=True)
    def project_remove_plugin_item(
        section: str,
        item_id: str,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Remove an item (item_id from project_plugin_parameters) from a plugin parameter list,
        as its Remove button does. Returns {section, removed, count}."""
        require_project(ctx)
        edits = ParamEdits(ctx.api)

        def _remove() -> dict[str, Any]:
            from xknxeditor.app.plugin_params import collection_item_id

            device = require_device(project, node_id, device_address)
            found = _find_section(device, section)
            if found.collection is None:
                raise ToolError(f"section {section!r} is not a list")
            if item_id not in {collection_item_id(p.label) for p in found.parameters}:
                raise ToolError(f"no item {item_id!r} in {section!r}")
            before = len(found.parameters)
            try:
                edits.remove_plugin_collection_item(
                    device, found.collection, item_id, raise_on_error=True
                )
            except ValueError as exc:
                raise ToolError(str(exc)) from exc
            count = len(
                _find_section(
                    require_device(project, device.node_id), section
                ).parameters
            )
            return {"section": section, "removed": count < before, "count": count}

        return ctx.run_locked(_remove)
