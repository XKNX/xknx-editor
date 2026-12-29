"""Product-data import and project-file exchange for RCP panels."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastmcp.exceptions import ToolError

from editor_mcp.context import (
    HostPath,
    McpContext,
    make_tool,
    require_project,
    write_file,
)
from editor_mcp.tools.project import require_device
from xknxeditor.app.plugin_providers import provider_for
from xknxeditor.app.plugin_providers.busch_jaeger_rcp import PROVIDER
from xknxeditor.app.plugins.project.messages import S

if TYPE_CHECKING:
    from fastmcp import FastMCP

    from xknxeditor.app.device import Device


def register(mcp: FastMCP, ctx: McpContext) -> None:
    tool = make_tool(mcp, ctx)
    project = ctx.api.project

    def rcp_device(node_id: int | None, device_address: str | None) -> Device:
        device = require_device(project, node_id, device_address)
        if provider_for(device) is not PROVIDER:
            raise ValueError(S.RCP_NOT_A_PANEL)
        return device

    @tool("read")
    def rcp_product_data_status() -> dict[str, Any]:
        """List locally imported RCP product databases: panel code/order number, assembly
        identity/version, supported/reason, SHA-256, satellite hashes, cultures, extractor version and diagnostic
        count. Diagnostics describe unsupported constructs, not hardware validation. No project
        or bus connection is required. Returns {products: [...]}."""
        try:
            return {"products": PROVIDER.product_data_status()}
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

    @tool("write")
    def rcp_product_data_import(paths: list[HostPath]) -> dict[str, Any]:
        """Import the user's RCP tool files from paths on the editor's computer: installer
        ZIP/EXE, installed folders or PDB DLLs with optional satellite DLLs. Statically extracts
        and validates product data, then publishes the per-user cache atomically. Executes no
        manufacturer code and changes no project. Browser uploads are paths in the server's
        file folder. Returns {products: [...]} as rcp_product_data_status; invalid inputs leave
        the published cache unchanged."""
        try:
            products = PROVIDER.import_product_data(tuple(paths))
            ctx.run_locked(project.refresh_plugin_product_data)
            return {"products": products}
        except (ValueError, OSError) as exc:
            raise ToolError(str(exc)) from exc

    @tool("destructive", edits_project=True)
    def project_rcp_edit(
        edits: list[dict[str, Any]],
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Apply a list of native panel edits in one undo step, addressed by node_id OR
        device_address. Each edit requires channel (the key from project_rcp_panel) and action:
        application with application (allowed type from project_rcp_edit_options); name with name;
        parameter with parameter (relative setting key) and value (string); flags with object
        (object key) and flags (boolean communication/read/write/transmit/update/read_on_init).
        Timer values are seconds (e.g. "1.5 s"), clock values HH:MM. Timers quantize downward
        to a supported range/factor; read the effective value with project_rcp_edit_options.
        links with object and links (complete list of {address: raw integer,
        internal: boolean=false, sending: boolean=false, group_speaker: boolean=false,
        name: optional text, external_id: optional original host identity}). External addresses
        must exist in the project. New external host identities are not derived from row IDs;
        compatibility of new links with the original host's project synchronization is unverified.
        Application and condition changes can remove controls, settings, objects and links.
        Requires imported matching product data. Rejects invalid edits atomically. Returns
        {lost_links: [...]}; does not access the bus. project_batch supports edit_rcp with edits.
        """
        require_project(ctx)
        try:
            return ctx.run_locked(
                lambda: {
                    "lost_links": project.edit_rcp(
                        require_device(project, node_id, device_address), edits
                    )
                }
            )
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

    @tool("read")
    def project_rcp_edit_options(
        channel: str, node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """Read allowed applications and current native parameter fields for a channel key
        from project_rcp_panel. Address the device by node_id OR device_address. Returns
        {applications: [{key, label}], fields: [{key, label, value, choices, writable, default}]}
        (default: the product's value). Values are strings accepted by project_rcp_edit. Requires imported matching product data.
        """
        from dataclasses import asdict

        require_project(ctx)
        try:

            def read() -> dict[str, Any]:
                editor = PROVIDER.editor(
                    require_device(project, node_id, device_address)
                )
                native = editor.channel(channel)
                application, definition, _ = editor.context(native)
                fields: list[dict[str, Any]] = []
                for parameter in editor.tree(application, "prjParameters"):
                    key = editor.text(parameter, "fullTypeName").removeprefix(
                        definition.type_name + "+"
                    )
                    try:
                        fields.append(asdict(editor.field(native, key)))
                    except ValueError as exc:
                        fields.append(
                            {"key": key, "writable": False, "reason": str(exc)}
                        )
                return {
                    "applications": [
                        {"key": key, "label": label}
                        for key, label in editor.applications(native)
                    ],
                    "fields": fields,
                }

            return ctx.run_locked(read)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

    @tool("read")
    def project_rcp_recovery(
        node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """Inspect retained panel recovery evidence by node_id OR device_address.
        Returns application_id, decoded native tables, functions with candidate application
        identities, parameters with stored bytes and value-loss descriptions, and overall losses.
        Requires a recovered panel snapshot and its matching imported product database.
        Function candidates do not establish original channel slots; first associations identify
        sending candidates. Unmapped and ambiguous values are never filled with defaults.
        This is a read-only report; it does not contact the bus or create an authoring project.
        """
        require_project(ctx)
        try:
            return ctx.run_locked(
                lambda: PROVIDER.recovery_report(
                    require_device(project, node_id, device_address)
                )
            )
        except (ValueError, OSError) as exc:
            raise ToolError(str(exc)) from exc

    @tool("destructive")
    def project_rcp_compile(
        path: HostPath, node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """Compile the current panel configuration to a managed resource image at path
        on the editor's computer. Address the device by node_id OR device_address.
        Requires the matching imported product database and system language resources.
        Returns {path, bytes, sha256}; changes neither the project nor the bus. The image
        contains the current individual/domain addresses. Unsupported recipes, assets or
        profiles fail before writing the file. Image export does not qualify bus programming.
        """
        require_project(ctx)
        try:

            def compile_image() -> bytes:
                return project.export_plugin_image(rcp_device(node_id, device_address))

            data = ctx.run_locked(compile_image)
            write_file(path, data)
            return {
                "path": path,
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
        except (ValueError, OSError) as exc:
            raise ToolError(str(exc)) from exc

    @tool("destructive", edits_project=True)
    def project_rcp_import(
        path: HostPath, node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """Replace an RCP panel's configuration from a raw .rcp project at path on the
        editor's computer. Address the device by node_id OR device_address. Profile, application
        and product database must match. The file's group addresses must already exist in the
        project; object links are replaced completely. Configuration and links change in one
        undo step, with no bus access. Returns {lost_links: [...]} for removed project links.
        Rejected or damaged files leave the project unchanged."""
        require_project(ctx)
        try:
            with Path(path).open("rb") as source:
                data = source.read((64 << 20) + 1)

            def apply() -> dict[str, Any]:
                device = rcp_device(node_id, device_address)
                return {"lost_links": project.import_plugin_project(device, data)}

            return ctx.run_locked(apply)
        except (ValueError, OSError) as exc:
            raise ToolError(str(exc)) from exc

    @tool("destructive")
    def project_rcp_export(
        path: HostPath, node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """Write the panel's raw .rcp project to path on the editor's computer. Address the
        device by node_id OR device_address. Preserves the stored raw stream, including padding,
        and validates the profile. No project or bus change. Returns {path, bytes, sha256}."""
        require_project(ctx)
        try:

            def export() -> bytes:
                return project.export_plugin_project(
                    rcp_device(node_id, device_address), require_readable=True
                )

            data = ctx.run_locked(export)
            write_file(path, data)
            return {
                "path": path,
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
        except (ValueError, OSError) as exc:
            raise ToolError(str(exc)) from exc
