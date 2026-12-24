from collections.abc import (
    Callable,
    Mapping,
)
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, cast

from editor_gui.concurrency import (
    io_guarded,
    revision_cached,
)
from editor_gui.device import (
    Device,
)
from editor_gui.plugins.project.service_mixins._declared import Declared
from xknxeditor.prod import Application
from xknxeditor.proj import ProjectService as _ProjectService
from xknxeditor.proj.core.export_inputs import (
    ExportInputs,
)

if TYPE_CHECKING:
    from editor_gui.manufacturer_help import HelpFile
    from editor_gui.plugins.project.project_diff import (
        DetailRow,
        DeviceSnap,
        DiffProgress,
        DiffResult,
    )
    from xknxeditor.proj.core.import_notes import ImportLoss
    from xknxeditor.proj.core.service import (
        DeviceInfo,
        GroupRangeInfo,
        ModelSource,
        SpaceDeviceInfo,
        SpaceInfo,
        TradeInfo,
    )

__all__ = [
    "_INSTALLATION",
    "BuildingsView",
    "ProjectInfo",
    "ProjectInfoMixin",
    "ProjectTrace",
]

_INSTALLATION = 0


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
    ) -> "DiffResult":
        """How the project ``other_pid`` of ``other`` (another file) differs from ``mine_pid`` of
        ``mine`` (the open project's file on a connection of its own): its devices, with the
        parameters and group objects that differ, and its group addresses.

        It reads nothing of the open project's session, so it runs on any thread: ``resolve_app``
        finds an application (default: here, on this thread), ``progress`` learns how many
        devices are compared, and it stops with ``DiffCanceled`` once ``canceled()``."""
        from editor_gui.plugins.project.project_diff import (
            DiffCanceled,
            diff_projects,
        )
        from editor_gui.plugins.project.project_snapshot import read_project_snapshot

        resolve = resolve_app or self._resolve_app
        base = read_project_snapshot(mine, mine_pid, "current")
        theirs = read_project_snapshot(other, other_pid, name)
        rows: dict[tuple[int, int], Any] = {}

        def row(side: int, svc: _ProjectService, pid: str, device_id: int) -> Any:
            if not any(key[0] == side for key in rows):
                rows.update(
                    ((side, r.id), r) for r in svc.devices(pid, with_contents=True)
                )
            return rows.get((side, device_id))

        def details(a: "DeviceSnap", b: "DeviceSnap") -> "list[DetailRow]":
            if canceled():
                raise DiffCanceled
            try:
                return self._device_differences(
                    (mine, mine_pid, row(0, mine, mine_pid, a.id)),
                    (other, other_pid, row(1, other, other_pid, b.id)),
                    resolve,
                )
            except Exception as e:
                self._log.warning(
                    "device not compared",
                    device=b.ia or b.name,
                    error=f"{type(e).__name__}: {e}",
                )
                return []

        return diff_projects(base, theirs, details, progress)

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

    def get_project_traces(self) -> list[ProjectTrace]:
        """The project log (ProjectInformation/ProjectTraces), in document order.

        Comments are stored verbatim (they are encrypted on disk); ``comment_plain`` is filled with
        the decrypted text when a trace key has been installed (see :mod:`editor_gui.trace_key`).
        Cached by revision and installed key: the Project Log reads it every frame.
        """
        from xknxeditor.proj import current_marker, decrypt_comment, looks_encrypted

        if self._pid is None:
            return []
        cache_key = f"project_traces:{current_marker()}"
        hit = self._revision_cache.get(cache_key)
        if hit is not None and hit[0] == self.revision:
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

    def next_free_group_address(self) -> str | None:
        """The next unused group address, style-formatted (e.g. ``"0/0/2"``); None if no project."""
        if self._pid is None:
            return None
        from xknxeditor.proj.core.addressing import format_ga

        value = self._svc.next_free_group_address(self._pid, _INSTALLATION)
        return format_ga(value, self.group_address_style)

    def manufacturer_help(
        self, device: Device, filenames: Mapping[str, str], language: str
    ) -> "HelpFile":
        """Cache help from this device's imported product, with language fallback."""
        from editor_gui.manufacturer_help import extract_help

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
