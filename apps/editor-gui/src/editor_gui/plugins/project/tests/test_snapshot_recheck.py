"""A device whose snapshot another editor version made opens from it at once and is evaluated again
in the background: replaced when its group objects came out different, and stored with a snapshot
of this version either way."""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from typing import Any

import pytest
from sqlalchemy import event

from editor_gui.device_snapshot import code_fingerprint
from editor_gui.plugins.project import service as service_module
from editor_gui.plugins.project.service import ProjectService
from editor_gui.plugins.project.tests.test_device_snapshots import (
    _evaluated,
    _project,
    _service,
    _state,
)


def _from_other_code(proj: ProjectService, change: Any = None) -> None:
    """Make every stored snapshot look made by another editor version (``change`` may alter the
    data too)."""
    pid = proj._pid
    assert pid is not None
    snapshots = proj._svc.device_snapshots(pid)
    proj._svc.store_device_snapshots(
        pid,
        {
            device_id: (
                f"{key.partition('.')[0]}.{'f' * 64}",
                change(data) if change is not None else data,
            )
            for device_id, (key, data) in snapshots.items()
        },
    )


def _rechecked(proj: ProjectService, timeout: float = 30.0) -> None:
    """Wait for the background evaluation and take its results over, as the frame loop does."""
    end = time.monotonic() + timeout
    while True:
        proj.take_rechecked_devices()
        with proj._recheck_lock:
            if (
                not proj._recheck_queue
                and not proj._rechecked
                and proj._recheck_generation == -1
            ):
                return
        assert time.monotonic() < end, "timed out"
        time.sleep(0.02)


def _stored_fingerprints(proj: ProjectService) -> set[str]:
    pid = proj._pid
    assert pid is not None
    return {
        key.partition(".")[2] for key, _data in proj._svc.device_snapshots(pid).values()
    }


def test_opens_from_the_snapshot_and_keeps_the_device_when_it_is_unchanged(
    tmp_path: Any,
) -> None:
    cat, path, ids = _project(tmp_path)
    expected = _evaluated(cat, path)
    proj = _service(cat)
    proj.open(path)
    _from_other_code(proj)
    proj.close()

    proj = _service(cat)
    proj.open(path)
    opened = {d.node_id: d for d in proj.devices}
    assert sorted(opened) == sorted(ids)
    for node_id, device in opened.items():
        assert _state(device) == expected[node_id][0]
    _rechecked(proj)
    assert {d.node_id: d for d in proj.devices} == opened
    assert all(proj.devices[i] is opened[d.node_id] for i, d in enumerate(proj.devices))
    assert _stored_fingerprints(proj) == {code_fingerprint()}
    proj.close()


def test_a_device_that_comes_out_different_is_replaced(tmp_path: Any) -> None:
    cat, path, (a, _b) = _project(tmp_path)
    expected = _evaluated(cat, path)

    def fewer_visible(data: str) -> str:
        value = json.loads(data)
        value["visible"] = value["visible"][:-1]
        return json.dumps(value, separators=(",", ":"))

    proj = _service(cat)
    proj.open(path)
    _from_other_code(proj, fewer_visible)
    proj.close()

    proj = _service(cat)
    proj.open(path)
    opened = next(d for d in proj.devices if d.node_id == a)
    assert _state(opened) != expected[a][0]
    revision = proj.revision
    _rechecked(proj)
    replaced = next(d for d in proj.devices if d.node_id == a)
    assert replaced is not opened
    assert _state(replaced) == expected[a][0]
    assert proj.revision > revision
    assert _stored_fingerprints(proj) == {code_fingerprint()}
    proj.close()
    # Reopened, it comes from its new snapshot.
    proj = _service(cat)
    proj.open(path)
    device = next(d for d in proj.devices if d.node_id == a)
    assert device.app is not None and not device.app.loaded
    assert _state(device) == expected[a][0]
    with proj._recheck_lock:
        assert not proj._recheck_queue
    proj.close()


