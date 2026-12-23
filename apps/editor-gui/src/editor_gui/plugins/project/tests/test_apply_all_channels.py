"""With "Apply Changes to All Channels" (#469), a parameter edit is made in every other channel
with the same parameter too, as one undo step, so one undo takes it back in all of them. The user is
told in how many channels it was made and which ones it left out."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from editor_gui.device import Device
from editor_gui.native_pages import NativeConfirmationRequired
from editor_gui.plugins.base import Logger
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.service import ParamMode, ProjectService
from editor_gui.plugins.project.strings import S
from xknxeditor.prod.parser_v2.calculation import ChangeSet

_PROG = "M-0008_A-7072-21-5CC3-O000A_MD-1"
# "Use disabling function" (a checkbox) of the two channels, M-100 and M-200.
_FIRST = f"{_PROG}_M-100_MI-1_P-135_R-136"
_SECOND = f"{_PROG}_M-200_MI-1_P-135_R-136"
# "Debounce time" (a number) of the two channels.
_DEBOUNCE = f"{_PROG}_M-100_MI-1_UP-35_R-137"
_DEBOUNCE_SECOND = f"{_PROG}_M-200_MI-1_UP-35_R-137"
# "Function" of the second channel, and "When pressed" of both for "Switching".
_FUNCTION_SECOND = f"{_PROG}_M-200_MI-1_P-2_R-2"
_PRESSED = f"{_PROG}_M-100_MI-1_UP-3_R-6"
_PRESSED_SECOND = f"{_PROG}_M-200_MI-1_UP-3_R-6"
_FORCED_SECOND = f"{_PROG}_M-200_MI-1_UP-151_R-1002"  # with "Forced position"


def _fixture() -> Path:
    for parent in Path(__file__).resolve().parents:
        candidate = (
            parent / "packages" / "prod" / "tests" / "fixtures"
        ) / "gira_2gang_button_interface.knxprod"
        if candidate.exists():
            return candidate
    raise FileNotFoundError("gira_2gang_button_interface.knxprod not found")


@pytest.fixture
def project(tmp_path: Path) -> tuple[ProjectService, int]:
    catalog = CatalogService(tmp_path / "c.xknxcatalog")
    catalog.import_knxprod(_fixture())
    service = ProjectService(catalog)
    service.set_logger(Logger(LogService(), "project"))
    service.new(tmp_path / "p.xknx")
    product = catalog.get_products()[0]
    device_id = service.add_device(
        product.product_ref_id,
        product.hardware2program_ref_id,
        "Gira",
        catalog.get_application(product.application_id),
    )
    assert device_id is not None
    return service, device_id


def _value(service: ProjectService, device_id: int, ref_id: str) -> str | None:
    device = service.find_device_by_node_id(device_id)
    assert device is not None
    return device.get_param_value(ref_id)


def _applied(
    service: ProjectService, device: Device, ref_id: str, value: str
) -> list[str]:
    edit = service.set_param_in_channels(device, ref_id, value)
    assert edit is not None
    return edit.applied


def test_the_edit_is_made_in_every_channel_as_one_undo_step(
    project: tuple[ProjectService, int],
) -> None:
    service, device_id = project
    device = service.find_device_by_node_id(device_id)
    assert device is not None

    assert _applied(service, device, _FIRST, "1") == [_SECOND]
    assert _value(service, device_id, _FIRST) == "1"
    assert _value(service, device_id, _SECOND) == "1"

    assert service.undo()
    assert _value(service, device_id, _FIRST) == "0"
    assert _value(service, device_id, _SECOND) == "0"


def test_a_rejected_value_changes_no_channel(
    project: tuple[ProjectService, int],
) -> None:
    service, device_id = project
    device = service.find_device_by_node_id(device_id)
    assert device is not None
    before = _value(service, device_id, _DEBOUNCE_SECOND)

    with pytest.raises(ValueError):
        service.set_param_in_channels(device, _DEBOUNCE, "not a number")
    assert _value(service, device_id, _DEBOUNCE_SECOND) == before


def test_rejected_peer_keeps_its_field_feedback(
    project: tuple[ProjectService, int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, device_id = project
    device = service.find_device_by_node_id(device_id)
    assert device is not None
    original = service.edit_params

    def reject_peer(
        current: Device, edits: list[tuple[str, str]], *, mode: ParamMode
    ) -> ChangeSet:
        if edits == [(_SECOND, "1")]:
            raise ValueError("This channel refuses the value")
        return original(current, edits, mode=mode)

    monkeypatch.setattr(service, "edit_params", reject_peer)
    edit = service.set_param_in_channels(device, _FIRST, "1")
    assert edit is not None
    assert edit.applied == []
    assert edit.left_out == ["Channel 2 (...)"]
    assert _value(service, device_id, _FIRST) == "1"
    assert _value(service, device_id, _SECOND) == "0"
    current = service.find_device_by_node_id(device_id)
    assert current is not None
    assert current.param_inputs[_SECOND] == "1"
    assert service.param_error(device_id, _SECOND) == "This channel refuses the value"


def test_rejected_inputs_are_submitted_again_once_after_all_channels(
    project: tuple[ProjectService, int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, device_id = project
    device = service.find_device_by_node_id(device_id)
    assert device is not None
    with pytest.raises(ValueError):
        service.set_param(device, _DEBOUNCE, "not a number")
    submitted: list[tuple[str, str]] = []
    original = service.edit_params

    def edit(
        current: Device, edits: list[tuple[str, str]], *, mode: ParamMode
    ) -> ChangeSet:
        submitted.extend(edits)
        return original(current, edits, mode=mode)

    monkeypatch.setattr(service, "edit_params", edit)
    assert _applied(service, device, _FIRST, "1") == [_SECOND]
    assert submitted == [(_FIRST, "1"), (_SECOND, "1"), (_DEBOUNCE, "not a number")]
    assert service.undo()
    assert _value(service, device_id, _FIRST) == "0"
    assert _value(service, device_id, _SECOND) == "0"


def test_confirmation_required_by_peer_reverts_primary_edit(
    project: tuple[ProjectService, int],
) -> None:
    service, device_id = project
    device = service.find_device_by_node_id(device_id)
    assert device is not None

    def confirm_peer(current: Device, target: str, requested: str) -> None:
        assert target == _SECOND
        assert requested == "1"
        assert current.get_param_value(_FIRST) == "1"
        raise NativeConfirmationRequired("Review removed associations")

    with pytest.raises(NativeConfirmationRequired, match="Review removed associations"):
        service.edit_param_in_channels(
            device, _FIRST, "1", service.set_param, confirm_peer
        )

    assert _value(service, device_id, _FIRST) == "0"
    assert _value(service, device_id, _SECOND) == "0"


def _forced_position_in_channel_2(service: ProjectService, device_id: int) -> Device:
    device = service.find_device_by_node_id(device_id)
    assert device is not None
    service.set_param(device, _FUNCTION_SECOND, "7")
    device = service.find_device_by_node_id(device_id)
    assert device is not None
    return device


def test_a_channel_with_another_function_keeps_its_own_parameters(
    project: tuple[ProjectService, int],
) -> None:
    service, device_id = project
    device = _forced_position_in_channel_2(service, device_id)

    edit = service.set_param_in_channels(device, _PRESSED, "2")  # OFF
    assert edit is not None
    assert (edit.applied, edit.left_out) == ([], ["Channel 2 (...)"])
    assert _value(service, device_id, _PRESSED) == "2"
    assert _value(service, device_id, _FORCED_SECOND) == "1"  # Forcing active, ON

    # What both functions have is set in both, in one undo step.
    device = service.find_device_by_node_id(device_id)
    assert device is not None
    assert _applied(service, device, _FIRST, "1") == [_SECOND]
    assert service.undo()
    assert _value(service, device_id, _FIRST) == "0"
    assert _value(service, device_id, _SECOND) == "0"


def test_the_user_is_told_which_channels_were_changed(
    project: tuple[ProjectService, int],
) -> None:
    service, device_id = project
    device = service.find_device_by_node_id(device_id)
    assert device is not None
    shown: list[tuple[str, str]] = []
    plugin: Any = ProjectPlugin.__new__(ProjectPlugin)
    plugin._api = SimpleNamespace(
        project=service,
        log=LogService(),
        notify=lambda text: shown.append(("done", text)),
        tell_refused=lambda text: shown.append(("warning", text)),
    )

    plugin._handle_param_change_channels(device, _FIRST, "1")
    device = _forced_position_in_channel_2(service, device_id)
    plugin._handle_param_change_channels(device, _PRESSED, "2")
    device = service.find_device_by_node_id(device_id)
    general = f"{_PROG.removesuffix('_MD-1')}_P-99_R-110"  # "Logic functions"
    plugin._handle_param_change_channels(device, general, "1")
    assert shown == [
        ("done", "Also changed in 1 other channel"),
        ("warning", "Not changed in 1 channel: Channel 2 (...)"),
        ("done", "No matching parameter found in other channels"),
    ]


def test_the_message_counts_the_changed_and_the_left_out_channels() -> None:
    assert S.CHANNEL_EDIT_RESULT(3, ["Channel B", "Channel D"]) == (
        "Also changed in 3 other channels\n"
        "Not changed in 2 channels: Channel B, Channel D"
    )
