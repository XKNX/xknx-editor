"""The .knxproj exports hold the window only while they copy the project: they evaluate the devices
and write the archive on the tool's own thread, from the project as it was when they were called."""

from __future__ import annotations

import asyncio
import sqlite3
import threading
import time
import zipfile
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, closing
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_mcp.context import McpContext
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from xknxeditor.app import __version__, running_tasks
from xknxeditor.app.concurrency import MainThreadExecutor
from xknxeditor.app.plugins.project.knxproj_manufacturer import catalog_export_sources
from xknxeditor.app.plugins.project.plugin_export import binary_data_for_export
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests._replaced_file import (
    HOW,
    not_on_windows,
    take_file,
)
from xknxeditor.app.plugins.project.tests.project_model_integration_support import (
    _activate_tree_objects,
    _with_allocator_application,
    _with_tree_application,
)
from xknxeditor.app.tests.export_evaluation_support import _content, _device
from xknxeditor.proj.core import export_inputs
from xknxeditor.proj.core.knxproj_export import export_knxproj

# pyright: reportPrivateUsage=false

TOOLS = ("project_export_knxproj", "project_export_via_ets")
STEPS = ("evaluation", "writing")


class _Step:
    """Holds a step of the export until ``go`` when it runs off the UI thread."""

    def __init__(self, run: Callable[..., Any]) -> None:
        self._run = run
        self._ui_thread = threading.current_thread()
        self.started = threading.Event()
        self.go = threading.Event()
        self.go.set()
        self.on_ui_thread = False
        self.count = 0
        self.fail: Exception | None = None

    def __call__(self, *args: Any, **options: Any) -> Any:
        self.count += 1
        if threading.current_thread() is self._ui_thread:
            self.on_ui_thread = True
        else:
            self.started.set()
            # Longer than anything the tests expect to go on meanwhile.
            assert self.go.wait(120)
        if self.fail is not None:
            raise self.fail
        return self._run(*args, **options)

    def hold(self) -> None:
        self.started.clear()
        self.go.clear()

    async def reached(self) -> None:
        assert await asyncio.to_thread(self.started.wait, 20)


class _Editor:
    """The editor with an open project: this thread draws the frames, as the window's does."""

    def __init__(self, ctx: McpContext, steps: dict[str, _Step], folder: Path) -> None:
        self.ctx = ctx
        self.project = ctx.api.project
        self.steps = steps
        self.folder = folder
        self.executor = MainThreadExecutor()
        ctx.run_on_ui = self.executor.run
        ctx.api.main_thread = self.executor

    async def asks(self, call: Callable[[], asyncio.Task[Any]]) -> asyncio.Task[Any]:
        """Start ``call``; it has had its first answer from the UI thread then."""
        answered = threading.Event()
        request = self.executor.request

        def first(fn: Callable[[], Any]) -> Any:
            self.executor.request = request
            future = request(fn)
            future.add_done_callback(lambda _: answered.set())
            return future

        self.executor.request = first
        task = call()
        assert await asyncio.to_thread(answered.wait, 20)
        return task

    def frame(self) -> None:
        self.executor.drain()
        self.project.take_calculated_values()

    @asynccontextmanager
    async def client(self) -> AsyncIterator[Client[Any]]:
        async def frames() -> None:
            while True:
                self.frame()
                await asyncio.sleep(0.005)

        drawing = asyncio.create_task(frames())
        try:
            async with Client(build_server(self.ctx)) as client:
                yield client
        finally:
            for step in self.steps.values():
                step.go.set()
            drawing.cancel()
            self.frame()

    def file(self, name: str) -> Path:
        return self.folder / f"{name}.knxproj"

    def start(self, client: Client[Any], tool: str, name: str) -> asyncio.Task[Any]:
        return asyncio.create_task(_data(client, tool, dest=str(self.file(name))))

    def copies(self) -> list[Path]:
        """The copies of the project the exports left behind."""
        return list((self.folder / "temp").iterdir())


