# The @mcp.tool decorator registers each tool via its side effect, not a direct call.
# pyright: reportUnusedFunction=false
"""Backup tools: the backups of the open project (File > Backups) and their settings."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any

from fastmcp.exceptions import ToolError

from editor_mcp.context import (
    McpContext,
    change_project,
    make_tool,
    require_project,
)
from xknxeditor.app.file_names import with_ending
from xknxeditor.app.plugins.backups.settings import BackupSettings, default_folder
from xknxeditor.app.plugins.backups.store import Backup, BackupError, list_backups

if TYPE_CHECKING:
    from fastmcp import FastMCP

    from xknxeditor.app.plugins.backups.service import BackupService
    from xknxeditor.app.plugins.project.service import ProjectService

# Restoring replaces and reopens the project, which takes a while on a large one.
_SLOW = 600.0


def _backup(service: BackupService, backup: Backup) -> dict[str, Any]:
    info = backup.info
    return {
        "path": str(backup.path),
        "created": info.created.isoformat(),
        "kind": info.kind,
        "comment": info.comment,
        "user": info.user,
        "machine": info.machine,
        "source": info.source,
        "of_open_file": service.of_open_file(backup),
        "size": backup.size,
        "pinned": backup.pinned,
    }


def _to_download(
    project: ProjectService, node_ids: tuple[int, ...]
) -> list[dict[str, Any]]:
    pending = project.pending_downloads()
    return [
        {
            "node_id": device.node_id,
            "individual_address": device.individual_address or None,
            "name": device.name,
            "parts": list(pending.get(device.node_id, ())),
        }
        for device in (*project.devices, *project.unloaded_devices)
        if device.node_id in node_ids
    ]


def _settings(settings: BackupSettings) -> dict[str, Any]:
    return {
        **settings.to_dict(),
        "effective_folder": str(settings.root),
        "default_folder": str(default_folder()),
    }


def register(mcp: FastMCP, ctx: McpContext) -> None:
    tool = make_tool(mcp, ctx)

    def service() -> BackupService:
        if ctx.backups is None:
            raise ToolError("backups are not available")
        return ctx.backups

    def find(path: str) -> Backup:
        require_project(ctx)
        try:
            return ctx.run_locked(lambda: service().find(path))
        except BackupError as e:
            raise ToolError(str(e)) from e

    @tool("read")
    def backup_settings() -> dict[str, Any]:
        """The backup settings (Settings > Backups), for every project:
        {folder ("" = the default folder), effective_folder, default_folder, on_close (a backup
        when a project is closed), interval and interval_minutes (a backup every that many minutes
        while a project is open and changed), expire, expire_days and keep_newest (automatic
        backups older than expire_days days are deleted, all but the newest keep_newest)}.
        Backups made by hand and pinned ones are never deleted automatically."""
        return _settings(service().settings)

    @tool("write")
    def backup_set_settings(
        folder: str | None = None,
        on_close: bool | None = None,
        interval: bool | None = None,
        interval_minutes: int | None = None,
        expire: bool | None = None,
        expire_days: int | None = None,
        keep_newest: int | None = None,
    ) -> dict[str, Any]:
        """Change the backup settings (see backup_settings); a parameter left out keeps its
        value, ``folder`` "" means the default folder. Numbers are kept within their bounds
        (interval_minutes 5-1440, expire_days 1-36500, keep_newest 0-1000). Not part of the
        project's undo history. Returns the settings as kept."""
        changes = {
            name: value
            for name, value in {
                "folder": folder,
                "on_close": on_close,
                "interval": interval,
                "interval_minutes": interval_minutes,
                "expire": expire,
                "expire_days": expire_days,
                "keep_newest": keep_newest,
            }.items()
            if value is not None
        }
        current = service().settings
        return _settings(service().set_settings(replace(current, **changes)))

    @tool("read")
    def backup_list() -> dict[str, Any]:
        """The backups of the open project, the newest first: {folder, backups: [{path,
        created (ISO time, UTC), kind (manual, close, interval, or restore: the project as it
        was before a restore), comment, user, machine, source (the project file it was made
        from, "" when not known), of_open_file (whether that is the file of the open project; null
        when not known), size (bytes), pinned}]}. The backups of every file of the same project
        are listed, e.g. of a copy someone goes on working with: with ``of_open_file`` false, the
        backup can hold the state of such a copy, or the project was only renamed, moved or
        backed up on another computer. A backup's path also works as the other project of
        project_compare_projects."""
        require_project(ctx)
        meta = ctx.run_locked(lambda: service().meta())
        if meta is None:
            raise ToolError("the project is busy; retry shortly")
        found = list_backups(service().root, meta.guid)
        folder = found[0].path.parent if found else service().root
        return {
            "folder": str(folder),
            "backups": [_backup(service(), b) for b in found],
        }

    @tool("write")
    def backup_create(comment: str = "", timeout: float = 600.0) -> dict[str, Any]:
        """Make a backup of the open project as it is now, with an optional ``comment``,
        like File > Backups > Create Backup…. The project is checked first; a
        damaged one gets no backup (an error). Waits until the backup is written (``timeout``
        seconds). Returns the backup (see backup_list)."""
        require_project(ctx)
        try:
            job = ctx.run_locked(lambda: service().create(comment.strip()))
        except BackupError as e:
            raise ToolError(str(e)) from e
        try:
            backup = job.future.result(timeout=timeout)
        except BackupError as e:
            raise ToolError(str(e)) from e
        except TimeoutError as e:
            if not job.future.done():
                raise ToolError(
                    f"the backup was not written within {timeout:g} s; "
                    "it is still being written"
                ) from e
            backup = job.future.result()
        if backup is None:
            raise ToolError("no backup was made")
        return _backup(service(), backup)

    @tool("destructive", edits_project=True)
    def backup_restore(
        path: str, password: str | None = None, without_keys: bool = False
    ) -> dict[str, Any]:
        """Restore the open project to the state of its backup at ``path`` (see backup_list).
        Look at its ``of_open_file`` and ``source`` in backup_list first: when it is false, the
        backup was made from another project file, and restoring it can put the state of a copy in
        the place of the open project; ask the user unless they named that backup. Nothing is
        refused for it. The project file is replaced and opened again. Its state before is saved
        as a backup first (kind "restore"), so a restore can be taken back by restoring that one;
        the undo history is the backup's. ``password``: the project's password when the backup was made,
        when it differs from the current one. Returns {restored: true, path, created, notices,
        devices_to_download} (``notices`` as in project_close).

        Restoring changes the project, not the devices. ``devices_to_download`` lists the devices
        that hold something other than the restored state, as they were loaded or unloaded since the
        backup was made: [{node_id, individual_address, name, parts}], ``parts`` as in
        pending_download_parts of project_list_devices. connection_program_device with scope
        PARTIAL loads what is missing. A device with "individual_address" in ``parts`` can ask for
        its programming button then. Devices that waited for a download when the backup was made
        are not in this list, only in project_list_devices.

        The KNX Secure keys the devices hold and their serial numbers stay in the project; a
        backup without a password gets the project's when it is given a key. The keys of devices
        the backup does not have cannot stay: the restore is refused then, naming these devices,
        and nothing is changed. A serial number behind a device says that the key is that of the
        device it was before or after a replacement. Without its key, a device cannot be programmed
        until it is reset by hand. Pass ``without_keys=true`` only after the user confirmed that; the
        state before, with the keys, is then a new, pinned backup."""
        from xknxeditor.app.plugins.project.service_mixins.project_file import KeysLost
        from xknxeditor.proj import InvalidProjectPassword, ProjectPasswordRequired

        backup = find(path)
        to_download: list[dict[str, Any]] = []

        def restore() -> None:
            try:
                try:
                    node_ids = service().restore(backup, password)
                except KeysLost as e:
                    if not without_keys:
                        raise
                    node_ids = service().restore(
                        backup, password, without_keys=e.devices
                    )
            except KeysLost as e:
                names = ", ".join(
                    f"{device.label} (node_id {device.node_id})" for device in e.devices
                )
                raise ToolError(
                    f"the backup does not have the KNX Secure keys of: {names}. With it restored, "
                    "the project cannot program a device with such a key until it is reset by hand; "
                    "pass without_keys=true only if the user explicitly confirmed that"
                ) from e
            to_download.extend(_to_download(ctx.api.project, node_ids))

        try:
            notices = change_project(ctx, restore, timeout=_SLOW)
        except (ProjectPasswordRequired, InvalidProjectPassword) as e:
            if password is None:
                raise ToolError(
                    "the backup has another password than the project; pass password"
                ) from e
            raise ToolError("wrong password for the backup") from e
        except (BackupError, OSError) as e:
            raise ToolError(str(e)) from e
        return {
            "restored": True,
            "path": str(backup.path),
            "created": backup.info.created.isoformat(),
            "notices": notices,
            "devices_to_download": to_download,
        }

    @tool("write")
    def backup_pin(path: str, pinned: bool = True) -> dict[str, Any]:
        """Pin (or with ``pinned`` false unpin) the backup at ``path``: a pinned backup is never
        deleted automatically. Only automatic backups are pinned (one made by hand is never
        deleted automatically: an error). Returns the backup."""
        backup = find(path)
        try:
            return _backup(service(), service().set_pinned(backup, pinned))
        except BackupError as e:
            raise ToolError(str(e)) from e

    @tool("destructive")
    def backup_delete(path: str) -> dict[str, Any]:
        """Delete the backup at ``path``; this cannot be undone. Returns {deleted: path}."""
        backup = find(path)
        try:
            service().delete(backup)
        except BackupError as e:
            raise ToolError(str(e)) from e
        return {"deleted": str(backup.path)}

    @tool("destructive")
    def backup_export(path: str, dest: str) -> dict[str, Any]:
        """Write the project of the backup at ``path`` as a project file ``dest`` (.xknx) on the
        editor host, e.g. to open it beside the project; the extension is added when it is missing.
        An existing file there is replaced (not the open project's file). Returns {exported}, the
        file written."""
        backup = find(path)
        file = with_ending(dest, ".xknx")
        try:
            service().export(backup, file)
        except BackupError as e:
            raise ToolError(str(e)) from e
        return {"exported": str(file)}

    @tool("read")
    def backup_check(path: str) -> dict[str, Any]:
        """Check that the backup at ``path`` can be restored: its file is complete and the project
        in it intact. Returns {ok, problem} (problem: why not, else "")."""
        backup = find(path)
        problem = service().check(backup)
        return {"ok": problem is None, "problem": problem or ""}
