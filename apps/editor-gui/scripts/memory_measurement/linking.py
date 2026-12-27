"""Measure Link All and the next device read on an isolated, reproducible project."""

from __future__ import annotations

import os
from pathlib import Path
from time import perf_counter

from sqlalchemy import event
from sqlalchemy.engine import Engine

from memory_measurement.editor import Recorder
from memory_measurement.launch import isolate


def measure_links(root: Path, devices: int, links: int) -> dict[str, int | float]:
    """Run once in a fresh process. Exclude fixture setup from all counters."""
    isolate(root)
    from editor_gui.plugins.project.tests.bulk_undo_support import _plugin  # pyright: ignore[reportPrivateUsage]

    from xknxeditor.app.device import ComObject
    from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
        _project_with_device,  # pyright: ignore[reportPrivateUsage]
    )

    catalog, project, product_id = _project_with_device(root)
    try:
        (product,) = catalog.get_products()
        app = project.devices[0].app
        for i in range(1, devices):
            project.add_device(
                product_id,
                product.hardware2program_ref_id,
                f"Button {i}",
                app,
                no_address=True,
            )
        project._finish_product_data()  # pyright: ignore[reportPrivateUsage]
        view = project.devices
        if len(view) != devices:
            raise RuntimeError("Incomplete fixture")
        objects = [
            co for co in view[-1].get_visible_com_objects() if co.db_id is not None
        ]
        pairs: list[tuple[ComObject, int]] = []
        for i in range(links):
            ga = project.create_group_address(None, f"Group {i}")
            if ga is None:
                raise RuntimeError("Could not create group address")
            pairs.append((objects[i % len(objects)], ga))
        plugin = _plugin(project)
        pid = root / "editor.pid"
        pid.write_text(str(os.getpid()), encoding="ascii")
        recorder = Recorder(pid)
        statements = selects = 0

        def count(
            _conn: object, _cursor: object, statement: str, *_args: object
        ) -> None:
            nonlocal statements, selects
            statements += 1
            if statement.lstrip().upper().startswith("SELECT"):
                selects += 1

        visited = 0

        def progress(_i: int, _total: int, _label: str) -> None:
            nonlocal visited
            visited += 1

        project.build_progress = progress
        event.listen(Engine, "before_cursor_execute", count)
        try:
            with recorder.phase("Link All"):
                start = perf_counter()
                linked, errors = plugin._ml_link_ga_co(pairs)  # pyright: ignore[reportPrivateUsage]
                grouped = perf_counter()
                current = project.devices
                end = perf_counter()
        finally:
            event.remove(Engine, "before_cursor_execute", count)
        if errors or linked != links or len(current) != devices:
            raise RuntimeError(f"Unexpected result: {linked} links, {errors}")
        return {
            "devices": devices,
            "objects": sum(len(d.com_objects) for d in view),
            "links": linked,
            "link_ms": (grouped - start) * 1000,
            "read_ms": (end - grouped) * 1000,
            "total_ms": (end - start) * 1000,
            "sql": statements,
            "selects": selects,
            "devices_visited": visited,
            "devices_replaced": sum(
                a is not b for a, b in zip(view, current, strict=True)
            ),
            "peak_rss_bytes": recorder.phases[0].main_peak_bytes,
        }
    finally:
        project.close()
