"""Keep core packages independent of the editor and shared editor logic independent of UI."""

import ast
import subprocess
import sys
from collections.abc import Iterator
from importlib.util import resolve_name
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[3]
_SRC = _ROOT / "apps/editor-gui/src"
_GUI = _SRC / "editor_gui"

# Remove entries as the remaining shared text moves out of the UI.
_EXCEPTIONS = {
    # priority_text uses the group object widget's translated priority names.
    ("editor_gui.device", "editor_gui.widgets.strings"),
    # Bulk edits tell that a name was cut like the name fields do.
    ("editor_gui.plugins.project.bulk_edits", "editor_gui.widgets.strings"),
}

# UI modules outside the dedicated UI packages.
_UI_MODULES = {
    # Application windows, drawing and desktop integration.
    "editor_gui.cli",
    "editor_gui.color",
    "editor_gui.dock_menus",
    "editor_gui.dock_proportions",
    "editor_gui.draw_guard",
    "editor_gui.file_dialogs",
    "editor_gui.late_views",
    "editor_gui.main",
    "editor_gui.settings_window",
    "editor_gui.shortcuts",
    "editor_gui.theme",
    "editor_gui.web.wake",
    "editor_gui.web.wake_frame",
    "editor_gui.window_title",
    "editor_gui.zoom",
    # Plugin views and dialogs that live alongside their services.
    "editor_gui.plugins.bus_diagram.canvas",
    "editor_gui.plugins.bus_diagram.links_view",
    "editor_gui.plugins.connection.configured_ui",
    "editor_gui.plugins.monitor.statistics_view",
    "editor_gui.plugins.monitor.table",
}


# Plugin entry points wire up panels, except for the embedded MCP server.
_PANEL_PLUGINS = {
    path for path in (_GUI / "plugins").glob("*/plugin.py") if path.parent.name != "mcp"
}


def _editor_sources() -> Iterator[tuple[Path, str]]:
    for path in _GUI.rglob("*.py"):
        relative = path.relative_to(_GUI)
        if (
            "tests" in relative.parts
            or relative.parts[0] in ("scripts", "web")
            or path.name == "conftest.py"
        ):
            continue
        module = ".".join(path.relative_to(_SRC).with_suffix("").parts).removesuffix(
            ".__init__"
        )
        if path in _PANEL_PLUGINS:
            continue
        if not _is_ui(module):
            yield path, module


def _is_launcher(module: str) -> bool:
    return any(
        module == root or module.startswith(root + ".")
        for root in ("editor_gui.host", "editor_gui.web")
    )


def _is_ui(module: str) -> bool:
    parts = module.split(".")
    return (
        parts[0] == "imgui_bundle"
        or module in _UI_MODULES
        or parts[:2] in (["editor_gui", "app"], ["editor_gui", "widgets"])
        or (
            parts[:2] == ["editor_gui", "plugins"]
            and parts[3:4] in (["ui"], ["strings"])
        )
    )


class _Imports(ast.NodeVisitor):
    """Collect runtime imports, including lazy imports, and optionally type imports."""

    def __init__(self, package: str, *, include_types: bool = False) -> None:
        self.include_types = include_types
        self.package = package
        self.imports: list[tuple[int, str]] = []

    def visit_If(self, node: ast.If) -> None:
        if self.include_types:
            self.generic_visit(node)
            return
        match node.test:
            case (
                ast.Name(id="TYPE_CHECKING")
                | ast.Attribute(value=ast.Name(id="typing"), attr="TYPE_CHECKING")
            ):
                for statement in node.orelse:
                    self.visit(statement)
            case _:
                self.generic_visit(node)

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.imports.append((node.lineno, alias.name))

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        module = resolve_name("." * node.level + (node.module or ""), self.package)
        self.imports.append((node.lineno, module))
        # Also catch "from editor_gui import widgets" and "from ...project import ui".
        if not _is_ui(module) and not _is_launcher(module):
            for alias in node.names:
                target = f"{module}.{alias.name}"
                if (
                    _is_ui(target)
                    or _is_launcher(target)
                    or target == "editor_gui.plugins.mcp"
                ):
                    self.imports.append((node.lineno, target))


