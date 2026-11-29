"""The scheduled check of Home Assistant's xknxproject pins (``scripts/check_ha_xknxproject.py``),
without the network."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from editor_gui.plugins.home_assistant.xknxproject_formats import SUPPORTED_VERSIONS


def _script() -> ModuleType:
    path = Path(__file__).resolve().parents[3] / "scripts/check_ha_xknxproject.py"
    spec = importlib.util.spec_from_file_location("check_ha_xknxproject", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


script = _script()


def _manifest(*requirements: str) -> dict[str, Any]:
    return {"domain": "knx", "requirements": list(requirements)}


def test_the_supported_versions_are_read_without_importing_the_editor() -> None:
    assert script.supported_versions() == SUPPORTED_VERSIONS


def test_a_plain_assignment_is_read_too(tmp_path: Path) -> None:
    formats = tmp_path / "formats.py"
    formats.write_text('OTHER = 1\nSUPPORTED_VERSIONS = ["3.9"]\n', encoding="utf-8")
    assert script.supported_versions(formats) == ("3.9",)
    formats.write_text("OTHER = 1\n", encoding="utf-8")
    with pytest.raises(LookupError):
        script.supported_versions(formats)


def test_the_pin_of_the_manifest() -> None:
    manifest = _manifest("xknx==3.15.0", "xknxproject==3.12.0", "knx-frontend==2026.11")
    assert script.pinned_version(manifest) == "3.12.0"
    assert script.pinned_version(_manifest("xknxproject>=3.12")) is None
    assert script.pinned_version({}) is None


def test_supported_pins_pass_and_others_fail() -> None:
    manifests = {
        "dev": _manifest("xknxproject==3.13.0"),
        "rc": _manifest("xknxproject==3.12.0"),
        "master": None,
        "old": _manifest("xknx==3.15.0"),
    }
    found, failures = script.check(
        ("3.11", "3.12"), manifests.__getitem__, ("dev", "rc", "master", "old")
    )
    assert found == [
        "dev: xknxproject 3.13.0",
        "rc: xknxproject 3.12.0",
        "master: no KNX manifest (branch missing), skipped",
    ]
    assert len(failures) == 2
    assert failures[0].startswith(
        "Home Assistant dev pins xknxproject 3.13.0, which the editor cannot write"
    )
    assert "(supported: 3.11, 3.12)" in failures[0]
    assert failures[1].startswith("old: the KNX manifest has no xknxproject== pin")


def test_the_exit_code_and_the_annotations(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pins = {"dev": "3.12.0", "rc": "3.12.0", "master": "3.12.0"}
    monkeypatch.setattr(
        script, "fetch_manifest", lambda b: _manifest(f"xknxproject=={pins[b]}")
    )
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert script.main() == 0
    pins["dev"] = "4.0.0"
    assert script.main() == 1
    assert (
        "::error::Home Assistant dev pins xknxproject 4.0.0" in capsys.readouterr().out
    )
