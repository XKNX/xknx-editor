"""Each package declares the packages of this repository and the xknx it imports: in the shared
development environment a missing one is not noticed."""

import re
import tomllib
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[3]
_PACKAGES = sorted(path.parent for path in _ROOT.glob("packages/*/pyproject.toml"))
_IMPORT = re.compile(
    r"^\s*(?:from|import)\s+(?:xknxeditor\.(\w+)|(xknx)\b)", re.MULTILINE
)


def _imported(package: Path) -> set[str]:
    found: set[str] = set()
    for path in (package / "src").rglob("*.py"):
        parts = path.relative_to(package).parts
        # The generated bindings only import each other.
        if {"tests", "files", "intermediate"} & set(parts):
            continue
        for part, xknx in _IMPORT.findall(path.read_text(encoding="utf-8")):
            found.add(xknx or f"xknxeditor-{part}")
    return found


@pytest.mark.parametrize(
    "package", [*_PACKAGES, _ROOT / "apps/editor-gui"], ids=lambda path: path.name
)
def test_imported_packages_are_declared(package: Path) -> None:
    project = tomllib.loads((package / "pyproject.toml").read_text(encoding="utf-8"))[
        "project"
    ]
    declared = {
        re.split(r"[^\w-]", dependency, maxsplit=1)[0]
        for dependency in project["dependencies"]
    }
    assert _imported(package) - declared - {project["name"]} == set()


def test_coverage_measures_every_package() -> None:
    config = tomllib.loads((_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    measured = set(config["tool"]["coverage"]["run"]["source"])
    assert {f"packages/{path.name}/src" for path in _PACKAGES} <= measured
