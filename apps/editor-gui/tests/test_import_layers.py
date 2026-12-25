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
}


def _editor_sources() -> Iterator[tuple[Path, str]]:
    for path in (_GUI / "runtime").rglob("*.py"):
        yield path, "Runtime"
    plugins = _GUI / "plugins"
    for path in (plugins / "mcp").rglob("*.py"):
        if "tests" not in path.relative_to(plugins).parts:
            yield path, "MCP"
    yield plugins / "project/operations_service.py", "Plugin services"
    yield plugins / "project/operation_text.py", "Shared editor modules"
    yield plugins / "connection/controller.py", "Shared editor modules"
    yield plugins / "connection/session.py", "Shared editor modules"
    yield plugins / "connection/settings_store.py", "Shared editor modules"
    for path in plugins.glob("*/service.py"):
        yield path, "Plugin services"
    for path in plugins.glob("*/service/**/*.py"):
        yield path, "Plugin services"
    for name in ("device", "plugin_params", "settings_model", "local_time", "dpt"):
        path = _GUI / f"{name}.py"
        if path.exists():
            yield path, "Shared editor modules"


def _is_ui(module: str) -> bool:
    parts = module.split(".")
    return (
        parts[0] == "imgui_bundle"
        or parts[:2] in (["editor_gui", "widgets"], ["editor_gui", "settings_window"])
        or (parts[:2] == ["editor_gui", "plugins"] and parts[3:4] == ["ui"])
    )


class _Imports(ast.NodeVisitor):
    """Collect runtime imports, including lazy imports and the else of TYPE_CHECKING."""

    def __init__(self, package: str) -> None:
        self.package = package
        self.imports: list[tuple[int, str]] = []

    def visit_If(self, node: ast.If) -> None:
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
        if not _is_ui(module):
            for alias in node.names:
                target = f"{module}.{alias.name}"
                if _is_ui(target):
                    self.imports.append((node.lineno, target))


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


def test_mcp_plugin_packages_defer_panels() -> None:
    """Importing a service runs its package initializer before the service module."""
    code = """
import sys
from importlib import import_module

for name in ("backups", "bus_diagram", "health", "keyring", "monitor"):
    package = f"editor_gui.plugins.{name}"
    import_module(package)
    assert package + ".plugin" not in sys.modules, package
"""
    subprocess.run([sys.executable, "-c", code], check=True, timeout=30)


def test_services_import_without_imgui() -> None:
    """Catch transitive UI imports, including those in package initializers."""
    services = sorted(
        path.parent.name for path in (_GUI / "plugins").glob("*/service.py")
    )
    code = """
import sys
from importlib import import_module

sys.modules["imgui_bundle"] = None
for name in sys.argv[1:]:
    import_module(f"editor_gui.plugins.{name}.service")

import editor_gui.plugins.connection.controller
import editor_gui.plugins.connection.session
import editor_gui.plugins.connection.settings_store
import editor_gui.plugins.signing.strings
import editor_gui.runtime.wiring
import editor_gui.signing_key
from editor_gui.concurrency import MainThreadExecutor
from editor_gui.web import wake_frame

wake_frame()
"""
    subprocess.run([sys.executable, "-c", code, *services], check=True, timeout=30)


def test_editor_imports() -> None:
    errors: list[str] = []
    unused = _EXCEPTIONS.copy()
    for path, layer in _editor_sources():
        importer = ".".join(path.relative_to(_SRC).with_suffix("").parts)
        visitor = _Imports(importer.rpartition(".")[0])
        visitor.visit(ast.parse(path.read_bytes(), filename=str(path)))
        for line, module in visitor.imports:
            if not _is_ui(module):
                continue
            if (importer, module) in _EXCEPTIONS:
                unused.discard((importer, module))
                continue
            errors.append(
                f"{path.relative_to(_ROOT)}:{line}: {module}: "
                f"{layer} must not import UI code. Move shared logic out of the UI."
            )

    assert not errors, "\n" + "\n".join(sorted(errors))
    assert not unused, f"Remove obsolete import exceptions: {unused}"


def test_runtime_edits_project_without_ui(tmp_path: Path) -> None:
    code = """
import sys
from pathlib import Path

sys.modules["imgui_bundle"] = None
from editor_gui.runtime import RuntimeHooks, build_runtime
from xknxeditor.prod import MasterData

master = MasterData(None)
runtime = build_runtime(Path("catalog.xknxcatalog"), RuntimeHooks(), master=master)
try:
    assert runtime.connection.master is master
    assert runtime.connection.load_master is None
    assert runtime.api.operations is runtime.operations
    assert runtime.api.main_thread is runtime.executor
    runtime.project.new(Path("home.xknx"))
    assert runtime.project.create_group_address("1/1/1", "Kitchen") is not None
    assert runtime.connection.project_device("1.1.1") is None
    runtime.api.notify("Saved")
    runtime.api.tell_refused("Busy")
    assert [r.event for r in runtime.log.get_records()][-2:] == ["Saved", "Busy"]
finally:
    runtime.close()
assert not runtime.project.is_open
assert not [m for m in sys.modules if m.startswith("editor_gui.") and
            (m.startswith("editor_gui.widgets") or "ui" in m.split("."))]
"""
    subprocess.run([sys.executable, "-c", code], cwd=tmp_path, check=True, timeout=30)
