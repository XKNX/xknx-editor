"""What a click in the Gira gateway window changes in the project."""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import gira_gateway as ui
from editor_gui.strings import S as AppStrings
from xknxeditor.app.gira_gateway import (
    configuration,
    edit_configuration,
    export_xml,
    parameter_defaults,
    save_configuration,
)
from xknxeditor.app.native_pages import confirmed_native_changes
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.dali.gira_gateway_model import (
    HIDE_ASSIGNED,
    REPORT_COMPLETE_TITLE,
    REPORT_OVERVIEW_TITLE,
    RETAIN_COLOUR,
    GiraGatewayEffectStep,
    GiraGatewayEffectValue,
    read_ecgs,
    read_effect,
    read_scene,
    set_effect,
)

from .gira_gateway_window import STAMP, GatewayWindow, entries
from .gira_gateway_window import gateway_window as gateway_window

CREATE = S.GIRA_DALI_ASSIGN + "###create-channel"
REMOVE = S.GIRA_DALI_UNASSIGN + "###remove-channel"
APPROVE = S.BTN_YES + "###native-confirm"
REFUSE = S.BTN_CANCEL + "###native-cancel"
TREE_APPLY = S.E64_APPLY + "###tree-apply"
TREE_CANCEL = S.BTN_CANCEL + "###tree-cancel"
TREE_NAME = S.E64_DESCRIPTION + "###tree-name"
COPY_TARGET = M.DALI_CHANNEL + "###copy-target"
KIND = S.SIEMENS_DALI_COL_TYPE + "###channel-kind"
RENAME = S.SMARTTOUCH_RENAME_BUTTON
DELETE = S.SMARTTOUCH_DELETE_BUTTON


def check_one_step(
    window: GatewayWindow,
    before: dict[int, str],
    history: int,
    *changed: tuple[str, int],
) -> None:
    """Only the ``changed`` entries differ, and one undo brings everything back."""
    old, new = entries(before), entries(window.values)
    assert {key for key in old if old[key] != new[key]} == set(changed), window.messages
    assert window.steps == history + 1
    other = window.project.find_device_by_node_id(window.other)
    assert other is not None
    assert configuration(other) == window.other_values
    assert window.project.undo()
    assert window.values == before


