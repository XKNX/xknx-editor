"""Measure main-thread work per drain during bursts of MCP building tree reads.

Run with uv run python apps/editor-gui/scripts/measure_request_bursts.py.
This measures the executor part of a frame, without drawing or waiting for vsync.
Work per burst excludes gaps between frames. The paced run sleeps between
drains to approximate a 60 Hz desktop and measures time to the last result.
"""

from contextlib import ExitStack
from pathlib import Path
from statistics import median, quantiles
from tempfile import TemporaryDirectory
from time import perf_counter, sleep

from editor_mcp.tools.project import _space_dict  # pyright: ignore[reportPrivateUsage]

from xknxeditor.app.concurrency import MainThreadExecutor
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService


def measure(
    project: ProjectService, requests: int, bursts: int = 100, *, fps: int = 0
) -> None:
    def read() -> int:
        return len([_space_dict(space) for space in project.get_space_tree()])

    executor = MainThreadExecutor()
    frames: list[float] = []
    totals: list[float] = []
    latency: list[float] = []
    for _ in range(bursts):
        work = [executor.request(read) for _ in range(requests)]
        submitted = perf_counter()
        total = 0.0
        while not work[-1].done():
            start = perf_counter()
            executor.drain()
            elapsed = (perf_counter() - start) * 1000
            frames.append(elapsed)
            total += elapsed
            if fps and not work[-1].done():
                sleep(max(0, 1 / fps - elapsed / 1000))
        latency.append((perf_counter() - submitted) * 1000)
        assert all(task.result(timeout=0) == 1 for task in work)
        totals.append(total)
    if fps:
        print(
            f"{requests} reads at {fps} Hz: {median(latency):.3f} ms median to last result"
        )
        return
    percentiles = quantiles(frames, n=100, method="inclusive")
    print(
        f"{requests} reads x {bursts} bursts, {len(frames)} drains: "
        f"p50 {median(frames):.3f}, p95 {percentiles[94]:.3f}, "
        f"p99 {percentiles[98]:.3f} ms per drain, "
        f"{median(totals):.3f} ms median work per burst"
    )


if __name__ == "__main__":
    with TemporaryDirectory() as folder, ExitStack() as cleanup:
        root = Path(folder)
        catalog = CatalogService(root / "catalog.xknxcatalog")
        cleanup.callback(catalog.close_snapshot_catalog)
        project = ProjectService(catalog)
        cleanup.callback(project.close)
        project.set_logger(Logger(LogService(), "project"))
        project.new(root / "test.xknx")
        building = project.get_space_tree()[0].id
        for i in range(256):
            project.create_space(building, "Room", f"Room {i}")
        assert len(project.get_space_tree()[0].children) == 256
        measure(project, 1)
        measure(project, 32)
        measure(project, 128)
        measure(project, 128, bursts=30, fps=60)
