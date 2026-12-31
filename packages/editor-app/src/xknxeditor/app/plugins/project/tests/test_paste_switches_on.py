"""One paste of a configuration brings every value the device takes, in whatever order they come:
also those of parameters that only another pasted value switches on."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from xknxeditor.app.device import Device
from xknxeditor.app.native_pages import NativeConfirmationRequired
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService

from .several_devices_support import devices_state, reopened_state
from .switching_application_support import (
    CHANNELS,
    COUNT,
    COUNTER,
    FIRST,
    ON_PAGE,
    PAGE,
    RIVALS,
    SECOND,
    STEPS,
    TWINS,
    detail,
    function,
    switching_app,
)

_CHANNELS = {
    COUNT: str(CHANNELS),
    **{function(n): str(n) for n in range(1, CHANNELS + 1)},
    **{detail(n): str(20 + n) for n in range(1, CHANNELS + 1)},
}


@pytest.fixture
def proj(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[ProjectService]:
    service = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    service.set_logger(Logger(LogService(), "project"))
    service.new(tmp_path / "p.xknx")
    app = switching_app()
    monkeypatch.setattr(service, "_resolve_app", lambda *_args: app)
    monkeypatch.setattr(service, "_application_source", lambda *_args: None)
    yield service
    service.close()


def _device(proj: ProjectService, node_id: int) -> Device:
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    return device


def _add(proj: ProjectService, values: dict[str, str] | None = None) -> int:
    """A device with these values, as an imported project can have them: not all are shown."""
    node_id = proj.add_device("P-1", "HP-1", "Device", proj._resolve_app("", ""))
    assert node_id is not None
    for edit in (values or {}).items():
        proj.edit_params(_device(proj, node_id), [edit], mode="raw")
    return node_id


def _paste(
    proj: ProjectService,
    target: int,
    values: dict[str, str],
    *,
    backwards: bool = False,
) -> int:
    """Paste the configuration of a device with ``values``, given in this order or backwards.
    Returns how many values were changed."""
    clip = proj.copy_device_config(_add(proj, values))
    assert clip is not None
    assert dict(clip.params) == values
    order = list(reversed(values)) if backwards else list(values)
    clip = replace(clip, params=[(ref, values[ref]) for ref in order])
    done, changed, _links = proj.paste_device_config(target, clip)
    assert done
    return changed


def _values(proj: ProjectService, node_id: int, refs: Any) -> dict[str, str | None]:
    device = _device(proj, node_id)
    return {ref: device.get_param_value(ref) for ref in refs}


def _count_passes(proj: ProjectService, monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Gets how many values each edit of a paste is given."""
    passes: list[int] = []
    edit = proj.edit_params

    def counted(device: Device, edits: Any, **options: Any) -> Any:
        if options.get("skip_invalid"):
            passes.append(len(edits))
        return edit(device, edits, **options)

    monkeypatch.setattr(proj, "edit_params", counted)
    return passes


@pytest.mark.parametrize("backwards", [False, True])
@pytest.mark.parametrize(
    "values",
    [
        _CHANNELS,
        dict.fromkeys(STEPS, "1"),
        {PAGE: "1", ON_PAGE: "7"},
        {**_CHANNELS, **dict.fromkeys(STEPS, "1"), PAGE: "1", ON_PAGE: "7"},
    ],
    ids=["channels", "one after another", "page of a group object", "all"],
)
def test_one_paste_brings_every_value(
    proj: ProjectService, values: dict[str, str], backwards: bool
) -> None:
    target = _add(proj)
    assert _paste(proj, target, values, backwards=backwards) == len(values)
    assert _values(proj, target, values) == values
    assert _paste(proj, target, values, backwards=backwards) == 0
    assert _values(proj, target, values) == values
    state = devices_state(proj)
    assert reopened_state(proj) == state


def test_it_is_one_undo_step(proj: ProjectService) -> None:
    target = _add(proj)
    clip = proj.copy_device_config(_add(proj, _CHANNELS))
    assert clip is not None
    clip = replace(clip, params=clip.params[::-1])
    before, entries = devices_state(proj), len(proj.history())
    assert proj.paste_device_config(target, clip)[0]
    after = devices_state(proj)
    assert len(proj.history()) == entries + 1
    assert proj.undo()
    assert devices_state(proj) == before
    assert proj.redo()
    assert devices_state(proj) == after


def test_what_the_device_rejects_is_left_out(proj: ProjectService) -> None:
    target = _add(proj)
    # The function takes at most 100, and the last step is not reached without the one before.
    refused = {function(2): "101", STEPS[2]: "1"}
    taken = {COUNT: "3", function(3): "3", detail(3): "23", STEPS[0]: "1"}
    assert _paste(proj, target, taken | refused, backwards=True) == len(taken)
    assert _values(proj, target, taken) == taken
    assert _values(proj, target, refused) == dict.fromkeys(refused, "0")


def test_two_values_that_hide_each_other(proj: ProjectService) -> None:
    """Only one can be set, and the paste ends: the first to come."""
    target = _add(proj)
    values = dict.fromkeys(RIVALS, "1")
    assert _paste(proj, target, values) == 1
    kept = {RIVALS[0]: "1", RIVALS[1]: "0"}
    assert _values(proj, target, RIVALS) == kept
    assert _paste(proj, target, values) == 0
    assert _values(proj, target, RIVALS) == kept


def test_two_values_that_take_each_other_back(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It ends with the value set last, and pasting again leaves it."""
    target = _add(proj)
    values = {TWINS[0]: "1", TWINS[1]: "2"}
    passes = _count_passes(proj, monkeypatch)
    _paste(proj, target, values)
    assert len(passes) <= 3
    assert _values(proj, target, TWINS) == dict.fromkeys(TWINS, "2")
    assert _paste(proj, target, values) == 0
    assert _values(proj, target, TWINS) == dict.fromkeys(TWINS, "2")


def test_a_calculation_that_goes_on_counting_ends(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = _add(proj)
    passes = _count_passes(proj, monkeypatch)
    # The counter does not take its value, so no pass ends with values that were there before.
    _paste(proj, target, {FIRST: "1", SECOND: "2", COUNTER: "101"})
    assert 1 < len(passes) < 12


def test_a_value_another_one_takes_back_is_set_again(proj: ProjectService) -> None:
    """The target has the value already, until a calculation of the other one changes it."""
    values = {COUNTER: "5", FIRST: "1"}
    target = _add(proj, {COUNTER: "5"})
    assert _paste(proj, target, values) == 1
    assert _values(proj, target, values) == values


def test_nothing_is_set_twice_when_all_was_shown(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Also with values left that belong to what is switched off."""
    target = _add(proj)
    passes = _count_passes(proj, monkeypatch)
    _paste(proj, target, {COUNT: "2", function(2): "4", detail(1): "5", STEPS[1]: "1"})
    assert len(passes) == 1


def test_a_question_in_a_later_pass_ends_the_paste(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The values set before stay, as nobody can be asked."""
    target = _add(proj)
    edit = proj.edit_params
    asked: list[int] = []

    def asking(device: Device, edits: Any, **options: Any) -> Any:
        if options.get("skip_invalid"):
            asked.append(len(edits))
            if len(asked) > 1:
                raise NativeConfirmationRequired("Delete?")
        return edit(device, edits, **options)

    monkeypatch.setattr(proj, "edit_params", asking)
    assert _paste(proj, target, dict.fromkeys(STEPS, "1"), backwards=True) == 1
    assert len(asked) == 2
    assert list(_values(proj, target, STEPS).values()) == ["1", "0", "0", "0"]
