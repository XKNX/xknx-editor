"""Cross-platform memory reporting for the Mass Linker probe."""

from types import SimpleNamespace
from unittest.mock import patch

import psutil
from memory_measurement import mass_link_suggestions


def test_windows_peak_rss_in_mib() -> None:
    with (
        patch.object(mass_link_suggestions.sys, "platform", "win32"),
        patch.object(psutil, "Process") as process,
    ):
        process.return_value.memory_info.return_value = SimpleNamespace(
            peak_wset=3 * 1024**2, rss=1024**2
        )
        assert mass_link_suggestions.peak_rss_mib() == 3
