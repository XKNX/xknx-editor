"""Measure Health callbacks and complete MCP calls without HTTP or queue waits.

Run with uv run python apps/editor-gui/scripts/measure_health_reads.py.
On Linux, prefix the command with taskset -c <cpu> to compare on one core.
Project views are warm. Each sample computes uncached findings or rows.
"""

from collections.abc import Callable
from contextlib import ExitStack
from pathlib import Path
from statistics import quantiles
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Any
from unittest.mock import Mock, patch

from editor_gui.plugins.cockpit.service import CockpitService
from editor_gui.plugins.health.service import HealthService
from editor_gui.plugins.mcp.tests.test_server import _build_ctx  # pyright: ignore[reportPrivateUsage]
from editor_gui.plugins.mcp.tools import health


def measure(root: Path) -> None:
    ctx = _build_ctx(root)
    project = ctx.api.project
    with ExitStack() as cleanup:
        cleanup.callback(ctx.api.catalog.close_snapshot_catalog)
        cleanup.callback(project.close)
        cleanup.enter_context(
            patch("editor_gui.settings.config_dir", return_value=root)
        )
        project.new(root / "test.xknx")
        source = root / "groups.csv"
        source.write_text(
            "".join(
                f"Light {i};{i >> 11}/{(i >> 8) & 7}/{i & 255}\n"
                for i in range(1, 10001)
            )
        )
        assert project.import_group_addresses(source)[0] == 10000
        server = Mock()
        health.register(server, ctx)
        calls: dict[str, Callable[[], Any]] = {
            fn.__name__: fn
            for (fn,), _ in server.tool.call_args_list
            if fn.__name__ in ("project_health", "project_health_export")
        }
        ui: list[float] = []

        def timed[T](fn: Callable[[], T], *, timeout: float = 30) -> T:
            start = perf_counter()
            result = fn()
            ui.append((perf_counter() - start) * 1000)
            return result

        ctx.run_on_ui = timed
        calls["uncached Cockpit rows"] = lambda: timed(CockpitService(project).rows)
        calls["uncached Health panel read"] = lambda: timed(
            HealthService(project).findings
        )
        for name, call in calls.items():
            total: list[float] = []
            ui.clear()
            for _ in range(110):
                start = perf_counter()
                result = call()
                total.append((perf_counter() - start) * 1000)
                if name.startswith("project_"):
                    assert result["count"] == 10000
                del result
            assert len(ui) == len(total)
            print(
                name,
                "p95 ms (UI, total)",
                *(
                    round(quantiles(samples[10:], n=100, method="inclusive")[94], 3)
                    for samples in (ui, total)
                ),
                flush=True,
            )


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        measure(Path(folder))
