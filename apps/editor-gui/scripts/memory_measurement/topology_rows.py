"""Measure steady-state headless Topology frames with an active device filter.

Run with uv run python apps/editor-gui/scripts/memory_measurement/topology_rows.py.
Use --source with an older topology.py to measure the same fixture before a change.
The fixture has a fixed project revision and preloads the device-to-segment map,
as the GUI's revision cache does before a steady-state frame.
"""

import argparse
import json
import os
import runpy
from collections import Counter
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

from editor import Recorder
from editor_gui.plugins.project.ui import topology
from editor_gui.plugins.project.ui.topology import Area, Line, TopologyPanel
from imgui_bundle import imgui
from sqlalchemy import event

from xknxeditor.app.device import Device
from xknxeditor.app.word_search import Words
from xknxeditor.proj import ProjectService


def measure(size: int, frames: int, source: Path, folder: Path) -> dict[str, float]:
    service = ProjectService()
    project = service.create(folder / "topology.xknx", "P-0001")
    counts: Counter[str] = Counter()

    def count_query(*_args: object) -> None:
        counts["sql_statements"] += 1

    try:
        installation = service.topology(project, 0)
        area_id = next(area.id for area in installation.areas if area.address == 1)
        for number in range(2, 6):
            service.create_line(project, area_id, number, f"Line {number}")
        installation = service.topology(project, 0)
        area = next(area for area in installation.areas if area.address == 1)
        lines = [
            Line(
                line.id,
                area.id,
                line.address,
                line.name,
                main_segment_id=line.segments[0].id,
            )
            for line in area.lines
        ]
        devices: list[Device] = []
        for i in range(size):
            line = lines[i % len(lines)]
            address = 1 + i // len(lines)
            name = f"{'Match' if i % 4 else 'Other'} {i}"
            node = service.add_device(
                project, line.main_segment_id, "M-1_H-1_P-1", address=address, name=name
            )
            devices.append(Device(node, name, None, f"1.{line.number}.{address}"))

        def get_lines(_area_id: int) -> list[Line]:
            counts["get_lines"] += 1
            return lines

        segment_map = service.device_segments(project)

        def get_segments() -> dict[int, int]:
            counts["get_device_segments"] += 1
            return segment_map

        namespace = runpy.run_path(str(source))
        panel_type: type[TopologyPanel] = namespace["TopologyPanel"]
        panel = panel_type(
            get_devices=lambda: devices,
            get_areas=lambda: [Area(area.id, 1, "Main")],
            get_lines=get_lines,
            get_device_segments=get_segments,
            on_select_device=lambda _device: None,
            on_move_device=lambda _device, _area, _line: None,
            on_create_area=lambda _number, _name, _medium: None,
            on_remove_area=lambda _area: None,
            on_create_line=lambda _area, _number, _name, _medium: None,
            on_remove_line=lambda _line: None,
        )
        session = service._state(project).session  # pyright: ignore[reportPrivateUsage]
        event.listen(session.connection(), "before_cursor_execute", count_query)

        def frame() -> None:
            imgui.new_frame()
            imgui.set_next_window_pos(imgui.ImVec2(0, 0))
            imgui.set_next_window_size(imgui.ImVec2(1000, 760))
            imgui.begin("Topology")
            panel.render()
            imgui.end()
            imgui.render()

        ctx = imgui.create_context()
        try:
            io = imgui.get_io()
            io.display_size = imgui.ImVec2(1024, 800)
            io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
            io.set_ini_filename(None)
            globals_ = panel_type.render.__globals__

            def match_filter(*_args: object) -> str:
                return "match"

            original_matches = panel_type._device_matches  # pyright: ignore[reportPrivateUsage]

            def counted_match(
                renderer: TopologyPanel, device: topology.TreeDevice, words: Words
            ) -> bool:
                counts["device_matches"] += 1
                return original_matches(renderer, device, words)

            pid_file = folder / "pid"
            pid_file.write_text(str(os.getpid()), encoding="ascii")
            recorder = Recorder(pid_file)
            with (
                patch.dict(globals_, {"filter_box": match_filter}),
                patch.object(panel_type, "_device_matches", counted_match),
            ):
                original_split = globals_["_split_line"]

                def counted_split(*args: object) -> object:
                    counts["split_line"] += 1
                    return original_split(*args)

                globals_["_split_line"] = counted_split
                for _ in range(5):
                    frame()
                counts.clear()
                counts["sql_statements"] = 0
                with recorder.phase("Topology"):
                    start = perf_counter()
                    for _ in range(frames):
                        frame()
                    elapsed = perf_counter() - start
            return {
                "ms_per_frame": 1000 * elapsed / frames,
                "peak_rss_mib": recorder.phases[0].main_peak_bytes / 1024**2,
                **{
                    f"{name}_per_frame": value / frames
                    for name, value in counts.items()
                },
            }
        finally:
            imgui.destroy_context(ctx)
    finally:
        service.close(project)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(topology.__file__))
    parser.add_argument("--frames", type=int, default=120)
    parser.add_argument("--runs", type=int, default=5)
    parser.add_argument("--devices", type=int, nargs="+", default=[10, 100, 500])
    args = parser.parse_args()
    for size in args.devices:
        samples: list[dict[str, float]] = []
        for _ in range(args.runs):
            with TemporaryDirectory() as folder:
                samples.append(measure(size, args.frames, args.source, Path(folder)))
        print(
            json.dumps(
                {
                    "devices": size,
                    "samples": samples,
                    "medians": {
                        name: median(sample[name] for sample in samples)
                        for name in samples[0]
                    },
                }
            ),
            flush=True,
        )


if __name__ == "__main__":
    main()