def test_translation_imports() -> None:
    """Shared messages only need the standard library and the translator."""
    for path in (_GUI / "i18n.py", _GUI / "strings" / "__init__.py"):
        for node in ast.walk(ast.parse(path.read_bytes(), filename=str(path))):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                assert not node.level
                modules = [node.module or ""]
            else:
                continue
            for module in modules:
                assert module.partition(".")[0] in sys.stdlib_module_names or (
                    path.parent.name == "strings" and module == "editor_gui.i18n"
                ), f"{path}:{node.lineno}: unexpected translation dependency {module}"


def test_core_imports() -> None:
    errors: list[str] = []
    for path in (_ROOT / "packages").glob("*/src/xknxeditor/**/*.py"):
        source = path.read_bytes()
        # Avoid parsing thousands of generated bindings without either name.
        if b"editor_gui" not in source and b"imgui_bundle" not in source:
            continue
        package = ".".join(path.parent.relative_to(_ROOT / "packages").parts[2:])
        visitor = _Imports(package)
        visitor.visit(ast.parse(source, filename=str(path)))
        for line, module in visitor.imports:
            if module.partition(".")[0] in ("editor_gui", "imgui_bundle"):
                errors.append(
                    f"{path.relative_to(_ROOT)}:{line}: {module}: "
                    "Core packages must not import the editor or ImGui."
                )

    assert not errors, "\n" + "\n".join(sorted(errors))


def test_plugin_packages_defer_panels() -> None:
    """Importing a service runs its package initializer before the service module."""
    code = """
import sys
from importlib import import_module

for name in sys.argv[1:]:
    package = f"editor_gui.plugins.{name}"
    import_module(package)
    assert package + ".plugin" not in sys.modules, package
"""
    subprocess.run(
        [
            sys.executable,
            "-c",
            code,
            *sorted(path.parent.name for path in _PANEL_PLUGINS),
        ],
        check=True,
        timeout=30,
    )


def test_services_import_without_imgui() -> None:
    """Catch transitive UI imports, including those in package initializers."""
    modules = sorted(module for _, module in _editor_sources())
    code = """
import sys
from importlib import import_module

sys.modules["imgui_bundle"] = None
for name in sys.stdin.read().splitlines():
    import_module(name)

from editor_gui.concurrency import MainThreadExecutor
from editor_gui.web import wake_frame

wake_frame()
"""
    subprocess.run(
        [sys.executable, "-c", code],
        input="\n".join(modules),
        text=True,
        check=True,
        timeout=300,
    )


def test_mcp_does_not_import_browser_ui() -> None:
    for path in (_GUI / "plugins/mcp").rglob("*.py"):
        if "tests" in path.parts:
            continue
        visitor = _Imports(
            ".".join(path.parent.relative_to(_SRC).parts), include_types=True
        )
        visitor.visit(ast.parse(path.read_bytes(), filename=str(path)))
        for line, module in visitor.imports:
            assert module.split(".")[:2] != ["editor_gui", "web"], (
                f"{path.relative_to(_ROOT)}:{line}: {module}: "
                "Pass browser services through McpContext."
            )


def test_editor_imports() -> None:
    errors: list[str] = []
    unused = _EXCEPTIONS.copy()
    for path, importer in _editor_sources():
        package = ".".join(path.parent.relative_to(_SRC).parts)
        visitor = _Imports(package)
        visitor.visit(ast.parse(path.read_bytes(), filename=str(path)))
        for line, module in visitor.imports:
            if importer.startswith("editor_gui.runtime") and module.split(".")[:3] == [
                "editor_gui",
                "plugins",
                "mcp",
            ]:
                errors.append(
                    f"{path.relative_to(_ROOT)}:{line}: {module}: "
                    "Attach MCP in the launcher."
                )
            if (
                importer.startswith("editor_gui.runtime")
                or importer
                in (
                    "editor_gui.plugins.connection.session",
                    "editor_gui.plugins.mcp.settings",
                )
            ) and _is_launcher(module):
                errors.append(
                    f"{importer} must receive launcher settings and the host link at startup instead of importing {module}"
                )
            if importer == "editor_gui.feedback" and _is_launcher(module):
                errors.append(
                    f"{path.relative_to(_ROOT)}:{line}: {module}: "
                    "The app supplies the report context at startup."
                )
            if not _is_ui(module):
                continue
            if (importer, module) in _EXCEPTIONS:
                unused.discard((importer, module))
                continue
            errors.append(
                f"{path.relative_to(_ROOT)}:{line}: {module}: "
                f"{importer} must not import UI code. Move shared logic out of the UI."
            )

    assert not errors, "\n" + "\n".join(sorted(errors))
    assert not unused, f"Remove obsolete import exceptions: {unused}"


