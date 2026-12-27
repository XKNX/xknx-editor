"""Measure 64 room renames as separate requests and as one long request.

Run with uv run python apps/editor-gui/scripts/measure_write_bursts.py.
Use the same executor and project service as MCP, without HTTP or drawing.
The first drain starts immediately, later drains at a simulated 60 Hz.
"""

import logging
from contextlib import ExitStack
from functools import partial
from pathlib import Path
from statistics import median, quantiles
from tempfile import TemporaryDirectory
from time import perf_counter, sleep

import structlog

from xknxeditor.app.concurrency import MainThreadExecutor
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService


def measure(project: ProjectService, *, together: bool) -> None:
    rooms = [room.id for room in project.get_space_tree()[0].children[:64]]
    assert len(rooms) == 64
    executor = MainThreadExecutor()
    frames: list[float] = []
    totals: list[float] = []
    latency: list[float] = []

    def rename(room: int, burst: int) -> None:
        project.rename_space(room, f"Room {room} ({burst})")

    def rename_all(burst: int) -> None:
        with project.rollback_on_error():
            for room in rooms:
                rename(room, burst)

    for burst in range(30):
        if together:
            work = [executor.request(partial(rename_all, burst))]
        else:
            work = [executor.request(partial(rename, room, burst)) for room in rooms]
        submitted = perf_counter()
        total = 0.0
        while not work[-1].done():
            start = perf_counter()
            executor.drain()
            elapsed = (perf_counter() - start) * 1000
            frames.append(elapsed)
            total += elapsed
            if not work[-1].done():
                sleep(max(0, 1 / 60 - elapsed / 1000))
        latency.append((perf_counter() - submitted) * 1000)
        totals.append(total)
        for task in work:
            task.result(timeout=0)
    percentiles = quantiles(frames, n=100, method="inclusive")
    print(
        f"Requests per burst {1 if together else len(rooms)}, p50 {median(frames):.3f}, "
        f"p95 {percentiles[94]:.3f}, p99 {percentiles[98]:.3f} ms per drain, "
        f"{median(totals):.3f} ms median work, "
        f"{median(latency):.3f} ms median to last result"
    )


if __name__ == "__main__":
    with TemporaryDirectory() as folder, ExitStack() as cleanup:
        root = Path(folder)
        catalog = CatalogService(root / "catalog.xknxcatalog")
        cleanup.callback(catalog.close_snapshot_catalog)
        project = ProjectService(catalog)
        cleanup.callback(project.close)
        project.set_logger(Logger(LogService(), "project"))
        logging.getLogger("xknxeditor").setLevel(logging.WARNING)
        structlog.configure(
            wrapper_class=structlog.make_filtering_bound_logger(logging.WARNING)
        )
        project.new(root / "test.xknx")
        building = project.get_space_tree()[0].id
        for i in range(256):
            project.create_space(building, "Room", f"Room {i}")
        measure(project, together=False)
        measure(project, together=True)
