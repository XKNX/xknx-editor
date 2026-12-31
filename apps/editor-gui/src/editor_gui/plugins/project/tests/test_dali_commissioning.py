"""Logic tests for the DALI commissioning tab (gating + async op-runner state machine).

The imgui rendering isn't unit-tested; this covers the parts that decide behaviour: which devices
show the tab, and that a started operation toggles busy / stashes a scan result / surfaces errors.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest
from xknx.exceptions import ManagementConnectionTimeout

from editor_gui.plugins.project.ui.dali_commissioning import (
    DaliCommissioningPanel,
    _scenes_from,
)
from xknxeditor.app.dali_assignment import LampEdits
from xknxeditor.app.dali_lamps import LampNumbers
from xknxeditor.app.programming_dali import (
    GatewayTables,
    dali_channel_count,
    dali_object_index_base,
    is_dali_dca_app,
)
from xknxeditor.dali.configuration import compile_configuration
from xknxeditor.dali.connection import DaliCommissioningError
from xknxeditor.dali.model import (
    DaliBusState,
    EcgAssignment,
    EcgState,
    Scene,
    SceneValue,
    Template,
    TemplateCommand,
)
from xknxeditor.dali.verification import verify_templates
from xknxeditor.download.errors import UnexpectedAnswer

# Siblings of other brands: order number and number of lines.
_SIBLINGS = {
    "M-00EF_A-DA22-11-9CCD": ("4101-145-11", 1),  # IPAS, one line
    "M-00EF_A-DA23-11-6593": ("4101-145-21", 2),  # IPAS, two lines
    "M-00B6_A-DA22-11-489B-O00EF": ("EK-BF1-TP-D1", 1),  # Ekinex, one line
    "M-00B6_A-DA23-11-18C6-O00EF": ("EK-BF1-TP-D2", 2),  # Ekinex, two lines
    "M-019C_A-C030-11-DF04-O00EF": (
        "GRDALI-TW02-KNX",
        2,
    ),  # Johnson Controls, two lines, v1.1
    "M-019C_A-C02F-40-462D-O00EF": ("GRDALI-TW01-KNX", 1),  # Johnson Controls, one line
    "M-019C_A-C030-40-B402-O00EF": (
        "GRDALI-TW02-KNX",
        2,
    ),  # Johnson Controls, two lines
    "M-006C_A-C02F-40-06FB-O00EF": ("IC01D01DAL", 1),  # Eelectron, one line
}
# Siblings of the Theben P64 V2, all with one line.
_P64_SIBLINGS = {
    "M-0064_A-7311-21-35AD-O00EF": "MTN6725-0101",  # Schneider
    "M-006C_A-C031-21-DA28-O00EF": "IC01D03DAL",  # Eelectron
    "M-019C_A-C031-21-9348-O00EF": "GRDALI-TW13-KNX",  # Johnson Controls
    "M-0077_A-DA11-21-A287-O00EF": "INKNXDAL0640300",  # Intesis
}


def test_gating_matches_only_dali_dca_apps() -> None:
    assert is_dali_dca_app("M-0083_A-0154-40-0F69-O00EF")  # MDT
    assert is_dali_dca_app("M-0083_A-0155-11-FA68-O00EF")  # MDT
    assert is_dali_dca_app("M-0083_A-0153-21-8829-O00EF")  # MDT Pro64
    # The layout of its version 1 is unknown.
    assert not is_dali_dca_app("M-0083_A-0153-10-297A-O00EF")
    assert is_dali_dca_app("M-0048_A-DA11-21-9400-O00EF")  # Theben P64
    assert is_dali_dca_app("M-0048_A-DA22-21-9D41-O00EF")  # Theben S64 V2
    assert is_dali_dca_app("M-0048_A-DA23-21-174E-O00EF")  # Theben S128 V2
    assert not is_dali_dca_app("M-0048_A-DA20-10-C573-O00EF")  # Theben S64 v1
    assert not is_dali_dca_app("M-0048_A-DA21-10-AEB3-O00EF")  # Theben S128 v1
    assert is_dali_dca_app("M-0064_A-7312-40-C823-O00EF")  # Schneider MTN6725-0003 v4.0
    assert is_dali_dca_app("M-0064_A-7312-11-E511-O00EF")  # Schneider MTN6725-0003 v1.1
    assert not is_dali_dca_app("M-0064_A-7308-10-08B9-O00EF")  # Schneider 7308 v1.0
    assert not is_dali_dca_app("M-0083_A-9999-40")  # other MDT app
    assert not is_dali_dca_app("M-0001_A-0154")  # other manufacturer
    assert not is_dali_dca_app(None)


@pytest.mark.parametrize("app_id", _SIBLINGS)
def test_the_siblings_of_other_brands_have_the_tab_and_their_lines(app_id: str) -> None:
    order_number, lines = _SIBLINGS[app_id]
    assert is_dali_dca_app(app_id)
    assert dali_object_index_base(app_id) == 6
    assert dali_channel_count(order_number) == lines
    assert dali_channel_count(order_number, app_id=app_id) == lines
    for unknown in ("", None):
        assert dali_channel_count(unknown, app_id=app_id) == lines


@pytest.mark.parametrize(
    "app_id",
    [
        "M-00EF_A-DA22-10-0000",
        "M-00EF_A-DA20-10-0000",
        "M-00B6_A-DA23-10-0000-O00EF",
        "M-00B6_A-DA21-10-0000-O00EF",
        "M-019C_A-C02F-11-0000-O00EF",
        "M-0064_A-7311-20-0000-O00EF",
        "M-006C_A-C031-22-0000-O00EF",
        "M-00B6_A-DA11-21-0000-O00EF",
    ],
)
def test_other_versions_of_the_siblings_have_no_tab(app_id: str) -> None:
    assert not is_dali_dca_app(app_id)
    assert dali_channel_count("", app_id=app_id) == 1


@pytest.mark.parametrize(("app_id", "order_number"), _P64_SIBLINGS.items())
def test_the_siblings_of_the_theben_p64_have_the_tab_with_one_line(
    app_id: str, order_number: str
) -> None:
    assert is_dali_dca_app(app_id)
    assert dali_object_index_base(app_id) == 7
    for number in (order_number, "", None):
        assert dali_channel_count(number, app_id=app_id) == 1


def test_object_index_base_is_vendor_specific() -> None:
    assert dali_object_index_base("M-0083_A-0154-40-0F69-O00EF") == 6  # MDT
    assert dali_object_index_base("M-0048_A-DA11-21-9400-O00EF") == 7  # Theben P64
    assert dali_object_index_base("M-0048_A-DA22-21-9D41-O00EF") == 6  # Theben S64 V2
    assert dali_object_index_base("M-0048_A-DA23-21-174E-O00EF") == 6  # Theben S128 V2
    assert dali_object_index_base("M-0064_A-7312-40-C823-O00EF") == 6  # Schneider 1-ch
    assert dali_object_index_base("M-0083_A-0153-21-8829-O00EF") == 7  # MDT Pro64
    assert dali_object_index_base("M-0001_A-0154") == 6  # unknown -> default


def test_channel_count_from_order_number() -> None:
    assert dali_channel_count("SCN-DA641.04") == 1  # 1x64 gateway
    assert dali_channel_count("SCN-DA641P.04S") == 1  # MDT Pro64
    assert dali_channel_count("SCN-DA642.04") == 2  # 2x64 gateway
    assert dali_channel_count("scn-da642") == 2  # case-insensitive
    assert dali_channel_count("IC02D01DAL") == 2  # Eelectron 2-channel gateway
    assert dali_channel_count("MTN6725-0003") == 1  # Schneider 1-channel gateway
    assert dali_channel_count("MTN6725-0004") == 2  # Schneider 2-channel gateway
    assert dali_channel_count("4940301") == 1  # Theben S64
    assert dali_channel_count("4940302") == 2  # Theben S128
    assert dali_channel_count("", app_id="M-0048_A-DA23-21-174E-O00EF") == 2
    assert dali_channel_count("", app_id="M-0048_A-DA22-21-9D41-O00EF") == 1
    assert dali_channel_count("Something Else") == 1  # unknown -> single channel
    assert dali_channel_count("") == 1
    assert dali_channel_count(None) == 1


def _device() -> Any:
    return SimpleNamespace(
        node_id=1, app=None, individual_address="1.1.1", name="Gateway"
    )


def _runner(
    commissioner: Any,
    *,
    started: bool = True,
    texts: list[str] | None = None,
    writes: list[bool] | None = None,
):
    """A fake of the queue the panel hands its operations to: runs the wrapped coroutine (like
    the async loop would), swallowing exceptions (the real future captures them), then reports
    the end; ``started=False`` ends it without running it (canceled while it waited).
    ``writes`` gets whether each operation changes something."""

    def run(
        device: Any,
        wrapped: Any,
        channel: int,
        text: str,
        ended: Callable[[], None],
        changes: bool,
    ) -> None:
        if texts is not None:
            texts.append(text)
        if writes is not None:
            writes.append(changes)
        if started:
            with contextlib.suppress(Exception):  # the real future captures the error
                asyncio.run(wrapped(commissioner))
        ended()

    return run


def test_scan_stashes_result_and_clears_busy() -> None:
    bus = DaliBusState(channel=0, ecgs=[EcgState(slot=0, present=True, group_index=5)])
    commissioner = SimpleNamespace(scan=lambda: _coro(bus))
    texts: list[str] = []
    panel = DaliCommissioningPanel(_runner(commissioner, texts=texts))

    panel._start(_device(), "scan", "Scan Bus", lambda c: c.scan(), store_scan=True)

    state = panel._state((1, ""), 0)
    assert state.busy == ""  # released
    assert state.error == ""
    assert state.scan is bus
    # Named in the Operations panel as the button that started it.
    assert texts == ["Scan Bus"]


def test_error_is_surfaced_and_busy_released() -> None:
    async def boom(_c: Any) -> object:
        raise RuntimeError("no ack")

    commissioner = SimpleNamespace()
    panel = DaliCommissioningPanel(_runner(commissioner))
    panel._start(_device(), "commission", "Program Groups…", boom)

    state = panel._state((1, ""), 0)
    assert state.busy == ""
    assert "no ack" in state.error


def test_released_when_it_never_ran() -> None:
    panel = DaliCommissioningPanel(_runner(SimpleNamespace(), started=False))
    panel._start(_device(), "scan", "Scan Bus", lambda c: c.scan(), store_scan=True)
    assert panel._state((1, ""), 0).busy == ""  # canceled while it waited in the queue


def test_the_end_of_an_older_operation_keeps_a_newer_one() -> None:
    ends: list[Callable[[], None]] = []

    def run(
        device: Any,
        wrapped: Any,
        channel: int,
        text: str,
        ended: Callable[[], None],
        _writes: bool,
    ) -> None:
        ends.append(ended)

    panel = DaliCommissioningPanel(run)
    panel._start(_device(), "scan", "Scan Bus", lambda c: c.scan())
    state = panel._state((1, ""), 0)
    assert state.busy == "scan"
    # A second start while the first is queued is ignored.
    panel._start(_device(), "broadcast", "All Off", lambda c: c.broadcast(False))
    assert len(ends) == 1
    ends[0]()
    assert state.busy == ""
    panel._start(_device(), "broadcast", "All Off", lambda c: c.broadcast(False))
    ends[0]()  # the first one's end, once more
    assert state.busy == "broadcast"
    ends[1]()
    assert state.busy == ""


async def _coro(value: Any) -> Any:
    return value


@pytest.mark.parametrize("operation", ["groups", "scenes"])
def test_persistence_uses_only_completed_operation_snapshot(operation):
    queued = []
    saved = []

    def persist(*args):
        saved.append(args)
        return True

    panel = DaliCommissioningPanel(lambda *args: queued.append(args), persist)
    device = _device()
    key = panel._key(device)
    state = panel._state(key, 0)
    state.scan = DaliBusState(
        channel=0, ecgs=[EcgState(slot=0, present=True, group_index=1, ets_ecg_index=0)]
    )
    state.edits.groups = {0: 5}
    state.scene_edits = {2: {5: 128}}
    if operation == "groups":
        panel._start_program_groups(device, key)
    else:
        panel._start_program_scenes(device, key)
    state.edits.groups[0] = 9
    state.scene_edits[2][5] = 200

    async def write_scenes(scenes, *, levels_only):
        assert levels_only

    commissioner = SimpleNamespace(
        commission=lambda _: _coro(True), write_scenes=write_scenes
    )
    asyncio.run(queued[0][1](commissioner))
    panel._persist_backup(device, 0, state)
    assert len(saved) == 1
    _, scan, assignments, scenes, channel, gateway = saved[0]
    assert channel == 0
    assert gateway == GatewayTables()  # no project to look for a blob in: nothing read
    if operation == "groups":
        assert [(a.slot, a.group_index) for a in assignments] == [(0, 5)]
        assert scan.ecgs[0].group_index == 5
        assert scenes == []
    else:
        assert assignments == []
        assert scenes[0].values[0].level == 128
    assert state.edits.groups == {0: 9}
    assert state.scene_edits == {2: {5: 200}}
    assert not state.persist_pending


def test_failed_write_does_not_persist():
    async def fail(_):
        raise RuntimeError("write failed")

    panel = DaliCommissioningPanel(_runner(SimpleNamespace(commission=fail)))
    device = _device()
    key = panel._key(device)
    state = panel._state(key, 0)
    state.scan = DaliBusState(channel=0, ecgs=[EcgState(slot=0, present=True)])
    state.edits.groups[0] = 5
    panel._start_program_groups(device, key)
    assert not state.persist_pending
    assert "write failed" in state.error


def test_missing_e64_backup_is_not_reported_saved():
    from xknxeditor.app.programming_dali import persist_dali_backup

    device = _device()
    device.app = SimpleNamespace(id="M-00EF_A-DA11-22-A545")
    project = SimpleNamespace(
        find_device_by_node_id=lambda _: device,
        device_binary_data=lambda *_: None,
        persist_dali_backup=lambda *_: pytest.fail("no backup to persist"),
    )
    assert not persist_dali_backup(
        project, device, DaliBusState(0), [], [], 0, label="DALI"
    )


@pytest.mark.parametrize("switch_project", [False, True])
def test_completed_write_saves_without_rendering_tab(switch_project):
    queued, saved = [], []
    generation = [1]

    def persist(*args):
        saved.append(args)
        return True

    panel = DaliCommissioningPanel(
        lambda *args: queued.append(args), persist, _generation=lambda: generation[0]
    )
    device = _device()
    key = panel._key(device)
    state = panel._state(key, 0)
    state.scan = DaliBusState(0, ecgs=[EcgState(0, present=True)])
    state.edits.groups[0] = 5
    panel._start_program_groups(device, key)
    if switch_project:
        generation[0] += 1
    asyncio.run(queued[0][1](SimpleNamespace(commission=lambda _: _coro(True))))
    queued[0][4]()
    assert len(saved) == (0 if switch_project else 1)


def test_queued_completion_persists_on_ui_thread():
    import threading
    from concurrent.futures import Future

    from xknxeditor.app.plugins.project.program_queue import ProgramQueue, QueueItem

    ui_calls, operations, saved_on = [], [], []
    future = Future()
    queue = ProgramQueue(
        is_busy=lambda: False,
        start=lambda _: future,
        submit=ui_calls.append,
    )

    def run(device, op, channel, text, ended, writes):
        operations.append(op)
        item = QueueItem(device.node_id, "1.1.1", "DALI", None, ended=Future())
        item.ended.add_done_callback(lambda _: ended())
        queue.enqueue(item)

    def persist(*args):
        saved_on.append(threading.get_ident())
        return True

    panel = DaliCommissioningPanel(run, persist)
    device = _device()
    key = panel._key(device)
    state = panel._state(key, 0)
    state.scan = DaliBusState(0, ecgs=[EcgState(0, present=True)])
    state.edits.groups[0] = 5
    panel._start_program_groups(device, key)

    def finish():
        result = asyncio.run(
            operations[0](SimpleNamespace(commission=lambda _: _coro(True)))
        )
        future.set_result(result)

    worker = threading.Thread(target=finish)
    worker.start()
    worker.join()
    assert not saved_on
    assert len(ui_calls) == 1
    ui_calls.pop()()
    assert saved_on == [threading.get_ident()]
    assert not state.persist_pending


def test_assignments_from_applies_group_edits() -> None:
    bus = DaliBusState(
        channel=0,
        ecgs=[
            EcgState(slot=0, present=True, group_index=5, ets_ecg_index=0),
            EcgState(slot=3, present=True, group_index=2, ets_ecg_index=3),
            EcgState(slot=7, present=False, group_index=255, ets_ecg_index=255),
        ],
    )
    edits = LampEdits(groups={0: 7})  # move slot 0 to group 7
    assignments = edits.assignments(bus)
    assert assignments == [
        EcgAssignment(slot=0, ets_index=0, group_index=7),  # edited
    ]
    assert LampEdits().assignments(bus) == []


def test_scenes_from_builds_sorted_values_and_skips_empty() -> None:
    scenes = _scenes_from({0: {5: 254, 2: 100, 7: 3}, 1: {}, 2: {7: 3}}, [2, 5])
    assert scenes == [
        Scene(
            index=0,
            knx_scene=1,
            values=[
                SceneValue(scene=0, target_index=2, level=100),
                SceneValue(scene=0, target_index=5, level=254),
            ],
        )
    ]  # scene 1 (empty) and the levels of group 7 dropped, values sorted by group


def test_new_scan_clears_stale_group_edits() -> None:
    bus = DaliBusState(channel=0, ecgs=[EcgState(slot=0, present=True, group_index=5)])
    commissioner = SimpleNamespace(scan=lambda: _coro(bus))
    panel = DaliCommissioningPanel(_runner(commissioner))
    panel._state((1, ""), 0).edits.groups[0] = 9  # stale edit from a prior scan

    panel._start(_device(), "scan", "Scan Bus", lambda c: c.scan(), store_scan=True)

    assert panel._state((1, ""), 0).edits.groups == {}  # dropped on fresh bus state


def test_only_a_scan_is_marked_as_writing_nothing() -> None:
    writes: list[bool] = []
    commissioner = SimpleNamespace(
        scan=lambda: _coro(DaliBusState(channel=0, ecgs=[])),
        broadcast=lambda _on: _coro(None),
    )
    panel = DaliCommissioningPanel(_runner(commissioner, writes=writes))
    panel._start(_device(), "scan", "Scan Bus", lambda c: c.scan(), store_scan=True)
    panel._start(_device(), "broadcast", "All On", lambda c: c.broadcast(True))
    # Block Bus Writes refuses all but the scan before they start.
    assert writes == [False, True]


def test_dali_state_survives_readdress_and_late_results_stay_in_old_project():
    generation = [1]
    queued = []
    panel = DaliCommissioningPanel(
        lambda *args: queued.append(args), _generation=lambda: generation[0]
    )
    device = _device()
    key = panel._key(device)
    state = panel._state(key, 0)
    state.scene_edits[1] = {2: 50}
    state.pending = "scenes"
    device.individual_address = "1.2.3"
    assert panel._state(panel._key(device), 0) is state
    other = SimpleNamespace(node_id=2, app=None, individual_address="1.2.3")
    assert not panel._state(panel._key(other), 0).scene_edits
    assert not panel._state(key, 1).pending
    scan = DaliBusState(channel=0, ecgs=[])
    panel._start(device, "scan", "Scan", lambda _: _coro(scan), store_scan=True)
    generation[0] += 1
    fresh = panel._state(panel._key(device), 0)
    assert fresh is not state and not fresh.scene_edits and not fresh.pending
    asyncio.run(queued[0][1](None))
    queued[0][4]()
    assert state.scan is scan
    assert fresh.scan is None


def test_siemens_dali_results_are_isolated_by_project_and_device():
    from editor_gui.plugins.project.ui.siemens_dali import SiemensDaliPanel
    from xknxeditor.dali.siemens import SiemensN141BusState

    generation = [1]
    queued = []
    panel = SiemensDaliPanel(
        lambda *args: queued.append(args), _generation=lambda: generation[0]
    )
    device = _device()
    scan = SiemensN141BusState(line=0, object_index=1, ecgs=[])
    panel._start(device, "scan", "Scan", lambda _: _coro(scan))
    state = panel._state(panel._key(device))
    device.individual_address = "1.2.3"
    assert panel._state(panel._key(device)) is state
    generation[0] += 1
    fresh = panel._state(panel._key(device))
    asyncio.run(queued[0][1](None))
    queued[0][3]()
    assert state.scan is scan and fresh.scan is None


def test_siemens_twin_scan_uses_selected_line(monkeypatch):
    from unittest.mock import AsyncMock

    from imgui_bundle import imgui

    from editor_gui.plugins.project.ui.siemens_dali import SiemensDaliPanel
    from xknxeditor.app.plugins.project.messages import S as M
    from xknxeditor.dali.siemens import SiemensN141BusState

    queued = []
    panel = SiemensDaliPanel(lambda *args: queued.append(args))
    device = _device()
    device.app = SimpleNamespace(id="M-0001_A-9834-11-0000")
    state = panel._state(panel._key(device))
    state.scan = SiemensN141BusState(line=0, object_index=35, ecgs=[])
    scan = AsyncMock(return_value=SiemensN141BusState(line=1, object_index=36, ecgs=[]))
    monkeypatch.setattr("editor_gui.plugins.project.ui.siemens_dali.scan_n141_03", scan)
    monkeypatch.setattr(
        "editor_gui.plugins.project.ui.siemens_dali.combo", lambda *_: (True, 1)
    )
    monkeypatch.setattr(imgui, "button", lambda text: text == M.SIEMENS_DALI_SCAN_BUS)
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    try:
        imgui.new_frame()
        imgui.begin("DALI")
        panel.render(device, True)
        imgui.end()
        imgui.end_frame()
    finally:
        imgui.destroy_context(context)
    assert state.scan is None and state.line == 1
    asyncio.run(queued[0][1](None))
    queued[0][3]()
    scan.assert_awaited_once_with(None, line=1)
    assert state.scan.line == 1


@pytest.mark.parametrize("siemens", [False, True])
def test_widget_state_is_scoped_to_project_device_and_channel(monkeypatch, siemens):
    from imgui_bundle import imgui

    from editor_gui.plugins.project.ui.siemens_dali import SiemensDaliPanel

    generation = [1]
    panel_type = SiemensDaliPanel if siemens else DaliCommissioningPanel
    panel = panel_type(lambda *_: None, _generation=lambda: generation[0])
    ids = []
    monkeypatch.setattr(panel, "_render", lambda *_: ids.append(imgui.get_id("field")))
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    device = _device()

    def render():
        imgui.new_frame()
        imgui.begin("DALI")
        panel.render(device, True)
        imgui.end()
        imgui.end_frame()

    try:
        render()
        device.individual_address = "1.2.3"
        render()
        device.node_id = 2
        render()
        generation[0] += 1
        render()
        assert ids[0] == ids[1]
        assert len(set(ids)) == 3
        if not siemens:
            panel._channel_count = lambda _: 2
            panel._active_channel[panel._key(device)] = 1
            render()
            assert len(set(ids)) == 4
    finally:
        imgui.destroy_context(context)


@pytest.mark.parametrize(
    ("app_id", "merged"),
    [
        ("M-0083_A-0154-40-0F69-O00EF", True),  # MDT
        ("M-006C_A-C030-40-CD03-O00EF", True),  # Eelectron, MDT's gc16 blob
        ("M-0048_A-DA11-21-9400-O00EF", False),  # Theben, e64pro blob
    ],
)
def test_gc16_backups_are_merged_with_the_scan(
    monkeypatch: pytest.MonkeyPatch, app_id: str, merged: bool
) -> None:
    from xknxeditor.app.programming_dali import persist_dali_backup

    calls: list[str] = []
    monkeypatch.setattr(
        "xknxeditor.dali.merge_commissioning_blob",
        lambda **_: calls.append("merge") or b"merged",
    )
    monkeypatch.setattr(
        "xknxeditor.dali.patch_assignments_in_blob",
        lambda existing, assignments, **kwargs: calls.append("patch") or b"patched",
    )
    saved: list[bytes] = []
    device = SimpleNamespace(
        node_id=7, individual_address="1.1.5", app=SimpleNamespace(id=app_id)
    )
    project = SimpleNamespace(
        find_device_by_node_id=lambda node_id: device,
        device_binary_data=lambda device, name: b"existing",
        get_project_metadata=lambda: SimpleNamespace(name="Project"),
        persist_dali_backup=lambda device, name, blob, *, label: saved.append(blob),
    )

    assert persist_dali_backup(
        project, device, DaliBusState(channel=0), [], [], 0, label="Scenes"
    )
    assert calls == (["merge"] if merged else ["patch"])
    assert saved == ([b"merged"] if merged else [b"patched"])


_MDT = "M-0083_A-0154-40-0F69-O00EF"
_EELECTRON = "M-006C_A-C030-40-CD03-O00EF"
_THEBEN = "M-0048_A-DA11-21-9400-O00EF"


def _gateway(app_id: str) -> Any:
    return SimpleNamespace(
        node_id=7,
        individual_address="1.1.5",
        name="Gateway",
        app=SimpleNamespace(id=app_id),
        dynamic_ui=None,
    )


def _blob_project(device: Any, blob: bytes | None, saved: list[bytes]) -> Any:
    return SimpleNamespace(
        dali_lamps=LampNumbers(),
        find_device_by_node_id=lambda node_id: device,
        device_binary_data=lambda device, name: blob,
        get_project_metadata=lambda: SimpleNamespace(name="Project"),
        persist_dali_backup=lambda device, name, blob, *, label: saved.append(blob),
    )


def _read_scene() -> Scene:
    return Scene(
        index=3,
        fade_time=2,
        knx_scene=4,
        values=[SceneValue(scene=3, target_index=1, level=255)],
    )


@pytest.mark.parametrize(
    ("app_id", "blob", "reads"),
    [
        (_MDT, None, True),
        (_EELECTRON, None, True),
        (_EELECTRON, b"existing", False),  # the blob's tables are kept: nothing to read
        (_THEBEN, None, False),  # no gc16 blob to make
    ],
)
def test_the_gateway_tables_are_read_after_a_write_without_a_blob(
    app_id: str, blob: bytes | None, reads: bool
) -> None:
    from xknxeditor.app.programming_dali import reading_gateway_tables

    device = _gateway(app_id)
    calls: list[str] = []

    async def op(commissioner: Any) -> str:
        calls.append("write")
        return "written"

    async def read_scenes() -> list[Scene]:
        calls.append("scenes")
        return [_read_scene()]

    async def read_templates() -> list[Template]:
        calls.append("templates")
        return _gateway_templates()

    sink = GatewayTables()
    run = reading_gateway_tables(_blob_project(device, blob, []), device, 0, op, sink)
    result = asyncio.run(
        run(SimpleNamespace(read_scenes=read_scenes, read_templates=read_templates))
    )

    assert result == "written"
    assert calls == (["write", "scenes", "templates"] if reads else ["write"])
    assert sink == (
        GatewayTables([_read_scene()], _gateway_templates())
        if reads
        else GatewayTables()
    )


@pytest.mark.parametrize(
    ("app_id", "version"),
    [
        (_MDT, "3.9.2.0"),
        (_EELECTRON, "4.0.0.0"),
        ("M-0064_A-7313-40-94C6-O00EF", "4.0.1.0"),
    ],
)
def test_a_new_blob_has_the_gateway_tables_and_the_vendor_version(
    app_id: str, version: str
) -> None:
    from xml.etree import ElementTree as ET

    from xknxeditor.app.programming_dali import persist_dali_backup

    device = _gateway(app_id)
    saved: list[bytes] = []
    written = Scene(
        index=5, knx_scene=6, values=[SceneValue(scene=5, target_index=0, level=128)]
    )

    assert persist_dali_backup(
        _blob_project(device, None, saved),
        device,
        DaliBusState(channel=0),
        [],
        [written],
        0,
        label="Scenes",
        gateway=GatewayTables([_read_scene()], _gateway_templates()),
    )
    root = ET.fromstring(saved[0].decode("utf-16-le"))
    assert root.get("version") == version
    read = root.find("scenes/Scene[@index='3']/SceneItem")
    assert read is not None
    assert (read.get("itemindex"), read.get("value")) == ("1", "100")
    item = root.find("scenes/Scene[@index='5']/SceneItem")
    assert item is not None
    assert item.get("value") == "50"
    # Programming this blob later writes the time control the gateway has.
    verify_templates(_gateway_templates(), compile_configuration(saved[0]).templates)


@pytest.mark.parametrize(
    "gateway",
    [None, GatewayTables(), GatewayTables(scenes=[]), GatewayTables(templates=[])],
)
def test_no_blob_is_made_without_the_gateway_tables(
    gateway: GatewayTables | None,
) -> None:
    """Programming it later would clear the time control or the scenes of the gateway."""
    from xknxeditor.app.programming_dali import persist_dali_backup

    device = _gateway(_MDT)
    saved: list[bytes] = []
    assert not persist_dali_backup(
        _blob_project(device, None, saved),
        device,
        DaliBusState(channel=0),
        [],
        [_read_scene()],
        0,
        label="Scenes",
        gateway=gateway,
    )
    assert not saved


@pytest.mark.parametrize("unreadable", ["read_scenes", "read_templates"])
@pytest.mark.parametrize(
    "error",
    [
        DaliCommissioningError("inconsistent template metadata received"),
        ManagementConnectionTimeout("no answer"),
        UnexpectedAnswer("2 of 3 elements"),
    ],
    ids=lambda error: type(error).__name__,
)
def test_the_tab_saves_nothing_when_a_table_of_the_gateway_cannot_be_read(
    unreadable: str, error: Exception
) -> None:
    from editor_gui.plugins.project.strings import S
    from xknxeditor.app.programming_dali import persist_dali_backup

    async def fail() -> Any:
        raise error

    written: list[Any] = []
    commissioner = SimpleNamespace(
        commission=lambda assignments: _coro(written.append(assignments)),
        read_scenes=lambda: _coro([_read_scene()]),
        read_templates=lambda: _coro(_gateway_templates()),
    )
    setattr(commissioner, unreadable, fail)
    queued: list[Any] = []
    saved: list[bytes] = []
    device = _gateway(_MDT)
    project = _blob_project(device, None, saved)
    panel = DaliCommissioningPanel(
        lambda *args: queued.append(args),
        lambda device, scan, assignments, scenes, channel, gateway: persist_dali_backup(
            project,
            device,
            scan,
            assignments,
            scenes,
            channel,
            label="Groups",
            gateway=gateway,
        ),
        _project=project,
    )
    key = panel._key(device)
    state = panel._state(key, 0)
    state.scan = DaliBusState(channel=0, ecgs=[EcgState(0, True, group_index=4)])
    state.edits.groups = {0: 5}
    panel._start_program_groups(device, key)
    asyncio.run(queued[0][1](commissioner))
    panel._persist_backup(device, 0, state)

    # The gateway has the new groups, and the tab tells that the project does not.
    assert len(written) == 1
    assert not state.edits.groups
    assert not saved
    assert state.error == S.DALI_PROJECT_NOT_UPDATED


def test_the_tab_saves_the_gateway_tables_of_a_new_blob() -> None:
    queued = []
    saved = []

    def persist(*args):
        saved.append(args)
        return True

    device = _gateway(_EELECTRON)
    panel = DaliCommissioningPanel(
        lambda *args: queued.append(args),
        persist,
        _project=_blob_project(device, None, []),
    )
    key = panel._key(device)
    state = panel._state(key, 0)
    state.scan = DaliBusState(channel=0, ecgs=[EcgState(0, True, group_index=4)])
    state.scene_edits = {2: {4: 128}}
    panel._start_program_scenes(device, key)

    async def write_scenes(scenes, *, levels_only):
        assert levels_only

    async def read_scenes():
        return [_read_scene()]

    commissioner = SimpleNamespace(
        write_scenes=write_scenes,
        read_scenes=read_scenes,
        read_templates=lambda: _coro(_gateway_templates()),
    )
    asyncio.run(queued[0][1](commissioner))
    panel._persist_backup(device, 0, state)

    assert saved[0][5] == GatewayTables([_read_scene()], _gateway_templates())


@pytest.mark.parametrize(
    ("app_id", "read_only"),
    [
        ("M-0064_A-7313-11-A4B6-O00EF", True),
        ("M-0064_A-7313-40-94C6-O00EF", False),
        ("M-0064_A-7312-40-C823-O00EF", True),
        ("M-0064_A-7312-11-E511-O00EF", True),
        ("M-0048_A-DA22-21-9D41-O00EF", True),
        ("M-0048_A-DA23-21-174E-O00EF", True),
        *((app_id, True) for app_id in (*_SIBLINGS, *_P64_SIBLINGS)),
        ("M-0083_A-0153-21-8829-O00EF", False),
        ("M-0083_A-0154-40-0F69-O00EF", False),
    ],
)
def test_a_read_only_gateway_offers_only_reading(monkeypatch, app_id, read_only):
    from imgui_bundle import imgui

    from editor_gui.plugins.project.strings import S
    from xknxeditor.app.plugins.project.messages import S as M

    module = "editor_gui.plugins.project.ui.dali_commissioning"
    panel = DaliCommissioningPanel(lambda *_: None, lambda *_: True)
    device = _device()
    device.app = SimpleNamespace(id=app_id)
    device.dynamic_ui, device.binary_data = None, []
    panel._state(panel._key(device), 0).scan = DaliBusState(
        channel=0, ecgs=[EcgState(slot=0, present=True, group_index=5)]
    )
    buttons: list[str] = []
    combos: list[str] = []
    texts: list[str] = []
    monkeypatch.setattr(
        f"{module}.combo",
        lambda label, current, _items: (combos.append(label), (False, current))[1],
    )
    monkeypatch.setattr(imgui, "button", lambda text: bool(buttons.append(text)))
    monkeypatch.setattr(imgui, "text_wrapped", texts.append)
    monkeypatch.setattr(imgui, "text", texts.append)
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    try:
        imgui.new_frame()
        imgui.begin("DALI")
        panel.render(device, True)
        imgui.end()
        imgui.end_frame()
    finally:
        imgui.destroy_context(context)
    assert (buttons == [M.DALI_SCAN, M.DALI_READ_TEMPLATES]) is read_only
    assert (not combos) is read_only
    assert (S.DALI_READ_ONLY in texts) is read_only
    # The group is still shown, as text.
    assert ("5" in texts) is read_only


def _time_control_blob(*, value: str = "30", ecg_in_group: bool = False) -> bytes:
    """A gc16 backup whose first template dims group 2 at six o'clock."""
    from xml.etree import ElementTree as ET

    from xknxeditor.dali.backup_store import BackupStore, backup_store_element

    root = backup_store_element(BackupStore.defaults(individual_address="1.1.1"))
    slot = root.find("templates/Tpl[@index='0']")
    assert slot is not None
    for child in list(slot):
        slot.remove(child)
    slot.set("mode", "Enabled")
    slot.set("description", "Hall")
    items = '<TplItem itemtype="Dali.DcaApp.Group" itemindex="2"/>'
    if ecg_in_group:
        items += '<TplItem itemtype="Dali.DcaApp.ECG" itemindex="27"/>'
        ecg = root.find("ecgs/ECG[@index='27']")
        assert ecg is not None
        ecg.set("groupindex", "2")
    slot.append(ET.fromstring(f"<Members>{items}</Members>"))
    slot.append(
        ET.fromstring(
            f'<Commands><TplCmd func="SetMaxOnValue" value="{value}" fadeIn="VFadeIn200" '
            'time="06:00" weekdays="1111111"/></Commands>'
        )
    )
    return ET.tostring(root, encoding="unicode").encode("utf-16-le")


