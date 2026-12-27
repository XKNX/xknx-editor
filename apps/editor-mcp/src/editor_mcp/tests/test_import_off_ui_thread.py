"""The product imports and downloads run on the tool's own thread: the window only looks up the open
project's products anew, once per call."""

from __future__ import annotations

import asyncio
import base64
import threading
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_mcp import product_import
from editor_mcp.context import McpContext
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from xknxeditor.app import running_tasks
from xknxeditor.app.concurrency import MainThreadExecutor
from xknxeditor.app.plugins.catalog.online_catalog import OnlineCatalogHTTPError
from xknxeditor.app.plugins.project.tests.import_unreadable_product_support import (
    broken,
    exported_project,
    product_file,
)

# pyright: reportPrivateUsage=false

PATH = "catalog_import_product"
BYTES = "catalog_import_product_bytes"
ONLINE = "catalog_download_online_products"
ALTERNATIVE = "catalog_alternative_download"
TOOLS = (PATH, BYTES, ONLINE, ALTERNATIVE)

# Only ends a test that hangs: nothing is measured.
_HANGS = 60


def _ref(number: int) -> str:
    return f"M-00FA_H-{number}_P-1"


class _Step:
    """A step of the import: counts its calls on and off the UI thread, and holds the latter until
    ``go``."""

    def __init__(self, run: Callable[..., Any]) -> None:
        self._run = run
        self._ui_thread = threading.current_thread()
        self.on_ui_thread = 0
        self.beside = 0
        self.started = threading.Event()
        self.go = threading.Event()
        self.go.set()

    def __call__(self, *args: Any, **options: Any) -> Any:
        if threading.current_thread() is self._ui_thread:
            self.on_ui_thread += 1
        else:
            self.beside += 1
            self.started.set()
            assert self.go.wait(_HANGS)
        return self._run(*args, **options)

    async def reached(self) -> None:
        assert await asyncio.to_thread(self.started.wait, _HANGS)


class _Editor:
    """The editor with an open project: this thread draws the frames, as the window's does. The
    catalogs on the internet have the products 1 to 3 under their numbers."""

    def __init__(self, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.folder = folder
        self.ctx: McpContext = _build_ctx(folder)
        self.project = self.ctx.api.project
        self.catalog = self.ctx.api.catalog
        self.executor = MainThreadExecutor()
        self.ctx.run_on_ui = self.executor.run
        self.ctx.api.main_thread = self.executor
        self.files = {
            str(n): product_file(folder / f"{n}.knxprod", n).read_bytes()
            for n in (1, 2, 3)
        }
        self.importing = _Step(self.catalog._import_knxprod_bytes)
        self.downloading = _Step(self._download)
        self.index = _Step(lambda: None)
        self.refresh = _Step(self.project.refresh_catalog_resolution)
        monkeypatch.setattr(self.catalog, "_import_knxprod_bytes", self.importing)
        monkeypatch.setattr(self.project, "refresh_catalog_resolution", self.refresh)
        monkeypatch.setattr(
            self.catalog,
            "_online_client",
            SimpleNamespace(download_product=self.downloading, cached_index=self.index),
        )
        self.catalog.alternative.close()
        monkeypatch.setattr(
            self.catalog,
            "alternative",
            SimpleNamespace(download=lambda entry: self.downloading([entry], [])),
        )

    def _download(self, ids: list[str], _languages: list[str]) -> bytes:
        if len(ids) > 1:
            raise OnlineCatalogHTTPError("DownloadProduct: 400 Bad Request", 400)
        return self.files[ids[0]]

    @asynccontextmanager
    async def client(self) -> AsyncIterator[Client[Any]]:
        async def frames() -> None:
            while True:
                self.executor.drain()
                await asyncio.sleep(0.005)

        drawing = asyncio.create_task(frames())
        try:
            async with Client(build_server(self.ctx)) as client:
                yield client
        finally:
            for step in (self.importing, self.downloading):
                step.go.set()
            drawing.cancel()
            self.executor.drain()

    def start(self, client: Client[Any], tool: str, number: int) -> asyncio.Task[Any]:
        data = self.files[str(number)]
        path = self.folder / f"{number}.knxprod"
        args: dict[str, Any] = {
            PATH: {"path": str(path)},
            BYTES: {
                "filename": path.name,
                "data_base64": base64.b64encode(data).decode(),
            },
            ONLINE: {"catalog_item_ids": [str(number)]},
            ALTERNATIVE: {"entry_id": str(number)},
        }[tool]
        return asyncio.create_task(_data(client, tool, **args))

    def refreshes(self) -> tuple[int, int]:
        """How often the project looked up its products anew, on the UI thread and beside it."""
        return self.refresh.on_ui_thread, self.refresh.beside


@pytest.fixture
def editor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Editor]:
    editor = _Editor(tmp_path, monkeypatch)
    editor.project.new(tmp_path / "p.xknx", name="Open")
    yield editor
    editor.project.close()


