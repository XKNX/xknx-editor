"""Callbacks supplied by the editor when building the services."""

from collections.abc import Callable
from dataclasses import dataclass

from editor_gui.master_data import MasterDataInfo
from xknxeditor.prod import MasterData


@dataclass
class RuntimeHooks:
    """Without a UI, feedback goes to the log and no dialogs or background tasks run."""

    wake: Callable[[], None] = lambda: None
    notify: Callable[[str], None] | None = None
    warn: Callable[[str], None] | None = None
    run_background: Callable[[str, Callable[[], None]], None] | None = None
    after_background: Callable[[Callable[[], None]], None] | None = None
    can_run_background: Callable[[], bool] | None = None
    master_reloaded: Callable[[MasterData, MasterDataInfo], None] | None = None
    request_project_password: (
        Callable[[str, Callable[[], None], Callable[[], None]], None] | None
    ) = None
    request_vd_password: Callable[[Callable[[], None]], None] | None = None
