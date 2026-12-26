"""Headless consumers can edit and compare projects without loading panels."""

import os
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
                from editor_gui.i18n import set_locale

                set_locale("de")
                assert priority_text("High") == "Hoch"
                assert priority_text("vendor-specific") == "vendor-specific"
                assert "editor_gui.strings" not in sys.modules
                assert "editor_gui.plugins.project.ui" not in sys.modules
                assert "editor_gui.widgets.group_objects_widgets" not in sys.modules
                """
            ),
        ],
        check=True,
    )


def test_mcp_project_tools_load_no_widgets() -> None:
    code = """
        import sys
        import editor_gui.plugins.mcp.tools.project

        assert not [m for m in sys.modules if m.startswith("editor_gui.widgets")]
        assert "imgui_bundle" not in sys.modules
    """
    subprocess.run([sys.executable, "-c", dedent(code)], check=True)


def test_project_edit_without_imgui(tmp_path: Path) -> None:
    code = """
        import sys
        from pathlib import Path
        sys.modules["imgui_bundle"] = None

        from editor_gui.plugins.base import Logger
        from editor_gui.plugins.catalog import CatalogService
        from editor_gui.plugins.logger import LogService
        from editor_gui.plugins.project import ProjectService

        project = ProjectService(CatalogService(Path("catalog.xknxcatalog")))
        logs = LogService()
        project.set_logger(Logger(logs, "project"))
        project.new(Path("house.xknx"), name="House")
        project.create_group_address("1/1/10", "Light")
        assert project.group_addresses[0].address == "1/1/10"
        assert project.undo()
        assert not project.group_addresses
        project.close()
        assert logs.get_records()[-1].timestamp_str
        assert "editor_gui.plugins.catalog.ui" not in sys.modules
        assert "editor_gui.widgets" not in sys.modules
    """
    env = os.environ | {
        name: str(tmp_path / name)
        for name in (
            "HOME",
            "XDG_DATA_HOME",
            "XDG_CONFIG_HOME",
            "XDG_STATE_HOME",
            "USERPROFILE",
            "APPDATA",
            "LOCALAPPDATA",
            # platformdirs can use Windows known folders instead of APPDATA.
            "WIN_PD_OVERRIDE_APPDATA",
            "WIN_PD_OVERRIDE_LOCAL_APPDATA",
        )
    }
    subprocess.run(
        [sys.executable, "-c", dedent(code)],
        cwd=tmp_path,
        env=env,
        check=True,
        timeout=30,
    )


def test_project_service_members_have_one_owner() -> None:
    """Shadowed methods can silently share a revision cache key (the method name)."""
    from editor_gui.plugins.project.service import ProjectService

    owners: dict[str, type] = {}
    for cls in ProjectService.__mro__:
        if cls is object:
            continue
        for name in vars(cls):
            if name.startswith("__") and name != "__init__":
                continue
            assert name not in owners, (name, owners.get(name), cls)
            owners[name] = cls
