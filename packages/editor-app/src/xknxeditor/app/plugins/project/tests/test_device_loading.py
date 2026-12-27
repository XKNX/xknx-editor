"""The parameters of the device shown are loaded and evaluated in the background: the same as
evaluated where they are shown, the selected device first, and never of a device or a state of it
that is gone."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

import random
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from xknxeditor.app import device as device_module
from xknxeditor.app.device import Device
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project import device_loading
from xknxeditor.app.plugins.project.device_loading import DeviceLoader
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.prod import Application
from xknxeditor.prod import application as residency
from xknxeditor.prod.application import parse_application_xml

APP = "M-00FA_A-0007-01-0000"
ENABLED = f"{APP}_P-1_R-1"
TYPE = f"{APP}_P-2_R-2"
MODE = f"{APP}_P-3_R-3"


def _app() -> Application:
    name = "packages/prod/tests/fixtures/fan_coil_application.xml"
    root = next(p for p in Path(__file__).resolve().parents if (p / name).exists())
    return parse_application_xml((root / name).read_bytes(), "M-00FA")[0]


@pytest.fixture
def proj(tmp_path: Path) -> ProjectService:
    service = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    service.set_logger(Logger(LogService(), "project"))
    service.new(tmp_path / "p.xknx")
    return service


class _Gate:
    """Holds the background thread where it evaluates a device, until it is opened."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.reached = threading.Event()
        self.open = threading.Event()
        self.threads: list[str] = []
        self.error: Exception | None = None
        evaluate = device_module._new_dynamic_ui

        def held(*args: object) -> object:
            name = threading.current_thread().name
            self.threads.append(name)
            if name == "device-load":
                self.reached.set()
                assert self.open.wait(20)
                if self.error is not None:
                    raise self.error
            return evaluate(*args)  # pyright: ignore[reportArgumentType]

        monkeypatch.setattr(device_module, "_new_dynamic_ui", held)


@pytest.fixture
def gate(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Gate]:
    monkeypatch.setattr(device_loading, "_FIRST_WAIT", 0.0)
    held = _Gate(monkeypatch)
    yield held
    held.open.set()


def _wait(condition: Callable[[], object]) -> None:
    end = time.monotonic() + 20
    while not condition():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.002)


def _add(proj: ProjectService, name: str = "Fan Coil") -> int:
    node_id = proj.add_device("P-1", "HP-1", name, _app())
    assert node_id is not None
    return node_id


def _device(proj: ProjectService, node_id: int) -> Device:
    device = proj.find_device_by_node_id(node_id)
    assert device is not None
    return device


def _asked(proj: ProjectService, node_id: int, gate: _Gate) -> Device:
    """The device, asked for and about to be evaluated in the background."""
    device = _device(proj, node_id)
    device.release_dynamic_ui()
    assert not device.evaluated
    assert not proj.application_ready(device)
    assert gate.reached.wait(20)
    return device


def _shown(device: Device) -> tuple[object, ...]:
    return (
        repr(device.get_ui()),
        device.get_com_object_modules(),
        device.get_visible_com_objects(),
        device.encode_to_memory(),
    )


