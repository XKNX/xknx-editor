"""``xknxeditor.proj`` and ``xknxeditor.proj.core`` load the .knxproj importer on first use."""

from __future__ import annotations

import subprocess
import sys

import pytest

import xknxeditor.proj as proj
import xknxeditor.proj.core as core
from xknxeditor.proj.core import knxproj_import


def test_importing_the_packages_leaves_the_importer_unloaded() -> None:
    probe = (
        "import sys\n"
        "import xknxeditor.proj, xknxeditor.proj.core\n"
        "print('xknxeditor.proj.core.knxproj_import' in sys.modules)\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", probe],
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )
    assert result.stdout.strip().splitlines()[-1] == "False"


def test_import_knxproj_is_the_importer_itself() -> None:
    # The same function, not a wrapper: a new parameter reaches callers without a second copy.
    assert core.import_knxproj is knxproj_import.import_knxproj
    assert proj.import_knxproj is knxproj_import.import_knxproj


@pytest.mark.parametrize("module", [proj, core])
def test_an_unknown_name_raises_attribute_error(module: object) -> None:
    with pytest.raises(AttributeError, match="no_such_name"):
        _ = module.no_such_name  # pyright: ignore[reportAttributeAccessIssue]
