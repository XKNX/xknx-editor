"""A reopened project restores its devices from their snapshots without loading their applications,
identical to evaluating them; a device whose data changed is evaluated again."""

from __future__ import annotations

import shutil
import time
import zipfile
from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Any

import pytest

from editor_gui.device import Device
from editor_gui.plugins.base import Logger
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.project import device_loading
from editor_gui.plugins.project.service import ProjectService
from xknxeditor.prod.parser_v2.ui import UiNode, UiParameter, UiParameterBlock, UiTab
from xknxeditor.proj import export_knxproj

_APP_ID = "M-0008_A-7072-21-5CC3-O000A"


def _fixture() -> Path:
    for parent in Path(__file__).resolve().parents:
        cand = (
            parent / "packages/prod/tests/fixtures/gira_2gang_button_interface.knxprod"
        )
        if cand.exists():
            return cand
    raise FileNotFoundError("gira_2gang_button_interface.knxprod not found")


def _service(cat: CatalogService) -> ProjectService:
    proj = ProjectService(cat)
    proj.set_logger(Logger(LogService(), "project"))
    return proj


def _project(tmp_path: Path) -> tuple[CatalogService, Path, list[int]]:
    cat = CatalogService(tmp_path / "c.xknxcatalog")
    cat.import_knxprod(_fixture())
    product = next(p for p in cat.get_products() if p.application_id == _APP_ID)
    app = cat.get_application(_APP_ID)
    assert app is not None
    proj = _service(cat)
    path = tmp_path / "p.xknx"
    proj.new(path)
    ids = []
    for name in ("A", "B"):
        node_id = proj.add_device(
            product.product_ref_id, product.hardware2program_ref_id, name, app
        )
        assert node_id is not None
        ids.append(node_id)
    _ = proj.devices  # evaluated, and the snapshots stored
    proj.close()
    return cat, path, ids


def _state(device: Device) -> tuple[Any, ...]:
    return (
        device.app.id if device.app else None,
        device.app.name if device.app else None,
        device.app.version if device.app else None,
        device.com_objects,
        device.get_visible_com_objects(),
        device.download_plugin_required,
        device.configuration_app,
    )


def _evaluated(cat: CatalogService, path: Path) -> dict[int, tuple[Any, ...]]:
    """Every device evaluated from its application (no snapshots)."""
    proj = _service(cat)
    proj._store_snapshots = lambda: None
    proj.open(path)
    proj._snapshots = {}
    result = {d.node_id: (_state(d), repr(d.get_ui())) for d in proj.devices}
    proj.close()
    return result