@contextmanager
def _busy(editor: _Editor) -> Iterator[Callable[[], None]]:
    """Another thread uses the project, until the end or until the given function is called."""
    held, done = threading.Event(), threading.Event()

    def hold() -> None:
        with editor.project.io_lock:
            held.set()
            assert done.wait(_HANGS)

    thread = threading.Thread(target=hold)
    thread.start()
    assert held.wait(_HANGS)

    def end() -> None:
        done.set()
        thread.join()

    try:
        yield end
    finally:
        end()


@pytest.mark.parametrize("tool", TOOLS)
async def test_the_ui_thread_only_looks_up_the_products(
    editor: _Editor, tool: str
) -> None:
    async with editor.client() as client:
        answer = await editor.start(client, tool, 1)
        assert answer["added_refs"] == [_ref(1)]
        assert [v["product_ref_id"] for v in answer["added_versions"]] == [_ref(1)]
        assert editor.refreshes() == (1, 0)
        # Once more: nothing new.
        assert (await editor.start(client, tool, 1))["added_refs"] == []
    assert (editor.importing.on_ui_thread, editor.importing.beside) == (0, 2)
    downloads = 2 if tool in (ONLINE, ALTERNATIVE) else 0
    assert editor.downloading.on_ui_thread == 0
    assert editor.downloading.beside == downloads
    assert editor.index.on_ui_thread == 0
    assert editor.index.beside == (2 if tool == ONLINE else 0)
    assert editor.refreshes() == (2, 0)


@pytest.mark.parametrize(
    ("tool", "step"),
    [
        *((tool, "importing") for tool in TOOLS),
        (ONLINE, "downloading"),
        (ALTERNATIVE, "downloading"),
    ],
)
async def test_other_calls_are_answered_meanwhile(
    editor: _Editor, tool: str, step: str
) -> None:
    held: _Step = getattr(editor, step)
    held.go.clear()
    async with editor.client() as client:
        call = editor.start(client, tool, 1)
        await held.reached()
        info = await _data(client, "project_info")
        assert info["path"] == str(editor.folder / "p.xknx")
        assert not call.done()
        if step == "importing":
            # Exiting would end the import, so it asks first.
            (task,) = running_tasks.tasks()
            assert task.asks
        held.go.set()
        assert (await call)["added_refs"] == [_ref(1)]
    assert running_tasks.tasks() == []


async def test_a_bundle_that_fails_in_part(editor: _Editor) -> None:
    editor.files["2"] = b"no archive"
    async with editor.client() as client:
        answer = await _data(client, ONLINE, catalog_item_ids=["1", "2", "3"])
    assert answer["added_refs"] == [_ref(1), _ref(3)]
    assert [f["catalog_item_id"] for f in answer["failed"]] == ["2"]
    assert (editor.importing.on_ui_thread, editor.importing.beside) == (0, 3)
    assert editor.refreshes() == (1, 0)


@pytest.mark.parametrize("tool", TOOLS)
async def test_an_error_after_the_products_are_stored(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch, tool: str
) -> None:
    store = editor.catalog._service.import_knxprod_contents

    def fail(*args: Any, **options: Any) -> Any:
        store(*args, **options)
        raise ValueError("broke off")

    async with editor.client() as client:
        with monkeypatch.context() as patch:
            patch.setattr(editor.catalog._service, "import_knxprod_contents", fail)
            with pytest.raises(ToolError, match="broke off"):
                await editor.start(client, tool, 1)
        assert editor.refreshes() == (1, 0)
        # The next one is not kept waiting.
        assert (await editor.start(client, PATH, 2))["added_refs"] == [_ref(2)]