def _bad_colour_blob() -> bytes:
    text = _time_control_blob().decode("utf-16-le")
    return (
        text.replace("SetMaxOnValue", "ColourHSV")
        .replace("VFadeIn200", "CFadeIn1")
        .replace('value="30"', 'value="x;0;0"')
        .encode("utf-16-le")
    )


def _gateway_templates() -> list[Template]:
    templates = [Template(index, mode=1) for index in range(16)]
    templates[0].groups = (2,)
    templates[0].commands = [TemplateCommand(16, 6, 0, bytes((76, 0, 0, 0)), 200, 127)]
    return templates


def _schneider(blob: bytes | None, name: str = "DaliGC16-Backup-Store.1") -> Any:
    device = _device()
    device.app = SimpleNamespace(id="M-0064_A-7313-40-94C6-O00EF")
    device.binary_data = [SimpleNamespace(name=name, data=blob)] if blob else []
    return device


def test_the_gateway_templates_are_compared_with_those_of_their_channel() -> None:
    from xknxeditor.app.programming_dali import compare_gateway_templates

    read = _gateway_templates()
    same = compare_gateway_templates(_schneider(_time_control_blob()), 1, read)
    assert same.compared and same.names[0] == "Hall"
    assert [t.same for t in same.templates] == [True]
    other = compare_gateway_templates(
        _schneider(_time_control_blob(value="40")), 1, read
    )
    assert [origin for _, origin in other.templates[0].commands] == [
        "gateway",
        "project",
    ]
    # Saved for the other channel only, and not at all.
    for device, channel in (
        (_schneider(_time_control_blob()), 0),
        (_schneider(None), 1),
    ):
        alone = compare_gateway_templates(device, channel, read)
        assert not alone.compared and not alone.error
        assert alone.templates[0].project is None
    # Damaged, also in a value that is free text in the project.
    for blob in (b"no xml", _time_control_blob(value="x"), _bad_colour_blob()):
        broken = compare_gateway_templates(_schneider(blob), 1, read)
        assert not broken.compared and broken.error and len(broken.templates) == 1


