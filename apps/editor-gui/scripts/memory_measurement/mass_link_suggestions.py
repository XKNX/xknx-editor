"""Measure unchanged Mass Linker frames with synthetic group addresses and paired objects.

Run from the checkout root with uv run python
apps/editor-gui/scripts/memory_measurement/mass_link_suggestions.py --addresses 100
(one line). Repeat in a fresh process for independent peak RSS measurements.
"""

import argparse
import json
import sys
from time import perf_counter
from unittest.mock import patch

from editor_gui.plugins.project.ui import mass_linker

from xknxeditor.app.device import ComObject, ComObjectFlags
from xknxeditor.app.dpt import DPT_UNKNOWN
from xknxeditor.app.plugins.project import mass_linking
from xknxeditor.proj.core.addressing import GroupAddressStyle, format_ga
from xknxeditor.proj.core.service import GroupAddressInfo, GroupRangeInfo

# This script benchmarks the panel's private frame path without starting ImGui.
# pyright: reportPrivateUsage=false


def peak_rss_mib() -> float:
    if sys.platform == "win32":
        import psutil

        return psutil.Process().memory_info().peak_wset / 1024**2

    import resource

    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return rss / (1024**2 if sys.platform == "darwin" else 1024)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--addresses", type=int, required=True)
    parser.add_argument("--frames", type=int, default=200)
    args = parser.parse_args()
    style = GroupAddressStyle.THREE_LEVEL
    addresses = [
        GroupAddressInfo(
            id=value,
            address=value,
            text=format_ga(value, style),
            name=f"Light {value}",
            datapoint_type="DPST-1-1",
            links=[],
            description="",
            comment="",
            data_secure=False,
        )
        for value in range(1, args.addresses + 1)
    ]
    tree = [GroupRangeInfo(1, "Lighting", 0, 2047, [], addresses)]
    panel = mass_linker.MassLinkerPanel(
        list,
        lambda: tree,
        lambda: True,
        lambda _: (0, []),
        lambda _pairs, _refused: (0, []),
        lambda: None,
        lambda: style,
    )
    for index in range(1, 21):
        source = ComObject(str(index), f"Light {index}", DPT_UNKNOWN, ComObjectFlags())
        target = ComObject(
            str(index + 20), f"Switch {index}", DPT_UNKNOWN, ComObjectFlags()
        )
        panel._rows2.append(mass_linker._Row("Lighting", source, target_co=target))

    calculations = 0
    first_free = mass_linking.first_free_values

    def counted(used: set[int], start: int, count: int) -> list[int]:
        nonlocal calculations
        calculations += 1
        return first_free(used, start, count)

    with patch.object(mass_linking, "first_free_values", counted):
        started = perf_counter()
        for _ in range(args.frames):
            suggestions = panel._co_suggestions()
            assert len(suggestions) == 20
        elapsed = perf_counter() - started

    print(
        json.dumps(
            {
                "addresses": args.addresses,
                "frames": args.frames,
                "elapsed_ms": elapsed * 1000,
                "calculations": calculations,
                "peak_rss_mib": peak_rss_mib(),
            }
        )
    )


if __name__ == "__main__":
    main()
