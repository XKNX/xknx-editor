# The @mcp.tool decorator registers each tool via its side effect, not a direct call.
# pyright: reportUnusedFunction=false
"""A single aggregate status/capability tool — a reliable first call for an LLM.

Combines project/connection/keyring/capture state and the enums (download scopes, com-object flags,
group-address style) an agent needs to form valid calls, instead of scattering them across many
tools and runtime validation.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from fastmcp.exceptions import ToolError

from editor_mcp.context import McpContext, make_tool
from editor_mcp.tools.network import capture_state

if TYPE_CHECKING:
    from fastmcp import FastMCP

    from xknxeditor.app.plugins.project.problem_report import ProblemReport


def register(mcp: FastMCP, ctx: McpContext) -> None:
    tool = make_tool(mcp, ctx)

    def _problem_report(ended_at: str) -> ProblemReport:
        from xknxeditor.app.plugins.project.program_queue import OperationState

        operations = ctx.api.operations
        if operations is None:
            raise ToolError("the Operations panel is not available here")
        for item in operations.program_queue.history:
            if (
                item.state is OperationState.FAILED
                and item.ended_at is not None
                and item.ended_at.isoformat() == ended_at
            ):
                return operations.problem_report(item)
        raise ToolError(
            f"no failed operation ended at {ended_at!r}: pass the ended_at of a failed entry "
            "in the history of connection_operations"
        )

    @tool("read")
    def status() -> dict[str, Any]:
        """One-call overview: editor, project, connection, keyring, capture state, plus valid enums.

        Call this first. ``editor`` is {version, installation, operating_system}: the XKNX Editor
        version, how it runs and where (the values a bug report asks for, see
        ``feedback_links``). ``project.untitled`` is explained at ``project_status``.
        ``capabilities`` lists the download scopes, com-object flags, and (when
        a project is open) the group-address style that other tools accept.
        ``problems_at_last_exit`` is what failed while the editor ended and the user has not
        confirmed yet, e.g. a project not written back to its network drive or a backup not made:
        texts with the project's path and what to do, usually [].
        ``read_only``: the user lets AI tools change nothing, neither the project nor files,
        settings, the connection or devices; tools that would do so refuse, except a preview with
        dry_run=true.
        ``connection.interrupted``: the open connection is lost at the moment, see
        ``connection_status``."""
        from xknxeditor.app import __version__, build_info, exit_notes, feedback
        from xknxeditor.download.scope import DownloadScope

        def _project() -> dict[str, Any]:
            info = ctx.api.project.get_project_metadata()
            return {
                "open": ctx.api.project.is_open,
                "path": str(ctx.api.project.path) if ctx.api.project.path else None,
                "untitled": ctx.api.project.is_untitled,
                "name": info.name if info else None,
                "group_address_style": info.group_address_style if info else None,
                "device_count": len(ctx.api.project.devices),
            }

        def _connection() -> dict[str, Any]:
            from xknxeditor.app.plugins.connection.service import ConnectionState

            conn = ctx.connection
            state = ctx.api.connection.state
            return {
                "state": state.value,
                "connected": state == ConnectionState.CONNECTED,
                "interrupted": ctx.api.connection.interrupted,
                "controller_ip": conn.controller_ip,
                "routing": conn.is_routing,
            }

        project, connection = ctx.run_locked(lambda: (_project(), _connection()))
        return {
            "editor": {
                "version": __version__,
                "commit": build_info.commit(),
                "installation": feedback.installation(),
                "operating_system": feedback.operating_system(),
            },
            "read_only": ctx.read_only(),
            "project": project,
            "problems_at_last_exit": [
                exit_notes.text(note) for note in exit_notes.load()
            ],
            "connection": connection,
            "keyring": {"loaded": ctx.keyring.keyring is not None},
            "capture": capture_state(ctx.monitor),
            "online_catalog_language": ctx.api.catalog.online_language,
            "capabilities": {
                "download_scopes": [s.name for s in DownloadScope],
                "com_object_flags": list(
                    (
                        "communication",
                        "read",
                        "write",
                        "transmit",
                        "update",
                        "read_on_init",
                    )
                ),
                "group_address_style": project["group_address_style"],
            },
        }

    @tool("read")
    def feedback_links(failed_operation_ended_at: str | None = None) -> dict[str, Any]:
        """Links to report a problem with XKNX Editor or to suggest a feature, as its Help menu
        opens them.

        Returns {bug_report_url, feature_request_url, issues_url, version, installation,
        operating_system, environment}. ``bug_report_url`` opens the repository's bug report form
        with the version, the operating system and ``environment`` (installation, browser or
        window, interface language, Python and xknx versions) filled in; the reporter still picks
        the installation and the area in the form's drop-downs. ``feature_request_url`` opens the
        feature request form with the version filled in; ``issues_url`` lists the existing issues
        (search them first). Nothing is sent: hand the link to the user.

        To report a failed operation, as "Report Problem…" in the Operations panel does, pass
        ``failed_operation_ended_at``: the ``ended_at`` of a failed entry in the history of
        connection_operations. ``bug_report_url`` then also has the operation with its error
        message, the device's product (manufacturer, name, order number, application ID) and the
        bus connection filled in, as far as they are known, and the result has ``log``: the log
        lines from the operation's start to its end ("" when the log has none), for the form's
        Log field. The project's and the device's name are left out of the link, but the log can
        contain them. The report will be public: tell the user to check both for private details
        first."""
        from xknxeditor.app import __version__, feedback

        report = (
            None
            if failed_operation_ended_at is None
            else ctx.run_on_ui(lambda: _problem_report(failed_operation_ended_at))
        )
        return {
            "bug_report_url": report.url if report else feedback.bug_report_url(),
            "feature_request_url": feedback.feature_request_url(),
            "issues_url": feedback.ISSUES_URL,
            "version": __version__,
            "installation": feedback.installation(),
            "operating_system": feedback.operating_system(),
            "environment": feedback.environment(),
            **({"log": report.log} if report else {}),
        }