@pytest.mark.parametrize(
    ("section", "inputs", "clicks", "changed"),
    [
        # A single device has the name of its ECG.
        (
            "offline",
            {M.E64_ECG: 3, S.E64_DESCRIPTION: "Desk"},
            [S.E64_APPLY],
            [("ecg", 3), ("channel", 35)],
        ),
        ("offline", {S.DALI_COL_LONG_ADDRESS: 77}, [S.E64_APPLY], [("ecg", 1)]),
        (
            "offline",
            {M.E64_ECG: 1, M.DALI_COL_GROUP: "2"},
            [S.E64_APPLY],
            [("ecg", 1)],
        ),
        ("offline", {M.E64_ECG: 4, S.DALI_COL_TYPE: 4}, [S.E64_APPLY], [("ecg", 4)]),
        (
            "offline",
            {M.E64_ECG: 1},
            [S.GIRA_DALI_UNASSIGN, S.BTN_NO],
            [("ecg", 1)],
        ),
        (
            "offline",
            {M.E64_ECG: 1},
            [S.GIRA_DALI_UNASSIGN, S.BTN_YES],
            [("ecg", 1)],
        ),
        (
            "offline",
            {M.E64_ECG: 1, S.GIRA_DALI_TARGET_SA: 4},
            [S.TOOLS_REPLACE_RUN],
            [("ecg", 1), ("ecg", 4)],
        ),
        (
            "offline",
            {},
            [S.GIRA_GATEWAY_DELETE_NAMES, S.BTN_YES],
            [("ecg", n) for n in (1, 2, 3, 4)],
        ),
        ("offline", {M.DALI_CHANNEL: 3}, [CREATE], [("channel", 3)]),
        # Its ECG and the effect's step that used it lose it.
        (
            "offline",
            {M.DALI_CHANNEL: 2},
            [REMOVE],
            [("channel", 2), ("ecg", 2), ("effect", 1)],
        ),
        ("offline", {}, [S.GIRA_GATEWAY_HIDE_ASSIGNED], []),
        (
            "offline",
            {M.DALI_CHANNEL: 1, COPY_TARGET: 2},
            [S.E64_COPY],
            [("channel", 2)],
        ),
        ("scenes", {S.DALI_SCENE: 3}, [S.E64_ACTIVE], [("scene", 3)]),
        ("scenes", {S.DALI_SCENE: 2}, [S.E64_ACTIVE], [("scene", 2)]),
        (
            "scenes",
            {S.DALI_SCENE: 2, M.DALI_CHANNEL: 2},
            [S.GIRA_DALI_ASSIGN],
            [("scene", 2)],
        ),
        (
            "scenes",
            {S.DALI_SCENE: 2, M.DALI_CHANNEL: 3, KIND: 1},
            [S.GIRA_DALI_UNASSIGN],
            [("scene", 2)],
        ),
        ("effects", {M.E64_EFFECTS: 3}, [S.E64_ACTIVE], [("effect", 3)]),
        ("effects", {M.E64_EFFECTS: 2}, [S.E64_ACTIVE], [("effect", 2)]),
        (
            "effects",
            {M.E64_EFFECTS: 1, M.GIRA_GATEWAY_STEP: 2, M.DALI_CHANNEL: 1},
            [S.GIRA_DALI_ASSIGN],
            [("effect", 1)],
        ),
        (
            "effects",
            {M.E64_EFFECTS: 1, M.GIRA_GATEWAY_STEP: 2, M.DALI_CHANNEL: 2},
            [S.GIRA_DALI_UNASSIGN],
            [("effect", 1)],
        ),
    ],
)
def test_an_edit_changes_only_its_own_entry(
    window: GatewayWindow,
    section: str,
    inputs: dict[str, Any],
    clicks: list[str],
    changed: list[tuple[str, int]],
) -> None:
    before, history = window.values, window.steps
    # Choose first, then enter: the fields follow the chosen entry.
    chosen = (M.E64_ECG, S.DALI_SCENE, M.E64_EFFECTS)
    window.inputs = {k: v for k, v in inputs.items() if k in chosen}
    window.do(section=section)
    window.do()
    window.inputs = dict(inputs)
    window.do(*clicks)
    check_one_step(window, before, history, *changed)


@pytest.mark.parametrize("missing", [False, True])
def test_hiding_assigned_ecgs_is_offered_only_with_its_parameter(
    window: GatewayWindow, monkeypatch: pytest.MonkeyPatch, missing: bool
) -> None:
    """The Hager TX216 has no parameter for it."""
    offered: list[str] = []

    def checkbox(label: str, value: bool) -> tuple[bool, bool]:
        offered.append(label)
        return False, value

    def values(device: Any) -> dict[int, str]:
        result = configuration(device)
        if missing:
            del result[HIDE_ASSIGNED]
        return result

    monkeypatch.setattr(ui, "checkbox", checkbox)
    monkeypatch.setattr(ui, "configuration", values)
    window.do(section="offline")
    assert (S.GIRA_GATEWAY_HIDE_ASSIGNED in offered) is not missing
    assert S.E64_APPLY in window.buttons


