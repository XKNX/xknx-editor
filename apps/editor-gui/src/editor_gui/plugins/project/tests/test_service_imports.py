"""Headless consumers can edit and compare projects without loading panels."""

import subprocess
import sys
from pathlib import Path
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


def test_project_lifecycle_without_imgui(tmp_path: Path) -> None:
    code = """
        import sys
        from datetime import date
        from pathlib import Path
        sys.modules["imgui_bundle"] = None

        from editor_gui.dpt import dpt_from_token
        from editor_gui.local_time import date_text
        from editor_gui.regional import RegionalFormat
        from editor_gui.plugins.base import Logger
        from editor_gui.plugins.catalog import CatalogService
        from editor_gui.plugins.logger import LogService
        from editor_gui.plugins.project import ProjectService

        assert dpt_from_token("DPST-1-1").code == "1.001"
        regional = RegionalFormat(short_date="dd.MM.yyyy")
        assert date_text(date(2026, 12, 24), regional) == "24.12.2026"
        assert date_text(date(2026, 12, 24))
        path = Path("house.xknx")
        project = ProjectService(CatalogService(Path("catalog.xknxcatalog")))
        logs = LogService()
        project.set_logger(Logger(logs, "project"))
        project.new(path, name="House")
        building = project.create_space(None, "Building", "House")
        room = project.create_space(building, "Room", "Kitchen")
        function = project.create_function(room, "SwitchableLight", "Ceiling")
        address = project.create_group_address("1/1/10", "Light")
        project.add_function_group_address(function, address, "SwitchOnOff")
        assert project.undo()
        assert not project.find_function(function).group_addresses
        assert project.redo()
        assert project.find_function(function).group_addresses
        project.close()

        project.open(path)
        kitchen = project.find_space(room)
        assert (kitchen.name, kitchen.space_type) == ("Kitchen", "Room")
        light, = kitchen.functions
        assert (light.name, light.function_type) == ("Ceiling", "SwitchableLight")
        link, = light.group_addresses
        assert (link.group_address_id, link.role) == (address, "SwitchOnOff")
        ga, = project.group_addresses
        assert (ga.id, ga.address, ga.name) == (address, "1/1/10", "Light")
        project.close()
        records = [r for r in logs.get_records() if r.plugin == "project"]
        assert records and records[-1].timestamp_str
        assert "editor_gui.plugins.catalog.ui" not in sys.modules
        assert "editor_gui.widgets" not in sys.modules
    """
    subprocess.run(
        [sys.executable, "-c", dedent(code)], cwd=tmp_path, check=True, timeout=300
    )
