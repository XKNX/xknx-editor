"""Siemens DALI-2 plans, operation lifecycle and narrow-screen rendering."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.ui.siemens_dali2 import SiemensDali2Panel
from xknxeditor.app.dali_lamps import LampNumbers
from xknxeditor.app.plugins.project.tests.siemens_dali2_support import APP, inventory
from xknxeditor.app.programming_siemens_dali2 import prepare_operation
from xknxeditor.dali.connection import DaliCommissioningError
from xknxeditor.dali.siemens_dali2 import (
    ColorTemperatureState,
    GearState,
    RgbwState,
    line_count,
    uses_legacy_identification,
)


def device():
    return SimpleNamespace(
        node_id=3, app=SimpleNamespace(id=APP), individual_address="1.1.20"
    )


@pytest.mark.parametrize(
    "app,count",
    [
        (APP, 2),
        ("M-0001_A-9A1B-02-ABCD", 1),
        ("m-0001_a-9a1b-03-abcd-O0001", 1),
        ("M-0001_A-9A1B-01-ABCD", 1),
        ("M-0001_A-9A1C-01-33CF", 2),
        ("M-0001_A-9A1C-00-ABCD", 0),
        (None, 0),
        ("M-0001_A-9837-02-ABCD", 0),
    ],
)
def test_supported_line_count(app, count):
    assert line_count(app) == count


@pytest.mark.parametrize("action", ["read", "discover", "address"])
def test_version_one_accepts_inventory_and_address_operations(action):
    operation = prepare_operation(
        "M-0001_A-9A1C-01-33CF",
        action,
        line=1,
        address=7,
        new_address=12,
        random_address=0x123456,
    )
    assert operation.line == 1
    assert operation.writes == (action != "read")


@pytest.mark.parametrize("action", ["on", "off"])
def test_version_one_rejects_sensor_switching_before_queuing(action):
    gateway = device()
    gateway.app.id = "M-0001_A-9A1C-01-33CF"
    panel = SiemensDali2Panel(lambda *args: pytest.fail("Must not queue"))
    panel._state(gateway).sensors = True
    panel._start(gateway, action, action)
    assert "blink and stop only" in panel._state(gateway).error
    assert uses_legacy_identification(gateway.app.id)
    assert not uses_legacy_identification(APP)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"line": 2},
        {"address": 64},
        {"address": True},
        {"action": "unknown"},
        {"timeout": 0},
        {"timeout": float("inf")},
        {"action": "address", "address": 7, "new_address": 7, "random_address": 1},
        {"action": "address", "address": 7, "new_address": 8, "random_address": 0},
    ],
)
def test_invalid_plan_is_rejected_before_bus_access(kwargs):
    with pytest.raises(ValueError):
        prepare_operation(APP, **({"action": "blink"} | kwargs))


@pytest.mark.parametrize(
    "kwargs",
    [
        {"action": "status", "sensors": True},
        {"action": "level", "sensors": True},
        {"action": "level", "level": 255},
        {"action": "level", "level": True},
    ],
)
def test_invalid_gear_test_never_reaches_queue(kwargs):
    with pytest.raises(ValueError):
        prepare_operation(APP, **kwargs)


@pytest.mark.parametrize("version", ["01", "02", "03", "30"])
async def test_gear_tests_use_shared_plan_on_selected_line(monkeypatch, version):
    result = GearState(1, 7, 2, 99, 0, 0)
    commissioner = SimpleNamespace(
        read_gear_state=AsyncMock(return_value=result),
        set_level=AsyncMock(return_value=result),
    )
    factory = []

    def create(*args):
        factory.append(args)
        return commissioner

    monkeypatch.setattr(
        "xknxeditor.app.programming_siemens_dali2.SiemensDali2Commissioner", create
    )
    gateway = device()
    gateway.app.id = f"M-0001_A-9A1C-{version}-ABCD"
    calls = []
    panel = SiemensDali2Panel(lambda *args: calls.append(args))
    state = panel._state(gateway)
    state.line, state.address, state.level = 1, 7, 120
    state.gear_states[(0, 7)] = GearState(0, 7, 0, 20, 0, 0)
    panel._start(gateway, "status", "Status")
    assert calls[-1][-1] is True
    await calls[-1][1](object())
    calls[-1][3]()
    assert state.gear_states[(1, 7)] is result and not state.busy
    commissioner.read_gear_state.assert_awaited_once_with(7, timeout=15)
    panel._start(gateway, "level", "Test")
    assert (1, 7) not in state.gear_states and (0, 7) in state.gear_states
    await calls[-1][1](object())
    calls[-1][3]()
    commissioner.set_level.assert_awaited_once_with(7, 120, timeout=15)
    assert all(args[1] == 1 for args in factory)
    assert state.gear_states[(1, 7)] is result


async def test_a_click_on_a_list_that_just_got_old_is_refused():
    from xknxeditor.app.plugins.project.messages import S as M

    calls = []
    panel = SiemensDali2Panel(lambda *args: calls.append(args))
    gateway = device()
    state = panel._state(gateway)
    state.address = 7
    panel._store(state, prepare_operation(APP, "read"), inventory())
    # A tool changed the addresses after the tab was drawn.
    panel._lamps.changed(gateway.node_id, 0)
    panel._start(gateway, "blink", "Blink")
    with pytest.raises(ValueError, match=M.SIEMENS_DALI2_OUTDATED):
        await calls[0][1](object())


def test_refresh_clears_only_queried_line_status():
    panel = SiemensDali2Panel(lambda *args: None)
    state = panel._state(device())
    for line in (0, 1):
        state.gear_states[(line, 7)] = GearState(line, 7, 0, 99, 0, 0)
    panel._store(state, prepare_operation(APP, "read", sensors=True), inventory(True))
    assert len(state.gear_states) == 2
    panel._store(state, prepare_operation(APP, "read", line=1), inventory(line=1))
    assert set(state.gear_states) == {(0, 7)}


@pytest.mark.parametrize("version", ["02", "03", "30"])
@pytest.mark.parametrize("action", ["temperature", "rgbw"])
@pytest.mark.parametrize("write", [False, True])
async def test_color_plan_and_panel_preserve_target_and_actual_result(
    monkeypatch, version, action, write
):
    result = (
        ColorTemperatureState(1, 7, 370)
        if action == "temperature"
        else RgbwState(1, 7, 1, 2, 3, 4)
    )
    commissioner = SimpleNamespace(
        color_temperature=AsyncMock(return_value=result),
        rgbw=AsyncMock(return_value=result),
    )
    monkeypatch.setattr(
        "xknxeditor.app.programming_siemens_dali2.SiemensDali2Commissioner",
        lambda *args: commissioner,
    )
    gateway = device()
    gateway.app.id = f"M-0001_A-9A1C-{version}-ABCD"
    queued = []
    panel = SiemensDali2Panel(lambda *args: queued.append(args))
    state = panel._state(gateway)
    state.line, state.address, state.kelvin, state.rgbw = 1, 7, 4000, (5, 6, 7, 8)
    state.colors[(0, 7, action)] = result
    state.colors[(1, 7, action)] = result
    panel._start(gateway, action, action, set_color=write)
    assert (1, 7, action) not in state.colors and (0, 7, action) in state.colors
    assert len(queued) == 1 and queued[0][-1]
    await queued[0][1](object())
    queued[0][3]()
    assert state.colors[(1, 7, action)] is result and not state.busy
    method = (
        commissioner.color_temperature if action == "temperature" else commissioner.rgbw
    )
    method.assert_awaited_once_with(
        7,
        (4000 if action == "temperature" else (5, 6, 7, 8)) if write else None,
        timeout=15,
    )


@pytest.mark.parametrize(
    "kwargs",
    [
        {"action": "temperature", "kelvin": 999},
        {"action": "temperature", "kelvin": 20001},
        {"action": "rgbw", "rgbw": (1, 2, 3, 256)},
        {"action": "rgbw", "rgbw": (1, 2, 3)},
        {"action": "temperature", "sensors": True},
        {"action": "rgbw", "sensors": True},
    ],
)
def test_invalid_color_plan_never_queues(kwargs):
    with pytest.raises(ValueError):
        prepare_operation(APP, **kwargs)


@pytest.mark.parametrize("action", ["temperature", "rgbw"])
def test_version_one_color_service_is_not_guessed(action):
    with pytest.raises(ValueError, match="version"):
        prepare_operation("M-0001_A-9A1C-01-33CF", action)


def test_color_cache_cleared_by_line_refresh_and_gateway_address_change():
    gateway = device()
    panel = SiemensDali2Panel(lambda *args: None)
    state = panel._state(gateway)
    for line in (0, 1):
        state.colors[(line, 7, "temperature")] = ColorTemperatureState(line, 7, 250)
    panel._store(state, prepare_operation(APP, "read", line=1), inventory(line=1))
    assert set(state.colors) == {(0, 7, "temperature")}
    gateway.individual_address = "1.1.21"
    assert not panel._state(gateway).colors and not panel._state(gateway).scans


@pytest.mark.parametrize("action", ["temperature", "rgbw"])
@pytest.mark.parametrize("write", [False, True])
async def test_color_buttons_reach_selected_gear(monkeypatch, action, write):
    from editor_gui.plugins.project.strings import S
    from xknxeditor.app.plugins.project.messages import S as M

    queued = []
    panel = SiemensDali2Panel(lambda *args: queued.append(args))
    gateway = device()
    state = panel._state(gateway)
    state.line, state.address = 1, 7
    stack = []
    push, pop = imgui.push_id, imgui.pop_id

    def push_id(value):
        stack.append(value)
        push(value)

    def pop_id():
        stack.pop()
        pop()

    monkeypatch.setattr(imgui, "push_id", push_id)
    monkeypatch.setattr(imgui, "pop_id", pop_id)
    monkeypatch.setattr(
        imgui,
        "button",
        lambda text: (
            stack[-1] == action
            and text == (S.E64_TEST if write else M.E64_BUS_ACTIONS["read"])
        ),
    )
    context = imgui.create_context()
    try:
        io = imgui.get_io()
        io.display_size = imgui.ImVec2(320, 700)
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        imgui.new_frame()
        imgui.begin("Colors")
        panel._colors(gateway, state)
        imgui.end()
        imgui.end_frame()
    finally:
        imgui.destroy_context(context)
    assert len(queued) == 1 and queued[0][-1]
    queued[0][3]()
    assert not state.busy


@pytest.mark.parametrize("action", ["temperature", "rgbw"])
async def test_failed_color_test_drops_both_previous_colors(monkeypatch, action):
    commissioner = SimpleNamespace(
        color_temperature=AsyncMock(side_effect=ValueError("color failed")),
        rgbw=AsyncMock(side_effect=ValueError("color failed")),
    )
    monkeypatch.setattr(
        "xknxeditor.app.programming_siemens_dali2.SiemensDali2Commissioner",
        lambda *args: commissioner,
    )
    queued = []
    panel = SiemensDali2Panel(lambda *args: queued.append(args))
    gateway = device()
    state = panel._state(gateway)
    state.address = 7
    state.colors[(0, 7, "temperature")] = ColorTemperatureState(0, 7, 250)
    state.colors[(0, 7, "rgbw")] = RgbwState(0, 7, 1, 2, 3, 4)
    panel._start(gateway, action, action, set_color=True)
    assert not state.colors
    with pytest.raises(ValueError, match="color failed"):
        await queued[0][1](object())
    queued[0][3]()
    assert not state.busy and not state.colors and state.error == "color failed"


@pytest.mark.parametrize("action", ["status", "level"])
async def test_gear_test_button_queues_selected_gear_on_second_line(
    monkeypatch, action
):
    from editor_gui.plugins.project.strings import S
    from xknxeditor.app.plugins.project.messages import S as M

    queued = []
    result = GearState(1, 7, None, None, 1, 2)
    commissioner = SimpleNamespace(
        read_gear_state=AsyncMock(return_value=result),
        set_level=AsyncMock(return_value=result),
    )
    monkeypatch.setattr(
        "xknxeditor.app.programming_siemens_dali2.SiemensDali2Commissioner",
        lambda *args: commissioner,
    )
    label = M.E64_STATUS if action == "status" else S.E64_TEST
    monkeypatch.setattr(imgui, "button", lambda text, *_: text == label)
    panel = SiemensDali2Panel(lambda *args: queued.append(args))
    gateway = device()
    state = panel._state(gateway)
    state.line, state.address, state.level = 1, 7, 99
    state.scans[(1, False)] = inventory(line=1)
    context = imgui.create_context()
    try:
        io = imgui.get_io()
        io.display_size = imgui.ImVec2(800, 700)
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        imgui.new_frame()
        imgui.begin("DALI-2")
        panel.render(gateway, True)
        imgui.end()
        imgui.end_frame()
    finally:
        imgui.destroy_context(context)
    assert len(queued) == 1 and queued[0][-1]
    await queued[0][1](object())
    queued[0][3]()
    assert state.gear_states[(1, 7)] is result
    if action == "status":
        commissioner.read_gear_state.assert_awaited_once_with(7, timeout=15)
    else:
        commissioner.set_level.assert_awaited_once_with(7, 99, timeout=15)


async def test_failed_status_refresh_drops_previous_values_and_releases_panel(
    monkeypatch,
):
    commissioner = SimpleNamespace(
        read_gear_state=AsyncMock(side_effect=ValueError("query failed"))
    )
    monkeypatch.setattr(
        "xknxeditor.app.programming_siemens_dali2.SiemensDali2Commissioner",
        lambda *args: commissioner,
    )
    queued = []
    panel = SiemensDali2Panel(lambda *args: queued.append(args))
    gateway = device()
    state = panel._state(gateway)
    state.address = 7
    state.gear_states[(0, 7)] = GearState(0, 7, 0, 99, 0, 0)
    panel._start(gateway, "status", "Status")
    assert not state.gear_states
    with pytest.raises(ValueError, match="query failed"):
        await queued[0][1](object())
    queued[0][3]()
    assert not state.busy and not state.gear_states and state.error == "query failed"


@pytest.mark.parametrize(
    "change", ["project", "removed", "address", "application", "replaced"]
)
def test_panel_keeps_guard_through_wrapper_and_rejects_changed_target(change):
    gateway = device()
    current = [gateway]
    project = SimpleNamespace(
        generation=1,
        find_device_by_node_id=lambda _: current[0],
        dali_lamps=LampNumbers(),
    )
    calls = []
    panel = SiemensDali2Panel(
        lambda *args: calls.append(args), lambda: project.generation, _project=project
    )
    panel._state(gateway).address = 7
    panel._start(gateway, "status", "Status")
    operation = calls[0][1]
    operation.validate_device(gateway)
    if change == "project":
        project.generation += 1
    elif change == "removed":
        current[0] = None
    elif change == "address":
        gateway.individual_address = "1.1.21"
    elif change == "application":
        gateway.app.id = "changed"
    else:
        current[0] = device()
        current[0].individual_address = "1.1.21"
    with pytest.raises(ValueError):
        operation.validate_device(gateway)
    calls[0][3]()
    assert not panel._state(gateway).busy


async def test_panel_uses_shared_plans_and_keeps_completed_scan(monkeypatch):
    calls = []
    scan = inventory()
    commissioner = SimpleNamespace(
        read_cached=AsyncMock(return_value=scan),
        identify=AsyncMock(),
        change_short_address=AsyncMock(return_value=scan),
    )
    monkeypatch.setattr(
        "xknxeditor.app.programming_siemens_dali2.SiemensDali2Commissioner",
        lambda *args: commissioner,
    )
    panel = SiemensDali2Panel(lambda *args: calls.append(args))
    gateway = device()
    panel._start(gateway, "read", "read")
    assert calls[-1][-1] is False
    await calls[-1][1](object())
    calls[-1][3]()
    state = panel._state(gateway)
    assert state.scans[(0, False)] is scan and not state.busy
    panel._start(gateway, "blink", "blink")
    assert calls[-1][-1] is True
    await calls[-1][1](object())
    calls[-1][3]()
    assert state.scans[(0, False)] is scan
    commissioner.identify.assert_awaited_once()
    state.address, state.target = 7, 12
    panel._start(gateway, "address", "address")
    await calls[-1][1](object())
    calls[-1][3]()
    commissioner.change_short_address.assert_awaited_once_with(
        7, 12, 0x123456, sensors=False, timeout=300
    )
    assert state.address == 12


async def test_panel_selects_second_line_and_input_inventory(monkeypatch):
    from xknxeditor.app.plugins.project.messages import S as M

    calls = []
    scan = inventory(sensors=True, line=1)
    commissioner = SimpleNamespace(read_cached=AsyncMock(return_value=scan))
    factory = []

    def create(*args):
        factory.append(args)
        return commissioner

    monkeypatch.setattr(
        "xknxeditor.app.programming_siemens_dali2.SiemensDali2Commissioner", create
    )
    monkeypatch.setattr(
        "editor_gui.plugins.project.ui.siemens_dali2.combo", lambda *_: (True, 1)
    )
    monkeypatch.setattr(imgui, "button", lambda text: text == M.E64_BUS_ACTIONS["read"])
    panel = SiemensDali2Panel(lambda *args: calls.append(args))
    gateway = device()
    context = imgui.create_context()
    try:
        io = imgui.get_io()
        io.display_size = imgui.ImVec2(800, 700)
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        imgui.new_frame()
        imgui.begin("DALI-2")
        panel.render(gateway, True)
        imgui.end()
        imgui.end_frame()
    finally:
        imgui.destroy_context(context)
    assert len(calls) == 1 and calls[0][-1] is False
    await calls[0][1](object())
    calls[0][3]()
    assert factory[0][1] == 1
    commissioner.read_cached.assert_awaited_once_with(sensors=True, timeout=300)
    assert panel._state(gateway).scans[(1, True)] is scan


def test_panel_cancellation_generation_and_late_completion():
    calls = []
    generation = [0]
    panel = SiemensDali2Panel(lambda *args: calls.append(args), lambda: generation[0])
    gateway = device()
    panel._start(gateway, "read", "read")
    state = panel._state(gateway)
    panel._start(gateway, "read", "read")
    assert len(calls) == 1
    calls[0][3]()
    panel._start(gateway, "read", "read")
    calls[0][3]()
    assert state.busy
    generation[0] += 1
    new_state = panel._state(gateway)
    assert new_state is not state
    calls[1][3]()
    assert not new_state.busy and not new_state.scans


@pytest.mark.parametrize(
    "error",
    [ValueError("queue failed"), DaliCommissioningError("queue failed")],
    ids=["ValueError", "DaliCommissioningError"],
)
async def test_panel_displays_execution_and_queue_errors(monkeypatch, error):
    calls = []
    commissioner = SimpleNamespace(
        read_cached=AsyncMock(side_effect=ValueError("broken cache"))
    )
    monkeypatch.setattr(
        "xknxeditor.app.programming_siemens_dali2.SiemensDali2Commissioner",
        lambda *args: commissioner,
    )
    gateway = device()
    panel = SiemensDali2Panel(lambda *args: calls.append(args))
    panel._start(gateway, "read", "read")
    with pytest.raises(ValueError, match="broken cache"):
        await calls[0][1](object())
    calls[0][3]()
    assert panel._state(gateway).error == "broken cache"
    assert not panel._state(gateway).busy

    def fail(*args):
        raise error

    panel._run = fail
    panel._start(gateway, "read", "read")
    assert panel._state(gateway).error == "queue failed"
    assert not panel._state(gateway).busy


@pytest.mark.parametrize("app_id", [APP, "M-0001_A-9A1C-01-33CF"])
@pytest.mark.parametrize("sensors,width", [(False, 360), (True, 360), (True, 1100)])
def test_panel_renders_in_narrow_and_wide_windows(sensors, width, app_id):
    context = imgui.create_context()
    try:
        io = imgui.get_io()
        io.display_size = imgui.ImVec2(width, 700)
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        gateway = device()
        gateway.app.id = app_id
        panel = SiemensDali2Panel(lambda *args: None)
        state = panel._state(gateway)
        state.sensors = sensors
        state.address = 7
        state.gear_states[(0, 7)] = GearState(0, 7, 2, 99, 0, 0)
        state.scans[(0, sensors)] = inventory(sensors)
        for _ in range(3):
            imgui.new_frame()
            imgui.set_next_window_size(imgui.ImVec2(width, 700))
            imgui.begin("DALI-2")
            panel.render(gateway, True)
            imgui.end()
            imgui.end_frame()
    finally:
        imgui.destroy_context(context)


async def test_legacy_panel_stop_interrupts_running_session_and_keeps_slot_until_cleanup(
    monkeypatch,
):
    import asyncio

    calls = []
    started = asyncio.Event()
    stopped = asyncio.Event()
    release = asyncio.Event()

    async def identify(*args, stopped: object, **kwargs):
        started.set()
        while not stopped():
            await asyncio.sleep(0)
        done.set()
        await release.wait()

    done = stopped
    commissioner = SimpleNamespace(identify_legacy=identify)
    monkeypatch.setattr(
        "xknxeditor.app.programming_siemens_dali2.SiemensDali2Commissioner",
        lambda *args: commissioner,
    )
    gateway = device()
    gateway.app.id = "M-0001_A-9A1C-01-33CF"
    panel = SiemensDali2Panel(lambda *args: calls.append(args))
    panel._start(gateway, "blink", "Blink")
    state = panel._state(gateway)
    target, session = state.session
    task = asyncio.create_task(calls[0][1](object()))
    await started.wait()
    panel._start(gateway, "stop", "Stop")
    await done.wait()
    assert state.busy and not session.ended.done() and len(calls) == 1
    release.set()
    await task
    calls[0][3]()
    assert not state.busy and session.ended.done()
    assert panel._identification.stop(target) is None


def test_legacy_panel_stop_before_queue_start_and_cancelled_queue_cleanup():
    calls = []
    gateway = device()
    gateway.app.id = "M-0001_A-9A1C-01-33CF"
    panel = SiemensDali2Panel(lambda *args: calls.append(args))
    panel._start(gateway, "blink", "Blink")
    state = panel._state(gateway)
    target, session = state.session
    panel._start(gateway, "stop", "Stop")
    assert session.stop.is_set() and not session.ended.done()
    calls[0][3]()
    assert session.ended.done() and panel._identification.stop(target) is None


def test_identification_control_separates_projects_and_propagates_cleanup_error():
    from xknxeditor.app.programming_siemens_dali2 import IdentificationControl

    control = IdentificationControl()
    target = (1, 7, APP, "1.1.20", 0, False)
    session = control.start(target)
    with pytest.raises(ValueError, match="already running"):
        control.start(target)
    assert control.stop((2, *target[1:])) is None
    assert not session.stop.is_set()
    assert control.stop(target) is session
    error = ValueError("cleanup failed")
    control.finish(target, session, error)
    with pytest.raises(ValueError, match="cleanup failed"):
        session.ended.result()
    assert control.stop(target) is None


def test_hint_before_a_scan_names_the_scan_buttons(monkeypatch):
    from editor_gui.plugins.project.strings import S
    from xknxeditor.app.plugins.project.messages import S as M

    buttons: list[str] = []
    hints: list[str] = []

    def button(text):
        buttons.append(text)
        return False

    monkeypatch.setattr(imgui, "button", button)
    monkeypatch.setattr(imgui, "text_disabled", hints.append)
    panel = SiemensDali2Panel(lambda *args: None)
    context = imgui.create_context()
    try:
        io = imgui.get_io()
        io.display_size = imgui.ImVec2(800, 700)
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        imgui.new_frame()
        imgui.begin("DALI-2")
        panel.render(device(), True)
        imgui.end()
        imgui.end_frame()
    finally:
        imgui.destroy_context(context)
    assert S.SIEMENS_DALI2_NO_SCAN in hints
    scan_buttons = [M.E64_BUS_ACTIONS["read"], M.DALI_SCAN]
    assert {M.E64_BUS_ACTIONS["read"], f"{M.DALI_SCAN}…"} <= set(buttons)
    assert all(f"'{label}'" in S.SIEMENS_DALI2_NO_SCAN for label in scan_buttons)


def test_panel_assigns_and_unassigns_ecg_and_cached_sensor_and_locks_line2(
    tmp_path, monkeypatch
):
    from editor_gui.plugins.project.strings import S
    from xknxeditor.app.plugins.base import Logger
    from xknxeditor.app.plugins.catalog.service import CatalogService
    from xknxeditor.app.plugins.logger.service import LogService
    from xknxeditor.app.plugins.project.messages import S as M
    from xknxeditor.app.plugins.project.service import ProjectService
    from xknxeditor.app.plugins.project.tests.siemens_dali2_support import (
        build_siemens_dali2_app,
        cached_blob,
    )
    from xknxeditor.app.siemens_dali2_assignments import BLOB_NAME

    app = build_siemens_dali2_app(
        twin=True,
        version="30",
        channel_count=4,
        brightness_count=2,
        presence_count=2,
        key_pair_count=2,
    )
    project = ProjectService(CatalogService(tmp_path / "catalog.db"))
    project.set_logger(Logger(LogService(), "project"))
    project.new(tmp_path / "gui_siemens.xknx")
    monkeypatch.setattr(project, "_resolve_app", lambda *args: app)
    monkeypatch.setattr(project, "_application_source", lambda *args: None)
    node_id = project.add_device("P-1", "HP-1", "DALI-2", app)
    gateway = project.find_device_by_node_id(node_id)
    assert gateway is not None
    project.persist_device_blob(gateway, BLOB_NAME, cached_blob())
    gateway = project.find_device_by_node_id(node_id)
    assert gateway is not None

    panel = SiemensDali2Panel(
        lambda *args: None,
        _generation=lambda: project.generation,
        _project=project,
    )
    state = panel._state(gateway)
    panel._store(state, prepare_operation(app.id, "read"), inventory())
    state.address = 7
    state.assign_channel = 2

    click_target: list[str] = []
    seen_buttons: list[str] = []
    seen_wrapped: list[str] = []

    def fake_button(label, *_size):
        seen_buttons.append(label)
        return bool(click_target and label == click_target[0])

    monkeypatch.setattr(imgui, "button", fake_button)
    monkeypatch.setattr(imgui, "text_wrapped", seen_wrapped.append)

    def draw(width=420):
        nonlocal gateway
        gateway = project.find_device_by_node_id(node_id)
        assert gateway is not None
        seen_buttons.clear()
        seen_wrapped.clear()
        imgui.new_frame()
        imgui.begin("DALI-2")
        panel.render(gateway, connected=False)
        imgui.end()
        imgui.end_frame()

    context = imgui.create_context()
    try:
        io = imgui.get_io()
        io.display_size = imgui.ImVec2(420, 700)
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures

        # Assign ECG 7 to channel 2 from live scan on narrow screen.
        click_target[:] = [f"{S.GIRA_DALI_ASSIGN}##siemens_dali2_ecg_assign"]
        draw()
        assert [
            (e.short_address, e.channel)
            for e in project.siemens_dali2_assignments(gateway, 0).ecgs
        ] == [(7, 2)]

        # Unassign ECG 7.
        click_target[:] = [f"{S.GIRA_DALI_UNASSIGN}##siemens_dali2_ecg_unassign"]
        draw()
        assert project.siemens_dali2_assignments(gateway, 0).ecgs == ()

        # Switch to Input Devices offline (no sensor scan!) -> cached sensor from blob is assignable.
        state.sensors = True
        state.assign_instance = (0, 1)
        state.assign_channel = 1
        click_target[:] = [f"{S.GIRA_DALI_ASSIGN}##siemens_dali2_sensor_assign"]
        draw()
        assert [
            (s.short_address, s.instance_number, s.channel, s.resolution)
            for s in project.siemens_dali2_assignments(gateway, 0).brightness
        ] == [(0, 1, 1, 12)]

        # Switch to Line 2 -> read-only warning shown, no assign/unassign buttons rendered.
        state.line = 1
        click_target[:] = []
        draw()
        assert M.SIEMENS_DALI2_LINE2_READ_ONLY in seen_wrapped
        assert not any("assign" in b for b in seen_buttons)
    finally:
        imgui.destroy_context(context)
        project.close()


def test_panel_preserves_saved_rnd_over_stale_cache_and_does_not_fallback_on_unsupported_sensor(
    tmp_path, monkeypatch
):
    from editor_gui.plugins.project.strings import S
    from xknxeditor.app.plugins.base import Logger
    from xknxeditor.app.plugins.catalog.service import CatalogService
    from xknxeditor.app.plugins.logger.service import LogService
    from xknxeditor.app.plugins.project.service import ProjectService
    from xknxeditor.app.plugins.project.tests.siemens_dali2_support import (
        build_siemens_dali2_app,
        cached_blob,
    )
    from xknxeditor.app.siemens_dali2_assignments import BLOB_NAME
    from xknxeditor.dali.siemens_dali2 import Device as ScanDevice
    from xknxeditor.dali.siemens_dali2 import Instance as ScanInstance
    from xknxeditor.dali.siemens_dali2 import Scan

    app = build_siemens_dali2_app(twin=False, version="30", brightness_count=2)
    project = ProjectService(CatalogService(tmp_path / "catalog.db"))
    project.set_logger(Logger(LogService(), "project"))
    project.new(tmp_path / "gui_stale.xknx")
    monkeypatch.setattr(project, "_resolve_app", lambda *args: app)
    monkeypatch.setattr(project, "_application_source", lambda *args: None)
    node_id = project.add_device("P-1", "HP-1", "DALI-2", app)
    gateway = project.find_device_by_node_id(node_id)
    assert gateway is not None
    # Cached blob has old random address 0x123456; saved mapping was updated to 0x456789.
    project.persist_device_blob(gateway, BLOB_NAME, cached_blob())
    project.edit_siemens_dali2_assignment(
        gateway,
        "assign_sensor",
        kind="brightness",
        short_address=0,
        instance_number=1,
        channel=1,
        random_address=0x456789,
        resolution=12,
    )

    panel = SiemensDali2Panel(
        lambda *args: None,
        _generation=lambda: project.generation,
        _project=project,
    )
    gateway = project.find_device_by_node_id(node_id)
    assert gateway is not None
    state = panel._state(gateway)
    state.sensors = True
    state.assign_instance = (0, 1)
    state.assign_channel = 2

    click_target: list[str] = [f"{S.GIRA_DALI_ASSIGN}##siemens_dali2_sensor_assign"]
    seen_buttons: list[str] = []

    def fake_button(label, *_size):
        seen_buttons.append(label)
        return label in click_target

    monkeypatch.setattr(imgui, "button", fake_button)

    def draw():
        nonlocal gateway
        gateway = project.find_device_by_node_id(node_id)
        assert gateway is not None
        seen_buttons.clear()
        imgui.new_frame()
        imgui.begin("DALI-2")
        panel.render(gateway, connected=False)
        imgui.end()
        imgui.end_frame()

    context = imgui.create_context()
    try:
        io = imgui.get_io()
        io.display_size = imgui.ImVec2(420, 700)
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        # Moving channel offline keeps saved 0x456789 instead of reverting to stale 0x123456.
        draw()
        saved = project.siemens_dali2_assignments(gateway, 0).brightness[0]
        assert saved.channel == 2
        assert saved.random_address == 0x456789

        # Selecting a scan device with only unsupported instance type 2 must NOT target SA 0
        # and a live scan must NOT resurrect stale unassigned instances from Dali2DcaBinaryData.
        scan = Scan(
            line=0,
            sensors=True,
            interface_id=1,
            devices=(
                ScanDevice(0, 0x123456, 0, 2, instances=(ScanInstance(0, 2, 8),)),
                ScanDevice(7, 0x777777, 0, 2, instances=(ScanInstance(0, 2, 8),)),
            ),
            raw=b"",
        )
        panel._store(state, prepare_operation(app.id, "read", sensors=True), scan)
        state.address = 7
        state.assign_instance = (7, -1)
        state.assign_channel = 1
        draw()
        assert f"{S.GIRA_DALI_ASSIGN}##siemens_dali2_sensor_assign" not in seen_buttons
        assert project.siemens_dali2_assignments(gateway, 0).brightness[0].channel == 2

        # Unassigned cached instance (0, 2) must not be offered when a live scan replaced SA 0.
        state.address = 0
        state.assign_instance = (0, 2)
        draw()
        assert f"{S.GIRA_DALI_ASSIGN}##siemens_dali2_sensor_assign" not in seen_buttons

        # Changing physical address from 0 to 7 moves state.assign_instance to SA 7 too.
        moved_scan = Scan(
            line=0,
            sensors=True,
            interface_id=1,
            devices=(
                ScanDevice(7, 0x456789, 0, 2, instances=(ScanInstance(1, 4, 12),)),
            ),
            raw=b"",
        )
        state.address = 0
        state.assign_instance = (0, 1)
        panel._store(
            state,
            prepare_operation(
                app.id,
                "address",
                sensors=True,
                address=0,
                new_address=7,
                random_address=0x456789,
            ),
            moved_scan,
        )
        assert state.address == 7
        assert state.assign_instance == (7, 1)
    finally:
        imgui.destroy_context(context)
        project.close()


LAMP, NEW = 0x112233, 0xABCDEF


class _AssignmentTab:
    """The tab of a gateway in a real project, with a scan; records what it draws."""

    def __init__(self, tmp_path, monkeypatch, *, sensors=False):
        from xknxeditor.app.plugins.base import Logger
        from xknxeditor.app.plugins.catalog.service import CatalogService
        from xknxeditor.app.plugins.logger.service import LogService
        from xknxeditor.app.plugins.project.service import ProjectService
        from xknxeditor.app.plugins.project.tests.siemens_dali2_support import (
            build_siemens_dali2_app,
        )

        app = build_siemens_dali2_app()
        self.project = ProjectService(CatalogService(tmp_path / "catalog.db"))
        self.project.set_logger(Logger(LogService(), "project"))
        self.project.new(tmp_path / "moved.xknx")
        monkeypatch.setattr(self.project, "_resolve_app", lambda *args: app)
        monkeypatch.setattr(self.project, "_application_source", lambda *args: None)
        self.node_id = self.project.add_device("P-1", "HP-1", "DALI-2", app)
        self.panel = SiemensDali2Panel(
            lambda *args: None,
            _generation=lambda: self.project.generation,
            _project=self.project,
        )
        self.sensors = sensors
        self.state = self.panel._state(self.gateway)
        self.state.sensors = sensors
        self.press = ""
        self.pick: str | None = None
        self.buttons: list[str] = []
        self.texts: list[str] = []
        self.entries: list[str] = []

        def button(label, *_size):
            self.buttons.append(label)
            return label == self.press

        def combo(label, index, items):
            if "_pick" not in label:
                return False, index
            self.entries = items
            if self.pick is None:
                return False, index
            return True, next(
                i for i, entry in enumerate(items) if entry.startswith(self.pick)
            )

        monkeypatch.setattr(imgui, "button", button)
        monkeypatch.setattr("editor_gui.plugins.project.ui.siemens_dali2.combo", combo)
        for name in ("text_unformatted", "text_wrapped"):
            monkeypatch.setattr(imgui, name, self.texts.append)

    @property
    def gateway(self):
        gateway = self.project.find_device_by_node_id(self.node_id)
        assert gateway is not None
        return gateway

    @property
    def assigned(self):
        """(short address, random address, channel) of what the project has."""
        saved = self.project.siemens_dali2_assignments(self.gateway, 0)
        items = saved.brightness if self.sensors else saved.ecgs
        return [(i.short_address, i.random_address, i.channel) for i in items]

    def assign(self, short_address, random_address, channel=1):
        self.project.edit_siemens_dali2_assignment(
            self.gateway,
            "assign_sensor" if self.sensors else "assign_ecg",
            short_address=short_address,
            channel=channel,
            random_address=random_address,
            **(
                {"kind": "brightness", "instance_number": 1, "resolution": 12}
                if self.sensors
                else {}
            ),
        )

    def scan(self, devices):
        from xknxeditor.dali.siemens_dali2 import Device, Instance, Scan

        instances = (Instance(1, 4, 12),) if self.sensors else ()
        self.panel._store(
            self.state,
            prepare_operation(self.gateway.app.id, "read", sensors=self.sensors),
            Scan(
                0,
                self.sensors,
                1,
                tuple(
                    Device(short, random, 0, 2, instances=instances)
                    for short, random in devices.items()
                ),
                b"",
            ),
        )

    def draw(self, pick=None, press=""):
        self.pick, self.press = pick, press
        for shown in (self.buttons, self.texts):
            shown.clear()
        gateway = self.gateway
        context = imgui.create_context()
        try:
            io = imgui.get_io()
            io.display_size = imgui.ImVec2(1000, 900)
            io.set_ini_filename("")
            io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
            imgui.new_frame()
            imgui.set_next_window_size(imgui.ImVec2(1000, 900))
            imgui.begin("DALI-2")
            self.panel.render(gateway, connected=False)
            imgui.end()
            imgui.end_frame()
        finally:
            imgui.destroy_context(context)

    @property
    def rows(self):
        """The channel column of the scan, by short address. A row has eight cells, of which the
        first is no text here."""
        scan = self.state.scans[(0, self.sensors)]
        assert scan is not None
        return {
            device.short_address: self.texts[7 * row + 6]
            for row, device in enumerate(scan.devices)
        }


_KIND = {False: "ecg", True: "sensor"}


@pytest.fixture(params=[False, True], ids=["lamps", "sensors"])
def tab(request, tmp_path, monkeypatch):
    shown = _AssignmentTab(tmp_path, monkeypatch, sensors=request.param)
    yield shown
    shown.project.close()


def _names(tab):
    """The first two channels as the scan and as the drop-down show them."""
    if tab.sensors:
        return ("1: A BS 1", "1: A BS 2"), ("A BS 1", "A BS 2")
    return ("A1", "A2"), ("A1", "A2")


def _entry(tab, short_address, random_address):
    from xknxeditor.app.plugins.project.messages import S as M

    return (
        f"{short_address} / 1 ({M.GIRA_DALI_INSTANCE_TYPES[4]})"
        if tab.sensors
        else f"{short_address} ({random_address:06X})"
    )


def test_an_unchanged_scan_shows_the_channel_beside_its_device(tab):
    (first, _), (entry, _) = _names(tab)
    tab.assign(2, LAMP)
    tab.scan({2: LAMP, 5: NEW})
    tab.draw(pick="2 ")
    assert tab.rows == {2: first, 5: ""}
    assert tab.entries == [f"{_entry(tab, 2, LAMP)} -> {entry}", _entry(tab, 5, NEW)]
    assert not any("112233)." in text for text in tab.texts)


def test_a_moved_device_keeps_its_channel_and_says_the_old_address(tab):
    from editor_gui.plugins.project.strings import S

    (first, _), (entry, _) = _names(tab)
    tab.assign(2, LAMP)
    tab.scan({9: LAMP})
    tab.draw(pick="9 ")
    assert tab.rows == {9: S.SIEMENS_DALI2_MOVED.format(channel=first, short_address=2)}
    moved = S.SIEMENS_DALI2_MOVED.format(channel=entry, short_address=2)
    assert tab.entries == [
        f"{_entry(tab, 2, LAMP)} -> {entry}",
        f"{_entry(tab, 9, LAMP)} -> {moved}",
    ]
    # Nothing is changed by itself.
    assert tab.assigned == [(2, LAMP, 1)]


@pytest.mark.parametrize("unassign_at", [2, 9])
def test_a_new_device_at_the_old_address_has_no_channel(tab, unassign_at):
    from editor_gui.plugins.project.strings import S

    (first, second), (entry, _) = _names(tab)
    kind = _KIND[tab.sensors]
    tab.assign(2, LAMP)
    tab.scan({2: NEW, 9: LAMP})
    tab.draw(pick=f"{unassign_at} ")
    other = S.SIEMENS_DALI2_OTHER_DEVICE.format(address="112233")
    moved = S.SIEMENS_DALI2_MOVED
    assert tab.rows == {2: other, 9: moved.format(channel=first, short_address=2)}
    assert tab.entries == [
        f"{_entry(tab, 2, NEW)} -> {other}",
        f"{_entry(tab, 9, LAMP)} -> {moved.format(channel=entry, short_address=2)}",
    ]
    hint = S.SIEMENS_DALI2_UNASSIGN_HINT.format(short_address=2, address="112233")
    assert hint in tab.texts

    # The moved one is refused until the old assignment is taken away, at either address.
    assign = f"{S.GIRA_DALI_ASSIGN}##siemens_dali2_{kind}_assign"
    tab.draw(pick="9 ", press=assign)
    assert "112233" in tab.state.assign_error
    unassign = f"{S.GIRA_DALI_UNASSIGN}##siemens_dali2_{kind}_unassign"
    tab.draw(pick=f"{unassign_at} ", press=unassign)
    assert tab.assigned == []
    tab.draw(pick="9 ")
    assert tab.rows == {2: "", 9: ""}
    assert unassign not in tab.buttons and hint not in tab.texts
    tab.state.assign_channel = 2
    tab.draw(press=assign)
    assert tab.assigned == [(9, LAMP, 2)]
    tab.draw()
    assert tab.rows == {2: "", 9: second}


def test_a_new_lamp_at_the_old_address_replaces_the_assignment(tmp_path, monkeypatch):
    from editor_gui.plugins.project.strings import S

    tab = _AssignmentTab(tmp_path, monkeypatch)
    try:
        tab.assign(2, LAMP)
        tab.scan({2: NEW, 9: LAMP})
        tab.state.assign_channel = 2
        tab.draw(pick="2 ", press=f"{S.GIRA_DALI_ASSIGN}##siemens_dali2_ecg_assign")
        assert tab.assigned == [(2, NEW, 2)]
        tab.draw()
        assert tab.rows == {2: "A2", 9: ""}
    finally:
        tab.project.close()


def test_picking_another_devices_address_does_not_take_over_its_channel(tab):
    tab.assign(2, LAMP, channel=2)
    tab.scan({2: NEW, 9: LAMP})
    tab.draw(pick="2 ")
    assert tab.state.assign_channel == 1
    tab.draw(pick="9 ")
    assert tab.state.assign_channel == 2


def test_without_a_scan_the_saved_assignment_is_offered_as_before(tab):
    from editor_gui.plugins.project.strings import S

    _, (entry, _) = _names(tab)
    tab.assign(2, LAMP)
    tab.draw(
        pick="2 ",
        press=f"{S.GIRA_DALI_UNASSIGN}##siemens_dali2_{_KIND[tab.sensors]}_unassign",
    )
    assert tab.entries == [f"{_entry(tab, 2, LAMP)} -> {entry}"]
    assert tab.assigned == []
