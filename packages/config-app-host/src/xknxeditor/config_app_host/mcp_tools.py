# pyright: reportUnusedFunction=false
"""ETSApp tools."""

from pathlib import Path
from typing import Any

from editor_mcp.context import HostPath, McpContext, make_tool, require_project
from editor_mcp.tools.project import require_device
from fastmcp import FastMCP

from xknxeditor.app.integrations import find_integration

from .service import ConfigAppService


def register(mcp: FastMCP, ctx: McpContext) -> None:
    tool = make_tool(mcp, ctx)

    def service() -> ConfigAppService:
        found = find_integration(ctx.integrations, ConfigAppService)
        if not found:
            raise ValueError("The ETSApp host is unavailable")
        return found

    @tool("read")
    def config_app_list() -> dict[str, Any]:
        """List eligible devices, their assigned app, sources, hashes, approvals and the current run."""

        def read() -> dict[str, Any]:
            require_project(ctx)
            apps = service()
            return {
                "devices": [
                    dict(
                        node_id=d.node_id,
                        device_address=d.individual_address,
                        application=d.app.id,
                        assigned=package.info()
                        if (package := apps.assigned(d))
                        else None,
                    )
                    for d in ctx.api.project.devices
                    if d.app and apps.eligible(d)
                ],
                "run": apps.status(apps.current.run_id) if apps.current else None,
            }

        return ctx.run_locked(read)

    @tool("destructive", open_world=True)
    def config_app_open(
        sha256: str, node_id: int | None = None, device_address: str | None = None
    ) -> dict[str, str]:
        """Start a GUI-approved package by SHA-256 for node_id or device_address. Returns run_id immediately. Runs with your OS rights and project access, without an editor bus connection."""
        return ctx.run_locked(
            lambda: {
                "run_id": service().start(
                    require_device(ctx.api.project, node_id, device_address),
                    sha256,
                    controlled=True,
                )
            }
        )

    @tool("destructive", open_world=True)
    def config_app_use(
        run_id: str, actions: list[str] | None = None, read: str = "all"
    ) -> dict[str, Any]:
        """Use the numbered panel of an open, approved run. Read all, none, a number or 'after 12'.
        Up to 32 actions run in order until one fails. Allow 45 seconds per call, 30 per wait. Use press 12, double 12, menu 12, set 13 = value,
        open 12, close 12, drag 5 to 9, key Enter, wait 1, wait for "text", ask for help, or leave.
        Use quoted names in place of numbers. Never send passwords or keys. Ask the user to fill them.
        Returns state, completed action count, panel text and held (outside effects suppressed).
        After ask, wait for the user. Take Over ends control. Leave closes for review only.
        Check config_app_status for the verified report before config_app_apply.
        """
        panel = ctx.run_locked(lambda: service().panel(run_id))
        return panel.use(actions or [], read)

    @tool("read")
    def config_app_status(run_id: str) -> dict[str, Any]:
        """Return run_id's state, device changes, excluded outside edits, blockers, can_apply and the receipt for a verified report."""
        return ctx.run_locked(lambda: service().status(run_id))

    @tool("destructive", edits_project=True)
    def config_app_apply(
        run_id: str, receipt: str = "", dry_run: bool = False
    ) -> dict[str, Any]:
        """Apply the verified device changes of run_id in one step using the receipt from config_app_status or a dry run. dry_run returns the report and receipt without editing. Returns the report and applied."""
        return ctx.run_locked(lambda: service().apply(run_id, dry_run, receipt=receipt))

    @tool("destructive")
    def config_app_discard(run_id: str) -> None:
        """Cancel a running host or discard run_id's pending result. External effects remain."""
        ctx.run_locked(lambda: service().discard(run_id))

    @tool("read")
    def config_app_cache_list() -> list[dict[str, Any]]:
        """Return cached app metadata, hashes and approvals across projects."""
        apps = service()
        return [apps.cached(e).info() for e in apps.cache.entries.values()]

    @tool("write")
    def config_app_cache_add(path: HostPath) -> dict[str, Any]:
        """Copy an app from an absolute path to the editor cache. Return its metadata and SHA-256. Only the GUI user can approve it."""
        apps = service()
        entry = apps.cache.add(Path(path))
        ctx.api.project.wake_ui()
        return apps.cached(entry).info()

    @tool("destructive")
    def config_app_cache_remove(sha256: str) -> None:
        """Remove the cached package with this SHA-256. An embedded copy remains in its project."""
        service().cache.remove(sha256)
        ctx.api.project.wake_ui()
