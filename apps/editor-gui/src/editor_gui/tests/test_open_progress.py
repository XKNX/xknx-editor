"""What the progress dialog shows while a project is opened or imported: how far its product data is
and, once its devices are loaded, that the views are prepared, which the worker then does."""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

from editor_gui.classic import KnxGuiApp
from editor_gui.strings import S


def test_preparing_the_views_is_shown_first() -> None:
    calls: list[object] = []
    app = SimpleNamespace(
        set_progress=lambda fraction, stage="": calls.append((fraction, stage)),
        _project_service=SimpleNamespace(
            prepare_views=lambda: calls.append("prepared")
        ),
    )
    KnxGuiApp._prepare_views(cast(Any, app))
    assert calls == [(None, S.PROGRESS_PREPARING_VIEWS), "prepared"]


class _Importing:
    """The project service while it imports a project: it tells how far the product data is."""

    build_progress: Callable[[int, int, str], None] | None = None
    product_import_progress: Callable[[int, int], None] | None = None
    product_import_share: Callable[[float], None] | None = None
    path = Path("p.xknx")
    mirroring_active = False

    def switching_project(self) -> threading.RLock:
        return threading.RLock()

    def copy_to(self, _dest: Path) -> None:
        raise AssertionError("copied without a download")

    def import_knxproj(self, *_paths: Path, cancel: threading.Event, **_: Any) -> None:
        assert self.product_import_share is not None
        assert self.product_import_progress is not None
        self.product_import_share(0.25)
        self.product_import_progress(3, 4)
        self.product_import_share(0.8)
        cancel.set()
        self.product_import_share(0.9)

    def get_import_notes(self) -> list[object]:
        return []


def test_an_import_shows_how_far_the_product_data_is() -> None:
    shown: list[tuple[float | None, str]] = []
    service = _Importing()
    app = SimpleNamespace(
        set_progress=lambda fraction, stage="", **_: shown.append((fraction, stage)),
        _project_service=service,
        _prepare_views=lambda: None,
        _add_recent=lambda _path: None,
        _cancel_no_longer_possible=lambda: None,
    )
    app._showing_product_import = lambda cancel=None: KnxGuiApp._showing_product_import(
        cast(Any, app), cancel
    )
    KnxGuiApp._try_import_knxproj(
        cast(Any, app), "p.knxproj", "p.xknx", None, None, threading.Event()
    )
    count = S.PROGRESS_PROJECT_PRODUCTS_COUNT
    # Not after Cancel, which says that it is cancelling.
    assert shown == [
        (0.25, S.PROGRESS_PROJECT_PRODUCTS),
        (0.25, count.format(done=3, total=4)),
        (0.8, count.format(done=3, total=4)),
    ]
    assert service.product_import_share is None
    assert service.product_import_progress is None


def test_cancel_is_still_shown_when_progress_was_just_being_told() -> None:
    shown: list[str] = []
    cancel = threading.Event()

    def set_progress(_fraction: float | None, stage: str = "", **_: Any) -> None:
        shown.append(stage)
        if (
            not cancel.is_set()
        ):  # Cancel is pressed at this very moment, on the UI thread
            cancel.set()
            shown[-1:] = [S.PROGRESS_CANCELLING, stage]

    service = _Importing()
    app = SimpleNamespace(set_progress=set_progress, _project_service=service)
    with KnxGuiApp._showing_product_import(cast(Any, app), cancel):
        assert service.product_import_share is not None
        service.product_import_share(0.5)
    assert shown[-1] == S.PROGRESS_CANCELLING