def test_the_shown_values_are_what_is_stored(window: GatewayWindow) -> None:
    window.inputs = {
        S.DALI_SCENE: 2,
        M.DALI_CHANNEL: 2,
        M.E64_BRIGHTNESS: 45,
        M.E64_COLOR_TEMPERATURE: 4100,
        S.GIRA_GATEWAY_SAVE_BRIGHTNESS: True,
    }
    window.do(S.GIRA_DALI_ASSIGN, section="scenes")
    (entry,) = (e for e in read_scene(window.values, 2) if e.channel == 2)
    assert (entry.brightness, entry.kelvin) == (45, 4100)
    assert entry.save_brightness and not entry.save_colour
    assert "2: 45, 4100 K" in window.messages

    window.inputs = {S.DALI_SCENE: 2, M.DALI_CHANNEL: 2}
    window.do(M.KEEP_COLOR, S.GIRA_DALI_ASSIGN)
    (entry,) = (e for e in read_scene(window.values, 2) if e.channel == 2)
    assert (entry.brightness, entry.kelvin) == (45, RETAIN_COLOUR)

    window.inputs = {
        M.E64_EFFECTS: 1,
        M.GIRA_GATEWAY_STEP: 2,
        M.DALI_CHANNEL: 1,
        M.E64_BRIGHTNESS: 33,
        M.E64_COLOR_TEMPERATURE: 5200,
    }
    window.do(S.GIRA_DALI_ASSIGN, section="effects")
    first, second, stop = read_effect(window.values, 1)
    assert first == GiraGatewayEffectStep((GiraGatewayEffectValue(1, 80, 3000),))
    assert set(second.values) == {
        GiraGatewayEffectValue(1, 33, 5200),
        GiraGatewayEffectValue(2, 90, 4000),
    }
    assert stop.values == (GiraGatewayEffectValue(1, 0, 2700),)

    window.inputs |= {KIND: 1, M.DALI_CHANNEL: 3}
    window.do(S.GIRA_DALI_ASSIGN)
    second = read_effect(window.values, 1)[1]
    assert {v.channel for v in second.values} == {1, 2, 35}


def test_the_name_goes_with_the_ecg_only_after_a_yes(window: GatewayWindow) -> None:
    def lamp() -> tuple[str, tuple[int, ...], bool]:
        ecg = read_ecgs(window.values)[0]
        return ecg.name, ecg.groups, ecg.assigned

    before = window.values
    window.do(S.GIRA_DALI_UNASSIGN, S.BTN_CANCEL, section="offline")
    assert window.values == before
    window.do(S.GIRA_DALI_UNASSIGN, S.BTN_NO)
    assert lamp() == ("Lamp 1", (), False)
    window.project.undo()
    window.do(S.GIRA_DALI_UNASSIGN, S.BTN_YES)
    assert lamp() == ("", (), False)


def test_delete_all_names_does_nothing_after_a_no(window: GatewayWindow) -> None:
    before = window.values
    window.do(S.GIRA_GATEWAY_DELETE_NAMES, S.BTN_NO, section="offline")
    window.do(S.GIRA_GATEWAY_DELETE_NAMES, S.BTN_CANCEL)
    assert window.values == before


def test_a_remembered_answer_is_not_asked_again(window: GatewayWindow) -> None:
    # The checkbox has the text of the product, which this application lacks.
    window.inputs = {"": True}
    window.do(S.GIRA_DALI_UNASSIGN, S.BTN_YES, section="offline")
    window.inputs = {M.E64_ECG: 2}
    window.do(S.GIRA_DALI_UNASSIGN)
    assert [e.name for e in read_ecgs(window.values)[:3]] == ["", "", "Lamp 3"]
    # The answer for removed ECGs is none for deleting all names.
    window.do(S.GIRA_GATEWAY_DELETE_NAMES)
    assert S.GIRA_GATEWAY_DELETE_NAMES_CONFIRM in window.messages


def test_move_or_swap_asks_and_uses_the_addresses_it_asked_for(
    window: GatewayWindow,
) -> None:
    before, history = window.values, window.steps
    window.inputs = {M.E64_ECG: 1, S.GIRA_DALI_TARGET_SA: 2}
    window.do(S.GIRA_DALI_MOVE_OR_SWAP, section="offline")
    assert "Change short address 1 with 2?" in window.messages
    assert window.values == before
    window.do(REFUSE)
    assert window.values == before
    window.do(S.GIRA_DALI_MOVE_OR_SWAP)
    window.inputs = {M.E64_ECG: 3, S.GIRA_DALI_TARGET_SA: 4}
    window.do()
    window.do(APPROVE)
    names = [e.name for e in read_ecgs(window.values)[:4]]
    assert names == ["Lamp 2", "Lamp 1", "Lamp 3", "Lamp 4"]
    check_one_step(window, before, history, ("ecg", 1), ("ecg", 2))