def test_runtime_edits_project_without_ui(tmp_path: Path) -> None:
    code = """
import os
import sys
from pathlib import Path

os.environ["XDG_DATA_HOME"] = os.environ["WIN_PD_OVERRIDE_LOCAL_APPDATA"] = os.getcwd()

sys.modules["imgui_bundle"] = None
from editor_gui.plugins.monitor import persistence
from editor_gui.settings import save_settings
from editor_gui.runtime import RuntimeHooks, RuntimeOptions, build_runtime
from editor_gui.runtime.projects import ProjectFiles
from xknxeditor.prod import MasterData
from xknxeditor.proj.core.addressing import GroupAddressStyle

master = MasterData(None)
save_settings("monitor", {"persist": True})
runtime = build_runtime(
    Path("catalog.xknxcatalog"),
    RuntimeHooks(),
    options=RuntimeOptions(home_assistant=True),
    master=master,
)
try:
    assert "editor_gui.plugins.mcp" not in sys.modules
    from editor_gui.plugins.mcp import McpServerPlugin
    from editor_gui.plugins.mcp.settings import McpSettings
    config = McpSettings(managed_endpoint=("localhost", 41000))
    mcp = McpServerPlugin.attach(runtime, config)
    assert config.host == "localhost"
    assert config.port == "41000"
    ctx = mcp._context()
    assert ctx.live_connection is runtime.connection_session.controller
    assert ctx.api is runtime.api and ctx.run_on_ui == runtime.executor.run
    assert ctx.monitor is runtime.monitor and ctx.keyring is runtime.keyring
    assert ctx.backups is runtime.backups and ctx.recover is runtime.recover
    assert ctx.home_assistant is runtime.home_assistant
    config.set_discovery("search")
    assert ctx.tool_discovery() == "search"
    assert runtime.connection.master is master
    assert runtime.connection.load_master is None
    assert runtime.api.operations is runtime.operations
    assert runtime.api.main_thread is runtime.executor
    files = ProjectFiles(runtime.project)
    files.new(Path("home.xknx"), GroupAddressStyle.THREE_LEVEL)
    assert runtime.project.create_group_address("1/1/1", "Kitchen") is not None
    files.close()
    assert not runtime.project.is_open
    files.open(Path("home.xknx"))
    assert [ga.name for ga in runtime.project.group_addresses] == ["Kitchen"]
    assert runtime.connection.project_device("1.1.1") is None
    runtime.executor.submit(lambda: runtime.api.notify("Saved"))
    runtime.tick()
    raw = bytes.fromhex("2900BCE0102F1820010081")
    runtime.connection.dispatch_raw_cemi(raw)
    guid = runtime.project.ensure_guid()
    runtime.api.tell_refused("Busy")
    assert [r.event for r in runtime.log.get_records()][-2:] == ["Saved", "Busy"]
finally:
    runtime.close()
assert not runtime.project.is_open
records = persistence.load(persistence.group_file(guid, "home"))
assert [r.raw for r in records if r.raw] == [raw]
assert not [m for m in sys.modules if m.startswith("editor_gui.") and
            (m.startswith("editor_gui.widgets") or "ui" in m.split("."))]
"""
    subprocess.run([sys.executable, "-c", code], cwd=tmp_path, check=True, timeout=30)
