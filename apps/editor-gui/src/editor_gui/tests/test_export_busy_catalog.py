"""An export has the product data of its devices also while another task uses the catalog.

The export's worker looks up the product files without the shared lock. Whoever holds the lock at
that moment (an import, a download, an MCP client) must not change what the archive has."""

from __future__ import annotations

import re
import threading
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

import xknxeditor.app.master_data
from editor_gui.app import knxproj_export
from editor_gui.classic import KnxGuiApp
from editor_gui.tests.app_patch import patch_app_global
from packages.proj.tests.project_model_fixture import knxproj_fixture, knxproj_variant
from xknxeditor.app import export_snapshot, settings
from xknxeditor.app.concurrency import MainThreadExecutor
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj.core.knxproj_export import export_knxproj
from xknxeditor.proj.core.project_store import StoreFormat

# pyright: reportPrivateUsage=false

_GUID = "8084aff1-f6d2-4368-b7f8-186ae9dadcaa"
_SCHEMA = re.compile(rb"knx\.org/xml/project/(\d+)")
_BUTTON = "M-0008_A-7072-21-5CC3-O000A"
_ACTUATOR = "M-0002_A-A066-14-550B"


class _App(KnxGuiApp):
    """Only what an export of the open project uses."""

    def __init__(self, project: ProjectService, folder: Path, schema: str) -> None:
        self._project_service = project
        self._catalog_service = project._catalog
        self._ui_executor = MainThreadExecutor()
        self._myknx_thread = None
        self._log = MagicMock()
        self._flash_toast = MagicMock()
        self._show_export_failure = MagicMock()
        self._show_ets_result = MagicMock()
        self._export_remove_unused = False
        self._export_schema = schema
        self._export_for_editor = False
        self._ets_is5 = False
        self._projectstore_format = StoreFormat.ETS6
        self._progress_running = False
        self._progress_cancel = None
        self.folder = folder

    def set_progress(
        self, fraction: float | None, stage: str = "", *, note: str = ""
    ) -> None:
        pass

    def export(self, mode: str, name: str) -> Path:
        """Export the project to its end; gives what was written."""
        project = self._project_service
        session = project.download_generation
        if mode == "store":
            assert project.pid is not None
            written = self.folder / name / project.pid
            self._export_to_ets6_projectstore(
                written.parent, _GUID, session, create_copy=False
            )
        else:
            written = self.folder / f"{name}.knxproj"
            if mode == "ets":
                self._do_export_via_ets(str(written), session, accept_untested=True)
            else:
                self._do_export_knxproj(str(written), session)
        assert self._myknx_thread is not None
        self._myknx_thread.join(60)
        assert not self._myknx_thread.is_alive()
        return written


class _OtherTask:
    """Holds the shared lock while the worker of an export reads the product files."""

    def __init__(self, lock: Any) -> None:
        self._lock = lock
        self.active = False

    def during[T](self, read: Callable[..., T]) -> Callable[..., T]:
        def wrapper(*args: Any, **options: Any) -> T:
            if not self.active:
                return read(*args, **options)
            held, done = threading.Event(), threading.Event()

            def hold() -> None:
                with self._lock:
                    held.set()
                    # An export that waits for the lock gets it then.
                    done.wait(60)

            holder = threading.Thread(target=hold)
            holder.start()
            assert held.wait(60)
            try:
                return read(*args, **options)
            finally:
                done.set()
                holder.join()

        return wrapper