@pytest.mark.parametrize("row", ["Group", "ECG"])
@pytest.mark.parametrize("index", ["", "x", None])
def test_a_damaged_index_keeps_the_templates_read(row: str, index: str | None) -> None:
    from xml.etree import ElementTree as ET

    from xknxeditor.app.programming_dali import compare_gateway_templates

    root = ET.fromstring(_time_control_blob())
    item = root.find(f"{row.lower()}s/{row}[@index='5']")
    assert item is not None
    if index is None:
        del item.attrib["index"]
    else:
        item.set("index", index)
    device = _schneider(ET.tostring(root, encoding="unicode").encode("utf-16-le"))
    result = compare_gateway_templates(device, 1, _gateway_templates())
    assert not result.compared and result.error and len(result.templates) == 1


def test_a_saved_member_that_must_not_be_programmed_is_still_compared() -> None:
    from xknxeditor.app.programming_dali import compare_gateway_templates

    blob = _time_control_blob(ecg_in_group=True)
    result = compare_gateway_templates(_schneider(blob), 1, _gateway_templates())
    assert result.compared and result.templates[0].members_differ


@pytest.mark.parametrize("value", ["30", "40"])
def test_reading_the_time_control_shows_it_beside_the_project(monkeypatch, value):
    from imgui_bundle import imgui

    from editor_gui.plugins.project.strings import S

    module = "editor_gui.plugins.project.ui.dali_commissioning"
    writes: list[bool] = []
    commissioner = SimpleNamespace(read_templates=lambda: _coro(_gateway_templates()))
    panel = DaliCommissioningPanel(_runner(commissioner, writes=writes))
    device = _schneider(_time_control_blob(value=value), "DaliGC16-Backup-Store")
    state = panel._state(panel._key(device), 0)
    panel._start_read_templates(device, 0, state)
    assert writes == [False] and state.busy == "" and state.error == ""
    assert state.templates is not None

    headers: list[str] = []
    texts: list[str] = []
    monkeypatch.setattr(
        f"{module}.collapsing_header", lambda label: headers.append(label) or True
    )
    monkeypatch.setattr(imgui, "text", texts.append)
    monkeypatch.setattr(imgui, "text_disabled", texts.append)
    monkeypatch.setattr(imgui, "text_colored", lambda _color, text: texts.append(text))
    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    try:
        imgui.new_frame()
        imgui.begin("DALI")
        panel.render(device, True)
        imgui.end()
        imgui.end_frame()
    finally:
        imgui.destroy_context(context)
    same = value == "30"
    status = S.DALI_TEMPLATE_SAME if same else S.DALI_TEMPLATE_DIFFERS
    assert headers == [f"Template 1: Hall ({status})###template"]
    assert {"06:00", "30 %", "200 s", "Mo-Su"} <= set(texts)
    assert (S.DALI_COMMAND_ORIGIN["both"] in texts) is same
    assert ("40 %" in texts) is not same


