"""An export evaluates the devices on its worker, from a copy taken at the click: the window stays
usable meanwhile, and what happens to the open project then is not in the export."""

from __future__ import annotations

import sqlite3
import threading
import zipfile
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest

from editor_gui.app import knxproj_export
from editor_gui.classic import KnxGuiApp
from editor_gui.strings import S
from editor_gui.tests.app_patch import patch_app_global
from xknxeditor.app import __version__, export_snapshot, settings
from xknxeditor.app.concurrency import MainThreadExecutor
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests._replaced_file import (
    HOW,
    not_on_windows,
    take_file,
)
from xknxeditor.app.plugins.project.tests.project_model_integration_support import (
    _activate_tree_objects,
    _import,
    _reopen,
    _with_allocator_application,
    _with_tree_application,
)
from xknxeditor.app.tests.export_evaluation_support import _content, _device
from xknxeditor.app.tests.waiting import wait_until
from xknxeditor.prod.parser_v2.dynamic import DynamicUI
from xknxeditor.proj import ExportInputs
from xknxeditor.proj.core import export_inputs
from xknxeditor.proj.core.knxproj_export import export_knxproj
from xknxeditor.proj.core.project_store import StoreFormat

# pyright: reportPrivateUsage=false

MODES = ("archive", "ets", "store")
_GUID = "8084aff1-f6d2-4368-b7f8-186ae9dadcaa"


class _App(KnxGuiApp):
    """Only what an export of the open project uses."""

    def __init__(self, project: ProjectService, folder: Path) -> None:
        self._project_service = project
        self._catalog_service = project._catalog
        self._ui_executor = MainThreadExecutor()
        self._myknx_thread = None
        self._log = MagicMock()
        self._flash_toast = MagicMock()
        self._show_export_failure = MagicMock()
        self._show_ets_result = MagicMock()
        self._add_recent = MagicMock()
        self._export_remove_unused = False
        self._export_schema = "23"
        self._export_for_editor = False
        self._ets_is5 = False
        self._projectstore_format = StoreFormat.ETS6
        self._progress_running = False
        self._progress_cancel = None
        self.folder = folder
        self.stages: list[tuple[float | None, str]] = []

    def set_progress(
        self, fraction: float | None, stage: str = "", *, note: str = ""
    ) -> None:
        self.stages.append((fraction, stage))

    def export(self, mode: str = "archive", name: str = "export") -> Path:
        """Click the export ``mode``; gives what it writes."""
        project = self._project_service
        session = project.download_generation
        if mode == "store":
            store = self.folder / name
            assert project.pid is not None
            self._export_to_ets6_projectstore(store, _GUID, session, create_copy=False)
            return store / project.pid
        dest = self.folder / f"{name}.knxproj"
        if mode == "ets":
            self._do_export_via_ets(str(dest), session, accept_untested=True)
        else:
            self._do_export_knxproj(str(dest), session)
        return dest

    def frame(self) -> None:
        self._ui_executor.drain()
        self._project_service.take_calculated_values()

    def finish(self) -> None:
        thread = self._myknx_thread
        assert thread is not None
        wait_until(
            lambda: not thread.is_alive(), "the end of the export", step=self.frame
        )
        self.frame()
        self.frame()

    def errors(self) -> list[Any]:
        return self._log.error.call_args_list


