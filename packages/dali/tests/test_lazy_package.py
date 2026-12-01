"""Importing ``xknxeditor.dali`` loads a submodule only when one of its names is used."""

from __future__ import annotations

import json
import subprocess
import sys

import pytest

import xknxeditor.dali as dali
from xknxeditor.dali.commissioning import MdtDaliCommissioner
from xknxeditor.dali.connection import MdtDaliConnection
from xknxeditor.dali.siemens import scan_n141_03


def _loaded_after(code: str) -> list[str]:
    probe = (
        "import json, sys\n"
        f"{code}\n"
        "print(json.dumps(sorted(m for m in sys.modules if m.startswith('xknxeditor.dali'))))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", probe],
        capture_output=True,
        text=True,
        check=True,
        timeout=120,
    )
    return json.loads(result.stdout.strip().splitlines()[-1])


def test_profiles_load_without_the_commissioning_code() -> None:
    loaded = _loaded_after("from xknxeditor.dali.profiles import is_dali_dca_app")
    assert loaded == ["xknxeditor.dali", "xknxeditor.dali.profiles"]


def test_a_name_loads_its_module_on_first_use() -> None:
    loaded = _loaded_after("from xknxeditor.dali import DaliBusState")
    assert "xknxeditor.dali.model" in loaded
    assert "xknxeditor.dali.commissioning" not in loaded


def test_every_exported_name_resolves() -> None:
    for name in dali.__all__:
        assert getattr(dali, name) is not None, name


def test_neutral_aliases_name_the_mdt_classes() -> None:
    assert dali.DaliCommissioner is MdtDaliCommissioner
    assert dali.DaliConnection is MdtDaliConnection
    assert dali.scan_n141_03 is scan_n141_03


def test_an_unknown_name_raises_attribute_error() -> None:
    with pytest.raises(AttributeError, match="no_such_name"):
        _ = dali.no_such_name  # pyright: ignore[reportAttributeAccessIssue]
