"""Tools > Labels: what it remembers after a restart, and that no stored value stops the editor."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import pytest

from editor_gui.plugins.project.ui.label_settings import (
    LabelSettings,
    from_stored,
    load_label_settings,
    save_label_settings,
)
from xknxeditor.app import settings

_CHANGED = LabelSettings(
    fields=("ia", "location"),
    output="sheet",
    own_sheet=True,
    cols=4,
    rows=10,
    label_w_mm=48.5,
    label_h_mm=25.4,
    margin_top_mm=21.5,
    margin_left_mm=-1.5,
    gap_x_mm=0.5,
    gap_y_mm=1.0,
)


@pytest.fixture(autouse=True)
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(settings, "config_dir", lambda: tmp_path)
    return tmp_path


def test_without_a_file_there_are_the_defaults() -> None:
    assert load_label_settings() == LabelSettings()


def test_all_settings_are_stored() -> None:
    save_label_settings(_CHANGED)
    assert load_label_settings() == _CHANGED


def test_no_field_chosen_is_kept() -> None:
    save_label_settings(LabelSettings(fields=()))
    assert load_label_settings().fields == ()


def test_what_a_newer_version_stored_stays(folder: Path) -> None:
    file = folder / "labels.json"
    file.write_text(json.dumps({"paper": "letter"}), encoding="utf-8")
    load_label_settings()
    save_label_settings(_CHANGED)
    assert json.loads(file.read_text("utf-8"))["paper"] == "letter"
    assert load_label_settings() == _CHANGED


@pytest.mark.parametrize(
    ("name", "values"),
    [
        ("fields", ["ia", None, 3, {"ia": 1}, ["gone"], [3, None], [["ia"]]]),
        ("output", ["pdf", 1, None, ["csv"], {}]),
        ("own_sheet", ["yes", 1, None]),
        ("cols", [0, -3, 2.5, "4", None, True, 100_000, math.nan]),
        ("rows", [0, -3, 2.5, "4", None, True, 100_000, math.inf]),
        ("label_w_mm", [0, -48.5, "48", None, True, math.nan, math.inf, 1e9]),
        ("label_h_mm", [0, -25.4, [], None, True, math.nan, math.inf, 10**400]),
        ("margin_top_mm", ["", None, False, math.nan, -math.inf, 1e9]),
        ("margin_left_mm", ["", None, False, math.nan, -1e9]),
        ("gap_x_mm", ["", None, False, math.nan, 1e9]),
        ("gap_y_mm", ["", None, False, math.nan, 1e9]),
    ],
)
def test_a_value_without_sense_is_the_default_and_the_others_stay(
    folder: Path, name: str, values: list[Any]
) -> None:
    stored = _CHANGED.stored()
    default = getattr(LabelSettings(), name)
    for value in values:
        data = {**stored, name: value}
        (folder / "labels.json").write_text(json.dumps(data), encoding="utf-8")
        loaded = load_label_settings()
        assert getattr(loaded, name) == default, value
        assert loaded.stored() == {**stored, name: LabelSettings().stored()[name]}


def test_unknown_fields_are_left_out() -> None:
    assert from_stored({"fields": ["gone", "name", 3, "ia"]}).fields == ("ia", "name")


@pytest.mark.parametrize("content", ["", "{", "[]", "null", '"labels"'])
def test_a_damaged_file_gives_the_defaults(folder: Path, content: str) -> None:
    (folder / "labels.json").write_text(content, encoding="utf-8")
    assert load_label_settings() == LabelSettings()