@pytest.fixture
def editor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    """A project whose devices need both evaluated inputs, none of them stored."""
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    source = _with_allocator_application(
        tmp_path, visible=True, base=_with_tree_application(tmp_path)
    )
    project.import_knxproj(source, tmp_path / "p.xknx")
    _activate_tree_objects(project)
    project.close()
    project.open(tmp_path / "p.xknx")

    def export(source: Path, dest: Path, **options: Any) -> Any:
        return export_knxproj(source, dest, **{**options, "fetch_master": False})

    def sign(staged: Path, dest: str, **_options: Any) -> SimpleNamespace:
        Path(dest).write_bytes(Path(staged).read_bytes())
        return SimpleNamespace(
            certificate_written=True,
            validation_ok=True,
            license_name="Owner",
            licensed_devices=1,
            notes=(),
        )

    steps = {
        "evaluation": _Step(export_inputs.group_object_tree_xml),
        "writing": _Step(export),
    }
    monkeypatch.setattr(
        export_inputs, "group_object_tree_xml", steps["evaluation"].__call__
    )
    monkeypatch.setattr(
        "xknxeditor.app.export_snapshot.export_knxproj", steps["writing"].__call__
    )
    monkeypatch.setattr("xknxeditor.proj.ets_local_available", lambda: True)
    monkeypatch.setattr("xknxeditor.proj.ets_local_sign", sign)
    (tmp_path / "temp").mkdir()
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path / "temp"))
    yield _Editor(ctx, steps, tmp_path)
    project.close()


def _edit(editor: _Editor) -> None:
    device = _device(editor.project)
    editor.project.set_param(device, f"{device.app.id}_P-1_R-1", "0")
    editor.project.set_device_name(device.node_id, device.name, "Edited")


def _undo(editor: _Editor) -> None:
    assert editor.project.undo()


def _switch(editor: _Editor) -> None:
    editor.project.new(editor.folder / "other.xknx", name="Other")


def _close(editor: _Editor) -> None:
    editor.project.close()


def _stored_evaluations(project: ProjectService) -> int:
    return len(project.model_export_cache())


@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize("step", STEPS)
async def test_the_window_is_free_during_an_export(
    editor: _Editor, tool: str, step: str
) -> None:
    held = editor.steps[step]
    held.hold()
    async with editor.client() as client:
        call = editor.start(client, tool, "out")
        await held.reached()
        # Neither the frames nor other tool calls wait, or find the project busy.
        assert not await asyncio.to_thread(lambda: editor.project.loading)
        info = await asyncio.wait_for(_data(client, "project_info"), 60)
        assert info["path"] == str(editor.folder / "p.xknx")
        assert not call.done()
        assert not editor.file("out").exists()
        # Exiting would end the export, so it asks first.
        (task,) = running_tasks.tasks()
        assert task.asks and "out.knxproj" in task.label

        held.go.set()
        assert (await call)["status"] == "exported"
        assert running_tasks.tasks() == []
    assert not any(s.on_ui_thread for s in editor.steps.values())
    assert editor.file("out").exists()
    assert editor.copies() == []


@pytest.mark.parametrize("tool", TOOLS)
async def test_the_export_is_that_of_the_open_project(
    editor: _Editor, tool: str
) -> None:
    """As it was when the open project itself was evaluated for it."""
    project = editor.project
    async with editor.client() as client:
        answer = await editor.start(client, tool, "out")
    inputs = project.export_inputs()
    assert inputs.group_object_trees
    assert inputs.module_arguments
    assert project.working_path is not None
    export_knxproj(
        project.working_path,
        editor.file("direct"),
        schema="23",
        catalog_sources=partial(catalog_export_sources, catalog=editor.ctx.api.catalog),
        module_arguments=inputs.module_arguments,
        group_object_trees=inputs.group_object_trees,
        binary_data_transform=binary_data_for_export,
        editor_version=__version__,
    )
    assert _content(editor.file("out")) == _content(editor.file("direct"))
    assert _products(editor.file("out")) == _products(editor.file("direct"))
    expected: dict[str, Any] = {"status": "exported", "dest": str(editor.file("out"))}
    if tool == "project_export_via_ets":
        expected |= {
            "certificate": True,
            "validation": True,
            "license": "Owner",
            "devices": 1,
        }
    else:
        # No signing key is set in the tests.
        expected["signed"] = False
    # The editor signs with no key here; the installed ETS needs none.
    opens = "no" if tool == "project_export_knxproj" else "yes"
    assert answer.pop("ets_result")["opens"] == opens
    assert answer == expected