def test_the_background_gives_what_the_window_would(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    node_id = _add(proj)
    proj.set_param(_device(proj, node_id), ENABLED, "1")
    proj._refresh_device(node_id)
    expected = _shown(_device(proj, node_id))
    proj._refresh_device(node_id)
    device = _device(proj, node_id)
    gate = _Gate(monkeypatch)
    gate.open.set()

    _wait(lambda: proj.application_ready(device))

    assert device.evaluated
    assert _shown(device) == expected
    assert gate.threads == ["device-load"]


def test_a_device_ready_soon_is_shown_at_once(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(device_loading, "_FIRST_WAIT", 20.0)
    device = _device(proj, _add(proj))
    device.release_dynamic_ui()
    assert proj.application_ready(device)
    assert device.evaluated


def test_devices_selected_together_are_waited_for_once(
    proj: ProjectService, gate: _Gate, monkeypatch: pytest.MonkeyPatch
) -> None:
    waits: list[float] = []
    wait = threading.Event.wait

    def noted(event: threading.Event, timeout: float | None = None) -> bool:
        if threading.current_thread() is threading.main_thread() and timeout:
            waits.append(timeout)
        return wait(event, timeout)

    devices = [_device(proj, node_id) for node_id in [_add(proj, n) for n in "ABCD"]]
    for device in devices:
        device.release_dynamic_ui()
    monkeypatch.setattr(device_loading, "_FIRST_WAIT", 0.2)
    monkeypatch.setattr(threading.Event, "wait", noted)
    assert not any([proj.application_ready(d) for d in devices])
    assert sum(waits) < 0.4
    gate.open.set()
    _wait(lambda: all([proj.application_ready(d) for d in devices]))


def test_devices_ready_one_after_the_other_are_waited_for_once(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    evaluate = device_module._new_dynamic_ui

    def slowly(*args: object) -> object:
        time.sleep(0.02)
        return evaluate(*args)  # pyright: ignore[reportArgumentType]

    nodes = [_add(proj, str(n)) for n in range(15)]
    devices = [_device(proj, node_id) for node_id in nodes]
    for device in devices:
        device.release_dynamic_ui()
    monkeypatch.setattr(device_module, "_new_dynamic_ui", slowly)
    monkeypatch.setattr(device_loading, "_FIRST_WAIT", 0.05)
    waited: list[float] = []
    for _frame in range(3):
        for device in devices:
            proj.application_ready(device)
        waited.append(proj._device_loader._waited)
        proj._device_loader.end_frame()
    # Each takes less than the time, all of them more.
    assert 0 < waited[0] < 0.2
    _wait(lambda: all([proj.application_ready(d) for d in devices]))


def test_a_loaded_device_nobody_shows_is_released(proj: ProjectService) -> None:
    """Selected or compared with a device that still loads, and left before that is ready."""
    shown, other = _device(proj, _add(proj, "A")), _device(proj, _add(proj, "B"))
    proj.set_resident_devices(1)
    proj.selected_device = shown
    other.release_dynamic_ui()
    _wait(lambda: proj.application_ready(other))
    assert other.evaluated
    for _frame in range(3):
        proj.release_unused_dynamic_ui()
    assert not other.evaluated


def test_an_edit_while_a_device_loads_is_kept(
    proj: ProjectService, gate: _Gate
) -> None:
    node_id = _add(proj)
    old = _asked(proj, node_id, gate)
    proj.set_param(old, ENABLED, "1")
    gate.open.set()
    _wait(lambda: proj.application_ready(_device(proj, node_id)))
    assert _device(proj, node_id).get_param_value(ENABLED) == "1"
    _wait(lambda: not proj._device_loader._working)
    proj.application_ready(old)
    assert old.get_param_value(ENABLED) == "1"


def test_an_undo_while_a_device_loads_is_shown(
    proj: ProjectService, gate: _Gate
) -> None:
    node_id = _add(proj)
    proj.set_param(_device(proj, node_id), ENABLED, "1")
    proj._refresh_device(node_id)
    _asked(proj, node_id, gate)
    assert proj.undo()
    gate.open.set()
    _wait(lambda: proj.application_ready(_device(proj, node_id)))
    device = _device(proj, node_id)
    assert device.get_param_value(ENABLED) in (None, "0")
    assert {p.ref_id for p in device.parameter_instance_refs} == set()


def test_what_needs_the_parameters_at_once_has_them(
    proj: ProjectService, gate: _Gate
) -> None:
    """A download, an MCP client: evaluated there, and that evaluation stays."""
    device = _asked(proj, _add(proj), gate)
    used = device.dynamic_ui
    assert used is not None
    gate.open.set()
    _wait(lambda: not proj._device_loader._working)
    assert proj.application_ready(device)
    assert device.dynamic_ui is used


def test_a_loaded_device_starts_the_next_frame(
    proj: ProjectService, gate: _Gate
) -> None:
    """The window draws few frames, or none for a second, while the user does nothing."""
    ready: list[bool] = []
    device = _asked(proj, _add(proj), gate)
    proj.wake_ui = lambda: ready.append(
        proj._device_loader._jobs[id(device)].done.is_set()
    )
    assert ready == []
    gate.open.set()
    _wait(lambda: ready)
    assert ready == [True]


def test_a_device_calculated_anew_meanwhile_is_evaluated_again(
    proj: ProjectService, gate: _Gate
) -> None:
    device = _asked(proj, _add(proj), gate)
    device.calculate_anew = not device.calculate_anew
    gate.open.set()
    _wait(lambda: not proj._device_loader._working)
    assert not proj.application_ready(device)
    assert not device.evaluated
    _wait(lambda: proj.application_ready(device))
    assert device.evaluated and not device.calculate_anew


def test_a_deleted_device_is_forgotten(proj: ProjectService, gate: _Gate) -> None:
    node_id = _add(proj)
    _asked(proj, node_id, gate)
    proj.remove_device(node_id)
    proj.release_unused_dynamic_ui()
    proj.release_unused_dynamic_ui()
    gate.open.set()
    _wait(lambda: not proj._device_loader._working)
    assert proj._device_loader._jobs == {}


def test_a_closed_project_leaves_nothing(
    proj: ProjectService, gate: _Gate, tmp_path: Path
) -> None:
    device = _asked(proj, _add(proj), gate)
    proj.close()
    assert proj._device_loader._jobs == {}
    proj.new(tmp_path / "other.xknx")
    gate.open.set()
    _wait(lambda: not proj._device_loader._working)
    assert not device.evaluated
    other = _device(proj, _add(proj))
    other.release_dynamic_ui()
    _wait(lambda: proj.application_ready(other))
    assert other.evaluated


def test_a_project_closed_while_a_device_is_evaluated_frees_its_application(
    proj: ProjectService, gate: _Gate, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(residency, "_resident", OrderedDict())
    app = _app()
    app.set_reloader(_app)
    node_id = proj.add_device("P-1", "HP-1", "Fan Coil", app)
    assert node_id is not None
    evaluated = threading.Event()
    calculate = device_module._parameter_pages

    def held(*args: object) -> object:
        evaluated.set()
        time.sleep(0.05)
        return calculate(*args)  # pyright: ignore[reportArgumentType]

    monkeypatch.setattr(device_module, "_parameter_pages", held)
    _asked(proj, node_id, gate)
    gate.open.set()
    assert evaluated.wait(20)
    proj.close()
    _wait(lambda: not proj._device_loader._working)
    assert not app.loaded and not residency._resident


def test_values_calculated_in_the_background_are_stored(
    proj: ProjectService, tmp_path: Path
) -> None:
    """The first evaluation after opening calculates the device: what it changes is stored in
    the same way, whichever thread calculated it."""
    results: list[tuple[object, ...]] = []
    for background in (False, True):
        node_id = _add(proj)
        proj.set_param(_device(proj, node_id), ENABLED, "1")
        proj.set_param(_device(proj, node_id), MODE, "1")
        proj._refresh_device(node_id)
        device = _device(proj, node_id)
        device.calculate_anew = True
        if background:
            _wait(lambda d=device: proj.application_ready(d))
        shown = repr(device.get_ui())
        assert proj._calculated_pending
        proj.take_calculated_values()
        assert proj._pid is not None
        row = proj._svc.device_row(proj._pid, node_id)
        stored = {p.ref_id: p.value for p in row.parameters}
        results.append((shown, stored, len(_device(proj, node_id).com_objects)))
    assert results[0] == results[1]


def test_an_evaluation_that_fails_is_reported_where_the_device_is_shown(
    proj: ProjectService, gate: _Gate
) -> None:
    device = _asked(proj, _add(proj), gate)
    gate.error = ValueError("broken product data")
    gate.open.set()
    _wait(lambda: proj.application_ready(device))
    assert not device.evaluated
    # Not tried again in every frame.
    assert proj.application_ready(device) and proj._device_loader._jobs == {}


def test_an_edited_device_stays_shown(proj: ProjectService, gate: _Gate) -> None:
    """An edit that adds or removes group objects builds the device again: its evaluation is
    kept, so its pages do not go away while it is evaluated once more."""
    gate.open.set()
    shown, other = _add(proj, "A"), _add(proj, "B")
    proj.set_multi_selection(shown, [shown])
    for node_id in (shown, other):
        before = _device(proj, node_id)
        before.get_ui()
        gate.threads.clear()
        proj.set_param(before, ENABLED, "1")
        after = _device(proj, node_id)
        assert after is not before
        assert after.evaluated == (node_id == shown)
        assert len(gate.threads) == 1
    assert proj.application_ready(_device(proj, shown))
    assert _device(proj, shown).get_param_value(ENABLED) == "1"


@pytest.mark.parametrize("shown", [True, False])
def test_many_edits_in_one_frame_keep_one_evaluation(
    proj: ProjectService, shown: bool
) -> None:
    """An MCP batch edits a device again and again before the next frame comes."""
    node_id, other = _add(proj, "A"), _add(proj, "B")
    selected = node_id if shown else other
    proj.set_multi_selection(selected, [selected])
    replaced: list[Device] = []
    for n in range(6):
        device = _device(proj, node_id)
        proj.set_param(device, ENABLED, str((n + 1) % 2))
        if _device(proj, node_id) is not device:
            replaced.append(device)
    assert len(replaced) > 3
    noted = {**proj._dynui_used, **proj._dynui_idle}
    assert not any(id(device) in noted for device in replaced)
    # Used once more by whoever still has it, it is not kept for that either.
    replaced[0].get_ui()
    assert id(replaced[0]) not in proj._dynui_used
    assert _device(proj, node_id).get_param_value(ENABLED) in (None, "0")


def test_devices_built_again_together_leave_no_evaluation(proj: ProjectService) -> None:
    node_id = _add(proj)
    device = _device(proj, node_id)
    device.get_ui()
    proj.refresh_catalog_resolution()
    proj._app_cache["HP-1"] = _app()
    assert _device(proj, node_id) is not device
    assert not device.evaluated
    assert id(device) not in proj._dynui_used


def test_only_the_devices_shown_stay_evaluated(proj: ProjectService) -> None:
    """Those selected with another application are not shown, and none is once another device is
    selected."""
    nodes = [_add(proj, str(n)) for n in range(3)]
    other = _add(proj, "Other")
    proj.set_resident_devices(1)
    proj.set_multi_selection(nodes[0], nodes)
    for node_id in nodes:
        proj.set_param(_device(proj, node_id), ENABLED, "1")
    assert all(_device(proj, n).evaluated for n in nodes)
    proj.release_unused_dynamic_ui()
    proj.release_unused_dynamic_ui()
    assert all(_device(proj, n).evaluated for n in nodes)
    proj.set_multi_selection(other, [other])
    for _frame in range(3):
        proj.release_unused_dynamic_ui()
    assert not any(_device(proj, n).evaluated for n in nodes)


def test_a_refused_edit_leaves_the_device_shown(
    proj: ProjectService, gate: _Gate
) -> None:
    """The device is then built again from its snapshot, which has no evaluation."""
    node_id = _add(proj)
    proj.set_multi_selection(node_id, [node_id])
    _device(proj, node_id).get_ui()
    restored = _device(proj, node_id)
    evaluate = proj._build_device

    def from_snapshot(row: object) -> Device | None:
        device = evaluate(row)
        assert device is not None
        device.release_dynamic_ui()
        return device

    proj._build_device = from_snapshot  # type: ignore[method-assign]
    proj._refresh_device(node_id)
    device = _device(proj, node_id)
    assert device is not restored and device.evaluated
    assert "device-load" not in gate.threads


class _Loads:
    """Loads that wait, by the name of the device, in the order they began."""

    def __init__(self) -> None:
        self.began: list[str] = []
        self.go = threading.Semaphore(0)

    def __call__(self, device: Device) -> Callable[[], bool]:
        def load() -> bool:
            self.began.append(device.name)
            return self.go.acquire(timeout=20)

        return load


def _devices(proj: ProjectService, *names: str) -> list[Device]:
    devices = [_device(proj, node_id) for node_id in [_add(proj, n) for n in names]]
    for device in devices:
        device.release_dynamic_ui()
    return devices


def test_a_device_clicked_past_is_left_out(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(device_loading, "_FIRST_WAIT", 0.0)
    loads = _Loads()
    a, b, c = _devices(proj, "A", "B", "C")
    loader = DeviceLoader(lambda: None)
    for device in (a, b, c):
        for _frame in range(3):
            assert not loader.ready(device, loads(device))
            loader.end_frame()
        _wait(lambda: loads.began)
    loads.go.release(2)
    _wait(lambda: loader.ready(c, loads(c)))
    assert loads.began == ["A", "C"]
    assert c.evaluated and not a.evaluated and not b.evaluated
    _wait(lambda: not loader._working)
    assert loader._jobs == {}


def test_the_selected_device_comes_first_then_the_last_one(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(device_loading, "_FIRST_WAIT", 0.0)
    loads = _Loads()
    a, b, c, d = _devices(proj, "A", "B", "C", "D")
    loader = DeviceLoader(lambda: b.node_id)
    assert not loader.ready(a, loads(a))
    _wait(lambda: loads.began)
    for device in (b, c, d):
        assert not loader.ready(device, loads(device))
    loads.go.release(4)
    _wait(lambda: all([loader.ready(x, loads(x)) or x.evaluated for x in (a, b, c, d)]))
    assert loads.began == ["A", "B", "D", "C"]


class _User:
    """Works on a project as the window does: one selected device, asked for in every frame."""

    def __init__(self, project: ProjectService, background: bool) -> None:
        self.project = project
        self.background = background

    def frame(self) -> object:
        """One frame: what the selected device shows, ``None`` while it loads."""
        project = self.project
        project.release_unused_dynamic_ui()
        project.take_calculated_values()
        device = project.selected_device
        if device is None:
            return ()
        if self.background and not project.application_ready(device):
            return None
        # The names tell that it is the selected device and as it is now.
        return (device.node_id, device.name, *_shown(device))

    def do(self, step: str, node: int, value: int) -> str:
        """Do ``step``; why it was refused (a parameter that is not active), else nothing."""
        try:
            self._do(step, node, value)
        except ValueError as refused:
            return str(refused)
        return ""

    def _do(self, step: str, node: int, value: int) -> None:
        project = self.project
        nodes = sorted(d.node_id for d in project.devices)
        device = _device(project, nodes[node % len(nodes)]) if nodes else None
        if step == "undo":
            project.undo()
        elif step == "redo":
            project.redo()
        elif device is None:
            return
        elif step == "click":
            project.set_multi_selection(device.node_id, [device.node_id])
        elif step == "edit":
            project.set_param(device, (ENABLED, TYPE, MODE)[value % 3], str(value % 2))
        elif step == "name":
            project.set_device_name(device.node_id, device.name, f"Device {value}")
        elif step == "delete" and len(nodes) > 2:
            project.remove_device(device.node_id)


@pytest.mark.parametrize("seed", range(6))
def test_any_clicks_and_edits_show_what_they_would_without_the_background(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, seed: int
) -> None:
    """Random fast clicks, edits, undos and deletions at random moments of the loading: what is
    shown is always the selected device as it is now, and the project ends up the same."""
    monkeypatch.setattr(device_loading, "_FIRST_WAIT", 0.0)
    rng = random.Random(seed)
    evaluate = device_module._new_dynamic_ui
    delays = random.Random(seed + 100)

    def slowly(*args: object) -> object:
        if threading.current_thread().name == "device-load":
            time.sleep(delays.choice((0.0, 0.001, 0.004)))
        return evaluate(*args)  # pyright: ignore[reportArgumentType]

    monkeypatch.setattr(device_module, "_new_dynamic_ui", slowly)
    users: list[_User] = []
    for name, background in (("shown", False), ("loaded", True)):
        project = ProjectService(CatalogService(tmp_path / f"{name}.xknxcatalog"))
        project.set_logger(Logger(LogService(), "project"))
        project.new(tmp_path / f"{name}.xknx")
        project.set_resident_devices(1)
        for n in range(5):
            _add(project, f"Device {n}")
        users.append(_User(project, background))
    expected, loaded = users
    steps = (
        "click",
        "click",
        "click",
        "edit",
        "edit",
        "undo",
        "redo",
        "name",
        "delete",
    )
    late = 0
    for _step in range(60):
        step = (rng.choice(steps), rng.randrange(100), rng.randrange(100))
        refused = [user.do(*step) for user in users]
        assert refused[0] == refused[1]
        for _frame in range(rng.randrange(4)):
            shown = loaded.frame()
            if shown is None:
                late += 1
                time.sleep(rng.choice((0.0, 0.002)))
            else:
                assert shown == expected.frame(), step
    _wait(lambda: loaded.frame() is not None)
    assert loaded.frame() == expected.frame()
    assert late  # some frames came before the background was done
    for user in users:
        user.project.selected_device = None
    states = [
        {d.node_id: (d.name, _shown(d)) for d in user.project.devices} for user in users
    ]
    assert states[0] == states[1]
    _wait(lambda: not loaded.project._device_loader._working)