@pytest.mark.parametrize("answer", [APPROVE, REFUSE])
def test_an_approval_is_for_the_values_shown_when_it_was_asked(
    window: GatewayWindow, answer: str
) -> None:
    """An emergency ECG (type 1) leaves its scenes and effects, which needs an approval."""
    with_emergency = {65024: "1", 65026: "1"}
    from xknxeditor.app.gira_gateway import edit_configuration

    edit_configuration(
        window.project, window.device, action="parameters", parameters=with_emergency
    )
    before, history = window.values, window.steps
    window.inputs = {M.E64_ECG: 3}
    window.do(section="offline")
    window.do()
    window.inputs = {
        M.E64_ECG: 3,
        S.DALI_COL_TYPE: 1,
        S.E64_DESCRIPTION: "Exit",
        M.DALI_GROUP_SINGLE: True,
    }
    window.do(S.E64_APPLY)
    assert APPROVE in window.buttons, window.messages
    assert window.values == before
    # Another ECG is chosen, with another name, before the answer.
    window.inputs = {M.E64_ECG: 1, S.E64_DESCRIPTION: "Other"}
    window.do()
    window.do(answer)
    ecgs = read_ecgs(window.values)
    assert ecgs[0].name == "Lamp 1"
    if answer == REFUSE:
        assert window.values == before
        return
    assert (ecgs[2].name, ecgs[2].device_type) == ("Exit", 1)
    assert window.steps == history + 1
    window.project.undo()
    assert window.values == before


# --- the tree ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("row", "entry"),
    [
        ("channel-2-1-None", ("channel", 2)),
        ("channel-35-1-None", ("channel", 35)),
        ("ecg-3-1-None", ("ecg", 3)),
        ("scene-2-1-None", ("scene", 2)),
        ("effect-2-1-None", ("effect", 2)),
    ],
)
def test_rename_in_the_tree(
    window: GatewayWindow, row: str, entry: tuple[str, int]
) -> None:
    before, history = window.values, window.steps
    window.frame(RENAME, menu=row)
    assert window.clicked == RENAME
    window.inputs = {TREE_NAME: "Renamed"}
    window.do(TREE_CANCEL)
    assert window.values == before
    window.inputs = {}
    window.frame(RENAME, menu=row)
    window.inputs = {TREE_NAME: "Renamed"}
    window.do(TREE_APPLY)
    assert "Renamed" in str(entries(window.values)[entry])
    check_one_step(window, before, history, entry)
    # The field has the name of now, not the one that was undone.
    window.inputs = {}
    window.frame(RENAME, menu=row)
    window.do(TREE_APPLY)
    assert window.values == before


@pytest.mark.parametrize(
    ("row", "changed"),
    [
        ("scene-2-1-None", [("scene", 2)]),
        ("effect-2-1-None", [("effect", 2)]),
        ("step-1-2-None", [("effect", 1)]),
        # One of two groups: the ECG stays in the other.
        ("ecg-2-1-2", [("ecg", 2)]),
        ("ecg-1-1-1", [("ecg", 1)]),
    ],
)
def test_delete_in_the_tree_asks_first(
    window: GatewayWindow, row: str, changed: list[tuple[str, int]]
) -> None:
    before, history = window.values, window.steps
    window.frame(DELETE, menu=row)
    window.frame()
    assert S.GIRA_GATEWAY_DELETE_CONFIRM in window.messages
    window.do(TREE_CANCEL)
    assert window.values == before
    window.frame(DELETE, menu=row)
    window.do(TREE_APPLY)
    check_one_step(window, before, history, *changed)