def _render(panel: DaliCommissioningPanel, device: Any, size=(800, 600)) -> None:
    from imgui_bundle import imgui

    context = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(*size)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    try:
        for _ in range(2):
            imgui.new_frame()
            imgui.set_next_window_size(imgui.ImVec2(*size))
            imgui.begin("DALI")
            panel.render(device, True)
            imgui.end()
            imgui.end_frame()
    finally:
        imgui.destroy_context(context)


def test_the_comparison_follows_an_edit_of_the_project() -> None:
    commissioner = SimpleNamespace(read_templates=lambda: _coro(_gateway_templates()))
    panel = DaliCommissioningPanel(_runner(commissioner))
    device = _schneider(_time_control_blob(), "DaliGC16-Backup-Store")
    state = panel._state(panel._key(device), 0)
    panel._start_read_templates(device, 0, state)
    assert state.templates is not None and state.templates.templates[0].same
    _render(panel, device)
    before = state.templates
    _render(panel, device)
    assert state.templates is before  # not compared again without a change
    device.binary_data = _schneider(
        _time_control_blob(value="40"), "DaliGC16-Backup-Store"
    ).binary_data
    _render(panel, device)
    assert not state.templates.templates[0].same


@pytest.mark.parametrize("size", [(900, 400), (375, 700)])
def test_every_table_keeps_a_height_below_an_opened_time_control(monkeypatch, size):
    from editor_gui.plugins.project.ui import dali_commissioning

    templates = _gateway_templates()
    for template in templates[1:4]:
        template.commands = templates[0].commands * 8
    commissioner = SimpleNamespace(read_templates=lambda: _coro(templates))
    panel = DaliCommissioningPanel(_runner(commissioner))
    device = _schneider(None)
    state = panel._state(panel._key(device), 0)
    state.scan = DaliBusState(
        channel=0,
        ecgs=[EcgState(slot=n, present=True, group_index=1) for n in range(20)],
    )
    panel._start_read_templates(device, 0, state)
    monkeypatch.setattr(dali_commissioning, "collapsing_header", lambda _label: True)
    # The heights given to the tables: one that is scrolled out of view is not drawn.
    heights: dict[str, list[float]] = {}
    begin = dali_commissioning.begin_data_table

    def begun(name: str, columns: int, flags: int, size: Any, **options: Any) -> bool:
        heights.setdefault(name, []).append(size.y)
        return begin(name, columns, flags, size, **options)

    monkeypatch.setattr(dali_commissioning, "begin_data_table", begun)
    _render(panel, device, size)
    line = 13
    first, *others = heights["##dali_template_5"][:4]
    assert first >= 2 * line  # the header and the only command
    assert min(others) >= 9 * line
    assert min(heights["##dali_ecgs"]) >= 10 * line


