"""Which actions of the i-bus Tool devices ask before they run."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from xknxeditor.vendor.ibus import families
from xknxeditor.vendor.ibus.model import Action, Table

# What each of them overwrites, as its question says.
_OVERWRITES = {
    "swap": "old address of the selected one",
    "artificial_light_calibration": "replaces the stored calibration",
    "daylight_calibration": "replaces the stored calibration",
}
# The modules with a scene to store.
_SCENES = {
    "aax": "parameters of the project keep the old one",
    "jra": "replaces what is stored for the scene",
    "ngfc": "replaces what is stored for the scene",
    "sahs": "replaces what is stored for the scene",
}


def _actions() -> Iterator[tuple[str, Action]]:
    for family in families():
        for example in family.examples():
            for page in example.pages():
                name = family.__name__.rpartition(".")[2]
                for action in page.actions:
                    yield name, action
                for block in page.blocks:
                    if isinstance(block, Table):
                        for action in block.actions:
                            yield name, action


@pytest.mark.parametrize("key", _OVERWRITES)
def test_a_question_says_what_is_overwritten(key: str) -> None:
    found = [action for _, action in _actions() if action.key == key]
    assert found and all(_OVERWRITES[key] in a.confirm for a in found)


def test_storing_a_scene_asks_on_every_device() -> None:
    found = [(name, a) for name, a in _actions() if a.key == "store_scene"]
    assert {name for name, _ in found} == set(_SCENES)
    assert all(_SCENES[name] in action.confirm for name, action in found)


def test_what_only_switches_or_can_be_set_back_does_not_ask() -> None:
    asked = {
        action.key
        for _, action in _actions()
        if action.confirm
        and action.key
        in {
            "switch_on",
            "recall_scene",
            "identify_ecg",
            "add_to_group",
            "remove_from_group",
            "enable_calibration",
            "disable_calibration",
            "write_setpoint",
            "write_daylight_factor",
        }
    }
    assert not asked