async def test_the_error_of_the_import_is_the_one_told(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(**_options: Any) -> None:
        raise RuntimeError("of the project")

    monkeypatch.setattr(editor.project, "refresh_catalog_resolution", fail)
    editor.files["1"] = b"PK no archive"
    async with editor.client() as client:
        with pytest.raises(ToolError) as error:
            await editor.start(client, BYTES, 1)
    assert "of the project" not in str(error.value)


@pytest.mark.parametrize("tool", TOOLS)
async def test_three_at_once_each_name_their_own_version(
    editor: _Editor, tool: str
) -> None:
    editor.importing.go.clear()
    if tool in (ONLINE, ALTERNATIVE):
        # All three wait for the internet together: no import keeps another one from it.
        together = threading.Barrier(3, timeout=_HANGS)
        download = editor.downloading._run

        def meet(*args: Any) -> bytes:
            together.wait()
            return download(*args)

        editor.downloading._run = meet
    async with editor.client() as client:
        calls = [editor.start(client, tool, number) for number in (1, 2, 3)]
        await editor.importing.reached()
        # The other two do not start theirs before the first one is taken over.
        await _data(client, "project_info")
        assert editor.importing.beside == 1
        editor.importing.go.set()
        answers = await asyncio.gather(*calls)
    assert [a["added_refs"] for a in answers] == [[_ref(1)], [_ref(2)], [_ref(3)]]
    assert editor.refreshes() == (3, 0)


@pytest.mark.parametrize("tool", TOOLS)
async def test_a_busy_project_is_asked_again(editor: _Editor, tool: str) -> None:
    async with editor.client() as client:
        await editor.start(client, tool, 1)
        asked = threading.Event()
        request = editor.executor.request

        def count(fn: Callable[[], Any]) -> Any:
            future = request(fn)
            future.add_done_callback(
                lambda f: asked.set() if f.exception() is not None else None
            )
            return future

        editor.executor.request = count
        with _busy(editor) as end:
            call = editor.start(client, tool, 2)
            assert await asyncio.to_thread(asked.wait, _HANGS)
            assert not call.done()
            assert editor.refreshes() == (1, 0)
            await asyncio.to_thread(end)
            # Only its own version, although the catalog could not be listed meanwhile.
            assert (await call)["added_refs"] == [_ref(2)]
    assert editor.refreshes() == (2, 0)


async def test_a_project_that_stays_busy(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(product_import, "_REFRESH_SECONDS", 0.0)
    # Without a time limit of its own, which would be over before the next frame.
    monkeypatch.setattr(
        editor.ctx, "run_on_ui", lambda fn, **_: editor.executor.run(fn)
    )
    async with editor.client() as client:
        with (
            _busy(editor),
            pytest.raises(ToolError, match=r"the import is done .*project busy"),
        ):
            await editor.start(client, PATH, 1)
        listed = await _data(client, "catalog_list_products")
        assert [p["product_ref_id"] for p in listed["items"]] == [_ref(1)]


@pytest.mark.parametrize("tool", TOOLS)
@pytest.mark.parametrize("first", ["the import", "the project"])
async def test_an_import_beside_the_opening_of_a_project(
    editor: _Editor,
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
    tool: str,
    first: str,
) -> None:
    """The project brings the products 1 and 3, and lacks the program of the 2nd, which is imported
    before or after them."""
    source = broken(
        exported_project(tmp_path_factory.mktemp("source")),
        editor.folder / "source.knxproj",
        2,
    )
    take = editor.catalog.import_project_products
    held, go = threading.Event(), threading.Event()

    def hold(*args: Any, **options: Any) -> Any:
        taken = take(*args, **options) if first == "the project" else None
        held.set()
        assert go.wait(_HANGS)
        return take(*args, **options) if taken is None else taken

    monkeypatch.setattr(editor.catalog, "import_project_products", hold)
    project = editor.project
    stored = threading.Event()
    run = editor.importing._run

    def imported(*args: Any, **options: Any) -> Any:
        added = run(*args, **options)
        stored.set()
        return added

    editor.importing._run = imported
    async with editor.client() as client:
        opening = asyncio.create_task(
            asyncio.to_thread(
                project.import_knxproj, source, editor.folder / "opened.xknx"
            )
        )
        try:
            assert await asyncio.to_thread(held.wait, _HANGS)
            call = editor.start(client, tool, 2)
            assert await asyncio.to_thread(stored.wait, _HANGS)
            assert not call.done()
        finally:
            go.set()
        await opening
        answer = await call
        listed = await _data(client, "catalog_list_products")
    assert answer["added_refs"] == [_ref(2)]
    assert {p["product_ref_id"] for p in listed["items"]} == {
        _ref(n) for n in (1, 2, 3)
    }
    assert project.path == editor.folder / "opened.xknx"
    assert sorted(d.name for d in project.devices) == [
        "Door",
        "Garden",
        "Hall",
        "Kitchen",
    ]
    assert project.unloaded_devices == []
    assert editor.refreshes() == (1, 0)
