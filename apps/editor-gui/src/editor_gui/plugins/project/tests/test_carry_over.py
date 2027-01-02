"""What a replacement takes over from the device it replaces, and a copy from its source: the
place, the texts and the settings of the group objects, in one undo step."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests.bulk_undo_support import _loaded_groups, _reserve
from editor_gui.plugins.project.tests.device_config_copy_paste_support import (
    _add,
    _project,
)
from editor_gui.plugins.project.tests.replace_device_support import _plugin
from xknxeditor.app import plugin_providers
from xknxeditor.app.device import ComObject, com_object_display_name
from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _project_with_device,
)
from xknxeditor.app.plugins.project.extended_copy import (
    ExtendedCopyOptions,
    Extension,
    General,
    PageOptions,
    RenameOptions,
    SourceKind,
)
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.paste import PasteTarget
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.service_mixins.carry_over import matching_object
from xknxeditor.app.plugins.project.tests.bulk_undo_support import (
    _join_group,
    _secure_pair,
)
from xknxeditor.proj.core.paste import PasteOptions
from xknxeditor.proj.core.text_limits import MAX_NAME
from xknxeditor.proj.models import ComObject as ObjectRow
from xknxeditor.proj.models import ComObjectLink
from xknxeditor.proj.models import Device as DeviceRow

_COMMENT = "{\\rtf1 Behind the door}"
_HINTS = "{\\rtf1 Deep box}"
# The function of the buttons.
_FUNCTIONS = ("_MD-1_M-100_MI-1_P-149_R-142", "_MD-1_M-200_MI-1_P-149_R-142")


@pytest.fixture
def setup(tmp_path: Path) -> tuple[ProjectService, int, int]:
    """A project with the devices "Old" and "Template" of one application."""
    proj, cat = _project(tmp_path)
    return proj, _add(proj, cat, "Old"), _add(proj, cat, "Template")


def _objects(proj: ProjectService, node_id: int) -> list[ComObject]:
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    return [co for co in device.get_visible_com_objects() if co.db_id is not None]


def _object(proj: ProjectService, node_id: int, number: int) -> ComObject:
    return next(co for co in _objects(proj, node_id) if co.number == number)


def _row(proj: ProjectService, node_id: int) -> DeviceRow:
    assert proj._pid is not None
    row = proj._svc.row(proj._pid, DeviceRow, node_id)
    assert row is not None
    return row


def _stored(proj: ProjectService, node_id: int, number: int) -> ObjectRow:
    db_id = _object(proj, node_id, number).db_id
    return next(co for co in _row(proj, node_id).com_objects if co.id == db_id)


def _change_object(proj: ProjectService, node_id: int, number: int) -> None:
    """Turn the flag Read of the group object around and set its priority, datapoint type and
    description."""
    co = _object(proj, node_id, number)
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    proj.set_flag(device, co.id, "read", not co.flags.read)
    proj.set_com_object_priority(device, co.id, "High")
    proj.set_com_object_datapoint_type(device, co.id, "1.008")
    proj.set_com_object_description(device, co.id, "Kitchen window")


def _settings(proj: ProjectService, node_id: int, number: int) -> tuple[Any, ...]:
    row = _stored(proj, node_id, number)
    co = _object(proj, node_id, number)
    return (
        row.read_flag_override,
        row.priority,
        row.datapoint_type_override,
        row.description_override,
        # As shown, and programmed into the device.
        co.flags.read,
        co.priority,
        co.dpt.code,
        co.description,
    )


def _read_flag(
    proj: ProjectService, node_id: int, number: int
) -> tuple[bool | None, bool]:
    """The flag Read of the group object, as set and in effect."""
    return (
        _stored(proj, node_id, number).read_flag_override,
        _object(proj, node_id, number).flags.read,
    )


def _own_settings(proj: ProjectService, node_id: int, number: int) -> tuple[Any, ...]:
    """What Paste Configuration leaves as it is on the target."""
    row = _stored(proj, node_id, number)
    return (
        row.priority,
        row.datapoint_type_override,
        row.description_override,
        row.text_override,
        row.function_text_override,
    )


def _place(proj: ProjectService, node_id: int) -> tuple[int, int]:
    """Put the device into a room and a trade, and give it texts and a status."""
    building = proj.create_space(None, "Building", "House")
    room = proj.create_space(building, "Room", "Kitchen")
    trade = proj.create_trade(None, "Lighting")
    assert room is not None and trade is not None
    assert proj.set_device_space(node_id, room) is None
    proj.add_trade_device(trade, node_id)
    proj.set_device_description(node_id, "", "Beside the door")
    proj.set_comment("device", node_id, _COMMENT)
    proj.set_comment("device", node_id, _HINTS, "installation_hints")
    proj.set_completion_status("device", node_id, "Tested")
    return room, trade


def _texts(proj: ProjectService, node_id: int) -> tuple[str, str, str, str]:
    row = _row(proj, node_id)
    return (
        row.description,
        row.comment,
        row.installation_hints,
        row.completion_status,
    )


def _new_device(proj: ProjectService, *known: int) -> int:
    (new,) = (d.node_id for d in proj.devices if d.node_id not in known)
    return new


def test_a_replacement_takes_the_place_the_texts_and_the_object_settings(
    setup: tuple[ProjectService, int, int],
) -> None:
    proj, old, template = setup
    room, trade = _place(proj, old)
    # The devices of the trade keep their order.
    proj.add_trade_device(trade, template)
    number = _objects(proj, old)[0].number
    _change_object(proj, old, number)
    wanted, texts = _settings(proj, old, number), _texts(proj, old)
    steps = len(proj.history())

    assert _plugin(proj).tools_replace_device(old, template) == (0, [])

    new = _new_device(proj, template)
    assert _row(proj, new).space_id == room
    links = sorted(_row(proj, new).trade_links, key=lambda link: link.order)
    assert [link.trade_id for link in links] == [trade]
    assert links[0].order < _row(proj, template).trade_links[0].order
    assert _texts(proj, new) == texts
    assert texts == ("Beside the door", _COMMENT, _HINTS, "Tested")
    assert _settings(proj, new, number) == wanted

    assert len(proj.history()) == steps + 1
    assert proj.undo()
    assert {d.node_id for d in proj.devices} == {old, template}
    assert _row(proj, old).space_id == room
    assert _settings(proj, old, number) == wanted
    assert proj.redo()
    assert _new_device(proj, template) == new
    assert _row(proj, new).space_id == room
    assert [link.trade_id for link in _row(proj, new).trade_links] == [trade]
    assert _texts(proj, new) == texts
    assert _settings(proj, new, number) == wanted


def test_a_replacement_is_not_the_replaced_device_on_the_bus(
    setup: tuple[ProjectService, int, int],
) -> None:
    proj, old, template = setup
    assert proj._pid is not None
    for node_id, serial in ((old, "000100000001"), (template, "000100000002")):
        proj._svc.set_device_commissioning(
            proj._pid,
            node_id,
            serial_number=serial,
            last_download="2026-12-01T00:00:00Z",
            individual_address_loaded=True,
            application_program_loaded=True,
            communication_part_loaded=True,
            medium_config_loaded=True,
            parameters_loaded=True,
            mac_address="00:11:22:33:44:55",
        )
    _plugin(proj).tools_replace_device(old, template)
    row = _row(proj, _new_device(proj, template))
    assert (row.serial_number, row.last_download) == ("", None)
    assert not (row.ip_config or {}).get("MACAddress")
    assert not (
        row.individual_address_loaded
        or row.application_program_loaded
        or row.communication_part_loaded
        or row.medium_config_loaded
        or row.parameters_loaded
    )


def test_a_replacement_has_nothing_of_the_place_of_the_template(
    setup: tuple[ProjectService, int, int],
) -> None:
    proj, old, template = setup
    _place(proj, template)
    number = _objects(proj, old)[0].number
    _change_object(proj, template, number)
    plain = _settings(proj, old, number)
    _plugin(proj).tools_replace_device(old, template)
    new = _new_device(proj, template)
    assert _row(proj, new).space_id is None
    assert _row(proj, new).trade_links == []
    assert _texts(proj, new) == ("", "", "", "Undefined")
    assert _settings(proj, new, number) == plain


def test_a_replacement_names_what_it_could_not_take_over(
    setup: tuple[ProjectService, int, int],
) -> None:
    proj, old, template = setup
    # Another function of its buttons: the template lacks some objects of the old device.
    for function in _FUNCTIONS:
        device = proj.find_device_by_node_id(template)
        assert device is not None and device.app is not None
        proj.set_param(device, f"{device.app.program.id}{function}", "5")
    kept = {(co.number, co.object_size) for co in _objects(proj, template)}
    lost = [co for co in _objects(proj, old) if (co.number, co.object_size) not in kept]
    assert len(lost) >= 2
    linked, changed = lost[:2]
    ga = proj.create_group_address("1/1/1", "Light")
    assert ga is not None and linked.db_id is not None
    assert proj.link_com_object_to_ga(linked.db_id, ga, is_sending=True)
    old_device = proj.find_device_by_node_id(old)
    assert old_device is not None
    proj.set_com_object_priority(old_device, changed.id, "High")
    _row(proj, old).extra_subtrees = {
        "ChannelInstances": '<ChannelInstances><ChannelInstance RefId="CH-1" Name="Door" /></ChannelInstances>'
    }

    mapped, errors = _plugin(proj).tools_replace_device(old, template)

    assert mapped == 0
    assert len(errors) == 3
    assert errors[0].startswith(f"#{linked.number} ") and "1/1/1" in errors[0]
    assert errors[1].startswith(f"#{changed.number} ")
    assert errors[2] == M.TOOLS_REPLACE_CHANNEL_NAMES


@pytest.mark.parametrize("links", [True, False])
def test_a_duplicate_has_the_texts_and_object_settings_of_its_source(
    setup: tuple[ProjectService, int, int], links: bool
) -> None:
    proj, source, other = setup
    _place(proj, source)
    co = _objects(proj, source)[0]
    _change_object(proj, source, co.number)
    ga = proj.create_group_address("1/1/1", "Light", "1.008")
    assert ga is not None and co.db_id is not None and proj._pid is not None
    assert proj.link_com_object_to_ga(co.db_id, ga, is_sending=True)
    proj._svc.set_com_object_acknowledgement(proj._pid, co.db_id, ga, True)
    wanted = _settings(proj, source, co.number)
    steps = len(proj.history())

    _plugin(proj)._on_duplicate_config(source, True, links)

    copy = _new_device(proj, source, other)
    assert _settings(proj, copy, co.number) == wanted
    assert _texts(proj, copy) == _texts(proj, source)
    # Not its place: a copy is another device.
    assert _row(proj, copy).space_id is None and _row(proj, copy).trade_links == []
    copied = _object(proj, copy, co.number)
    assert copied.db_id is not None
    assert len(proj.get_links_for_com_object(copied.db_id)) == links
    assert ((copied.db_id, ga) in proj._svc.acknowledged_links(proj._pid)) == links

    assert len(proj.history()) == steps + 1
    assert proj.undo()
    assert {d.node_id for d in proj.devices} == {source, other}
    assert proj.redo()
    assert _settings(proj, copy, co.number) == wanted
    assert _texts(proj, copy) == _texts(proj, source)


def test_a_duplicate_can_leave_the_object_settings_out(
    setup: tuple[ProjectService, int, int],
) -> None:
    proj, source, other = setup
    number = _objects(proj, source)[0].number
    plain = _settings(proj, source, number)
    _change_object(proj, source, number)
    _plugin(proj)._on_duplicate_config(source, True, False, False)
    assert _settings(proj, _new_device(proj, source, other), number) == plain


@pytest.mark.parametrize("paste_special", [True, False])
def test_the_copy_of_an_imported_device_has_its_object_settings(
    setup: tuple[ProjectService, int, int], paste_special: bool
) -> None:
    # An import keeps the id of the object of a module without its instance, beside the
    # instance's own id.
    from xknxproject.util import strip_module_instance

    proj, source, other = setup
    numbers = [co.number for co in _objects(proj, source)]
    device = proj.find_device_by_node_id(source)
    assert device is not None and device.app is not None
    prefix = f"{device.app.program.id}_"
    row = _row(proj, source)
    for co in row.com_objects:
        co.instance_ref_id = co.ref_id.removeprefix(prefix)
        co.ref_id = f"{prefix}{strip_module_instance(co.instance_ref_id, 'O')}"
    assert proj._pid is not None
    proj._svc._state(proj._pid).session.commit()
    for number in numbers:
        proj.set_com_object_description(
            device, _object(proj, source, number).id, f"Object {number}"
        )
    if paste_special:
        segment = proj.device_segments()[source]
        proj.paste("device", [source], PasteTarget("segment", segment), PasteOptions())
    else:
        proj.clone_device(source)
    copy = _new_device(proj, source, other)
    assert [_stored(proj, copy, n).description_override for n in numbers] == [
        f"Object {n}" for n in numbers
    ]


def test_a_pasted_configuration_has_the_object_settings(
    setup: tuple[ProjectService, int, int],
) -> None:
    proj, source, target = setup
    changed, reset, both = (co.number for co in _objects(proj, source)[:3])
    _change_object(proj, source, changed)
    _change_object(proj, source, both)
    _stored(proj, source, both).text_override = "Bell"
    # A flag the source leaves to the application the target does too, but all else set on its
    # objects stays, whether the source has something there or not.
    _change_object(proj, target, reset)
    co = _object(proj, target, both)
    device = proj.find_device_by_node_id(target)
    assert device is not None
    proj.set_com_object_priority(device, co.id, "Alert")
    proj.set_com_object_datapoint_type(device, co.id, "1.001")
    proj.set_com_object_description(device, co.id, "Bath mirror")
    _stored(proj, target, both).text_override = "Mirror"
    _commit(proj)
    own = {n: _own_settings(proj, target, n) for n in (changed, reset, both)}
    flags = {n: _read_flag(proj, source, n) for n in (changed, reset, both)}
    assert proj._pid is not None
    proj._svc.set_device_commissioning(
        proj._pid, target, communication_part_loaded=True
    )
    before = _settings(proj, target, reset)
    steps = len(proj.history())
    plugin = _plugin(proj)
    plugin._device_config_clipboard = proj.copy_device_config(source)
    plugin._topology_panel = SimpleNamespace(marked_with=lambda node: (node,))  # pyright: ignore[reportAttributeAccessIssue]

    plugin._on_paste_config(target, False, False, False)
    assert len(proj.history()) == steps

    plugin._on_paste_config(target, False, False, True)
    assert {n: _read_flag(proj, target, n) for n in flags} == flags
    assert {n: _own_settings(proj, target, n) for n in own} == own
    # The flags are in the device: it has to be programmed again.
    assert not _row(proj, target).communication_part_loaded

    assert len(proj.history()) == steps + 1
    assert proj.undo()
    assert _settings(proj, target, reset) == before
    assert _stored(proj, target, changed).read_flag_override is None
    assert proj.redo()
    assert {n: _read_flag(proj, target, n) for n in flags} == flags


@pytest.mark.parametrize("mode", ["duplicate", "paste"])
def test_the_dialog_can_leave_the_object_settings_out(
    monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    # A paste takes the flags only, and says so.
    objects = {
        "duplicate": S.CONFIG_INCLUDE_OBJECTS,
        "paste": S.CONFIG_INCLUDE_FLAGS,
    }[mode]
    from editor_gui.plugins.project.ui import config_dialog

    asked: list[tuple[int, bool, bool, bool]] = []
    unticked = {objects}
    states: list[bool] = []

    def buttons(*_labels: str, enabled: list[bool]) -> int:
        states.append(enabled[0])
        return 0

    monkeypatch.setattr(
        config_dialog,
        "imgui",
        SimpleNamespace(
            **{
                name: lambda *_a: None
                for name in (
                    "open_popup",
                    "text_wrapped",
                    "separator",
                    "begin_disabled",
                    "end_disabled",
                    "close_current_popup",
                )
            }
        ),
    )
    monkeypatch.setattr(config_dialog, "begin_dialog", lambda *_a, **_k: True)
    monkeypatch.setattr(config_dialog, "end_dialog", lambda: None)
    monkeypatch.setattr(config_dialog, "dialog_buttons", buttons)
    monkeypatch.setattr(
        config_dialog,
        "checkbox",
        lambda text, value: (text in unticked, value and text not in unticked),
    )
    dialog = config_dialog.DeviceConfigDialog(
        "test",
        lambda *args: asked.append(args) if mode == "paste" else None,
        lambda *args: asked.append(args) if mode == "duplicate" else None,
    )
    dialog.open(7, "Switch", mode)
    dialog.render()
    # Ticked again the next time it is opened.
    unticked = {S.CONFIG_INCLUDE_PARAMS, S.CONFIG_INCLUDE_LINKS}
    dialog.open(7, "Switch", mode)
    dialog.render()
    assert asked == [(7, True, True, False), (7, False, False, True)]
    assert states == [True, True]


def test_a_device_with_a_plug_in_is_set_through_its_edits(
    setup: tuple[ProjectService, int, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    """They keep the configuration of the plug-in in step, and what it refuses is named."""
    proj, old, template = setup
    first, second = _objects(proj, old)[:2]
    _change_object(proj, old, first.number)
    _change_object(proj, old, second.number)
    wanted = _settings(proj, old, first.number)
    monkeypatch.setattr(plugin_providers, "provider_for", lambda _device: object())
    set_flag = proj.set_flag

    def refuse_second(device: Any, co_id: str, flag: str, value: bool) -> None:
        if co_id == second.id:
            raise ValueError("decided by the plug-in")
        set_flag(device, co_id, flag, value)

    monkeypatch.setattr(proj, "set_flag", refuse_second)
    monkeypatch.setattr(proj, "_set_native_object_fields", lambda *_a: False)
    _, errors = _plugin(proj).tools_replace_device(old, template)
    label = f"#{second.number} {com_object_display_name(second)}"
    assert errors == [M.TOOLS_REPLACE_SETTINGS_REFUSED.format(object=label)]
    new = _new_device(proj, template)
    assert _settings(proj, new, first.number) == wanted
    # Its description is no part of the configuration.
    stored = _stored(proj, new, second.number)
    assert stored.description_override == "Kitchen window"
    assert stored.read_flag_override is None


def test_a_replacement_keeps_the_attributes_and_renamed_objects(
    setup: tuple[ProjectService, int, int],
) -> None:
    proj, old, template = setup
    number = _objects(proj, old)[0].number
    _row(proj, old).extra_attributes = {"IsRFRetransmitter": "true", "UniqueId": "1"}
    _row(proj, template).extra_attributes = {"Context": "Template"}
    _stored(proj, old, number).text_override = "Doorbell"
    # As imported, which the editor itself would not take.
    _stored(proj, old, number).datapoint_type_override = "DPT-1 DPST-1-8"
    _commit(proj)
    assert _plugin(proj).tools_replace_device(old, template) == (0, [])
    new = _new_device(proj, template)
    assert _stored(proj, new, number).datapoint_type_override == "DPT-1 DPST-1-8"
    assert _row(proj, new).extra_attributes == {"IsRFRetransmitter": "true"}
    assert _object(proj, new, number).name == "Doorbell"


def test_a_replacement_commissioned_in_the_clear_is_named(
    setup: tuple[ProjectService, int, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    proj, old, template = setup
    monkeypatch.setattr(proj, "secure_commissioning_of", lambda node: node == old)
    _, errors = _plugin(proj).tools_replace_device(old, template)
    assert errors == [M.CONFIGURE_SECURE_COMMISSIONING]


def _commit(proj: ProjectService) -> None:
    assert proj._pid is not None
    proj._svc._state(proj._pid).session.commit()
    proj._bump()


def _set_early(proj: ProjectService, node_id: int, number: int) -> None:
    """Turn Read around as an early version stored it: only the history says that it was set."""
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    co = _object(proj, node_id, number)
    proj.set_flag(device, co.id, "read", not co.flags.read)
    _stored(proj, node_id, number).read_flag_override = None
    _commit(proj)


def test_objects_match_by_number_and_size(
    setup: tuple[ProjectService, int, int],
) -> None:
    proj, old, _template = setup
    objects = _objects(proj, old)
    number, size = objects[0].number, objects[0].object_size
    assert matching_object(objects, number, size) is objects[0]
    assert matching_object(objects, number, "") is objects[0]
    assert matching_object(objects, number, "14 Bytes") is None
    assert matching_object(objects, 9999, size) is None


def test_a_replacement_acknowledges_what_the_replaced_device_did(
    setup: tuple[ProjectService, int, int],
) -> None:
    proj, old, template = setup
    co = _objects(proj, old)[0]
    ga = proj.create_group_address("1/1/1", "Light")
    assert ga is not None and co.db_id is not None and proj._pid is not None
    assert proj.link_com_object_to_ga(co.db_id, ga, is_sending=True)
    proj._svc.set_com_object_acknowledgement(proj._pid, co.db_id, ga, True)
    assert _plugin(proj).tools_replace_device(old, template) == (1, [])
    new = _object(proj, _new_device(proj, template), co.number)
    assert (new.db_id, ga) in proj._svc.acknowledged_links(proj._pid)


@pytest.mark.parametrize("way", ["replace", "duplicate", "paste special"])
def test_a_flag_set_by_an_early_version_goes_along(
    setup: tuple[ProjectService, int, int], way: str
) -> None:
    proj, source, other = setup
    number = _objects(proj, source)[0].number
    _set_early(proj, source, number)
    wanted = _object(proj, source, number).flags.read
    if way == "replace":
        _plugin(proj).tools_replace_device(source, other)
        new = _new_device(proj, other)
    else:
        if way == "duplicate":
            proj.clone_device(source)
        else:
            segment = proj.device_segments()[source]
            target = PasteTarget("segment", segment)
            proj.paste("device", [source], target, PasteOptions())
        new = _new_device(proj, source, other)
    assert _object(proj, new, number).flags.read == wanted
    # Stored as set, so that the next copy has it too.
    assert _stored(proj, new, number).read_flag_override == wanted


def test_a_pasted_configuration_resets_a_flag_set_by_an_early_version(
    setup: tuple[ProjectService, int, int],
) -> None:
    proj, source, target = setup
    number = _objects(proj, source)[0].number
    default = _object(proj, source, number).flags.read
    _set_early(proj, target, number)
    assert _object(proj, target, number).flags.read != default
    clip = proj.copy_device_config(source)
    assert clip is not None
    proj.paste_device_config(target, clip)
    assert _object(proj, target, number).flags.read == default


def test_a_duplicate_without_parameters_has_the_settings_by_number(
    setup: tuple[ProjectService, int, int],
) -> None:
    # With its default parameters the copy has another object of the same number.
    proj, source, other = setup
    for function in _FUNCTIONS:
        device = proj.find_device_by_node_id(source)
        assert device is not None and device.app is not None
        proj.set_param(device, f"{device.app.program.id}{function}", "5")
    others = {co.number: co.id for co in _objects(proj, other)}
    co = next(
        co for co in _objects(proj, source) if others.get(co.number, co.id) != co.id
    )
    _change_object(proj, source, co.number)
    ga = proj.create_group_address("1/1/1", "Light")
    assert ga is not None and co.db_id is not None and proj._pid is not None
    assert proj.link_com_object_to_ga(co.db_id, ga, is_sending=True)
    proj._svc.set_com_object_acknowledgement(proj._pid, co.db_id, ga, True)
    steps = len(proj.history())
    proj.clone_device(source, include_params=False, include_links=True)
    copy = _new_device(proj, source, other)
    assert _object(proj, copy, co.number).id != co.id
    assert _settings(proj, copy, co.number) == _settings(proj, source, co.number)
    copied = _object(proj, copy, co.number).db_id
    assert (copied, ga) in proj._svc.acknowledged_links(proj._pid)
    assert len(proj.history()) == steps + 1


def test_pasting_the_same_again_is_no_step(
    setup: tuple[ProjectService, int, int],
) -> None:
    proj, source, target = setup
    number = _objects(proj, source)[0].number
    _change_object(proj, source, number)
    clip = proj.copy_device_config(source)
    assert clip is not None
    refused: list[str] = []
    proj.paste_device_config(target, clip, refused=refused)
    assert refused == []
    assert _read_flag(proj, target, number) == _read_flag(proj, source, number)
    steps = len(proj.history())
    proj.paste_device_config(target, clip)
    assert len(proj.history()) == steps


def test_paste_configuration_tells_what_a_plug_in_refuses(
    setup: tuple[ProjectService, int, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    proj, source, target = setup
    co = _objects(proj, source)[0]
    _change_object(proj, source, co.number)
    plugin = _plugin(proj)
    told: list[str] = []
    plugin._api.tell_refused = told.append  # pyright: ignore[reportAttributeAccessIssue]
    plugin._device_config_clipboard = proj.copy_device_config(source)
    plugin._topology_panel = SimpleNamespace(marked_with=lambda node: (node,))  # pyright: ignore[reportAttributeAccessIssue]
    monkeypatch.setattr(plugin_providers, "provider_for", lambda _device: object())
    monkeypatch.setattr(proj, "_set_native_object_fields", lambda *_a: False)

    def refuse(*_args: Any) -> None:
        raise ValueError("decided by the plug-in")

    monkeypatch.setattr(proj, "set_flag", refuse)
    plugin._on_paste_config(target, False, False)
    label = f"#{co.number} {com_object_display_name(co)}"
    refused = M.TOOLS_REPLACE_SETTINGS_REFUSED.format(object=label)
    assert told == [f"{S.TOOLS_REPLACE_LOST}\n{refused}"]


@pytest.mark.parametrize("links", [True, False])
def test_pasted_flags_wait_for_a_device_being_programmed(
    tmp_path: Path, links: bool
) -> None:
    # Its security tables hold the senders of its group addresses.
    _, proj, _ = _project_with_device(tmp_path)
    target, peer = _secure_pair(proj)
    ga = proj.create_group_address("0/0/1", "Light")
    assert ga is not None
    (source,) = proj.clone_device(target)
    number = _objects(proj, target)[0].number
    for node_id, communication in ((target, False), (source, True)):
        for flag, value in (("transmit", True), ("communication", communication)):
            device = proj.find_device_by_node_id(node_id)
            assert device is not None
            proj.set_flag(device, _object(proj, node_id, number).id, flag, value)
    _join_group(proj, target, ga)
    _join_group(proj, peer, ga)
    for node_id in (target, peer):
        proj.record_download(node_id, "full")
    clip = proj.copy_device_config(source)
    assert clip is not None
    loaded = _loaded_groups(proj, target, peer)
    refused = _reserve(proj, peer)
    before = proj.history()

    done = proj.paste_device_config(target, clip, include_links=links)

    assert done == (False, 0, 0)
    assert len(refused) == 1
    assert proj.history() == before
    assert _loaded_groups(proj, target, peer) == loaded
    proj.set_programming_guard(lambda _node: None)
    assert proj.paste_device_config(target, clip, include_links=links)[0]
    assert _object(proj, target, number).flags.communication
    proj.close()


def test_channels_and_tunnels_without_settings_are_not_named(
    setup: tuple[ProjectService, int, int],
) -> None:
    proj, old, template = setup
    _row(proj, old).extra_subtrees = {
        "ChannelInstances": '<ChannelInstances><ChannelInstance RefId="CH-1" IsActive="1" /></ChannelInstances>',
        "BusInterfaces": '<BusInterfaces><BusInterface RefId="BI-1" /></BusInterfaces>',
    }
    _commit(proj)
    assert _plugin(proj).tools_replace_device(old, template) == (0, [])


@pytest.mark.parametrize(
    "tunnel",
    [
        '<BusInterface RefId="BI-1" Name="Tablet" />',
        '<BusInterface RefId="BI-1"><Connectors /></BusInterface>',
    ],
)
def test_tunnels_and_fast_acknowledge_are_named(
    setup: tuple[ProjectService, int, int], tunnel: str
) -> None:
    proj, old, template = setup
    _row(proj, old).extra_subtrees = {
        "BusInterfaces": f"<BusInterfaces>{tunnel}</BusInterfaces>",
        "RfFastAckSlots": "<RfFastAckSlots />",
    }
    _commit(proj)
    assert _plugin(proj).tools_replace_device(old, template) == (
        0,
        [M.TOOLS_REPLACE_TUNNELS, "RF Fast Ack"],
    )


def test_links_of_objects_not_shown_and_point_to_point_links_are_named(
    setup: tuple[ProjectService, int, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    proj, old, template = setup
    ga = proj.create_group_address("1/1/1", "Light")
    assert ga is not None and proj._pid is not None
    hidden = ObjectRow(device_id=old, ref_id="M-1_A-1_O-99_R-1", text_override="Bell")
    session = proj._svc._state(proj._pid).session
    session.add(hidden)
    session.flush()
    session.add(ComObjectLink(com_object_id=hidden.id, group_address_id=ga))
    _commit(proj)
    monkeypatch.setattr(proj._svc, "p2p_security", lambda _pid, node: [node])
    assert _plugin(proj).tools_replace_device(old, template) == (
        0,
        [
            M.TOOLS_REPLACE_NO_OBJECT.format(object="Bell, 1/1/1"),
            M.TOOLS_REPLACE_P2P_LINKS,
        ],
    )


def _label_parameters(proj: ProjectService, node_id: int) -> dict[str, Any]:
    """Give two parameters with a value what an import brings along: a text of their own, and that
    the customer may change one of them."""
    device = proj.find_device_by_node_id(node_id)
    assert device is not None and device.app is not None
    for function in _FUNCTIONS:
        proj.set_param(device, f"{device.app.program.id}{function}", "5")
    row = _row(proj, node_id)
    first, second = (p for p in row.parameters if p.ref_id.endswith(_FUNCTIONS))
    first.customized_text = "Ceiling light"
    second.customized_text = "Blind"
    second.grant_use_by_customer = "true"
    return _labels(proj, node_id)


def _labels(proj: ProjectService, node_id: int) -> dict[str, Any]:
    return {
        p.ref_id: (p.value, p.customized_text, p.grant_use_by_customer)
        for p in _row(proj, node_id).parameters
        if p.customized_text or p.grant_use_by_customer
    }


@pytest.mark.parametrize("way", ["duplicate", "paste special", "extended copy"])
def test_copies_have_the_texts_of_the_parameters(
    setup: tuple[ProjectService, int, int], way: str
) -> None:
    proj, source, other = setup
    wanted = _label_parameters(proj, source)
    assert sorted(wanted.values(), key=str) == [
        ("5", "Blind", "true"),
        ("5", "Ceiling light", None),
    ]
    steps = len(proj.history())
    if way == "duplicate":
        copies = proj.clone_device(source, 2)
    elif way == "paste special":
        target = PasteTarget("segment", proj.device_segments()[source])
        copies = proj.paste("device", [source], target, PasteOptions(count=2))
    else:
        options = ExtendedCopyOptions(source=SourceKind.DEVICES, count=2)
        copies = proj.extended_copy([source], options)

    assert len(copies) == 2
    assert [_labels(proj, copy) for copy in copies] == [wanted] * 2
    assert _labels(proj, other) == {}

    assert len(proj.history()) == steps + 1
    assert proj.undo()
    assert {d.node_id for d in proj.devices} == {source, other}
    assert _labels(proj, source) == wanted
    assert proj.redo()
    assert [_labels(proj, copy) for copy in copies] == [wanted] * 2


def test_copies_without_the_values_and_replacements_have_no_texts_of_parameters(
    setup: tuple[ProjectService, int, int],
) -> None:
    proj, source, other = setup
    _label_parameters(proj, source)
    (copy,) = proj.clone_device(source, include_params=False)
    assert _labels(proj, copy) == {}
    # The texts name what the template is used for, not the device replaced by one like it.
    _plugin(proj).tools_replace_device(other, source)
    assert _labels(proj, _new_device(proj, source, copy)) == {}


_LONG = "Beside the door, " * 30


@pytest.mark.parametrize(
    ("values", "description"),
    [
        ({}, _LONG),
        (
            {
                "devices": PageOptions(
                    General.CREATE,
                    rename=RenameOptions(extension=Extension.PREFIX, text="New "),
                )
            },
            f"New {_LONG}",
        ),
        (
            {"copy_names_find": "door", "copy_names": ("kitchen window",)},
            _LONG.replace("door", "kitchen window"),
        ),
    ],
)
def test_an_extended_copy_keeps_the_whole_description(
    setup: tuple[ProjectService, int, int], values: dict[str, Any], description: str
) -> None:
    proj, source, _other = setup
    proj.set_device_description(source, "", _LONG)
    proj.set_device_name(source, "Old", "N" * MAX_NAME)
    steps = len(proj.history())
    options = ExtendedCopyOptions(source=SourceKind.DEVICES, **values)
    (planned,) = proj.extended_copy_preview([source], options)["devices"]
    assert planned["description"] == description
    (copy,) = proj.extended_copy([source], options)
    assert _row(proj, copy).description == description
    assert len(_row(proj, copy).name) == MAX_NAME
    assert len(proj.history()) == steps + 1
