import datetime
from collections.abc import (
    Callable,
    Mapping,
)
from dataclasses import replace
from typing import TYPE_CHECKING, cast

from xknxeditor.app.concurrency import (
    io_guarded,
    revision_cached,
)
from xknxeditor.app.device import (
    Device,
)
from xknxeditor.app.plugins.project.service_mixins._declared import Declared
from xknxeditor.app.plugins.project.service_mixins.views import (
    BuildingsView,
    ProjectInfo,
    ProjectTrace,
)
from xknxeditor.prod import Application
from xknxeditor.proj import ProjectService as _ProjectService
from xknxeditor.proj.core.export_inputs import (
    ExportInputs,
)

if TYPE_CHECKING:
    from xknxeditor.app.manufacturer_help import HelpFile
    from xknxeditor.app.plugins.project.project_diff import (
        DetailRow,
        DeviceSnap,
        DiffProgress,
        DiffResult,
    )
    from xknxeditor.proj.core.import_notes import ImportLoss
    from xknxeditor.proj.core.reused_ids import HistoryMark
    from xknxeditor.proj.core.service import (
        DeviceInfo,
        GroupRangeInfo,
        ModelSource,
        SpaceInfo,
    )

__all__ = [
    "_INSTALLATION",
    "BuildingsView",
    "ProjectInfo",
    "ProjectInfoMixin",
    "ProjectTrace",
]

_INSTALLATION = 0


