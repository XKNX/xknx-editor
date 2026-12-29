"""Each package declares the packages of this repository and the xknx it imports: in the shared
development environment a missing one is not noticed."""

import re
import tomllib
from pathlib import Path
from typing import Any

import pytest

_ROOT = Path(__file__).resolve().parents[3]
_PACKAGES = sorted(
    path.parent
    for folder in ("packages", "apps")
    for path in _ROOT.glob(f"{folder}/*/pyproject.toml")
)
_IMPORT = re.compile(
    r"^\s*(?:from|import)\s+(xknxeditor\.\w+|editor_\w+|xknx)\b", re.MULTILINE
)


def _project(package: Path) -> dict[str, Any]:
    config = tomllib.loads((package / "pyproject.toml").read_text(encoding="utf-8"))
    return config["project"]


def _names() -> dict[str, str]:
    """The name of the package that has each module: ``xknxeditor.app`` -> ``xknx-editor-app``."""
    names = {"xknx": "xknx"}
    for package in _PACKAGES:
        for path in (package / "src").glob("*/"):
            modules = path.glob("*/") if path.name == "xknxeditor" else [path]
            for module in modules:
                dotted = ".".join(module.relative_to(package / "src").parts)
                names[dotted] = _project(package)["name"]
    return names


def _imported(package: Path) -> set[str]:
    names = _names()
    found: set[str] = set()
    for path in (package / "src").rglob("*.py"):
        parts = path.relative_to(package).parts
        # The generated bindings only import each other.
        if {"tests", "files", "intermediate"} & set(parts):
            continue
        for module in _IMPORT.findall(path.read_text(encoding="utf-8")):
            if module in names:
                found.add(names[module])
    return found


@pytest.mark.parametrize("package", _PACKAGES, ids=lambda path: path.name)
def test_imported_packages_are_declared(package: Path) -> None:
    project = _project(package)
    declared = {
        re.split(r"[^\w-]", dependency, maxsplit=1)[0]
        for dependency in project["dependencies"]
    }
    assert _imported(package) - declared - {project["name"]} == set()


def test_every_package_is_found() -> None:
    assert {
        "xknx-editor-app",
        "xknx-editor-mcp",
        "xknxeditor-gui",
        "xknxeditor-home-assistant",
    } <= set(_names().values())


def test_coverage_measures_every_package() -> None:
    config = tomllib.loads((_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    measured = set(config["tool"]["coverage"]["run"]["source"])
    expected = {f"{path.relative_to(_ROOT).as_posix()}/src" for path in _PACKAGES}
    assert expected <= measured