def test_new_items_in_the_tree(window: GatewayWindow) -> None:
    new = AppStrings.KNXPROD_STATUS_NEW
    for menu, click, changed in (
        ("tree-groups", new, [("channel", 3)]),
        ("tree-scenes", new, [("scene", 3)]),
        ("tree-effects", new, [("effect", 3)]),
        ("members-2-1-None", new, [("ecg", 4)]),
        ("step-1-1-None", new, [("effect", 1)]),
        ("effect-1-1-None", new, [("effect", 1)]),
        ("tree-scenes", S.GIRA_GATEWAY_CREATE_ALL, None),
    ):
        before, history = window.values, window.steps
        if menu.startswith("tree-"):
            with pytest.MonkeyPatch.context() as patch:
                patch.setattr(
                    imgui,
                    "is_item_clicked",
                    lambda *_, folder=menu: window._last == folder,
                )
                window.frame()
        window.frame(click, menu=menu)
        assert window.clicked == click, (menu, window.messages)
        if changed is None:
            changed = [("scene", n) for n in range(3, 17)]
        check_one_step(window, before, history, *changed)


def test_reset_restores_the_defaults_in_one_step(window: GatewayWindow) -> None:
    """The product asks once more, as scenes and effects lose their channels."""
    before, history = window.values, window.steps
    window.do(S.GIRA_GATEWAY_RESET, TREE_CANCEL)
    window.do(S.GIRA_GATEWAY_RESET, TREE_APPLY)
    assert any("assignments will be deleted" in text for text in window.messages)
    window.do(REFUSE)
    assert window.values == before
    window.do(S.GIRA_GATEWAY_RESET, TREE_APPLY, APPROVE)
    dynamic_ui = window.device.dynamic_ui
    assert dynamic_ui is not None
    defaults = parameter_defaults(dynamic_ui)
    assert entries(window.values) == entries(defaults)
    check_one_step(
        window,
        before,
        history,
        *(("ecg", n) for n in (1, 2, 3, 4)),
        *(("channel", n) for n in (1, 2, 35)),
        *(("scene", n) for n in (1, 2)),
        *(("effect", n) for n in (1, 2)),
    )