class ProjectInfoMixin(Declared):
    @io_guarded(list)
    def get_group_range_tree(self) -> list["GroupRangeInfo"]:
        """The named group-address range tree (roots → children → GAs) for the GA view."""
        if self._pid is None:
            return []
        grouped = self._grouped_addresses()
        if self._ga_tree_cache is None or self._ga_tree_cache[0] is not grouped:
            tree = self._svc.group_ranges(self._pid, _INSTALLATION, grouped)
            self._ga_tree_cache = (grouped, tree)
        return self._ga_tree_cache[1]

    @io_guarded(BuildingsView)
    def buildings_view(self) -> BuildingsView:
        """Hold the project across all three cached reads, returning an empty view if busy."""
        return BuildingsView(
            self.get_space_tree(), self.get_trade_tree(), self.get_unassigned_devices()
        )

    @io_guarded(list)
    @revision_cached
    def get_space_tree(self) -> list["SpaceInfo"]:
        """The building/location tree (spaces → devices/functions) for the Buildings view."""
        if self._pid is None:
            return []
        return self._svc.space_tree(self._pid, _INSTALLATION)

    @io_guarded(dict)
    @revision_cached
    def devices_added(self) -> "dict[int, datetime.datetime]":
        """When each device was added in the editor, by its id: the id of a deleted device can be
        given to a new one."""
        return {} if self._pid is None else self._svc.devices_added(self._pid)

    @io_guarded(lambda: None)
    def model_source(self) -> "ModelSource | None":
        """The rows of the whole project for a full description of it (``ModelSource``); None
        with no project open or while a background import holds the project."""
        if self._pid is None:
            return None
        return self._svc.model_source(self._pid)

    @io_guarded(lambda: None)
    def model_source_as_exported(
        self, before_each: "Callable[[Device], None] | None" = None
    ) -> "tuple[ModelSource, ExportInputs] | None":
        """Read model rows and evaluated export inputs in one hold of the project
        (``before_each``: see :meth:`export_inputs`)."""
        source = self.model_source()
        if source is None:
            return None
        return source, self.export_inputs(before_each)

    @io_guarded(lambda: None)
    @revision_cached
    def get_project_metadata(self) -> ProjectInfo | None:
        """Project-level metadata (name, author, tool/schema version, …) from the imported project."""
        if self._pid is None:
            return None
        p = self._svc.project(self._pid)
        installations = self._svc.installations(self._pid)
        attributes = p.extra_attributes or {}
        return ProjectInfo(
            id=p.id,
            name=p.name,
            group_address_style=p.group_address_style,
            guid=p.guid,
            created_by=p.created_by,
            last_modified=p.last_modified,
            schema_version=p.schema_version,
            tool_version=p.tool_version,
            installation_name=installations[0].name if installations else "",
            original_project_id=p.original_project_id,
            master_data_size=len(p.knx_master_xml) if p.knx_master_xml else 0,
            validation_size=len(p.knx_validation),
            certificate_size=len(p.knx_certificate),
            password_protected=self._svc.is_password_protected(self._pid),
            code_page=self._code_page,
            import_notes=tuple(self.get_import_notes()),
            project_number=attributes.get("ProjectNumber", ""),
            contract_number=attributes.get("ContractNumber", ""),
        )

    def compare_projects(
        self,
        mine: _ProjectService,
        mine_pid: str,
        other: _ProjectService,
        other_pid: str,
        name: str,
        *,
        resolve_app: "Callable[[str | None, str | None], Application | None] | None" = None,
        progress: "DiffProgress | None" = None,
        canceled: Callable[[], bool] = lambda: False,
        later_state: bool = False,
    ) -> "DiffResult":
        """How the project ``other_pid`` of ``other`` (another file) differs from ``mine_pid`` of
        ``mine`` (the open project's file on a connection of its own): its devices, with the
        parameters and group objects that differ, its group addresses, groups, building parts,
        functions, topology and trades.

        It reads nothing of the open project's session, so it runs on any thread: ``resolve_app``
        finds an application (default: here, on this thread), ``progress`` learns how many
        devices are compared, and it stops with ``DiffCanceled`` once ``canceled()``.
        ``later_state``: the other one is this project after edits."""
        from xknxeditor.app.plugins.project.project_diff import (
            DiffCanceled,
            diff_projects,
            renumbered_addresses,
        )
        from xknxeditor.app.plugins.project.project_snapshot import read_project

        resolve = resolve_app or self._resolve_app
        history = None if later_state else mine.history_mark(mine_pid)
        base = read_project(mine, mine_pid, "current")
        theirs = read_project(other, other_pid, name)
        if later_state:
            theirs = replace(
                theirs, snapshot=replace(theirs.snapshot, later_state=True)
            )
        # Another project has a history of its own, and its ids do not count. A later state of
        # this one has reused none (see keep_ids_unique).
        reused = (
            mine.reused_ids(mine_pid, other, other_pid)
            if not later_state
            and base.snapshot.project_id == theirs.snapshot.project_id
            else {}
        )
        names = renumbered_addresses(base.snapshot, theirs.snapshot, reused)

        def details(a: "DeviceSnap", b: "DeviceSnap") -> "list[DetailRow] | None":
            if canceled():
                raise DiffCanceled
            try:
                return self._device_differences((base, a), (theirs, b), resolve, names)
            except Exception as e:
                self._log.warning(
                    "device not compared",
                    device=b.ia or b.name,
                    error=f"{type(e).__name__}: {e}",
                )
                return []

        result = diff_projects(
            base.snapshot, theirs.snapshot, details, progress, reused
        )
        result.history = history
        return result

    @io_guarded(lambda: None)
    def still_compared(
        self, history: "HistoryMark", kind: str, element_id: int
    ) -> bool | None:
        """Whether the element an entry of a comparison is about (``DiffEntry.element``) is still
        in the open project, whose history was ``history`` when it was compared: not when it was
        deleted, even if its id is another element's by now. None while a background task holds
        the project."""
        from xknxeditor.app.plugins.project.project_diff import ELEMENT_MODELS

        return self._pid is not None and self._svc.is_same_element(
            self._pid, history, ELEMENT_MODELS[kind], element_id
        )

    def keep_ids_unique(self) -> None:
        """For a copy that is compared with its earlier state: nothing created from now on gets
        the id of something removed, which it would be taken for."""
        assert self._pid is not None
        self._svc.keep_ids_unique(self._pid)

    def changes_since(
        self, before: _ProjectService, before_pid: str, canceled: Callable[[], bool]
    ) -> "DiffResult":
        """How this project differs from ``before_pid`` of ``before``, an earlier state of it."""
        assert self._pid is not None
        return self.compare_projects(
            before,
            before_pid,
            self._svc,
            self._pid,
            "",
            canceled=canceled,
            later_state=True,
        )

    def resolve_application(
        self, program_ref: str | None, application_ref: str | None = None
    ) -> Application | None:
        """The application of a device with the hardware program ``program_ref`` (and the
        application ref ``application_ref``), from the catalog; None when it is not there."""
        return self._resolve_app(program_ref, application_ref)

    def set_project_name(self, name: str) -> None:
        """Rename the project (one undo step); an empty name keeps the current one."""
        name = name.strip()
        if self._pid is None or not name or name == self._svc.project(self._pid).name:
            return
        self._svc.set_project_name(self._pid, name)
        self._bump(structural=False)

    @io_guarded(lambda: None)
    def has_project_log(self) -> bool | None:
        """Whether the open project has entries in its log (only an imported project has, the
        editor writes none); None while that cannot be read (an import is running)."""
        return bool(self.get_project_traces())

    @io_guarded(list)
    def get_project_traces(self) -> list[ProjectTrace]:
        """The project log (ProjectInformation/ProjectTraces), in document order.

        Comments are stored verbatim (they are encrypted on disk); ``comment_plain`` is filled with
        the decrypted text when a trace key has been installed (see :mod:`xknxeditor.app.trace_key`).
        Read once while the project is open and per installed key, not again after an edit: only an
        import writes the log, and a project ETS programmed for years has many thousands of entries.
        """
        from xknxeditor.proj import current_marker, decrypt_comment, looks_encrypted

        if self._pid is None:
            return []
        cache_key = f"project_traces:{current_marker()}"
        hit = self._revision_cache.get(cache_key)
        if hit is not None:
            return cast("list[ProjectTrace]", hit[1])
        traces: list[ProjectTrace] = []
        for date, user_name, comment in self._svc.project_traces(self._pid):
            plain = decrypt_comment(comment)
            traces.append(
                ProjectTrace(
                    date=date,
                    user_name=user_name,
                    comment=comment,
                    comment_plain=plain,
                    encrypted=plain is None and looks_encrypted(comment),
                )
            )
        self._revision_cache[cache_key] = (self.revision, traces)
        return traces

    def get_import_notes(self) -> list["ImportLoss"]:
        """Lossy-import notes recorded when the current project was built from a ``.knxproj``
        (data ETS/xknxproject carried that our store cannot fully represent). Empty when the
        project was not imported or nothing was dropped."""
        if self._pid is None:
            return []
        from xknxeditor.proj.core.import_notes import loads

        p = self._svc.project(self._pid)
        return loads(p.import_notes)

    def next_free_group_address(
        self, start_address: str | None = None, count: int = 1
    ) -> str | None:
        """The next unused group address, style-formatted (e.g. ``"0/0/2"``); None if no project.

        It is looked for from ``start_address`` on, and with ``count`` it is the first of that many
        free ones in a row within one group. Raises ``ValueError`` when there are none, for a
        ``start_address`` that is no group address and for a ``count`` no group can hold."""
        if self._pid is None:
            return None
        from xknxeditor.proj.core.addressing import format_ga, parse_ga

        style = self.group_address_style
        start = 1 if start_address is None else parse_ga(start_address, style)
        value = self._svc.next_free_group_address(
            self._pid, _INSTALLATION, start=start, count=count
        )
        return format_ga(value, style)

    @io_guarded(lambda: None)
    def next_free_in_middle_group(self, main: int, middle: int) -> int | None:
        """The lowest free last number (0 to 255) in the middle group ``main/middle`` of a project
        with three levels, which does not need to have the group yet. None when the group is full
        and when there is no project. The reserved 0/0/0 is never free."""
        if self._pid is None:
            return None
        from xknxeditor.proj.core.addressing import (
            GroupAddressStyle,
            free_block,
            in_same_group,
        )

        style = GroupAddressStyle.THREE_LEVEL
        start = (main << 11) | (middle << 8)
        used = self._svc.used_group_addresses(self._pid, _INSTALLATION)
        address = free_block(used, start, 1, style)
        if address is None or not in_same_group(start, address, style):
            return None
        return address - start

    def manufacturer_help(
        self, device: Device, filenames: Mapping[str, str], language: str
    ) -> "HelpFile":
        """Cache help from this device's imported product, with language fallback."""
        from xknxeditor.app.manufacturer_help import extract_help

        info = self.get_device_info(device.node_id)
        program = info.hardware2program_ref_id if info is not None else None
        source = self._catalog.get_program_source(program) if program else None
        return extract_help(source, filenames, language)

    @io_guarded(lambda: None)
    def get_device_info(self, node_id: int) -> "DeviceInfo | None":
        """Descriptive device metadata (manufacturer/order number/hardware/description) from the
        imported project, independent of catalog resolution.

        Cached by revision per node id. The Configure panel reads this every frame; an uncached read
        there is a 60 Hz SQLite query that both churns the CPU and, when a background writer (import,
        download) holds the database lock, can raise ``database is locked`` straight out of the render
        loop. @revision_cached only memoises zero-arg reads, so this keys the shared revision cache by
        node id itself; the dict is cleared on project open/close like the other per-frame caches."""
        if self._pid is None:
            return None
        cache_key = f"get_device_info:{node_id}"
        hit = self._revision_cache.get(cache_key)
        if hit is not None and hit[0] == self.revision:
            return cast("DeviceInfo | None", hit[1])
        try:
            info = self._svc.device(self._pid, node_id)
        except KeyError:
            info = None
        self._revision_cache[cache_key] = (self.revision, info)
        return info
