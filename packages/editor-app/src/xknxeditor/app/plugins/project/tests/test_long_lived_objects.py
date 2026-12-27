"""The devices built when a project opens are left out of the garbage collections while it is
open (see xknxeditor.prod.gc_pause), and looked at again once it closes."""

from __future__ import annotations

import gc
import sys
import weakref
from collections import Counter
from collections.abc import Iterator
from threading import Event, Thread
from typing import Any

import pytest
from sqlalchemy.engine import Engine

from xknxeditor.app.plugins.project.service import BuildCancelled
from xknxeditor.app.plugins.project.tests.device_snapshots_support import (
    _project,
    _service,
)
from xknxeditor.prod import Application
from xknxeditor.prod import application as residency
from xknxeditor.prod.gc_pause import (
    gc_paused,
    keep_long_lived,
    release_long_lived,
)
from xknxeditor.prod.parser_v2.dynamic import DynamicUI
from xknxeditor.proj.core.ga_security import ProjectSecurity
from xknxeditor.proj.models import Device as DeviceRow


@pytest.fixture
def no_automatic_collections() -> Iterator[None]:
    """Keep long-lived objects as the editor does, with only the collections the code asks for."""
    gc.collect()
    gc.disable()
    keep_long_lived(True)
    try:
        yield
    finally:
        keep_long_lived(False)
        release_long_lived()
        gc.enable()


@pytest.fixture(autouse=True)
def _room_for_every_application(monkeypatch: pytest.MonkeyPatch) -> None:
    """The applications earlier tests left in memory push none of a test's own out."""
    monkeypatch.setattr(residency, "_budget", [sys.maxsize])


class _Cycle:
    """An object only a collection frees."""

    itself: object = None


def _project_objects() -> int:
    """How many device rows and security evaluations of any project are in memory."""
    return sum(isinstance(o, DeviceRow | ProjectSecurity) for o in gc.get_objects())


def test_the_devices_are_left_out_while_the_project_is_open(tmp_path: Any) -> None:
    cat, path, _ids = _project(tmp_path)
    keep_long_lived(True)
    try:
        release_long_lived()
        proj = _service(cat)
        proj.open(path)
        _ = proj.devices
        assert gc.get_freeze_count() > 0
        proj.close()
        assert gc.get_freeze_count() == 0
    finally:
        keep_long_lived(False)
        release_long_lived()


@pytest.mark.usefixtures("no_automatic_collections")
def test_closing_a_project_frees_it(tmp_path: Any) -> None:
    cat, path, _ids = _project(tmp_path)
    gc.collect()
    before = _project_objects()
    proj = _service(cat)
    proj.open(path)
    app = proj.devices[0].app
    assert app is not None
    proj.devices[0].get_ui()
    _ = proj.group_addresses
    assert app.loaded
    proj.close()
    assert _project_objects() == before
    assert not app.loaded


@pytest.mark.usefixtures("no_automatic_collections")
def test_a_rebuild_after_an_edit_leaves_nothing_more_out(tmp_path: Any) -> None:
    """What an edit replaced is still collected while the project is open."""
    cat, path, ids = _project(tmp_path)
    proj = _service(cat)
    proj.open(path)
    before = proj.devices
    replaced = _Cycle()
    replaced.itself = replaced
    alive = weakref.ref(replaced)
    del replaced
    # A name keeps the device list, an address has it built again.
    address = before[0].individual_address
    assert proj.set_device_individual_address(ids[0], address, "1.1.200")
    assert proj.devices is not before
    gc.collect()
    assert alive() is None
    proj.close()


class _CancelledWhileEvaluated(Event):
    """Cancels a build as soon as a device of its copy is evaluated."""

    def __init__(self) -> None:
        super().__init__()
        # An earlier test may have left some behind.
        self._before = set(residency._evaluated)

    def is_set(self) -> bool:
        return not self._before.issuperset(residency._evaluated)


def _in_memory() -> Counter[str]:
    """How many device rows, databases and applications of any project are in memory, also
    those left out of the collections (all are left out afterwards)."""
    gc.unfreeze()
    kinds = (DeviceRow, Engine, Application)
    found = Counter(type(o).__name__ for o in gc.get_objects() if isinstance(o, kinds))
    gc.freeze()
    return found


@pytest.mark.usefixtures("no_automatic_collections")
@pytest.mark.parametrize("cancelled", [False, True])
def test_a_model_build_frees_its_copy_and_leaves_the_open_project(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch, cancelled: bool
) -> None:
    cat, path, _ids = _project(tmp_path)
    proj = _service(cat)
    proj.open(path)
    device = proj.devices[0]
    assert device.app is not None
    device.app.resolved()
    # The first calculation of a device changes a value: it then keeps its evaluation.
    ref = device.app.program.static.parameter_refs.parameter_ref[0].id
    monkeypatch.setattr(DynamicUI, "calculate_anew", lambda _ui: {ref: ("0", "1")})
    gc.collect()
    before = _in_memory()

    failures: list[BaseException] = []
    for _ in range(2):
        model = proj.capture_model_snapshot()
        assert model is not None
        if cancelled:
            with pytest.raises(BuildCancelled) as failure:
                model.build(_CancelledWhileEvaluated())
            # Kept, as the future of the Home Assistant service keeps it.
            failures.append(failure.value)
        else:
            assert model.build(Event()).data["devices"]

    # The open project keeps its application, and its devices stay out of the collections.
    assert device.app.loaded
    assert not any(o is device for o in gc.get_objects())
    assert _in_memory() == before
    proj.close()


@pytest.mark.usefixtures("no_automatic_collections")
def test_a_model_build_frees_its_copy_when_an_application_loads_meanwhile(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The user looks at another device while the model is built."""
    cat, path, _ids = _project(tmp_path)
    proj = _service(cat)
    proj.open(path)
    _ = proj.devices
    gc.collect()
    before = _in_memory()
    loads: list[int] = []

    def load() -> None:
        with gc_paused(long_lived=True):
            loads.append(gc.get_freeze_count())

    def evaluated(_ui: DynamicUI) -> dict[str, tuple[str, str]]:
        other = Thread(target=load)
        other.start()
        other.join()
        return {}

    monkeypatch.setattr(DynamicUI, "calculate_anew", evaluated)
    model = proj.capture_model_snapshot()
    assert model is not None
    assert model.build(Event()).data["devices"]
    assert loads
    assert _in_memory() == before
    proj.close()
