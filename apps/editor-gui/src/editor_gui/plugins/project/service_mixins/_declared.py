from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import contextlib
    import threading
    from collections.abc import (
        Callable,
        Generator,
        Mapping,
    )

    from editor_gui.concurrency import (
        io_guarded,
        revision_cached,
        revision_cached_by_args,
    )
    from editor_gui.device import (
        Device,
    )
    from editor_gui.plugins.base import Logger
    from editor_gui.plugins.project.service import Assignment, GroupAddressInfo
    from editor_gui.plugins.project.service_mixins import ParamMode
    from editor_gui.programming_mdt import FirmwareReadTarget
    from xknxeditor.dali.report import DiagnosticReport
    from xknxeditor.download.image import GroupCommunication
    from xknxeditor.prod import Application
    from xknxeditor.prod.parser_v2.calculation import ChangeSet
    from xknxeditor.proj import ProjectService as _ProjectService
    from xknxeditor.proj.core.service import (
        SpaceInfo,
    )
    from xknxeditor.vendor.mdt.firmware import FirmwareInfo


class Declared:
    if TYPE_CHECKING:
        _dali_reports: dict[tuple[int, int], tuple[str, str, DiagnosticReport]]
        _io_lock: threading.RLock
        _log: Logger
        _mdt_firmware_reads: dict[int, tuple[FirmwareReadTarget, FirmwareInfo, str]]
        _pid: str | None
        _svc: _ProjectService

        def programming_conflict(self, node_id: int | None) -> str | None: ...
        def _edit_blocked(self, node_id: int) -> bool: ...
        def _step_blocked(self, step: Callable[[], object]) -> bool: ...
        @property
        def generation(self) -> int: ...
        def _bump(self, *, structural: bool = True) -> None: ...
        def _refresh_device(self, node_id: int) -> None: ...
        def find_device_by_node_id(self, node_id: int) -> Device | None: ...
        @io_guarded(lambda: None)
        @revision_cached_by_args
        def get_group_address(self, ga_id: int) -> GroupAddressInfo | None: ...
        @io_guarded(list)
        @revision_cached_by_args
        def get_links_for_com_object(
            self, com_object_db_id: int
        ) -> list[Assignment]: ...
        def group_communication_for(
            self, device: Device
        ) -> "GroupCommunication | None": ...
        def _project_name_for_keyring(self) -> str: ...
        def persist_device_blob(
            self, device: Device, name: str, data: bytes, *, label: str | None = None
        ) -> None: ...
        @staticmethod
        def is_smarttouch(device: Device | None) -> bool: ...
        def _smarttouch_blob(
            self, device: Device, existing: bytes | None
        ) -> bytes | None: ...
        def _synced_binary_data(
            self,
            device: Device,
            values: Mapping[str, str],
            binary_data: dict[str, bytes] | None = None,
            *,
            backup: bool = True,
            sync_navigation: bool = True,
        ) -> dict[str, bytes] | None: ...
        def device_binary_data(self, device: Device, name: str) -> bytes | None: ...
        @io_guarded(list)
        @revision_cached
        def get_space_tree(self) -> list["SpaceInfo"]: ...
        def _initial_device(
            self, name: str, app: Application, parameters: list[tuple[str, str]] | None
        ) -> Device: ...
        def edit_params(
            self,
            device: Device,
            edits: list[tuple[str, str]],
            *,
            mode: ParamMode = "edit",
            label: str | None = None,
            skip_invalid: bool = False,
        ) -> "ChangeSet": ...
        def parameter_driven_com_objects(self, device: Device) -> set[str]: ...
        def commit_param_changes(
            self,
            device: Device,
            changes: "ChangeSet",
            old_active: set[str],
            *,
            label: str | None = None,
        ) -> None: ...
        def _persist_param_changes(
            self,
            device: Device,
            changes: "ChangeSet",
            old_active: set[str],
            *,
            label: str | None = None,
            binary_data: dict[str, bytes] | None = None,
            sync_navigation: bool = True,
        ) -> None: ...
        def _com_object_changes(
            self, device: Device, old_active: set[str]
        ) -> tuple[set[str] | None, list[tuple[str, str]], list[str]]: ...
        def set_flag(
            self, device: Device, co_id: str, flag_name: str, value: bool
        ) -> None: ...
        def set_com_object_datapoint_type(
            self, device: Device, co_id: str, value: str | None
        ) -> None: ...
        def create_group_address_value(
            self, value: int, name: str = ""
        ) -> int | None: ...
        def link_com_object_to_ga(
            self, com_object_id: int, group_address_id: int, is_sending: bool = False
        ) -> int | None: ...
        def unlink_com_object_from_ga(
            self,
            assignment_id: int,
            com_object_id: int = 0,
            group_address_id: int = 0,
            is_sending: bool = False,
        ) -> None: ...
        @contextlib.contextmanager
        def one_undo_step(
            self,
            label: str | Callable[[], str] | None = None,
            *,
            atomic: bool = False,
            structural: bool = True,
        ) -> Generator[None]: ...