@not_on_windows
@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize("how", HOW)
async def test_the_open_project_is_exported_without_its_file(
    editor: _Editor, tool: str, how: str
) -> None:
    path = editor.folder / "p.xknx"
    async with editor.client() as client:
        await editor.start(client, tool, "before")
        take_file(path, how)
        assert (await editor.start(client, tool, "out"))["status"] == "exported"
    assert _content(editor.file("out")) == _content(editor.file("before"))
    assert _products(editor.file("out")) == _products(editor.file("before"))
    assert path.exists() is (how == "replaced")
    assert editor.copies() == []


@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize("step", STEPS)
@pytest.mark.parametrize("change", [_edit, _undo, _switch, _close])
async def test_what_happens_during_an_export_is_not_in_it(
    editor: _Editor, tool: str, step: str, change: Callable[[_Editor], None]
) -> None:
    device = _device(editor.project)
    editor.project.set_param(device, f"{device.app.id}_P-1_R-1", "0")
    device = _device(editor.project)
    editor.project.set_param(device, f"{device.app.id}_P-1_R-1", "1")
    async with editor.client() as client:
        undisturbed = await editor.start(client, tool, "undisturbed")
        # The frame that stores the evaluations is over then.
        await _data(client, "project_info")
        with closing(sqlite3.connect(editor.folder / "p.xknx")) as db, db:
            db.execute("DELETE FROM device_export_inputs")
        held = editor.steps[step]
        held.hold()
        call = editor.start(client, tool, "changed")
        await held.reached()
        change(editor)
        held.go.set()
        answer = await call
    assert _content(editor.file("changed")) == _content(editor.file("undisturbed"))
    assert {**answer, "dest": ""} == {**undisturbed, "dest": ""}
    assert editor.copies() == []


@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize("step", STEPS)
async def test_a_failed_export_is_reported_and_leaves_nothing_behind(
    editor: _Editor, tool: str, step: str
) -> None:
    editor.steps[step].fail = ValueError("cannot do it")
    async with editor.client() as client:
        with pytest.raises(ToolError, match="cannot do it"):
            await editor.start(client, tool, "out")
        assert not editor.file("out").exists()
        assert editor.copies() == []
        # The next one is not kept waiting.
        editor.steps[step].fail = None
        assert (await editor.start(client, tool, "out"))["status"] == "exported"


@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize("error_type", [OSError, sqlite3.OperationalError])
async def test_a_project_that_cannot_be_copied_is_a_tool_error(
    editor: _Editor,
    monkeypatch: pytest.MonkeyPatch,
    tool: str,
    error_type: type[Exception],
) -> None:
    def fail(_project: ProjectService, _dest: Path) -> None:
        raise error_type("disk full")

    monkeypatch.setattr(ProjectService, "copy_to", fail)
    async with editor.client() as client:
        with pytest.raises(ToolError, match="could not be copied: disk full") as error:
            await editor.start(client, tool, "out")
    assert "Error calling tool" not in str(error.value)
    assert editor.copies() == []


async def test_the_open_project_keeps_the_evaluations(editor: _Editor) -> None:
    async with editor.client() as client:
        await editor.start(client, TOOLS[0], "first")
        await _data(client, "project_info")
        assert _stored_evaluations(editor.project) == 2
        assert editor.steps["evaluation"].count == 1
        await editor.start(client, TOOLS[0], "second")
        assert editor.steps["evaluation"].count == 1
    assert _content(editor.file("second")) == _content(editor.file("first"))


async def test_another_project_does_not_get_the_evaluations(editor: _Editor) -> None:
    held = editor.steps["evaluation"]
    held.hold()
    editor.project.save_as(editor.folder / "copy.xknx")
    async with editor.client() as client:
        call = editor.start(client, TOOLS[0], "out")
        await held.reached()
        # The same devices with the same ids.
        editor.project.open(editor.folder / "p.xknx")
        held.go.set()
        assert (await call)["status"] == "exported"
    assert _stored_evaluations(editor.project) == 0