def test_reopen_restores_devices_without_loading_their_application(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cat, path, ids = _project(tmp_path)
    expected = _evaluated(cat, path)
    reads = []
    read_facts = cat._service.application_facts

    def counted(app_id: str):
        reads.append(app_id)
        return read_facts(app_id)

    monkeypatch.setattr(cat._service, "application_facts", counted)
    proj = _service(cat)
    proj.open(path)
    devices = {d.node_id: d for d in proj.devices}
    assert sorted(devices) == sorted(ids)
    assert reads == []
    for node_id, device in devices.items():
        assert device.app is not None
        assert not device.app.loaded
        assert _state(device) == expected[node_id][0]
        assert proj.secure_commissioning(device) == (
            False if device.app.facts.is_secure_enabled else None
        )
        assert proj.download_tool_key(device) is None
        assert not proj.download_disables_security(device)
        assert (
            proj.additional_address_count(device)
            == device.app.facts.additional_addresses_count
        )
        assert not device.app.loaded
    assert reads == [_APP_ID]
    # Used, the application loads and the device evaluates exactly as without a snapshot.
    for node_id, device in devices.items():
        assert repr(device.get_ui()) == expected[node_id][1]
    assert all(d.app is not None and d.app.loaded for d in devices.values())
    proj.close()


def test_unreadable_product_keeps_snapshot_devices(tmp_path: Path) -> None:
    cat, path, ids = _project(tmp_path)
    product = next(p for p in cat.get_products() if p.application_id == _APP_ID)
    source = cat.get_program_source(product.hardware2program_ref_id)
    assert source is not None
    Path(source[0]).write_bytes(b"incomplete archive")
    proj = _service(cat)
    proj.open(path)
    assert sorted(d.node_id for d in proj.devices) == sorted(ids)
    for device in proj.devices:
        assert device.app is not None
        assert device.app.available_facts() is None
        assert not device.app.loaded
    proj.close()


def test_changed_device_is_evaluated_again(tmp_path: Path) -> None:
    cat, path, (a, b) = _project(tmp_path)
    proj = _service(cat)
    proj.open(path)
    device = next(d for d in proj.devices if d.node_id == a)
    ref = next(
        node.ref_id for node in _walk(device.get_ui()) if isinstance(node, UiParameter)
    )
    pid = proj._pid
    assert pid is not None
    proj._svc.set_parameter(pid, a, ref, "1")
    proj.close()
    expected = _evaluated(cat, path)
    proj = _service(cat)
    proj.open(path)
    devices = {d.node_id: d for d in proj.devices}
    # The changed device is evaluated (its application loads), the other one restored.
    assert devices[a].app is not None and devices[a].app.loaded
    assert _state(devices[a]) == expected[a][0]
    assert _state(devices[b]) == expected[b][0]
    proj.close()
    proj = _service(cat)
    proj.open(path)
    restored = next(d for d in proj.devices if d.node_id == a)
    assert restored.app is not None and not restored.app.loaded
    assert _state(restored) == expected[a][0]
    proj.close()


def test_unrelated_blob_string_keeps_snapshot_restore(tmp_path: Path) -> None:
    cat, path, (a, _b) = _project(tmp_path)
    proj = _service(cat)
    proj.open(path)
    device = next(d for d in proj.devices if d.node_id == a)
    proj.persist_device_blob(device, "BLOB_STRING", b"unrelated configuration")
    expected = _state(next(d for d in proj.devices if d.node_id == a))
    proj.close()
    proj = _service(cat)
    proj.open(path)
    device = next(d for d in proj.devices if d.node_id == a)
    assert device.app is not None and not device.app.loaded
    assert _state(device) == expected
    assert proj.device_binary_data(device, "BLOB_STRING") == b"unrelated configuration"
    proj.close()


@pytest.mark.parametrize("data", ["not json", '{"format": 0}', "[]"])
def test_unusable_snapshot_is_evaluated_again(tmp_path: Path, data: str) -> None:
    cat, path, (a, _b) = _project(tmp_path)
    expected = _evaluated(cat, path)
    proj = _service(cat)
    proj.open(path)
    pid = proj._pid
    assert pid is not None
    key = proj._svc.device_snapshots(pid)[a][0]
    proj._svc.store_device_snapshots(pid, {a: (key, data)})
    proj.close()
    proj = _service(cat)
    proj.open(path)
    device = next(d for d in proj.devices if d.node_id == a)
    assert _state(device) == expected[a][0]
    proj.close()


def test_snapshot_of_other_content_is_not_used(tmp_path: Path) -> None:
    cat, path, (a, b) = _project(tmp_path)
    proj = _service(cat)
    proj.open(path)
    pid = proj._pid
    assert pid is not None
    snapshots = proj._svc.device_snapshots(pid)
    # Device b's data under device a's id: the key does not match device a, so it is evaluated.
    proj._svc.store_device_snapshots(pid, {a: ("0" * 64, snapshots[b][1])})
    proj.close()
    proj = _service(cat)
    proj.open(path)
    device = next(d for d in proj.devices if d.node_id == a)
    assert device.app is not None and device.app.loaded
    proj.close()


def test_application_loads_in_the_background(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(device_loading, "_FIRST_WAIT", 0.0)
    cat, path, (a, _b) = _project(tmp_path)
    proj = _service(cat)
    proj.open(path)
    device = next(d for d in proj.devices if d.node_id == a)
    assert not proj.application_ready(device)
    _wait(lambda: proj.application_ready(device))
    assert device.app is not None and device.app.loaded
    proj.close()


def test_application_that_fails_to_load_leaves_its_devices_unloaded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cat, path, ids = _project(tmp_path)

    def broken(*_args: object) -> None:
        raise LookupError("product data missing")

    monkeypatch.setattr(cat._service, "load_application", broken)
    monkeypatch.setattr(cat._service, "get_application", broken)
    proj = _service(cat)
    proj.open(path)
    device = next(d for d in proj.devices if d.node_id == ids[0])
    assert not proj.application_ready(device)
    _wait(lambda: device.app is not None and device.app.id in proj._failed_loads)
    assert not proj.application_ready(device)
    assert proj.devices == []
    assert sorted(d.node_id for d in proj.unloaded_devices) == sorted(ids)
    proj.close()


def test_an_application_that_failed_to_load_once_is_shown_later(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cat, path, ids = _project(tmp_path)
    load = cat._service.load_application
    failures = [OSError("not readable just now")]

    def once(*args: Any) -> Any:
        if failures:
            raise failures.pop()
        return load(*args)

    monkeypatch.setattr(cat._service, "load_application", once)
    proj = _service(cat)
    proj.open(path)

    def ready(node_id: int) -> bool:
        device = proj.find_device_by_node_id(node_id)
        return device is not None and proj.application_ready(device)

    for node_id in ids:
        _wait(lambda n=node_id: ready(n))
        device = proj.find_device_by_node_id(node_id)
        assert device is not None
        # Evaluated anew the next time it is shown.
        device.release_dynamic_ui()
        _wait(lambda n=node_id: ready(n))
    assert failures == []
    proj.close()


def test_failed_application_drops_every_cached_wrapper_of_that_id(
    tmp_path: Path,
) -> None:
    """When an application fails to load, every cached wrapper for that application id is dropped,
    not just the one instance - two hardware programs can resolve to the same application through
    separate wrappers, and a sibling would otherwise stay cached and never rebuild."""
    cat, path, (a, _b) = _project(tmp_path)
    proj = _service(cat)
    proj.open(path)
    device = next(d for d in proj.devices if d.node_id == a)
    app = device.app
    assert app is not None and not app.loaded
    # A second wrapper with the same application id under a different key, as a second hardware
    # program resolving to the same application would produce.
    sibling = cat.unloaded_application(
        app.id, app.name, app.version, app.manufacturer_id
    )
    assert sibling is not app
    proj._app_cache["P-OTHER-PROGRAM"] = sibling
    with proj._loading_lock:
        proj._failed_loads.add(app.id)
    assert not proj.application_ready(device)
    assert "P-OTHER-PROGRAM" not in proj._app_cache
    proj.close()


def test_stale_background_load_does_not_contaminate_a_newer_project(
    tmp_path: Path,
) -> None:
    """A background load started for an earlier project must not write its failure into the
    current one after the project changed (which bumps the load generation)."""
    cat, path, _ = _project(tmp_path)
    proj = _service(cat)
    proj.open(path)
    generation = proj._load_generation

    class _Broken:
        id = "A-stale-generation"

        def resolved(self) -> None:
            raise LookupError("archive gone")

    proj._reset()  # a project switch bumps the generation
    proj._load_application(_Broken(), generation)  # the old-generation worker now fails
    with proj._loading_lock:
        assert "A-stale-generation" not in proj._failed_loads
    proj.close()


def _exported_device_xml(archive: Path) -> dict[str, bytes]:
    """The installation XML (``0.xml``) of a .knxproj: topology, devices, their com-object and
    parameter instances and links - everything the devices contribute to the export. ``project.xml``
    is excluded because it carries a per-export-run id/timestamp unrelated to the device data."""
    with zipfile.ZipFile(archive) as zf:
        return {
            name: zf.read(name) for name in zf.namelist() if name.endswith("/0.xml")
        }


def test_export_is_identical_whether_devices_came_from_snapshots_or_full_eval(
    tmp_path: Path,
) -> None:
    """Opening from device snapshots must not change what the project exports: the export reads the
    database, not the (snapshot-restored) display devices, so a snapshot open and a full evaluation
    produce the same device XML. Guards against snapshot data loss on export."""
    cat, path, _ = _project(tmp_path)
    snap_src, full_src = tmp_path / "snap.xknx", tmp_path / "full.xknx"
    shutil.copy(path, snap_src)
    shutil.copy(path, full_src)

    # Open via the snapshot path: devices are restored from their stored snapshots.
    proj = _service(cat)
    proj.open(snap_src)
    assert proj.devices and not any(
        d.app is not None and d.app.loaded for d in proj.devices
    )
    proj.close()

    # Open forcing full evaluation (no snapshots), as a project open before #80 did.
    proj = _service(cat)
    proj._store_snapshots = lambda: None  # type: ignore[method-assign]
    proj.open(full_src)
    proj._snapshots = {}
    assert proj.devices
    proj.close()

    snap_out, full_out = tmp_path / "snap.knxproj", tmp_path / "full.knxproj"
    export_knxproj(snap_src, snap_out)
    export_knxproj(full_src, full_out)
    assert _exported_device_xml(snap_out) == _exported_device_xml(full_out)


def _wait(condition: Any, timeout: float = 30.0) -> None:
    end = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < end, "timed out"
        time.sleep(0.02)


def _walk(nodes: Sequence[UiNode]) -> Iterator[UiNode]:
    for node in nodes:
        yield node
        if isinstance(node, (UiTab, UiParameterBlock)):
            yield from _walk(node.children)