def test_the_selected_device_is_evaluated_first(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    cat, path, (a, b) = _project(tmp_path)
    proj = _service(cat)
    proj.open(path)
    _from_other_code(proj)
    proj.close()

    order: list[int] = []
    compute = service_module._compute_device

    def recorded(inputs: Any, app: Any) -> Any:
        order.append(inputs.node_id)
        return compute(inputs, app)

    monkeypatch.setattr(service_module, "_compute_device", recorded)
    # The evaluation starts once the devices are built: select the last queued device by then.
    proj = _service(cat)
    start = ProjectService._recheck
    selected: list[int] = []

    def select_then_start(self: ProjectService) -> None:
        with self._recheck_lock:
            selected.append(list(self._recheck_queue)[-1])
        self._selected_node_id = selected[0]
        start(self)

    monkeypatch.setattr(ProjectService, "_recheck", select_then_start)
    proj.open(path)
    _ = proj.devices
    _rechecked(proj)
    assert sorted(order) == sorted([a, b])
    assert order[0] == selected[0]
    proj.close()


def test_a_device_changed_meanwhile_is_not_replaced(tmp_path: Any) -> None:
    cat, path, (a, _b) = _project(tmp_path)

    def fewer_visible(data: str) -> str:
        value = json.loads(data)
        value["visible"] = value["visible"][:-1]
        return json.dumps(value, separators=(",", ":"))

    proj = _service(cat)
    proj.open(path)
    _from_other_code(proj, fewer_visible)
    proj.close()

    proj = _service(cat)
    proj.open(path)
    opened = next(d for d in proj.devices if d.node_id == a)
    # As a parameter change rebuilding the device records what it was built from now.
    proj._build_keys[a] = ("changed",)
    _rechecked(proj)
    assert next(d for d in proj.devices if d.node_id == a) is opened
    proj.close()


def test_the_evaluation_waits_while_the_user_works(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    cat, path, ids = _project(tmp_path)
    proj = _service(cat)
    proj.open(path)
    _from_other_code(proj)
    proj.close()

    evaluated: list[int] = []
    compute = service_module._compute_device

    def recorded(inputs: Any, app: Any) -> Any:
        evaluated.append(inputs.node_id)
        return compute(inputs, app)

    monkeypatch.setattr(service_module, "_compute_device", recorded)
    monkeypatch.setattr(service_module, "_RECHECK_IDLE_POLL", 0.01)
    busy = [True]
    proj = _service(cat)
    proj.ui_busy = lambda: busy[0]
    proj.open(path)
    _ = proj.devices
    time.sleep(0.3)
    assert evaluated == []
    # The user pauses: the devices are evaluated.
    busy[0] = False
    _rechecked(proj)
    assert sorted(evaluated) == sorted(ids)
    assert _stored_fingerprints(proj) == {code_fingerprint()}
    proj.close()


def test_a_waiting_evaluation_ends_with_its_project(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    cat, path, _ids = _project(tmp_path)
    proj = _service(cat)
    proj.open(path)
    _from_other_code(proj)
    proj.close()

    monkeypatch.setattr(service_module, "_RECHECK_IDLE_POLL", 0.01)
    proj = _service(cat)
    proj.ui_busy = lambda: True
    proj.open(path)
    _ = proj.devices
    with proj._recheck_lock:
        assert proj._recheck_queue
    proj.close()
    end = time.monotonic() + 5
    while proj._recheck_generation != -1:
        assert time.monotonic() < end, "the evaluation did not end"
        time.sleep(0.01)


def test_the_evaluation_rests_as_long_as_each_device_took(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    cat, path, ids = _project(tmp_path)
    proj = _service(cat)
    proj.open(path)
    _from_other_code(proj)
    proj.close()

    spans: list[tuple[float, float]] = []
    compute = service_module._compute_device

    def slow(inputs: Any, app: Any) -> Any:
        started = time.monotonic()
        device = compute(inputs, app)
        # Every device takes a while at least.
        time.sleep(max(0.0, 0.3 - (time.monotonic() - started)))
        spans.append((started, time.monotonic()))
        return device

    monkeypatch.setattr(service_module, "_compute_device", slow)
    monkeypatch.setattr(service_module, "_RECHECK_IDLE_POLL", 0.01)
    proj = _service(cat)
    proj.ui_busy = lambda: False
    proj.open(path)
    _ = proj.devices
    _rechecked(proj)
    assert len(spans) == len(ids) == 2
    (first_start, first_end), (second_start, _second_end) = spans
    # The second device starts no sooner than the first one took after it.
    assert second_start - first_end >= (first_end - first_start) * 0.95
    proj.close()


def _rename(proj: ProjectService, node_id: int) -> None:
    proj.set_device_name(node_id, "A", "Renamed")


def _describe(proj: ProjectService, node_id: int) -> None:
    proj.set_device_description(node_id, "", "Kitchen")


def _readdress(proj: ProjectService, node_id: int) -> None:
    assert proj.set_device_individual_address(node_id, "1.1.1", "1.1.77")


@pytest.mark.parametrize(
    ("edit", "expected"),
    [
        (_rename, ("Renamed", "", "1.1.1")),
        (_describe, ("A", "Kitchen", "1.1.1")),
        (_readdress, ("A", "", "1.1.77")),
    ],
)
def test_a_replaced_device_keeps_an_edit_made_meanwhile(
    tmp_path: Any,
    edit: Callable[[ProjectService, int], None],
    expected: tuple[str, str, str],
) -> None:
    def fewer_visible(data: str) -> str:
        value = json.loads(data)
        value["visible"] = value["visible"][:-1]
        return json.dumps(value, separators=(",", ":"))

    cat, path, (a, _b) = _project(tmp_path)
    proj = _service(cat)
    proj.open(path)
    _from_other_code(proj, fewer_visible)
    proj.close()

    proj = _service(cat)
    proj.open(path)

    def shown() -> tuple[str, str, str]:
        device = proj.find_device_by_node_id(a)
        assert device is not None
        return device.name, device.description, device.individual_address

    opened = proj.find_device_by_node_id(a)
    # Edited, and drawn again, before the evaluation in the background is taken over.
    edit(proj, a)
    assert shown() == expected
    assert proj.find_device_by_node_id(a) is opened
    _rechecked(proj)
    assert proj.find_device_by_node_id(a) is not opened
    assert shown() == expected
    assert proj.undo()
    assert shown() == ("A", "", "1.1.1")
    proj.close()


def test_the_evaluation_reads_nothing_from_the_open_project(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The main thread may be storing an edit at that moment, and its session is not made for two
    threads."""

    def fewer_visible(data: str) -> str:
        value = json.loads(data)
        value["visible"] = value["visible"][:-1]
        return json.dumps(value, separators=(",", ":"))

    cat, path, (a, b) = _project(tmp_path)
    proj = _service(cat)
    proj.open(path)
    device = proj.find_device_by_node_id(a)
    assert device is not None
    proj.persist_device_blob(device, "BLOB_STRING", b"unrelated configuration")
    evaluated = proj.find_device_by_node_id(a)
    assert evaluated is not None
    expected = _state(evaluated)
    _from_other_code(proj, fewer_visible)
    proj.close()

    monkeypatch.setattr(service_module, "_RECHECK_IDLE_POLL", 0.01)
    busy = [True]
    proj = _service(cat)
    proj.ui_busy = lambda: busy[0]
    proj.open(path)
    opened = proj.find_device_by_node_id(a)
    assert opened is not None
    # Stored before the evaluation: every row read at open would be read again when used.
    proj.set_device_name(b, "B", "Renamed")
    pid = proj._pid
    assert pid is not None
    main = threading.current_thread()
    elsewhere: list[str] = []

    def executed(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
        if threading.current_thread() is not main:
            elsewhere.append(statement)

    event.listen(proj._svc._state(pid).engine, "before_cursor_execute", executed)
    busy[0] = False
    _rechecked(proj)
    assert elsewhere == []

    replaced = proj.find_device_by_node_id(a)
    assert replaced is not None and replaced is not opened
    assert _state(replaced) == expected
    assert proj.device_binary_data(replaced, "BLOB_STRING") == (
        b"unrelated configuration"
    )
    # It holds the project's own entries, so a later change elsewhere keeps the device.
    row = proj._svc.device_row(pid, a)
    assert row is not None
    assert replaced.binary_data == list(row.binary_data)
    proj._bump()
    assert proj.find_device_by_node_id(a) is replaced
    proj.close()


def test_results_wait_while_another_thread_holds_the_project(tmp_path: Any) -> None:
    """They change the devices, which an import or a save on a worker may be reading."""
    cat, path, _ids = _project(tmp_path)
    proj = _service(cat)
    proj.open(path)
    _from_other_code(proj)
    proj.close()

    proj = _service(cat)
    proj.open(path)
    end = time.monotonic() + 30.0
    while not proj._rechecked:
        assert time.monotonic() < end, "timed out"
        time.sleep(0.02)
    held, release = threading.Event(), threading.Event()

    def hold() -> None:
        with proj.io_lock:
            held.set()
            release.wait(30.0)

    worker = threading.Thread(target=hold)
    worker.start()
    try:
        assert held.wait(30.0)
        proj.take_rechecked_devices()
        assert proj._rechecked
    finally:
        release.set()
        worker.join()
    _rechecked(proj)
    assert _stored_fingerprints(proj) == {code_fingerprint()}
    proj.close()
