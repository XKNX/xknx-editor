"""Headless consumers can read project history and comparisons without loading panels."""

import subprocess
import sys
from textwrap import dedent


def test_service_imports_without_panels() -> None:
    subprocess.run(
        [
            sys.executable,
            "-c",
            dedent(
                """
                import sys
                from editor_gui.plugins.project import ProjectService
                from editor_gui.plugins.project.device_diff import diff_devices
                from editor_gui.plugins.project.project_snapshot import read_project_snapshot
                from editor_gui.device import priority_text
                from editor_gui.strings import set_locale

                set_locale("de")
                assert priority_text("High") == "Hoch"
                assert priority_text("vendor-specific") == "vendor-specific"
                assert "editor_gui.plugins.project.ui" not in sys.modules
                assert "editor_gui.widgets.group_objects_widgets" not in sys.modules
                """
            ),
        ],
        check=True,
    )
