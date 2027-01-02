"""``scripts/check_packages.py`` finds built packages without their compiled translations."""

from __future__ import annotations

import runpy
import tarfile
import zipfile
from collections.abc import Callable
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[3] / "scripts/check_packages.py"
_missing: Callable[[Path], list[str]] = runpy.run_path(str(_SCRIPT))["missing"]


def _build(folder: Path, names: list[str]) -> None:
    """A wheel and a source distribution with these files."""
    file = folder / "file"
    file.touch()
    with (
        zipfile.ZipFile(folder / "shop-1.whl", "w") as wheel,
        tarfile.open(folder / "shop-1.tar.gz", "w:gz") as source,
    ):
        for name in names:
            wheel.write(file, name)
            source.add(file, f"shop-1/{name}")


@pytest.mark.parametrize("compiled", [True, False])
def test_every_translation_has_to_be_compiled(tmp_path: Path, compiled: bool) -> None:
    de, fr = "locales/de/LC_MESSAGES/shop", "locales/fr/LC_MESSAGES/shop"
    _build(tmp_path, [f"{de}.po", f"{de}.mo", f"{fr}.po", *([f"{fr}.mo"] * compiled)])
    assert _missing(tmp_path) == (
        [] if compiled else [f"shop-1.tar.gz: shop-1/{fr}.mo", f"shop-1.whl: {fr}.mo"]
    )


def test_the_build_hooks_are_the_same() -> None:
    root = _SCRIPT.parents[1]
    hooks = {
        package: (root / package / "hatch_build.py").read_text("utf-8")
        for package in (
            "apps/editor-gui",
            "packages/config-app-host",
            "packages/gira-x1",
            "packages/home-assistant",
            "packages/vendor",
        )
    }
    assert len(set(hooks.values())) == 1
