"""What the user does in the DALI commissioning window (MDT, Theben), what reaches the (simulated)
gateway, and what the window and the project say afterwards."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from xml.etree import ElementTree as ET

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.base import Logger
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.project.messages import S as M
from editor_gui.plugins.project.service import ProjectService
from editor_gui.plugins.project.strings import S
from xknxeditor.prod import parse_application_xml
from xknxeditor.prod.application import Application

from .dali_window import APP_ID, DaliWindow, lamp
from .e64pro_window import imgui_screen

ROOT = next(p for p in Path(__file__).parents if (p / "packages/dali").exists())
BLOB = "DaliGC16-Backup-Store"
NEW, POST = M.DALI_NEW_INSTALLATION, M.DALI_POST_INSTALLATION
GROUPS, SCENES = M.DALI_PROGRAM_GROUPS, M.DALI_PROGRAM_SCENES
REPLACE = M.E64_BUS_ACTIONS["replace"]


@pytest.fixture(name="application", scope="module")
def _application() -> Application:
    sample = parse_application_xml(
        (ROOT / "packages/download/tests/fixtures/powertool/21.xml").read_bytes(),
        "M-0007",
    )[0]
    return Application(replace(sample.program, id=APP_ID), sample.version, "M-0083")


@pytest.fixture(name="project")
def _project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, application: Application
) -> Iterator[ProjectService]:
    """A project with two gateways of two DALI channels each."""
    project = ProjectService(CatalogService(tmp_path / "catalog.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    project.new(tmp_path / "fixture.xknx")
    monkeypatch.setattr(project, "_resolve_app", lambda *_: application)
    monkeypatch.setattr(project, "_application_source", lambda *_: None)
    monkeypatch.setattr(
        project, "get_device_info", lambda _: SimpleNamespace(order_number="SCN-DA642")
    )
    try:
        for name in ("First", "Second"):
            project.add_device("P-1", "HP-1", name, application)
        yield project
    finally:
        project.close()


@pytest.fixture(name="window")
def _window(
    project: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> Iterator[DaliWindow]:
    with imgui_screen():
        window = DaliWindow(project, monkeypatch)
        window.settle()
        yield window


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
    assert S.DALI_CONFIRM_GROUPS not in window.settle()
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
        (POST, S.DALI_CONFIRM_POST),
        (REPLACE, S.E64_REPLACE_CONFIRM),
        (GROUPS, S.DALI_CONFIRM_GROUPS),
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
    assert S.DALI_GROUP_EDITS_LOST.format(changes="#1 (8)") in window.texts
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
    assert S.DALI_GROUP_EDITS_LOST.format(changes="#1 (8), #2 (9)") in window.texts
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
    assert S.DALI_GROUP_EDITS_LOST.format(changes="#0 (7)") in window.texts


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
    assert S.DALI_CONFIRM_GROUPS not in window.settle()
    assert not window.gateway.sent
    _scan(window)
    assert M.DALI_SCAN_OUTDATED not in window.texts
    assert S.DALI_GROUP_EDITS_LOST.format(changes="#0 (7)") in window.texts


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
    assert not any(state.group_edits for state in window.dali._ui.values())


def test_a_gateway_deleted_meanwhile_is_not_saved(window: DaliWindow) -> None:
    _edit(window)
    window.hold = True
    window.confirm(GROUPS)
    window.project.remove_device(window.device.node_id)
    window.release()
    assert window.gateway.sent
    assert _nothing_saved(window)  # the second gateway is the first one now
    assert S.DALI_SCAN_HINT in window.settle()
