"""The devices built when a project opens are left out of the garbage collections while it is
open (see xknxeditor.prod.gc_pause), and looked at again once it closes."""

from __future__ import annotations

import gc
import weakref
from collections.abc import Iterator
from typing import Any

import pytest

from editor_gui.plugins.project.tests.test_device_snapshots import _project, _service
from xknxeditor.prod.gc_pause import keep_long_lived, release_long_lived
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