class _Evaluation:
    """Holds the evaluation of the devices until ``go``."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.started = threading.Event()
        self.go = threading.Event()
        self.on_ui_thread = False
        self.count = 0
        self.fail: Exception | None = None
        ui_thread = threading.current_thread()
        evaluate = export_inputs.group_object_tree_xml

        def held(*args: Any) -> str:
            self.count += 1
            if threading.current_thread() is ui_thread:
                self.on_ui_thread = True
            else:
                self.started.set()
                assert self.go.wait(60)
            if self.fail is not None:
                raise self.fail
            return evaluate(*args)

        monkeypatch.setattr(export_inputs, "group_object_tree_xml", held)


@pytest.fixture
def evaluation(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Evaluation]:
    held = _Evaluation(monkeypatch)
    yield held
    held.go.set()


@pytest.fixture
def folders(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """The folders the exports copied the project to."""
    made: list[Path] = []
    copy = ProjectService.copy_to

    def copy_to(project: ProjectService, dest: Path) -> None:
        made.append(dest.parent)
        copy(project, dest)

    monkeypatch.setattr(ProjectService, "copy_to", copy_to)
    return made


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_App]:
    """A project whose devices need both evaluated inputs: a tree and module arguments."""
    config = tmp_path / "config"
    config.mkdir()
    monkeypatch.setattr(settings, "config_dir", lambda: config)
    patch_app_global(monkeypatch, "config_dir", lambda: config)
    patch_app_global(monkeypatch, "signing_key_is_placeholder", lambda: False)

    def export(source: Path, dest: Path, **options: Any) -> Any:
        options.update(fetch_master=False)
        return export_knxproj(source, dest, **options)

    def sign(staged: Path, dest: str, **_options: Any) -> SimpleNamespace:
        Path(dest).write_bytes(Path(staged).read_bytes())
        return SimpleNamespace(
            certificate_written=True,
            validation_ok=True,
            license_name="Owner",
            licensed_devices=1,
            notes=(),
        )

    monkeypatch.setattr(export_snapshot, "export_knxproj", export)
    patch_app_global(monkeypatch, "ets_local_sign", sign)
    source = _with_allocator_application(
        tmp_path, visible=True, base=_with_tree_application(tmp_path)
    )
    project = _import(tmp_path, source)
    _activate_tree_objects(project)
    # As right after opening it: no evaluation is stored.
    project.close()
    project = _reopen(tmp_path)
    made = _App(project, tmp_path)
    yield made
    if made._myknx_thread is not None:
        made._myknx_thread.join(60)
    project.close()


def _edit(app: _App) -> None:
    project = app._project_service
    device = _device(project)
    project.set_param(device, f"{device.app.id}_P-1_R-1", "0")
    project.set_device_name(device.node_id, device.name, "Edited")


def _undo(app: _App) -> None:
    assert app._project_service.undo()


def _switch(app: _App) -> None:
    app._project_service.new(app.folder / "other.xknx", name="Other")


def _close(app: _App) -> None:
    app._project_service.close()


def _forget_evaluations(app: _App) -> None:
    with closing(sqlite3.connect(app.folder / "p.xknx")) as db, db:
        db.execute("DELETE FROM device_export_inputs")


def _stored_evaluations(app: _App) -> int:
    return len(app._project_service.model_export_cache())


@pytest.mark.parametrize("mode", MODES)
def test_the_window_is_free_while_the_devices_are_evaluated(
    app: _App, evaluation: _Evaluation, mode: str
) -> None:
    written = app.export(mode)
    assert not evaluation.on_ui_thread
    assert evaluation.started.wait(60)
    # Another thread finds the project free, and so do the frames.
    busy: list[bool] = []
    reader = threading.Thread(target=lambda: busy.append(app._project_service.loading))
    reader.start()
    reader.join(60)
    assert busy == [False]
    assert _device(app._project_service).name == "Tree"
    assert app._progress_running
    assert app._progress_cancel is not None
    assert not written.exists()

    evaluation.go.set()
    app.finish()
    assert app.errors() == []
    assert written.exists()
    assert not app._progress_running
    # The bar followed the devices of the project.
    count = len(app._project_service.devices)
    text = S.PROGRESS_DEVICES.format(done=count, total=count)
    assert (1.0, text) in app.stages


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("change", [_edit, _undo, _switch, _close])
def test_the_export_is_of_the_moment_of_the_click(
    app: _App,
    evaluation: _Evaluation,
    folders: list[Path],
    mode: str,
    change: Callable[[_App], None],
) -> None:
    project = app._project_service
    device = _device(project)
    project.set_param(device, f"{device.app.id}_P-1_R-1", "0")
    project.set_param(_device(project), f"{device.app.id}_P-1_R-1", "1")
    evaluation.go.set()
    undisturbed = app.export(mode, "undisturbed")
    app.finish()
    _forget_evaluations(app)
    evaluation.go.clear()
    evaluation.started.clear()

    written = app.export(mode, "changed")
    assert evaluation.started.wait(60)
    change(app)
    app.frame()
    evaluation.go.set()
    app.finish()

    assert app.errors() == []
    assert _content(written) == _content(undisturbed)
    assert len(folders) == 2
    assert not any(folder.exists() for folder in folders)


@not_on_windows
@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("how", HOW)
def test_the_open_project_is_exported_without_its_file(
    app: _App, evaluation: _Evaluation, mode: str, how: str
) -> None:
    evaluation.go.set()
    before = app.export(mode, "before")
    app.finish()
    take_file(app.folder / "p.xknx", how)
    written = app.export(mode)
    app.finish()

    assert app.errors() == []
    assert _content(written) == _content(before)


@pytest.mark.parametrize("mode", MODES)
def test_an_export_is_cancelled_while_the_devices_are_evaluated(
    app: _App, evaluation: _Evaluation, folders: list[Path], mode: str
) -> None:
    written = app.export(mode)
    assert evaluation.started.wait(60)
    assert app._progress_cancel is not None
    app._progress_cancel()
    assert app.stages[-1] == (None, S.EXPORT_STAGE_CANCELLING)
    evaluation.go.set()
    app.finish()

    # Not every device was evaluated any more.
    assert evaluation.count == 1
    assert app.stages[-1] == (None, S.EXPORT_STAGE_CANCELLING)
    app._flash_toast.assert_called_once_with(S.EXPORT_CANCELLED)
    assert app.errors() == []
    assert not written.exists()
    assert not app._progress_running
    assert not any(folder.exists() for folder in folders)
    assert _stored_evaluations(app) == 0
    # The next one runs to its end.
    written = app.export(mode)
    app.finish()
    assert written.exists()


@pytest.mark.parametrize("mode", ["archive", "ets"])
def test_the_window_shows_each_step_of_the_export_once(app: _App, mode: str) -> None:
    app.export(mode)
    app.finish()

    count = len(app._project_service.devices)
    devices = S.PROGRESS_DEVICES.format(done=count, total=count)
    texts = list(dict.fromkeys(text for _, text in app.stages))
    shown = texts[texts.index(devices) + 1 :]
    assert shown[:2] == [S.EXPORT_STAGE_BUNDLE, S.EXPORT_STAGE_WRITE]
    assert app.stages.count((None, S.EXPORT_STAGE_BUNDLE)) == 1
    assert app.stages.count((None, S.EXPORT_STAGE_WRITE)) == 1


@pytest.mark.parametrize("mode", ["archive", "ets"])
@pytest.mark.parametrize("step", ["EXPORT_STAGE_BUNDLE", "EXPORT_STAGE_WRITE"])
def test_an_export_is_cancelled_while_the_file_is_written(
    app: _App, monkeypatch: pytest.MonkeyPatch, mode: str, step: str
) -> None:
    """The evaluation is over then: what it gave is kept for the next export."""
    shown = app.set_progress

    def cancel_at_step(fraction: float | None, stage: str = "") -> None:
        shown(fraction, stage)
        if stage == getattr(S, step):
            assert app._progress_cancel is not None
            app._progress_cancel()

    monkeypatch.setattr(app, "set_progress", cancel_at_step)
    written = app.export(mode)
    app.finish()

    assert app.stages[-1] == (None, S.EXPORT_STAGE_CANCELLING)
    app._flash_toast.assert_called_once_with(S.EXPORT_CANCELLED)
    assert app.errors() == []
    assert not written.exists()
    assert _stored_evaluations(app) == 2


@pytest.mark.parametrize("mode", ["archive", "ets"])
def test_unused_product_data_is_left_out_only_when_chosen(app: _App, mode: str) -> None:
    device = _device(app._project_service)
    app._project_service.remove_device(device.node_id)
    complete = app.export(mode, "complete")
    app.finish()
    app._export_remove_unused = True
    reduced = app.export(mode, "reduced")
    app.finish()

    assert app.errors() == []
    assert _product_data_size(reduced) < _product_data_size(complete)


def _product_data_size(archive: Path) -> int:
    with zipfile.ZipFile(archive) as files:
        return sum(i.file_size for i in files.infolist() if i.filename[:2] == "M-")


def test_the_certificate_is_requested_after_the_file_is_signed(app: _App) -> None:
    dest = app.folder / "out.knxproj"
    session = app._project_service.download_generation
    app._do_export_knxproj(str(dest), session, lambda *_: b"certificate")
    app.finish()

    assert app.errors() == []
    assert app.stages[-1] == (None, S.EXPORT_STAGE_CERTIFICATE)
    with zipfile.ZipFile(dest) as files:
        (name,) = (n for n in files.namelist() if n.endswith(".certificate"))
        assert files.read(name) == b"certificate"


@pytest.mark.parametrize("mode", ["archive", "ets"])
def test_the_export_of_an_edited_project_names_the_editor_in_its_history(
    app: _App, evaluation: _Evaluation, mode: str
) -> None:
    evaluation.go.set()
    _edit(app)
    written = app.export(mode)
    app.finish()

    assert app.errors() == []
    entry = f'Text="Edited with XKNX Editor {__version__}"'.encode()
    (project_xml,) = (
        data for name, data in _content(written).items() if name.endswith("project.xml")
    )
    assert project_xml.count(entry) == 1


@pytest.mark.parametrize("mode", MODES)
def test_a_failing_evaluation_is_reported(
    app: _App, evaluation: _Evaluation, folders: list[Path], mode: str
) -> None:
    evaluation.fail = ValueError("no tree")
    evaluation.go.set()
    written = app.export(mode)
    app.finish()

    assert len(app.errors()) == 1
    assert "no tree" in app.errors()[0].kwargs["error"]
    expected = str(written.parent if mode == "store" else written)
    app._show_export_failure.assert_called_once_with(expected, "no tree")
    assert not written.exists()
    assert not app._progress_running
    assert not any(folder.exists() for folder in folders)


def test_the_next_export_does_not_evaluate_the_devices_again(
    app: _App, evaluation: _Evaluation
) -> None:
    evaluation.go.set()
    first = app.export(name="first")
    app.finish()
    # One device needs a tree, the other the arguments of its module instances.
    assert evaluation.count == 1
    assert _stored_evaluations(app) == 2
    second = app.export(name="second")
    app.finish()
    assert evaluation.count == 1
    assert _content(second) == _content(first)


def test_the_evaluations_are_not_stored_in_a_project_opened_meanwhile(
    app: _App, evaluation: _Evaluation
) -> None:
    project = app._project_service
    project.save_as(app.folder / "copy.xknx")
    app.export()
    assert evaluation.started.wait(60)
    # The same devices with the same ids.
    project.open(app.folder / "p.xknx")
    evaluation.go.set()
    app.finish()
    assert app.errors() == []
    assert _stored_evaluations(app) == 0


@pytest.mark.parametrize("change", [None, _switch])
def test_values_the_evaluation_calculates_anew_are_stored_in_the_exported_project(
    app: _App,
    evaluation: _Evaluation,
    monkeypatch: pytest.MonkeyPatch,
    change: Callable[[_App], None] | None,
) -> None:
    """The first evaluation of a device since the project opened can change values, which the
    project then gets (see ``Device.calculate_anew``)."""
    ref = f"{_device(app._project_service).app.id}_P-1_R-1"

    def calculate(ui: DynamicUI) -> dict[str, tuple[str, str]]:
        return {ref: ("1", "0")} if ui.get_parameter_ref(ref) == "1" else {}

    monkeypatch.setattr(DynamicUI, "calculate_anew", calculate)
    history = app._project_service.history()
    app.export()
    assert evaluation.started.wait(60)
    if change is not None:
        change(app)
    evaluation.go.set()
    app.finish()
    if change is not None:
        assert app._project_service.devices == []
        app._project_service.open(app.folder / "p.xknx")
    project = app._project_service
    node_id = _device(project).node_id
    row = next(r for r in project._svc.devices(project.pid or "") if r.id == node_id)
    values = [p.value for p in row.parameters if p.ref_id == ref]
    assert values == ["0" if change is None else "1"]
    # It is no step of the history.
    assert project.history() == history


@pytest.mark.parametrize("mode", MODES)
def test_the_open_project_does_not_lock_the_catalog_the_export_reads(
    app: _App, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    """The product files are looked up without waiting for the lock: held by the open project
    storing the evaluations, they would count as missing."""
    storing, written = threading.Event(), threading.Event()
    core = app._project_service._svc
    store = core.store_device_export_input_snapshots

    def slowly(*args: Any) -> None:
        storing.set()
        written.wait(1)
        store(*args)

    monkeypatch.setattr(core, "store_device_export_input_snapshots", slowly)
    module, name = (
        (knxproj_export, "collect_manufacturer_bundle")
        if mode == "store"
        else (export_snapshot, "export_knxproj")
    )
    read = getattr(module, name)

    def read_later(*args: Any, **options: Any) -> Any:
        storing.wait(0.3)
        try:
            return read(*args, **options)
        finally:
            written.set()

    monkeypatch.setattr(module, name, read_later)
    app.export(mode)
    app.finish()
    assert app.errors() == []
    assert app._log.warning.call_args_list == []
    assert storing.is_set()
    assert _stored_evaluations(app) == 2


@pytest.mark.parametrize("mode", MODES)
def test_a_protected_project_is_exported(app: _App, mode: str) -> None:
    app._project_service.set_project_password("secret")
    written = app.export(mode)
    app.finish()
    assert app.errors() == []
    assert written.exists()


@pytest.mark.parametrize("state", ["set directly", "not stored yet", "not storable"])
def test_the_export_calculates_the_devices_as_the_open_project_has_them(
    app: _App, monkeypatch: pytest.MonkeyPatch, state: str
) -> None:
    project = app._project_service
    device = _device(project)
    ref = f"{device.app.id}_P-1_R-1"

    def calculate(ui: DynamicUI) -> dict[str, tuple[str, str]]:
        if ui.get_parameter_ref(ref) != "1":
            return {}
        ui.set_parameter_ref(ref, "0")
        return {ref: ("1", "0")}

    monkeypatch.setattr(DynamicUI, "calculate_anew", calculate)
    if state == "not storable":
        monkeypatch.setattr(
            project._svc,
            "store_calculated_parameters",
            MagicMock(side_effect=OSError("write-protected")),
        )
    _ = device.dynamic_ui
    if state != "not stored yet":
        project.take_calculated_values()
    if state == "set directly":
        project.set_param(_device(project), ref, "1")
    given: list[ExportInputs] = []

    def export(_source: Path, _dest: Path, **options: Any) -> Any:
        given.append(
            ExportInputs(options["group_object_trees"], options["module_arguments"])
        )
        raise ValueError("enough")

    monkeypatch.setattr(export_snapshot, "export_knxproj", export)
    app.export()
    assert app._myknx_thread is not None
    app._myknx_thread.join(60)
    expected = project.export_inputs()
    assert expected.group_object_trees
    assert expected.module_arguments
    assert given == [expected]


@pytest.mark.parametrize("mode", MODES)
def test_a_product_deleted_before_the_evaluation_fails_the_export(
    app: _App, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    """An MCP client can delete it while the worker has not read it yet: the export must not
    leave out what its devices need."""
    capture = export_snapshot.capture_export

    def capture_then_delete(*args: Any) -> Any:
        prepared = capture(*args)
        monkeypatch.setattr(ProjectService, "_resolve_app", lambda *_: None)
        monkeypatch.setattr(ProjectService, "_application_source", lambda *_: None)
        return prepared

    patch_app_global(monkeypatch, "capture_export", capture_then_delete)
    written = app.export(mode)
    app.finish()
    assert len(app.errors()) == 1
    assert "deleted" in app.errors()[0].kwargs["error"]
    assert not written.exists()


def test_the_project_store_export_leaves_the_progress_window_to_a_running_task(
    app: _App, evaluation: _Evaluation
) -> None:
    cancel = MagicMock()
    app._begin_progress("Downloading")
    app._progress_cancel = cancel
    app.stages.clear()
    app.export("store")
    assert evaluation.started.wait(60)
    evaluation.go.set()
    app.finish()
    assert app.errors() == []
    assert app._progress_text == "Downloading"
    assert app._progress_running
    assert app._progress_cancel is cancel
    assert app.stages == []
