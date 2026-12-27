from __future__ import annotations

import multiprocessing
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

from editor_gui.tests._touch_app import Phone, Steps, run_app

# pyright: reportPrivateUsage=false

_WIDE = (1440, 900)


def _run(folder: Path, *scripts: Any, screen: tuple[int, int] = _WIDE) -> None:
    """Each script in a new start of the editor, in a process of its own."""
    for script in scripts:
        with ProcessPoolExecutor(1, multiprocessing.get_context("spawn")) as process:
            process.submit(run_app, folder, script, screen).result()


def _tabs() -> dict[str, Any]:
    from imgui_bundle import hello_imgui

    windows = hello_imgui.get_runner_params().docking_params.dockable_windows
    return {w.label.split("###")[-1]: w for w in windows}


def _places() -> dict[str, tuple[int, ...] | None]:
    """Where each tab's section is on the screen; None for one that is in no section."""
    from imgui_bundle import imgui

    places: dict[str, tuple[int, ...] | None] = {}
    for name, tab in _tabs().items():
        if tab.is_visible:
            node: Any = imgui.internal.find_window_by_name(tab.label).dock_node
            places[name] = node and tuple(
                round(v) for v in (node.pos.x, node.pos.y, node.size.x, node.size.y)
            )
    return places


def _open_project(phone: Phone) -> Steps:
    from xknxeditor.app.settings import config_dir

    yield 20
    phone.app._do_open_project(str(config_dir() / "files" / "house.xknx"))
    yield from phone.until(
        lambda: phone.project.is_open and not phone.app._progress_running,
        "the project",
    )
    yield 20
