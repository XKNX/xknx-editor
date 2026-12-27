"""With "Apply changes to all channels" (#469), a parameter edit is made in every other channel
with the same parameter too, as one undo step, so one undo takes it back in all of them. The user is
told in how many channels it was made and which ones it left out."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from editor_gui.plugins.project.plugin import ProjectPlugin
from editor_gui.plugins.project.tests.apply_all_channels_support import (
    _DEBOUNCE,
    _FUNCTION_SECOND,
    _PROG,
)
from xknxeditor.app.device import Device
from xknxeditor.app.native_pages import NativeConfirmationRequired
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.service import (
    ChannelEdit,
    ParamMode,
    ProjectService,
)
from xknxeditor.namespaces.intermediate.access_t import Access
from xknxeditor.prod.parser_v2.calculation import ChangeSet
from xknxeditor.prod.parser_v2.dynamic import DynamicUI
from xknxeditor.prod.parser_v2.ui import UiNode, UiParameter, UiParameterBlock, UiTab
from xknxeditor.prod.parser_v2.ui.channel_parameters import flatten_parameters

# "Use disabling function" (a checkbox) of the two channels, M-100 and M-200.
_FIRST = f"{_PROG}_M-100_MI-1_P-135_R-136"
_SECOND = f"{_PROG}_M-200_MI-1_P-135_R-136"
# "Debounce time" (a number) of the two channels.
_DEBOUNCE_SECOND = f"{_PROG}_M-200_MI-1_UP-35_R-137"
# "Function" of the second channel, and "When pressed" of both for "Switching".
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

    checked: list[tuple[str, str]] = []
    check = Device.check_param_value

    def check_again(current: Device, ref_id: str, value: str) -> None:
        checked.append((ref_id, value))
        # After all channels, not between them.
        assert submitted == [(_FIRST, "1"), (_SECOND, "1")]
        check(current, ref_id, value)

    monkeypatch.setattr(service, "edit_params", edit)
    monkeypatch.setattr(Device, "check_param_value", check_again)
    assert _applied(service, device, _FIRST, "1") == [_SECOND]
    # Still rejected, which shows without the edit.
    assert checked == [(_DEBOUNCE, "not a number")]
    assert submitted == [(_FIRST, "1"), (_SECOND, "1")]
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


_ABB = "M-0002_A-A066-14-550B_"
# "DOWN time" of the four channels of a shutter actuator.
_DOWN_TIME = [f"{_ABB}{ref}" for ref in ("P-59_R-250", "P-630_R-630")] + [
    f"{_ABB}P-{n}_R-{n}" for n in (1148, 1666)
]


@pytest.fixture
def four_channels(tmp_path: Path) -> Iterator[tuple[ProjectService, int]]:
    knxproj = _fixture().parents[3] / "proj/tests/fixtures"
    service = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    service.set_logger(Logger(LogService(), "project"))
    service.import_knxproj(
        knxproj / "xknx_test_project_no_password.knxproj", tmp_path / "p.xknx"
    )
    (device_id,) = (
        d.node_id for d in service.devices if d.app and d.app.id == _ABB.rstrip("_")
    )
    yield service, device_id
    service.close()


def _record_edits(
    service: ProjectService, monkeypatch: pytest.MonkeyPatch, refused: str | None = None
) -> list[list[str]]:
    """The parameters of each edit made; ``refused`` does not take a value."""
    made: list[list[str]] = []
    original = service.edit_params

    def edit(device: Device, edits: list[tuple[str, str]], **options: Any) -> ChangeSet:
        made.append([ref_id for ref_id, _ in edits])
        if refused in made[-1]:
            raise ValueError("This channel refuses the value")
        return original(device, edits, **options)

    monkeypatch.setattr(service, "edit_params", edit)
    return made


def test_all_other_channels_are_edited_together(
    four_channels: tuple[ProjectService, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Each edit evaluates and builds the device again, seconds for many channels.
    service, device_id = four_channels
    device = service.find_device_by_node_id(device_id)
    assert device is not None
    # The second channel has the value already, and a rejected input in its field.
    service.set_param(device, _DOWN_TIME[1], "77")
    device = service.find_device_by_node_id(device_id)
    assert device is not None
    before = [_value(service, device_id, ref) for ref in _DOWN_TIME]
    steps = len(service.history())
    device.param_errors[_DOWN_TIME[1]] = "Rejected before"
    device.param_inputs[_DOWN_TIME[1]] = "x"
    made = _record_edits(service, monkeypatch)
    together: list[bool] = []
    evaluate = DynamicUI.edit_parameters

    def record(self: DynamicUI, edits: Any, **options: Any) -> ChangeSet:
        together.append(options.get("together", False))
        return evaluate(self, edits, **options)

    monkeypatch.setattr(DynamicUI, "edit_parameters", record)

    assert _applied(service, device, _DOWN_TIME[0], "77") == _DOWN_TIME[1:]
    assert made == [[_DOWN_TIME[0]], _DOWN_TIME[1:]]
    assert together == [False, True]
    assert [_value(service, device_id, ref) for ref in _DOWN_TIME] == ["77"] * 4
    assert service.param_error(device_id, _DOWN_TIME[1]) is None

    assert len(service.history()) == steps + 1
    assert service.undo()
    assert [_value(service, device_id, ref) for ref in _DOWN_TIME] == before
    assert service.redo()
    assert [_value(service, device_id, ref) for ref in _DOWN_TIME] == ["77"] * 4


@pytest.mark.parametrize("together", [True, False])
def test_the_links_lost_in_the_other_channels_are_told(
    four_channels: tuple[ProjectService, int],
    monkeypatch: pytest.MonkeyPatch,
    together: bool,
) -> None:
    service, device_id = four_channels
    # A setting of channel D that shows a group object of the channel with "0" and hides it with
    # "1", and that object; the others are the objects of the channels A to C.
    setting, own = f"{_ABB}P-1870_R-1870", f"{_ABB}O-129_R-1604"
    others = {f"{_ABB}O-{o}" for o in ("39_R-61", "69_R-1460", "99_R-1532")}

    def set_everywhere(value: str) -> ChannelEdit[None]:
        device = service.find_device_by_node_id(device_id)
        assert device is not None
        edit = service.set_param_in_channels(device, setting, value)
        assert edit is not None and len(edit.applied) == 3
        return edit

    assert set_everywhere("0").lost_links == []
    device = service.find_device_by_node_id(device_id)
    assert device is not None
    linked: dict[str, int] = {}
    for co in device.com_objects:
        if co.id in {own, *others}:
            assert co.db_id is not None
            group = service.create_group_address()
            assert group is not None
            assert service.link_com_object_to_ga(co.db_id, group, is_sending=True)
            linked[co.id] = group
    assert linked.keys() == {own, *others}
    if not together:
        monkeypatch.setattr(service, "_edit_peers_together", lambda *_: False)

    lost = set_everywhere("1").lost_links
    assert {link["com_object_ref_id"]: link["group_address_id"] for link in lost} == {
        ref_id: linked[ref_id] for ref_id in others
    }
    assert len(lost) == 3


def test_when_one_channel_refuses_the_others_still_take_the_value(
    four_channels: tuple[ProjectService, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, device_id = four_channels
    device = service.find_device_by_node_id(device_id)
    assert device is not None
    refusing = _DOWN_TIME[2]
    before = _value(service, device_id, refusing)
    made = _record_edits(service, monkeypatch, refused=refusing)

    edit = service.set_param_in_channels(device, _DOWN_TIME[0], "77")
    assert edit is not None
    assert edit.applied == [_DOWN_TIME[1], _DOWN_TIME[3]]
    assert edit.left_out == ["C: Drive"]
    assert made[:5] == [
        [_DOWN_TIME[0]],
        _DOWN_TIME[1:],
        *([ref] for ref in _DOWN_TIME[1:]),
    ]
    assert _value(service, device_id, refusing) == before
    assert _value(service, device_id, _DOWN_TIME[3]) == "77"
    assert service.param_error(device_id, refusing) == "This channel refuses the value"


def test_a_channel_that_became_read_only_is_not_written(
    four_channels: tuple[ProjectService, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, device_id = four_channels
    device = service.find_device_by_node_id(device_id)
    assert device is not None
    locked = _DOWN_TIME[2]
    before = _value(service, device_id, locked)

    def access(current: Device, ref_id: str) -> Access:
        parameters = flatten_parameters(current.get_ui())
        return next(p.access for p in parameters if p.ref_id == ref_id)

    def edit_primary(current: Device, ref_id: str, value: str) -> None:
        service.set_param(current, ref_id, value)
        get_ui = Device.get_ui

        def with_lock(self: Device) -> list[UiNode]:
            return [_read_only(node, locked) for node in get_ui(self)]

        monkeypatch.setattr(Device, "get_ui", with_lock)

    def edit_peer(current: Device, ref_id: str, value: str) -> None:
        if access(current, ref_id) is not Access.READ_WRITE:
            raise ValueError("read-only")
        service.edit_params(current, [(ref_id, value)])

    edit = service.edit_param_in_channels(
        device, _DOWN_TIME[0], "77", edit_primary, edit_peer
    )
    assert edit.applied == [_DOWN_TIME[1], _DOWN_TIME[3]]
    assert [ref_id for ref_id, _, _ in edit.rejected] == [locked]
    assert _value(service, device_id, locked) == before


def _read_only(node: UiNode, ref_id: str) -> UiNode:
    if isinstance(node, UiParameter) and node.ref_id == ref_id:
        return replace(node, access=Access.READ)
    if isinstance(node, (UiTab, UiParameterBlock)):
        children = tuple(_read_only(child, ref_id) for child in node.children)
        return replace(node, children=children)
    return node


def test_native_pages_edit_channel_by_channel(
    four_channels: tuple[ProjectService, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Their edits have rules of their own and can ask the user.
    service, device_id = four_channels
    made = _record_edits(service, monkeypatch)
    monkeypatch.setattr(
        "xknxeditor.app.native_pages.native_pages", lambda _app: object()
    )
    assert not service._edit_peers_together(device_id, _DOWN_TIME[1:], "77")  # pyright: ignore[reportPrivateUsage]
    assert made == []


def test_no_other_device_is_read_again(
    four_channels: tuple[ProjectService, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    # In a project with many devices that takes longer than the edit.
    service, device_id = four_channels
    others = {id(d) for d in service.devices if d.node_id != device_id}
    device = service.find_device_by_node_id(device_id)
    assert device is not None

    def read_all(*_args: Any, **_options: Any) -> list[Any]:
        raise AssertionError("all devices are read")

    monkeypatch.setattr(service._svc, "devices", read_all)  # pyright: ignore[reportPrivateUsage]
    assert _applied(service, device, _DOWN_TIME[0], "77") == _DOWN_TIME[1:]
    assert _value(service, device_id, _DOWN_TIME[3]) == "77"
    assert {id(d) for d in service.devices if d.node_id != device_id} == others