@pytest.fixture(autouse=True)
def _offline(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = tmp_path / "config"
    config.mkdir()
    monkeypatch.setattr(settings, "config_dir", lambda: config)
    patch_app_global(monkeypatch, "config_dir", lambda: config)
    patch_app_global(monkeypatch, "signing_key_is_placeholder", lambda: False)
    monkeypatch.setattr(xknxeditor.app.master_data, "master_xml_bytes", lambda: None)

    def sign(staged: Path, dest: str, **_options: Any) -> SimpleNamespace:
        Path(dest).write_bytes(Path(staged).read_bytes())
        return SimpleNamespace(
            certificate_written=True,
            validation_ok=True,
            license_name="Owner",
            licensed_devices=1,
            notes=(),
        )

    patch_app_global(monkeypatch, "ets_local_sign", sign)


@pytest.fixture
def project(tmp_path: Path) -> Iterator[ProjectService]:
    service = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    service.set_logger(Logger(LogService(), "project"))
    yield service
    service.close()


@pytest.fixture
def other_task(project: ProjectService, monkeypatch: pytest.MonkeyPatch) -> _OtherTask:
    task = _OtherTask(project._catalog.io_lock)

    def export(source: Path, dest: Path, **options: Any) -> Any:
        return export_knxproj(source, dest, **{**options, "fetch_master": False})

    collect = knxproj_export.collect_manufacturer_bundle
    monkeypatch.setattr(export_snapshot, "export_knxproj", task.during(export))
    patch_app_global(monkeypatch, "collect_manufacturer_bundle", task.during(collect))
    return task


def _schemas(archive: Path) -> dict[str, str]:
    """The schema of each XML file of an exported archive."""
    found: dict[str, str] = {}
    with zipfile.ZipFile(archive) as files:
        for name in files.namelist():
            if name.endswith(".xml"):
                match = _SCHEMA.search(files.read(name)[:2000])
                assert match is not None, name
                found[name] = match[1].decode()
    return found


def _store_files(folder: Path) -> list[str]:
    return sorted(str(f.relative_to(folder)) for f in folder.rglob("*") if f.is_file())


def _add_button(project: ProjectService, tmp_path: Path) -> None:
    """A device of a catalog product whose data the project does not store yet: that happens in
    the background, a frame or more after the device was added."""
    catalog = project._catalog
    catalog.import_knxprod(
        knxproj_fixture().parents[3]
        / "prod/tests/fixtures/gira_2gang_button_interface.knxprod"
    )
    product = next(p for p in catalog.get_products() if p.application_id == _BUTTON)
    app = catalog.get_application(_BUTTON)
    assert app is not None and product.hardware2program_ref_id is not None
    project.new(tmp_path / "p.xknx")
    project.add_device(
        product.product_ref_id, product.hardware2program_ref_id, "Button", app
    )


@pytest.mark.parametrize("mode", ["archive", "ets", "store"])
def test_a_product_of_the_catalog_is_exported(
    project: ProjectService, other_task: _OtherTask, tmp_path: Path, mode: str
) -> None:
    _add_button(project, tmp_path)
    app = _App(project, tmp_path, "23")
    free = app.export(mode, "free")
    assert app._log.error.call_args_list == []

    other_task.active = True
    busy = app.export(mode, "busy")
    assert app._log.error.call_args_list == []
    if mode == "store":
        assert _store_files(busy) == _store_files(free)
    else:
        assert f"M-0008/{_BUTTON}.xml" in _schemas(free)
        assert _schemas(busy) == _schemas(free)


@pytest.mark.parametrize("mode", ["archive", "ets"])
@pytest.mark.parametrize(("own", "chosen"), [(23, "20"), (20, "23")])
def test_an_imported_project_keeps_its_product_data_and_the_chosen_format(
    project: ProjectService,
    other_task: _OtherTask,
    tmp_path: Path,
    mode: str,
    own: int,
    chosen: str,
) -> None:
    source = knxproj_variant(tmp_path / "source.knxproj", schema=own)
    project.import_knxproj(source, tmp_path / "p.xknx")
    app = _App(project, tmp_path, chosen)
    free = _schemas(app.export(mode, "free"))
    assert free["P-01D2/0.xml"] == free["knx_master.xml"] == chosen
    assert f"M-0002/{_ACTUATOR}.xml" in free
    app._log.reset_mock()

    other_task.active = True
    busy = app.export(mode, "busy")
    assert busy.exists(), app._log.error.call_args_list
    assert _schemas(busy) == free


@pytest.mark.parametrize("mode", ["archive", "ets", "store"])
def test_a_product_deleted_during_the_export_fails_it(
    project: ProjectService,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    other_task: _OtherTask,
    mode: str,
) -> None:
    """Without its file the export would lack the product, or get another format."""
    _add_button(project, tmp_path)
    app = _App(project, tmp_path, "23")
    module, name = (
        (knxproj_export, "collect_manufacturer_bundle")
        if mode == "store"
        else (export_snapshot, "export_knxproj")
    )
    read = getattr(module, name)

    def delete_then_read(*args: Any, **options: Any) -> Any:
        for ref in project.program_refs():
            source = project._catalog.get_program_source(ref)
            assert source is not None
            Path(source[0]).unlink()
        return read(*args, **options)

    monkeypatch.setattr(module, name, delete_then_read)
    written = app.export(mode, "out")
    assert "deleted from the catalog" in str(app._log.error.call_args_list)
    assert not written.exists()
