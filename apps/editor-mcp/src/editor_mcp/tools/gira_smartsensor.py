"""The Gira SmartSensor: its character set, its configuration's elements and their edits, and
the exchange of its configuration and compiler output with files."""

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
from xknxeditor.app.plugin_providers import PluginConfirmation, provider_for
from xknxeditor.app.plugin_providers.gira_lkext import PROVIDER
from xknxeditor.app.plugins.project.messages import S

if TYPE_CHECKING:
    from fastmcp import FastMCP

    from xknxeditor.app.device import Device


def confirmation_message(question: PluginConfirmation) -> str:
    """The plug-in's question and how to confirm it: none of the edits was made."""
    return (
        f"{question.question} Nothing was changed. To confirm, send the same edits again "
        f"with confirm: true on edit {question.index} (counted from 0)."
    )


def register(mcp: FastMCP, ctx: McpContext) -> None:
    tool = make_tool(mcp, ctx)
    project = ctx.api.project

    def sensor(node_id: int | None, device_address: str | None) -> Device:
        device = require_device(project, node_id, device_address)
        if provider_for(device) is not PROVIDER:
            raise ValueError(S.GIRA_LKEXT_NOT_A_SENSOR)
        return device

    @tool("read")
    def gira_smartsensor_charset_status() -> dict[str, Any]:
        """The SmartSensor character set imported as product data, which the display needs
        when a device's configuration holds none. Returns {products: [{order_number, version}]},
        empty without one. Needs no project or bus connection."""
        return {"products": PROVIDER.product_data_status()}

    @tool("destructive")
    def gira_smartsensor_charset_import(paths: list[HostPath]) -> dict[str, Any]:
        """Import the SmartSensor character set from paths on the editor's computer: the
        plug-in's CharsetSmartSensor.ezs, a configuration export (.rbg) or a project (.knxproj)
        with a configured SmartSensor, or a folder holding the .ezs. Replaces the character set
        imported before; a file the compiler cannot read is skipped. Changes no project.
        Browser uploads are paths in the server's file folder. Returns {products} as
        gira_smartsensor_charset_status."""
        try:
            products = PROVIDER.import_product_data(tuple(paths))
            ctx.run_locked(project.refresh_plugin_product_data)
            return {"products": products}
        except (ValueError, OSError) as exc:
            raise ToolError(str(exc)) from exc

    @tool("destructive", edits_project=True)
    def project_gira_smartsensor_edit(
        edits: list[dict[str, Any]],
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Change a SmartSensor's configuration as its Plugin Config tab does, in one undo step;
        address the device by node_id OR device_address. The elements, their rows and their
        Add/Delete actions are the sections of project_plugin_parameters (section key
        "element:<handle>", row ref_id "gira-lkext:<handle>/<field>", actions with the edit to
        send). Each edit has action:
        - set: element (handle), field, value (string; for a choice its value)
        - add: element (the parent's handle), type (the record type an action names)
        - delete: element
        - reset: no element; replaces the configuration with the plug-in's defaults (device id
          and character set stay, the group objects lose their links, returned as lost_links)
        - move: element, up (true: up, false: down; offered for lines, logic gates and their
          inputs)
        - internal_create: name and number, both optional (default name, next number);
          internal_rename: group (handle, section "internal:<handle>"), name; internal_delete:
          group; internal_link / internal_unlink: group, object (its number)
        - picture_add: data (an image file of at most 133 x 48 pixels, base64), name (optional,
          else file: the file's name); picture_rename: name, new_name; picture_delete: name.
          Display level 0's "picture" field takes a picture's name, "" for none. The library
          is the section "pictures", each picture a section "picture:<name>".
        A change the plug-in asks about first (e.g. deleting a display line that is used, or a
        reset) fails with the question and the index of that edit: nothing is changed, send
        the same edits again with confirm: true on that edit. Rows of objects are
        read-only here: links and flags are those of the device's group objects. Rejected
        edits change nothing. Returns {lost_links: [...]}; does not access the bus.
        project_batch supports edit_gira_smartsensor with edits."""
        require_project(ctx)

        def apply() -> dict[str, Any]:
            device = sensor(node_id, device_address)
            return {"lost_links": project.edit_plugin_actions(device, edits)}

        try:
            return ctx.run_locked(apply)
        except PluginConfirmation as question:
            raise ToolError(confirmation_message(question)) from question
        except ValueError as exc:
            raise ToolError(str(exc)) from exc

    @tool("destructive")
    def project_gira_smartsensor_picture_export(
        name: str,
        path: HostPath,
        node_id: int | None = None,
        device_address: str | None = None,
    ) -> dict[str, Any]:
        """Write a background picture of a SmartSensor's library (section "picture:<name>" of
        project_plugin_parameters) as its bitmap file (133 x 48 pixels, 1 bit, .bmp) to path on
        the editor's computer, as its Export… button does; address the device by node_id OR
        device_address. Returns {path, bytes, sha256}; no project or bus change."""
        require_project(ctx)

        def read() -> bytes:
            device = sensor(node_id, device_address)
            mapping = project.plugin_mapping(device)
            sections = project.plugin_sections(device, mapping) if mapping else []
            for section in sections:
                if section.key == f"picture:{name}":
                    for action in section.actions:
                        if action.save is not None:
                            return action.save[1]
            raise ValueError(f"The SmartSensor has no picture {name!r}")

        try:
            data = ctx.run_locked(read)
            write_file(path, data)
            return {
                "path": path,
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
        except (ValueError, OSError) as exc:
            raise ToolError(str(exc)) from exc

    @tool("destructive")
    def project_gira_smartsensor_compile(
        path: HostPath, node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """Compile a SmartSensor's configuration with the project's group links and its
        individual address to the plug-in's compiler output (.x19) at path on the editor's
        computer; address the device by node_id OR device_address. The module ids the
        download reads from the device are left unset (FF). Returns {path, bytes, sha256};
        changes neither the project nor the bus."""
        require_project(ctx)
        try:
            data = ctx.run_locked(
                lambda: project.export_plugin_image(sensor(node_id, device_address))
            )
            write_file(path, data)
            return {
                "path": path,
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
        except (ValueError, OSError) as exc:
            raise ToolError(str(exc)) from exc

    @tool("destructive", edits_project=True)
    def project_gira_smartsensor_import(
        path: HostPath,
        node_id: int | None = None,
        device_address: str | None = None,
        group_addresses: str = "link",
    ) -> dict[str, Any]:
        """Replace a SmartSensor's configuration with the plug-in's configuration export
        (.rbg) at path on the editor's computer; address the device by node_id OR
        device_address. The objects' links and flags become the file's. group_addresses:
        "link" (default) needs every group address the file links in the project and fails
        naming the missing ones, "create" creates the missing ones first, "none" imports the
        objects without links. One undo step, no bus access. Returns {lost_links: [...]}."""
        require_project(ctx)
        try:
            with Path(path).open("rb") as source:
                data = source.read((64 << 20) + 1)

            def apply() -> dict[str, Any]:
                device = sensor(node_id, device_address)
                return {
                    "lost_links": project.import_plugin_project(
                        device, data, group_addresses=group_addresses
                    )
                }

            return ctx.run_locked(apply)
        except (ValueError, OSError) as exc:
            raise ToolError(str(exc)) from exc

    @tool("destructive")
    def project_gira_smartsensor_export(
        path: HostPath, node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, Any]:
        """Write a SmartSensor's configuration as the plug-in's configuration export (.rbg) to
        path on the editor's computer; address the device by node_id OR device_address. Its
        objects are linked as the project links the device's group objects. No project or bus
        change. Returns {path, bytes, sha256}."""
        require_project(ctx)
        try:
            data = ctx.run_locked(
                lambda: project.export_plugin_project(sensor(node_id, device_address))
            )
            write_file(path, data)
            return {
                "path": path,
                "bytes": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
            }
        except (ValueError, OSError) as exc:
            raise ToolError(str(exc)) from exc
