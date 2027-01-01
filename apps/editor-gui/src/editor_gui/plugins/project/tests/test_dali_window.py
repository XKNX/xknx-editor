"""What the user does in the DALI commissioning window (MDT, Theben), what reaches the (simulated)
gateway, and what the window and the project say afterwards."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import Mock
from xml.etree import ElementTree as ET

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests.dali_window_support import (
    _application as _application,
)
from editor_gui.plugins.project.tests.dali_window_support import _project as _project
from editor_gui.plugins.project.tests.dali_window_support import _window as _window
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.tests.dali_window import lamp
from xknxeditor.app.plugins.project.tests.dali_window_support import (
    GROUPS,
    NEW,
    POST,
    REPLACE,
    SAVED_SCENES,
    SCENES,
    TEMPLATES,
)
from xknxeditor.dali.backup_store import (
    BackupSceneItem,
    BackupStore,
    BackupTplCommand,
    BackupTplMember,
    dump_backup_store,
)
from xknxeditor.dali.connection import DaliCommissioningError
from xknxeditor.proj import ProjectWriteError, WriteProblem

from .dali_window import DaliWindow

BLOB = "DaliGC16-Backup-Store"


def _scan(window: DaliWindow) -> None:
    window.click(M.DALI_SCAN)
    window.settle()


def _saved(window: DaliWindow, channel: int = 0) -> ET.Element | None:
    """The backup of a channel in the project."""
    name = BLOB if channel == 0 else f"{BLOB}.{channel}"
    data = window.project.device_binary_data(window.device, name)
    return None if data is None else ET.fromstring(data.decode("utf-16-le"))


def _nothing_saved(window: DaliWindow) -> bool:
    return _saved(window, 0) is None and _saved(window, 1) is None


# --- what the tables show is what is sent --------------------------------------------------------


def test_the_groups_changed_in_the_table_are_sent_and_saved(window: DaliWindow) -> None:
    _scan(window)
    assert window.groups() == {0: "1", 1: "2", 2: M.DALI_GROUP_SINGLE}
    window.group(0, "7")
    window.group(2, S.DALI_GROUP_UNASSIGNED)
    assert window.groups() == {0: "7", 1: "2", 2: S.DALI_GROUP_UNASSIGNED}
    window.confirm(GROUPS)
    assert window.gateway.sent == [("groups", 0, {0: (0, 7), 2: (2, 32)})]
    assert window.groups() == {0: "7", 1: "2", 2: S.DALI_GROUP_UNASSIGNED}
    saved = _saved(window)
    assert saved is not None and _saved(window, 1) is None
    ecg = saved.find("ecgs/ECG[@index='0']")
    assert ecg is not None and ecg.get("groupindex") == "7"
    # Nothing is left to program.
    window.click(GROUPS)
    assert S.DALI_CONFIRM_ASSIGNMENT not in window.settle()
    assert len(window.gateway.sent) == 1


def test_each_channel_gets_its_own_edits(window: DaliWindow) -> None:
    _scan(window)
    window.group(1, "5")
    window.level(1, 10)
    window.channel(1)
    assert S.DALI_SCAN_HINT in window.texts  # not the other channel's lamps
    _scan(window)
    assert window.groups() == {0: "3", 1: "4"}
    window.group(1, "6")
    window.level(3, 30)
    window.channel(0)
    assert window.groups() == {0: "1", 1: "5", 2: M.DALI_GROUP_SINGLE}
    window.channel(1)
    window.confirm(GROUPS)
    window.confirm(SCENES)
    assert window.gateway.sent == [
        ("groups", 1, {1: (1, 6)}),
        ("scenes", 1, {0: {3: 30}}),
    ]
    assert _saved(window, 0) is None and _saved(window, 1) is not None
    window.channel(0)
    window.gateway.sent.clear()
    window.confirm(GROUPS)
    window.confirm(SCENES)
    assert window.gateway.sent == [
        ("groups", 0, {1: (1, 5)}),
        ("scenes", 0, {0: {1: 10}}),
    ]
    assert _saved(window, 0) is not None


def test_the_levels_of_every_scene_shown_are_sent(window: DaliWindow) -> None:
    _scan(window)
    window.level(1, 128)
    window.level(2, 999)  # above the highest level
    window.scene(4)
    window.level(2, 5)
    window.confirm(SCENES)
    assert window.gateway.sent == [("scenes", 0, {0: {1: 128, 2: 255}, 4: {2: 5}})]
    saved = _saved(window)
    assert saved is not None
    item = saved.find("scenes/Scene[@index='0']/SceneItem[@itemindex='1']")
    assert item is not None and item.get("value") == "50"
    # The scenes the gateway had before are in the new backup too.
    assert saved.find("scenes/Scene[@index='3']/SceneItem") is not None
    window.click(SCENES)
    assert S.DALI_CONFIRM_SCENES not in window.settle()


def test_a_scene_can_switch_a_group_off(window: DaliWindow) -> None:
    """0 is what a level nobody set shows, so it needs the tick to be sent."""
    _scan(window)
    assert S.DALI_SCENE_LEVELS_HINT in window.texts
    window.click(SCENES)
    assert S.DALI_CONFIRM_SCENES not in window.settle()
    window.click("##set1")
    window.click("##set2")
    window.click("##set2")
    window.confirm(SCENES)
    assert window.gateway.sent == [("scenes", 0, {0: {1: 0}})]


def test_a_level_that_is_no_longer_shown_is_not_sent(window: DaliWindow) -> None:
    _scan(window)
    window.level(1, 100)
    window.level(2, 50)
    window.group(0, "2")  # nobody is left in group 1
    hidden = S.DALI_SCENE_LEVELS_HIDDEN.format(
        groups=S.DALI_GROUP_NUMBER.format(number=1)
    )
    assert hidden in window.settle()
    assert not window.drawn(window.level_field(1))
    window.confirm(SCENES)
    assert window.gateway.sent == [("scenes", 0, {0: {2: 50}})]
    window.group(0, "1")  # it was kept
    assert hidden not in window.settle()
    window.confirm(SCENES)
    assert window.gateway.sent[1:] == [("scenes", 0, {0: {1: 100}})]


def test_an_edit_made_while_programming_is_not_taken_for_programmed(
    window: DaliWindow,
) -> None:
    _scan(window)
    window.group(0, "7")
    window.group(1, "8")
    window.hold = True
    window.confirm(GROUPS)
    window.group(0, "9")
    window.release()
    assert window.gateway.sent == [("groups", 0, {0: (0, 7), 1: (1, 8)})]
    assert window.groups()[0] == "9"
    window.confirm(GROUPS)
    assert window.gateway.sent[1:] == [("groups", 0, {0: (0, 9)})]


def test_a_level_changed_while_programming_is_not_taken_for_programmed(
    window: DaliWindow,
) -> None:
    _scan(window)
    window.level(1, 10)
    window.level(2, 20)
    window.hold = True
    window.confirm(SCENES)
    window.level(1, 30)
    window.release()
    assert window.gateway.sent == [("scenes", 0, {0: {1: 10, 2: 20}})]
    window.confirm(SCENES)
    assert window.gateway.sent[1:] == [("scenes", 0, {0: {1: 30}})]


# --- the questions -------------------------------------------------------------------------------


def _edit(window: DaliWindow) -> None:
    _scan(window)
    window.group(0, "7")
    window.level(2, 50)


@pytest.mark.parametrize("answer", ["cancel", "escape"])
@pytest.mark.parametrize(
    ("button", "question"),
    [
        (NEW, S.DALI_CONFIRM_NEW),
        (POST, f"{S.DALI_CONFIRM_POST_POWER}\n{S.DALI_CONFIRM_POST}"),
        (REPLACE, S.E64_REPLACE_CONFIRM),
        (GROUPS, S.DALI_CONFIRM_ASSIGNMENT),
        (SCENES, S.DALI_CONFIRM_SCENES),
    ],
)
def test_nothing_is_sent_before_the_answer_or_after_cancel(
    window: DaliWindow, button: str, question: str, answer: str
) -> None:
    _edit(window)
    window.click(button)
    assert question in window.settle()
    assert window.started == 1  # the scan
    if answer == "cancel":
        window.click(S.DALI_CANCEL)
    else:
        window.key(imgui.Key.escape)
    assert question not in window.settle()
    assert window.started == 1 and not window.gateway.sent
    assert window.groups()[0] == "7"


@pytest.mark.parametrize(("button", "kind"), [(NEW, "new"), (POST, "post")])
def test_an_installation_shows_the_lamps_it_found(
    window: DaliWindow, button: str, kind: str
) -> None:
    window.gateway.found[1] = [lamp(5, 4, 0xB7)]
    window.channel(1)
    window.confirm(button)
    assert window.gateway.sent == [(kind, 1)]
    assert window.groups() == {5: "4"}
    window.channel(0)
    assert window.groups() == {}


def test_a_replacement_keeps_the_edits_of_the_other_lamps(window: DaliWindow) -> None:
    _scan(window)
    window.group(0, "7")
    window.group(1, "8")
    window.gateway.found[0] = [lamp(0, 1, 0xA0), lamp(1, 2, 0xAA), lamp(2, 16, 0xA2)]
    window.confirm(REPLACE)
    assert window.gateway.sent == [("replace", 0)]
    assert window.groups() == {0: "7", 1: "2", 2: M.DALI_GROUP_SINGLE}
    assert S.DALI_LAMP_EDITS_LOST.format(changes="#1 (8)") in window.texts
    assert M.DALI_SCAN_OUTDATED not in window.texts
    assert _saved(window) is not None


def test_a_question_does_not_outlive_the_connection(window: DaliWindow) -> None:
    window.click(NEW)
    assert S.DALI_CONFIRM_NEW in window.settle()
    window.connection._xknx = None
    assert S.DALI_CONNECT_HINT in window.settle()
    window.connection._xknx = object()
    assert S.DALI_CONFIRM_NEW not in window.settle()
    assert not window.started


# --- another scan --------------------------------------------------------------------------------


def test_a_scan_keeps_the_edits_of_the_same_lamps_and_names_the_lost_ones(
    window: DaliWindow,
) -> None:
    window.gateway.lamps[0].append(lamp(3, 2, 0xA3))
    _scan(window)
    for slot, group in ((0, "7"), (1, "8"), (2, "9")):
        window.group(slot, group)
    window.level(8, 77)
    # Another lamp at 1, none at 2 and a new one at 4.
    window.gateway.lamps[0] = [
        *(lamp(0, 1, 0xA0), lamp(1, 2, 0xAF), lamp(3, 2, 0xA3), lamp(4, 1, 0xA4))
    ]
    _scan(window)
    assert window.groups() == {0: "7", 1: "2", 3: "2", 4: "1"}
    assert S.DALI_LAMP_EDITS_LOST.format(changes="#1 (8), #2 (9)") in window.texts
    hidden = S.DALI_GROUP_NUMBER.format(number=8)
    assert S.DALI_SCENE_LEVELS_HIDDEN.format(groups=hidden) in window.texts
    window.confirm(GROUPS)
    assert window.gateway.sent == [("groups", 0, {0: (0, 7)})]


def test_lamps_without_a_known_long_address_are_not_taken_for_the_same(
    window: DaliWindow,
) -> None:
    window.gateway.lamps[0] = [lamp(0, 1, 0)]
    _scan(window)
    window.group(0, "7")
    _scan(window)
    assert window.groups() == {0: "1"}
    assert S.DALI_LAMP_EDITS_LOST.format(changes="#0 (7)") in window.texts


@pytest.mark.parametrize("button", [NEW, POST, REPLACE])
def test_after_an_installation_that_failed_the_groups_wait_for_a_scan(
    window: DaliWindow, button: str
) -> None:
    _scan(window)
    window.group(0, "7")
    window.gateway.found[0] = [lamp(0, 1, 0xA2), lamp(1, 2, 0xA0)]
    window.gateway.failure = RuntimeError("no answer")
    texts = window.confirm(button)
    assert any("no answer" in text for text in texts)
    assert M.DALI_SCAN_OUTDATED in texts
    window.gateway.sent.clear()
    window.click(GROUPS)
    assert S.DALI_CONFIRM_ASSIGNMENT not in window.settle()
    assert not window.gateway.sent
    _scan(window)
    assert M.DALI_SCAN_OUTDATED not in window.texts
    assert S.DALI_LAMP_EDITS_LOST.format(changes="#0 (7)") in window.texts


# --- failures ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("failure", "said"),
    [
        (RuntimeError("no answer"), "RuntimeError: no answer"),
        (ConnectionError("tunnel lost"), "ConnectionError: tunnel lost"),
        (asyncio.CancelledError(), M.OPERATION_CANCELED),
    ],
)
@pytest.mark.parametrize("button", [GROUPS, SCENES])
def test_what_did_not_finish_is_shown_and_not_taken_for_programmed(
    window: DaliWindow, button: str, failure: BaseException, said: str
) -> None:
    _edit(window)
    window.gateway.failure = failure
    assert said in window.confirm(button)
    assert _nothing_saved(window)
    first = window.gateway.sent.copy()
    window.confirm(button)  # the edits are still there
    assert window.gateway.sent == [*first, *first]
    assert said not in window.texts
    assert not _nothing_saved(window)


def test_the_reason_is_shown_also_without_the_connection(window: DaliWindow) -> None:
    _edit(window)
    window.hold = True
    window.confirm(GROUPS)
    window.gateway.failure = ConnectionError("tunnel lost")
    window.connection._xknx = None
    window.release()
    texts = window.settle()
    assert S.DALI_CONNECT_HINT in texts
    assert "ConnectionError: tunnel lost" in texts
    window.connection._xknx = object()
    assert window.groups()[0] == "7"
    assert _nothing_saved(window)


def test_an_operation_canceled_while_it_ran_says_so(window: DaliWindow) -> None:
    _edit(window)
    window.hold = True
    window.confirm(GROUPS)
    window.plugin.operations.program_queue.cancel_current()
    assert M.OPERATION_CANCELED_BY_USER in window.settle()
    assert window.groups()[0] == "7"
    assert not window.gateway.sent and _nothing_saved(window)


_WRITES: list[Callable[[DaliWindow], Any]] = [
    lambda w: w.click(M.DALI_ALL_ON),
    lambda w: w.click(M.DALI_ALL_OFF),
    lambda w: w.click(f"{M.DALI_BLINK}##blink0"),
    lambda w: w.click(f"{M.DALI_STOP}##stop0"),
    *(
        lambda w, b=button: w.confirm(b)
        for button in (NEW, POST, REPLACE, GROUPS, SCENES)
    ),
]


@pytest.mark.parametrize("action", _WRITES)
def test_block_bus_writes_sends_nothing_and_says_so(
    window: DaliWindow, action: Callable[[DaliWindow], Any]
) -> None:
    _edit(window)
    window.connection.block_bus_writes = True
    action(window)
    assert any("Block Bus Writes" in text for text in window.settle())
    assert window.started == 1 and not window.gateway.sent
    assert _nothing_saved(window)
    assert M.DALI_SCAN_OUTDATED not in window.texts
    _scan(window)  # reading is allowed
    assert window.started == 2
    assert not any("Block Bus Writes" in text for text in window.texts)


def test_without_a_connection_the_window_offers_nothing(window: DaliWindow) -> None:
    _edit(window)
    window.connection._xknx = None
    assert S.DALI_CONNECT_HINT in window.settle()
    assert not window._rects


def test_the_buttons_in_the_table_act_on_their_lamp(window: DaliWindow) -> None:
    window.channel(1)
    _scan(window)
    window.click(f"{M.DALI_BLINK}##blink1")
    window.click(f"{M.DALI_STOP}##stop0")
    window.click(M.DALI_ALL_ON)
    window.click(M.DALI_ALL_OFF)
    assert window.gateway.sent == [
        ("blink", 1, 1, True),
        ("blink", 1, 0, False),
        ("all", 1, True),
        ("all", 1, False),
    ]


# --- another device or project meanwhile ---------------------------------------------------------


@pytest.mark.parametrize("change", ["device", "channel"])
def test_a_late_result_stays_with_its_gateway_and_channel(
    window: DaliWindow, change: str
) -> None:
    _edit(window)
    window.hold = True
    window.confirm(GROUPS)
    if change == "device":
        window.shown = 1
    else:
        window.dali._active_channel[window.dali._key(window.device)] = 1
    assert S.DALI_SCAN_HINT in window.settle()
    window.release()
    assert S.DALI_SCAN_HINT in window.settle()
    assert window.groups() == {}
    if change == "device":
        assert _nothing_saved(window)
        window.shown = 0
    else:
        window.channel(0)
    assert _saved(window) is not None and _saved(window, 1) is None
    assert window.groups()[0] == "7"


@pytest.mark.parametrize("button", [GROUPS, SCENES, M.DALI_SCAN])
def test_a_project_opened_meanwhile_gets_nothing(
    window: DaliWindow, tmp_path: Path, button: str
) -> None:
    _edit(window)
    window.hold = True
    window.click(button)
    if button != M.DALI_SCAN:
        window.click(S.DALI_CONTINUE)
    window.project.save_as(tmp_path / "copy.xknx")
    assert S.DALI_SCAN_HINT in window.settle()
    window.release()
    assert S.DALI_SCAN_HINT in window.settle()
    assert _nothing_saved(window)
    _scan(window)
    assert not any(state.edits.slots() for state in window.dali._ui.values())


def test_a_gateway_deleted_meanwhile_is_not_saved(window: DaliWindow) -> None:
    _edit(window)
    window.hold = True
    window.confirm(GROUPS)
    window.project.remove_device(window.device.node_id)
    window.release()
    assert window.gateway.sent
    assert _nothing_saved(window)  # the second gateway is the first one now
    assert S.DALI_SCAN_HINT in window.settle()


# --- which lamp is which ECG of the project ------------------------------------------------------


def _plan(window: DaliWindow, *, used: bool = True, channel: int = 0) -> None:
    """Save DALI data with a named ECG in group 5 and, if ``used``, a time control."""
    store = BackupStore.defaults(individual_address="1.1.1")
    store.ecgs[8].description, store.ecgs[8].groupindex = "Hall", 5
    if used:
        template = store.templates[0]
        template.mode, template.is_dirty = "Enabled", True
        template.members = [BackupTplMember("Dali.DcaApp.Group", 5)]
        template.commands = [
            BackupTplCommand("SetValue", "30", "VFadeIn0", "07:30", "1111111")
        ]
    name = BLOB if channel == 0 else f"{BLOB}.{channel}"
    window.project.persist_device_blob(window.device, name, dump_backup_store(store))


def test_a_lamp_found_becomes_a_planned_ecg(window: DaliWindow) -> None:
    _plan(window)
    _scan(window)
    assert window.numbers() == {0: "1 (#0)", 1: "2 (#1)", 2: "3 (#2)"}
    window.number(0, "9: Hall")
    assert window.numbers()[0] == "9: Hall"
    assert window.groups()[0] == "5"  # the group planned for it
    window.confirm(GROUPS)
    assert window.gateway.sent == [("groups", 0, {0: (8, 5)})]
    assert window.numbers()[0] == "9: Hall (#0)"
    assert M.DALI_SCAN_OUTDATED not in window.texts
    saved = _saved(window)
    assert saved is not None
    row = saved.find("ecgs/ECG[@index='8']")
    lamp_row = saved.find("devecgs/DevECG[@index='0']")
    assert row is not None and lamp_row is not None
    assert [row.get(k) for k in ("short-address", "groupindex", "description")] == [
        *("0", "5", "Hall")
    ]
    assert lamp_row.get("short-address") == "8"


def test_two_lamps_change_places_and_back(window: DaliWindow) -> None:
    _scan(window)
    window.number(0, "2 (#1)")
    assert window.numbers() == {0: "2 (#1)", 1: "1 (#0)", 2: "3 (#2)"}
    assert window.groups() == {0: "2", 1: "1", 2: M.DALI_GROUP_SINGLE}
    window.number(0, "1 (#0)")
    window.click(GROUPS)  # nothing is left to program
    assert S.DALI_CONFIRM_ASSIGNMENT not in window.settle()
    window.number(0, "2 (#1)")
    window.confirm(GROUPS)
    assert window.gateway.sent == [("groups", 0, {0: (1, 2), 1: (0, 1)})]
    assert window.numbers() == {0: "2 (#0)", 1: "1 (#1)", 2: "3 (#2)"}


def test_a_number_set_back_while_programming_is_still_a_change(
    window: DaliWindow,
) -> None:
    _scan(window)
    window.number(2, "9")
    window.hold = True
    window.confirm(GROUPS)
    window.number(2, "3 (#2)")
    window.release()
    assert window.numbers()[2] == "3"
    window.confirm(GROUPS)
    assert window.gateway.sent[1:] == [("groups", 0, {2: (2, 16)})]


def test_a_scan_that_finds_another_lamp_drops_its_number(window: DaliWindow) -> None:
    _scan(window)
    window.number(0, "2 (#1)")
    window.gateway.lamps[0][1].long_address = 0xFF
    _scan(window)
    changes = f"#0 ({M.E64_ECG} 2, 2), #1 ({M.E64_ECG} 1, 1)"
    assert S.DALI_LAMP_EDITS_LOST.format(changes=changes) in window.texts
    assert window.numbers() == {0: "1 (#0)", 1: "2 (#1)", 2: "3 (#2)"}


def test_after_numbers_that_failed_to_program_a_scan_is_needed(
    window: DaliWindow,
) -> None:
    _scan(window)
    window.number(0, "9")
    window.gateway.failure = RuntimeError("no answer")
    window.confirm(GROUPS)
    assert M.DALI_SCAN_OUTDATED in window.texts
    assert window.numbers()[0] == "9"  # the change is still there


# --- the time control the project has saved ------------------------------------------------------


def test_the_saved_time_control_is_programmed_and_shown(window: DaliWindow) -> None:
    assert window.drawn(TEMPLATES) == 0  # nothing saved
    _plan(window)
    window.click(TEMPLATES)
    assert S.DALI_CONFIRM_TEMPLATES in window.settle()
    window.click(S.DALI_CANCEL)
    assert not window.gateway.sent
    window.confirm(TEMPLATES)
    assert window.gateway.sent == [("templates", 0, list(range(16)))]
    shown = window.dali._ui[window.dali._key(window.device), 0].templates
    assert shown is not None
    assert [(t.gateway.index, t.same) for t in shown.templates] == [(0, True)]
    saved = _saved(window)
    assert saved is not None
    assert {t.get("isDirty") for t in saved.findall("templates/*")} == {"False"}


def test_the_time_control_of_the_channel_shown_is_programmed(
    window: DaliWindow,
) -> None:
    _plan(window, channel=1)
    window.settle()
    assert window.drawn(TEMPLATES) == 0
    window.channel(1)
    window.confirm(TEMPLATES)
    assert [sent[:2] for sent in window.gateway.sent] == [("templates", 1)]


def test_an_empty_time_control_asks_before_it_deletes(window: DaliWindow) -> None:
    _plan(window, used=False)
    window.click(TEMPLATES)
    texts = window.settle()
    assert S.DALI_CONFIRM_CLEAR_TEMPLATES in texts
    assert S.DALI_CONFIRM_TEMPLATES not in texts
    _plan(window)  # edited over MCP while the question is open
    window.click(S.DALI_CONTINUE)
    assert M.E64_CONFIGURATION_CHANGED in window.settle()
    assert not window.gateway.sent


def test_a_time_control_edited_while_it_is_programmed_is_kept(
    window: DaliWindow,
) -> None:
    _plan(window)
    window.hold = True
    window.confirm(TEMPLATES)
    _plan(window, used=False)
    window.release()
    assert M.E64_CONFIGURATION_CHANGED in window.settle()
    # The gateway has what was sent, the project what was edited, and the comparison shows it.
    saved = _saved(window)
    assert saved is not None and not saved.findall("templates/Tpl/Commands/TplCmd")
    shown = window.dali._ui[window.dali._key(window.device), 0].templates
    assert shown is not None and [t.same for t in shown.templates] == [False]


def test_a_time_control_that_cannot_be_sent_says_why(window: DaliWindow) -> None:
    store = BackupStore.defaults(individual_address="1.1.1")
    store.ecgs[8].groupindex = 5
    store.templates[0].members = [BackupTplMember("Dali.DcaApp.ECG", 8)]
    window.project.persist_device_blob(window.device, BLOB, dump_backup_store(store))
    window.click(TEMPLATES)
    assert any("ECG 9 belongs to a group" in text for text in window.settle())
    assert S.DALI_CONFIRM_TEMPLATES not in window.texts and not window.gateway.sent


# --- the scenes the project has saved ------------------------------------------------------------


DELETE = S.DALI_DELETE_EMPTY_SCENES + "##delete_scenes"


def _marked(window: DaliWindow) -> list[str | None]:
    """The scenes the project has marked as not programmed."""
    saved = _saved(window)
    assert saved is not None
    slots = saved.findall("scenes/Scene[@isDirty='True']")
    return [slot.get("index") for slot in slots]


def _plan_scenes(window: DaliWindow, *, value: int = 40, channel: int = 0) -> None:
    """Save DALI data with a named scene 2 and an emptied scene 5."""
    store = BackupStore.defaults(individual_address="1.1.1")
    scene = store.scenes[1]
    scene.description, scene.is_dirty = "Evening", True
    scene.items = [BackupSceneItem("Dali.DcaApp.Group", 2, value=value)]
    store.scenes[4].is_dirty = True
    name = BLOB if channel == 0 else f"{BLOB}.{channel}"
    window.project.persist_device_blob(window.device, name, dump_backup_store(store))


def test_the_saved_scenes_are_named_programmed_and_shown(window: DaliWindow) -> None:
    window.settle()
    assert window.drawn(SAVED_SCENES) == 0  # nothing saved
    _plan_scenes(window)
    _scan(window)
    window.click(SAVED_SCENES)
    question = [
        S.DALI_CONFIRM_SAVED_SCENES,
        S.DALI_SCENES_REPLACED.format(scenes="2 (Evening)"),
    ]
    assert "\n".join(question) in window.settle()
    window.click(S.DALI_CANCEL)
    assert not window.gateway.sent
    window.confirm(SAVED_SCENES)
    assert window.gateway.sent == [("saved scenes", 0, {1: {2: 102}})]
    assert _marked(window) == ["4"]  # empty in the project, and left alone
    # Only when the user says so, the empty one is deleted in the gateway.
    window.click(SAVED_SCENES)
    window.settle()
    window.click(DELETE.format(scenes="5"))
    window.click(S.DALI_CONTINUE)
    window.settle()
    assert window.gateway.sent[1:] == [("saved scenes", 0, {1: {2: 102}, 4: {}})]
    assert _marked(window) == []
    # The levels below are those the gateway has now.
    levels = window.dali._ui[window.dali._key(window.device), 0].scene_levels
    assert levels == {1: {2: 102}, 4: {}}


@pytest.mark.parametrize("button", [SAVED_SCENES, TEMPLATES])
@pytest.mark.parametrize(
    "error",
    [
        ValueError("The project is being saved"),
        DaliCommissioningError("incomplete scenes"),
        ProjectWriteError(WriteProblem.FULL, "The disk is full"),
    ],
    ids=lambda error: type(error).__name__,
)
def test_what_was_sent_but_not_stored_says_why(
    window: DaliWindow,
    monkeypatch: pytest.MonkeyPatch,
    button: str,
    error: Exception,
) -> None:
    _plan_scenes(window) if button == SAVED_SCENES else _plan(window)
    monkeypatch.setattr(window.project, "persist_dali_backup", Mock(side_effect=error))
    window.confirm(button)
    assert window.gateway.sent and str(error) in window.settle()


@pytest.mark.parametrize("button", [SAVED_SCENES, TEMPLATES, REPLACE])
def test_saved_data_that_cannot_be_read_says_why(
    window: DaliWindow, button: str
) -> None:
    _scan(window)
    window.project.persist_device_blob(window.device, BLOB, b"broken")
    window.click(button)
    if button == REPLACE:
        window.click(S.DALI_CONTINUE)
    assert any("syntax error" in text for text in window.settle())
    assert not window.gateway.sent


def test_with_only_an_emptied_scene_the_tick_is_needed(window: DaliWindow) -> None:
    store = BackupStore.defaults(individual_address="1.1.1")
    store.scenes[4].is_dirty = True
    window.project.persist_device_blob(window.device, BLOB, dump_backup_store(store))
    window.confirm(SAVED_SCENES)
    assert not window.gateway.sent
    window.click(DELETE.format(scenes="5"))
    window.click(S.DALI_CONTINUE)
    window.settle()
    assert window.gateway.sent == [("saved scenes", 0, {4: {}})]
    # The tick is not kept for the next question.
    window.project.persist_device_blob(window.device, BLOB, dump_backup_store(store))
    window.confirm(SAVED_SCENES)
    assert len(window.gateway.sent) == 1


def test_the_scenes_of_the_channel_shown_are_programmed(window: DaliWindow) -> None:
    _plan_scenes(window, channel=1)
    window.channel(1)
    window.confirm(SAVED_SCENES)
    assert [sent[:2] for sent in window.gateway.sent] == [("saved scenes", 1)]


def test_scenes_edited_while_the_question_is_open_are_not_sent(
    window: DaliWindow,
) -> None:
    _plan_scenes(window)
    window.click(SAVED_SCENES)
    window.settle()
    _plan_scenes(window, value=50)  # over MCP
    window.click(S.DALI_CONTINUE)
    assert any(M.E64_CONFIGURATION_CHANGED in text for text in window.settle())
    assert not window.gateway.sent


def test_scenes_that_failed_to_program_stay_marked(window: DaliWindow) -> None:
    _plan_scenes(window)
    window.gateway.failure = RuntimeError("no answer")
    window.confirm(SAVED_SCENES)
    assert any("no answer" in text for text in window.texts)
    saved = _saved(window)
    assert saved is not None
    scene = saved.find("scenes/Scene[@index='1']")
    assert scene is not None and scene.get("isDirty") == "True"


def test_without_saved_scenes_the_window_says_so(window: DaliWindow) -> None:
    _plan(window)  # only a time control
    window.click(SAVED_SCENES)
    assert M.DALI_NO_SAVED_SCENES in window.settle()
    assert S.DALI_CONFIRM_SAVED_SCENES not in window.texts and not window.gateway.sent