def test_a_delete_that_loses_links_is_done_after_the_second_question(
    window: GatewayWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The project asks on its own when group addresses are lost."""
    from xknxeditor.app import gira_gateway as model

    monkeypatch.setattr(model, "change_confirmation", lambda *_: "Links are lost")
    before, history = window.values, window.steps
    window.frame(DELETE, menu="scene-2-1-None")
    window.do(TREE_APPLY)
    assert "Links are lost" in window.messages
    assert window.values == before
    # Another row is chosen before the answer.
    window.do("effect-1-1-None")
    window.do(APPROVE)
    check_one_step(window, before, history, ("scene", 2))


# --- files -------------------------------------------------------------------------------------

IMPORT_APPLY = S.E64_APPLY + "###gira-gateway-import-apply"
IMPORT_CANCEL = S.BTN_CANCEL + "###gira-gateway-import-cancel"


def _link(window: GatewayWindow, address: int) -> None:
    com_object = window.device.get_visible_com_objects()[0]
    ga = window.project.create_group_address_value(address)
    assert com_object.db_id is not None and ga is not None
    window.project.link_com_object_to_ga(com_object.db_id, ga, is_sending=True)


@pytest.mark.parametrize("links", [True, False])
def test_an_exported_file_brings_everything_back(
    window: GatewayWindow, links: bool
) -> None:
    _link(window, 2563)
    saved, exported = window.values, export_xml(window.project, window.device)
    window.path = window.folder / "gateway.xml"
    window.do(M.GIRA_GATEWAY_EXPORT_XML)
    assert window.path.read_bytes() == exported
    # Another gateway with a configuration of its own takes the file.
    window.do(S.GIRA_GATEWAY_RESET, TREE_APPLY, APPROVE)
    window.inputs = {M.E64_ECG: 1, M.DALI_CHANNEL: 3, S.E64_DESCRIPTION: "Changed"}
    window.do(S.E64_APPLY, CREATE, section="offline")
    window.inputs = {}
    before, history = window.values, window.steps
    changed_export = export_xml(window.project, window.device)
    window.do(S.GIRA_GATEWAY_IMPORT_XML)
    assert S.GIRA_GATEWAY_IMPORT_CONFIRM in window.messages
    window.do(IMPORT_CANCEL)
    assert window.values == before
    window.do(S.GIRA_GATEWAY_IMPORT_XML)
    if not links:
        window.do(S.CONFIG_INCLUDE_LINKS)
    window.do(IMPORT_APPLY)

    def without_stamp(values: dict[int, str]) -> dict[int, str]:
        return {n: v for n, v in values.items() if n not in STAMP}

    assert without_stamp(window.values) == without_stamp(saved)
    com_object = window.device.get_visible_com_objects()[0]
    assert com_object.db_id is not None
    linked = window.project.get_links_for_com_object(com_object.db_id)
    assert len(linked) == int(links)
    assert window.steps == history + 1
    window.project.undo()
    assert export_xml(window.project, window.device) == changed_export


def _with_groups(exported: bytes, value: str) -> bytes:
    """The file with ``value`` as the groups of the first ECG."""
    return re.sub(rb'(?<=UniqueNr="601">)\d+', value.encode(), exported)


def _damaged(name: str, exported: bytes) -> bytes:
    return {
        "empty": b"",
        "truncated": exported[: len(exported) // 2],
        "binary": bytes(range(256)),
        "other_xml": b"<html><body/></html>",
        "other_device": exported.replace(
            b"<Application>49184<", b"<Application>12345<"
        ),
        "other_manufacturer": exported.replace(
            b"<Manufacturer>8<", b"<Manufacturer>9<"
        ),
        "text_for_a_number": exported.replace(
            b'UniqueNr="65014">4<', b'UniqueNr="65014">four<'
        ),
        # The groups of an ECG are 32 bits.
        "number_too_large": _with_groups(exported, "99999999999"),
        "negative_number": _with_groups(exported, "-1"),
    }[name]


@pytest.mark.parametrize(
    "name",
    [
        "empty",
        "truncated",
        "binary",
        "other_xml",
        "other_device",
        "other_manufacturer",
        "text_for_a_number",
        "number_too_large",
        "negative_number",
    ],
)
def test_a_damaged_or_foreign_file_changes_nothing_and_says_why(
    window: GatewayWindow, name: str
) -> None:
    _link(window, 2563)
    exported = export_xml(window.project, window.device)
    data = _damaged(name, exported)
    assert data != exported
    window.path = window.folder / "damaged.xml"
    window.path.write_bytes(data)
    history = window.steps
    window.do(S.GIRA_GATEWAY_IMPORT_XML)
    if IMPORT_APPLY in window.buttons:
        window.do(IMPORT_APPLY)
    state = window.panel._state(window.device)
    assert state.error and state.error in window.messages
    assert export_xml(window.project, window.device) == exported
    assert window.steps == history
    assert IMPORT_APPLY not in window.buttons


def test_a_file_that_cannot_be_read_or_written_says_why(window: GatewayWindow) -> None:
    before = window.values
    window.path = window.folder / "missing" / "gateway.xml"
    for button in (
        S.GIRA_GATEWAY_IMPORT_XML,
        M.GIRA_GATEWAY_EXPORT_XML,
        S.GIRA_GATEWAY_EXPORT_REPORT,
    ):
        state = window.panel._state(window.device)
        state.error = ""
        window.do(button)
        assert state.error and state.error in window.messages
    assert window.values == before


def test_a_closed_file_dialog_does_nothing(window: GatewayWindow) -> None:
    before = sorted(window.folder.iterdir())
    for button in (
        S.GIRA_GATEWAY_IMPORT_XML,
        M.GIRA_GATEWAY_EXPORT_XML,
        S.GIRA_GATEWAY_EXPORT_REPORT,
    ):
        window.do(button)
        assert not window.panel._state(window.device).error
        assert IMPORT_APPLY not in window.buttons
    assert sorted(window.folder.iterdir()) == before


def test_the_report_is_the_chosen_one(window: GatewayWindow) -> None:
    window.path = window.folder / "report.html"
    window.do(S.GIRA_GATEWAY_EXPORT_REPORT)
    complete = window.path.read_text(encoding="utf-8")
    window.inputs = {"###gira-gateway-report-kind": 1}
    window.do(S.GIRA_GATEWAY_EXPORT_REPORT)
    overview = window.path.read_text(encoding="utf-8")
    assert "Effect 1" in complete and "Effect 1" not in overview
    assert "Lamp 1" in complete and "Lamp 1" in overview


def test_the_reports_have_names_without_titles_in_the_application(
    window: GatewayWindow, monkeypatch: pytest.MonkeyPatch
) -> None:
    titles = {REPORT_COMPLETE_TITLE, REPORT_OVERVIEW_TITLE}
    shown: dict[str, list[str]] = {}
    combo = ui.combo

    def noted(label: str, value: int, items: list[str]) -> tuple[bool, int]:
        shown[label] = items
        return combo(label, value, items)

    monkeypatch.setattr(ui, "combo", noted)
    monkeypatch.setattr(
        ui,
        "configuration",
        lambda device: {
            n: text for n, text in configuration(device).items() if n not in titles
        },
    )
    window.do(S.GIRA_GATEWAY_EXPORT_REPORT)
    assert shown["###gira-gateway-report-kind"] == ["Parameters", "Groups"]


def test_copy_cut_and_paste_in_the_tree(window: GatewayWindow) -> None:
    def menu(row: str, entry: str) -> None:
        window.frame(entry, menu=row)
        assert window.clicked == entry, (row, window.messages)

    before = window.values
    for source, target, changed in (
        ("scene-1-1-None", "scene-2-1-None", ("scene", 2)),
        ("effect-1-1-None", "effect-2-1-None", ("effect", 2)),
        ("step-1-1-None", "step-1-2-None", ("effect", 1)),
        ("channel-1-1-None", "channel-2-1-None", ("channel", 2)),
        ("ecg-1-1-1", "ecg-4-1-None", ("ecg", 4)),
    ):
        history = window.steps
        menu(source, S.CONTEXT_COPY)
        assert window.values == before
        menu(target, S.CONTEXT_PASTE)
        if source.startswith("effect"):
            assert read_effect(window.values, 2) == read_effect(before, 1)
        check_one_step(window, before, history, changed)
    # A cut ECG moves from its group only when it is pasted.
    history = window.steps
    menu("ecg-1-1-1", S.CONTEXT_CUT)
    assert window.values == before
    menu("members-2-1-None", S.CONTEXT_PASTE)
    ecgs = read_ecgs(window.values)
    assert (ecgs[0].groups, ecgs[3].groups) == ((), (2,))
    assert ecgs[3].name == "Lamp 1"
    check_one_step(window, before, history, ("ecg", 1), ("ecg", 4))


def test_the_keys_of_the_tree(window: GatewayWindow) -> None:
    before, history = window.values, window.steps
    io = imgui.get_io()
    # On a Mac, ImGui takes Cmd for Ctrl otherwise.
    io.config_mac_osx_behaviors = False

    def press(key: str) -> None:
        io.add_key_event(imgui.Key.mod_ctrl, True)
        window.frame(key=key)
        io.add_key_event(imgui.Key.mod_ctrl, False)
        window.frame()

    window.do("scene-1-1-None")
    press("c")
    window.do("scene-2-1-None")
    press("v")
    assert window.steps == history + 1
    check_one_step(window, before, history, ("scene", 2))
    window.frame(key="f2")
    window.frame()
    assert window.panel._state(window.device).tree_name == "Scene 2"
    window.do(TREE_CANCEL)
    window.frame(key="delete")
    window.do(TREE_APPLY)
    check_one_step(window, before, history, ("scene", 2))


@pytest.mark.parametrize("typed", [99, -20, 0])
@pytest.mark.parametrize(
    ("section", "label"),
    [
        ("effects", M.E64_EFFECTS),
        ("effects", M.GIRA_GATEWAY_STEP),
        ("scenes", S.DALI_SCENE),
        ("scenes", M.DALI_CHANNEL),
    ],
)
def test_the_page_is_drawn_on_after_a_number_that_does_not_exist_was_typed(
    window: GatewayWindow, section: str, label: str, typed: int
) -> None:
    history = window.steps
    window.inputs = {label: typed}
    window.frame(section=section)
    window.inputs = {}
    window.frame(section=section)
    assert window.steps == history


def _delete(window: GatewayWindow, **options: Any) -> None:
    with confirmed_native_changes():
        edit_configuration(window.project, window.device, enabled=False, **options)


@pytest.mark.parametrize(
    ("source", "target", "changed"),
    [
        ("scene-1-1-None", "scene-2-1-None", ("scene", 2)),
        ("effect-2-1-None", "effect-1-1-None", ("effect", 1)),
        ("step-2-1-None", "step-1-2-None", ("effect", 1)),
    ],
)
def test_paste_leaves_out_what_was_deleted_and_says_so(
    window: GatewayWindow, source: str, target: str, changed: tuple[str, int]
) -> None:
    def menu(row: str, entry: str) -> None:
        window.frame(entry, menu=row)
        assert window.clicked == entry, (row, window.messages)
        window.frame()

    steps = list(read_effect(window.values, 2))
    steps[0] = replace(steps[0], scenes=(1, 2))
    edit_configuration(
        window.project, window.device, action="effect", number=2, steps=steps
    )
    menu(source, S.CONTEXT_COPY)
    _delete(window, action="channel", number=35)
    scenes: list[int] = []
    if not source.startswith("scene"):
        _delete(window, action="scene", number=2)
        scenes.append(2)
    before, history = window.values, window.steps
    menu(target, S.CONTEXT_PASTE)
    left_out = M.GIRA_GATEWAY_LEFT_OUT([35], scenes)
    assert left_out in window.messages
    if source.startswith("scene"):
        assert [v.channel for v in read_scene(window.values, 2)] == [1]
        assert read_scene(window.values, 2) == read_scene(before, 1)
    else:
        position = 1 if source.startswith("step") else 0
        pasted = read_effect(window.values, 1)[position]
        assert (pasted.values, pasted.scenes) == ((), (1,))
        assert pasted.seconds == steps[0].seconds
    check_one_step(window, before, history, changed)

    # A paste that loses nothing takes the text away.
    menu(target, S.CONTEXT_COPY)
    menu(target, S.CONTEXT_PASTE)
    assert left_out not in window.messages


def test_a_deleted_channel_of_an_earlier_paste_can_be_taken_out(
    window: GatewayWindow,
) -> None:
    def stored(steps: list[GiraGatewayEffectStep]) -> None:
        save_configuration(
            window.project, window.device, set_effect(window.values, 2, steps)
        )

    _delete(window, action="channel", number=35)
    _delete(window, action="channel", number=2)
    gone = tuple(GiraGatewayEffectValue(n, 50, 3000) for n in (2, 35))
    stored([GiraGatewayEffectStep(gone, (3,)), GiraGatewayEffectStep()])
    window.inputs = {M.E64_EFFECTS: 2}
    window.do(section="effects")
    window.inputs = {M.DALI_CHANNEL: 2}
    window.do(S.GIRA_DALI_UNASSIGN)
    step = read_effect(window.values, 2)[0]
    assert [v.channel for v in step.values] == [35], window.messages

    # None can be added, also not once more.
    before = window.values
    for steps, missing in (
        ([step, GiraGatewayEffectStep((gone[0],))], "channels"),
        ([step, GiraGatewayEffectStep((gone[1],))], "channels"),
        ([step, GiraGatewayEffectStep(scenes=(3,))], "scenes"),
    ):
        with pytest.raises(ValueError, match=f"Create effect {missing} first"):
            edit_configuration(
                window.project, window.device, action="effect", number=2, steps=steps
            )
    assert window.values == before
