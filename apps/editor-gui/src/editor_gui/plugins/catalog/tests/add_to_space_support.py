from __future__ import annotations

import threading
from types import SimpleNamespace
from typing import Any, cast

from editor_gui.plugins.catalog.plugin import CatalogPlugin


def _space(sid: int, name: str, space_type: str, *children: Any) -> Any:
    return SimpleNamespace(
        id=sid, name=name, space_type=space_type, children=list(children)
    )


def _plugin(
    project: Any,
    notices: list[str],
    refused: list[str] | None = None,
    **api: Any,
) -> CatalogPlugin:
    """The plugin on ``project``: confirmations go to ``notices``, refusals to ``refused``;
    ``api`` sets more of the plugin API (without a progress dialog and a user interface thread,
    the work runs at once)."""
    plugin = CatalogPlugin.__new__(CatalogPlugin)
    # The lines and the room of a project that names none.
    project.segment_choices = lambda: [(5, "1.1"), (12, "1.2"), (30, "1.3")]
    if not hasattr(project, "get_space_tree"):
        project.is_open = True
        project.get_space_tree = lambda: [_space(3, "Kitchen", "Room")]
    if not hasattr(project, "find_device_by_node_id"):
        # Its devices are not there to be looked at, so no address is told.
        project.find_device_by_node_id = lambda _node: None
    fields: dict[str, Any] = {
        "project": project,
        "notify": notices.append,
        "tell_refused": (refused if refused is not None else []).append,
        "ask_device_certificate": None,
        "run_background": None,
        "main_thread": None,
        # Product names in the product language: the catalog's own.
        "catalog": SimpleNamespace(
            product_name=lambda p: p.name or "", io_lock=threading.RLock()
        ),
    }
    plugin._api = cast(Any, SimpleNamespace(**(fields | api)))  # pyright: ignore[reportPrivateUsage]
    plugin._log = cast(  # pyright: ignore[reportPrivateUsage]
        Any,
        SimpleNamespace(warning=lambda *_a, **_k: None, info=lambda *_a, **_k: None),
    )
    return plugin


class _SyncThread:
    """A thread that runs its target when started (the download of a test)."""

    def __init__(self, target: Any, args: tuple[Any, ...] = (), **_options: Any):
        self._target, self._args = target, args

    def start(self) -> None:
        self._target(*self._args)