def test_the_values_and_members_are_named_as_the_user_knows_them() -> None:
    from editor_gui.plugins.project.strings import S
    from editor_gui.plugins.project.ui.dali_commissioning import (
        _template_settings,
        _value_text,
    )
    from xknxeditor.app.plugins.project.messages import S as M
    from xknxeditor.app.programming_dali import compare_gateway_templates
    from xknxeditor.dali.model import TemplateCommand
    from xknxeditor.dali.template_comparison import command_text

    def value(func: int, *data: int) -> str:
        return _value_text(
            command_text(TemplateCommand(func, 0, 0, bytes((*data, 0, 0, 0))[:4]))
        )

    assert value(17, 3) == "4"  # the scene drop-down counts from 1
    assert value(18, 2, 1) == f"3 {S.E64_START}"
    assert value(18, 2, 0) == f"3 {M.DALI_STOP}"
    blob = _time_control_blob(ecg_in_group=True)
    text = blob.decode("utf-16-le").replace(
        '<Group index="2"', '<Group index="2" description="Hall lights"'
    )
    device = _schneider(text.encode("utf-16-le"))
    readback = compare_gateway_templates(device, 1, _gateway_templates())
    saved = readback.templates[0].project
    assert saved is not None
    # The ECG's number in the configuration, and its row in the table of the scan.
    settings = _template_settings(saved, readback, {27: 41})
    assert "Group 2 (Hall lights)" in settings and "ECG 28 #41" in settings


def test_a_failed_read_keeps_the_time_control_shown_before() -> None:
    async def fail() -> Any:
        raise RuntimeError("no ack")

    panel = DaliCommissioningPanel(_runner(SimpleNamespace(read_templates=fail)))
    device = _schneider(None)
    state = panel._state(panel._key(device), 0)
    before = state.templates = object()  # type: ignore[assignment]
    panel._start_read_templates(device, 0, state)
    assert "no ack" in state.error and state.templates is before