@pytest.mark.parametrize("tool", TOOLS)
async def test_a_busy_catalog_does_not_change_the_export(
    editor: _Editor, tool: str
) -> None:
    """The product files are looked up while the project is copied: whoever holds the lock while
    the archive is written does not hide them."""
    writing = editor.steps["writing"]
    async with editor.client() as client:
        await editor.start(client, tool, "free")
        writing.hold()
        call = editor.start(client, tool, "busy")
        await writing.reached()
        with editor.project.io_lock:
            writing.go.set()
            await asyncio.wait([call], timeout=5)
        answer = await call
    assert answer["status"] == "exported"
    assert _content(editor.file("busy")) == _content(editor.file("free"))
    assert _products(editor.file("busy")) == _products(editor.file("free"))


def _products(archive: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(archive) as files:
        found = {n: files.read(n) for n in files.namelist() if n.startswith("M-")}
    assert found
    return found


async def test_exports_to_one_file_run_one_after_the_other(editor: _Editor) -> None:
    """The project as it is later has to win."""
    writing = editor.steps["writing"]
    writing.hold()
    async with editor.client() as client:
        first = editor.start(client, TOOLS[0], "out")
        await writing.reached()
        _edit(editor)
        second = editor.start(client, TOOLS[0], "out")
        await asyncio.wait([second], timeout=0.5)
        assert writing.count == 1
        writing.go.set()
        assert (await first)["status"] == (await second)["status"] == "exported"
        await editor.start(client, TOOLS[0], "edited")
    assert _content(editor.file("out")) == _content(editor.file("edited"))


async def test_an_export_that_waited_does_not_take_another_project(
    editor: _Editor,
) -> None:
    writing = editor.steps["writing"]
    writing.hold()
    async with editor.client() as client:
        first = editor.start(client, TOOLS[0], "first")
        await writing.reached()
        second = await editor.asks(lambda: editor.start(client, TOOLS[0], "second"))
        _switch(editor)
        writing.go.set()
        assert (await first)["status"] == "exported"
        with pytest.raises(ToolError, match="nothing was exported"):
            await second
    assert not editor.file("second").exists()


@pytest.mark.parametrize("tool", TOOLS)
async def test_an_export_called_during_save_as_is_made_after_it(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch, tool: str
) -> None:
    """The project stays the same one, although Save As opens its new file."""
    opening = threading.Event()
    project = editor.project

    def slowly() -> None:
        opening.set()
        time.sleep(0.5)

    async with editor.client():
        monkeypatch.setattr(project, "_sync_product_data", slowly)
        editor.executor.submit(
            lambda: project.save_as(editor.folder / "copy.xknx") and None
        )

        # The tool's thread runs while the UI thread is in Save As.
        def call() -> Any:
            assert opening.wait(60)
            return asyncio.run(_export(editor, tool))

        answer = await asyncio.to_thread(call)
    assert answer["status"] == "exported"


async def _export(editor: _Editor, tool: str) -> Any:
    async with Client(build_server(editor.ctx)) as client:
        return await editor.start(client, tool, "out")


@pytest.mark.parametrize("tool", TOOLS)
async def test_a_product_deleted_during_an_export_fails_it(
    editor: _Editor, tool: str
) -> None:
    """Without its file the archive would lack the product, or get another format."""
    writing = editor.steps["writing"]
    writing.hold()
    async with editor.client() as client:
        call = editor.start(client, tool, "out")
        await writing.reached()
        for ref in editor.project.program_refs():
            source = editor.ctx.api.catalog.get_program_source(ref)
            assert source is not None
            Path(source[0]).unlink(missing_ok=True)
        writing.go.set()
        with pytest.raises(ToolError, match="deleted from the catalog meanwhile"):
            await call
    assert not editor.file("out").exists()


async def test_a_product_file_missing_before_the_export_does_not_fail_it(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The project has the product data itself, for this format."""
    monkeypatch.setattr("editor_mcp.tools.project.export_schema", lambda: "20")
    async with editor.client() as client:
        await editor.start(client, TOOLS[0], "before")
        ref = sorted(editor.project.program_refs())[0]
        source = editor.ctx.api.catalog.get_program_source(ref)
        assert source is not None
        Path(source[0]).unlink()
        answer = await editor.start(client, TOOLS[0], "out")
    assert answer["status"] == "exported"
    assert _products(editor.file("out")) == _products(editor.file("before"))
