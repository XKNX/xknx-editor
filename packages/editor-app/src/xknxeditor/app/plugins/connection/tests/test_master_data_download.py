"""A download or test of an editor that started without KNX master data loads it first."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Iterator
from concurrent.futures import Future
from functools import cache
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import MagicMock
from zipfile import ZipFile

import pytest
from xknx import XKNX

import xknxeditor.app.programming as programming
from xknxeditor.app import master_data
from xknxeditor.app.master_data import MasterDataLoader
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.operations_service import OperationsService
from xknxeditor.download.errors import MasterDataRequired
from xknxeditor.download.merge import resolve_download_controls
from xknxeditor.download.scope import DownloadScope
from xknxeditor.namespaces.intermediate.load_procedure_style_t import (
    LoadProcedureStyle,
)
from xknxeditor.prod import load

_REPO = Path(__file__).parents[8]
_PRODUCT = _REPO / "packages/prod/tests/fixtures/gira_2gang_button_interface.knxprod"


@cache
def _application() -> Any:
    """An application with a merged procedure: the mask's, from the master data."""
    return next(iter(load(_PRODUCT.read_bytes()).applications.values()))


class _Editor:
    """A connection service with a running bus loop, started without master data."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.online = False
        self.fetches = 0
        self.asked = threading.Event()
        self.answer = threading.Event()
        self.answer.set()
        with ZipFile(_PRODUCT) as archive:
            xml = archive.read("knx_master.xml")

        def fetch(**_: object) -> bytes:
            self.fetches += 1
            self.asked.set()
            assert self.answer.wait(10)
            if not self.online:
                raise OSError("offline")
            return xml

        monkeypatch.setattr(master_data, "fetch_master_xml", fetch)
        monkeypatch.setattr(
            master_data, "_cache_path", lambda: tmp_path / "knx_master.xml"
        )
        monkeypatch.setattr(
            master_data, "product_cache_dir", lambda: tmp_path / "parsed"
        )

        async def resolve(
            xknx: object, device: Any, scope: DownloadScope, *_: Any, **kwargs: Any
        ) -> int:
            """The part of the operation before the bus: its load controls."""
            master = kwargs["master"]
            raw = master.raw if master is not None else None
            return len(resolve_download_controls(device.app, raw, scope=scope))

        monkeypatch.setattr(programming, "download_device", resolve)
        monkeypatch.setattr(programming, "eval_device", resolve)
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True)
        self.thread.start()
        self.service = ConnectionService()
        self.service.set_logger(MagicMock())
        self.service._loop = self.loop  # pyright: ignore[reportPrivateUsage]
        self.service._xknx = XKNX()  # pyright: ignore[reportPrivateUsage]

        def loaded(master: Any, info: object) -> None:
            self.service.master = master

        self.service.load_master = MasterDataLoader(loaded, MagicMock()).load
        self.device = cast(
            Any,
            SimpleNamespace(
                individual_address="1.2.20",
                name="Button",
                app=_application(),
                download_plugin_required=False,
                configuration_app=None,
                factory_image=None,
                second_application=None,
            ),
        )

    def start(self, operation: str, scope: DownloadScope) -> Future[Any]:
        start = (
            self.service.program_device
            if operation == "program"
            else self.service.evaluate_device
        )
        future = start(self.device, scope)
        assert future is not None
        return future

    def close(self) -> None:
        self.answer.set()
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(10)
        self.loop.close()


@pytest.fixture
def editor(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Editor]:
    made = _Editor(tmp_path, monkeypatch)
    yield made
    made.close()


@pytest.mark.parametrize("operation", ["program", "test"])
@pytest.mark.parametrize("scope", [DownloadScope.FULL, DownloadScope.PARAMETERS])
def test_the_operation_loads_the_missing_master_data(
    editor: _Editor, operation: str, scope: DownloadScope
) -> None:
    editor.online = True
    assert editor.start(operation, scope).result(timeout=20) > 0
    assert editor.service.master is not None
    # The next one has it.
    assert editor.start(operation, scope).result(timeout=20) > 0
    assert editor.fetches == 1


def test_the_caller_does_not_wait_for_the_network(editor: _Editor) -> None:
    editor.online = True
    editor.answer.clear()
    future = editor.start("program", DownloadScope.FULL)
    assert not future.done()
    assert editor.service.busy_operation == ("program", "1.2.20")
    editor.answer.set()
    assert future.result(timeout=20) > 0


def test_canceling_while_it_waits_frees_the_bus(editor: _Editor) -> None:
    editor.answer.clear()
    future = editor.start("program", DownloadScope.FULL)
    assert editor.asked.wait(10)
    freed = threading.Event()
    future.add_done_callback(lambda _: freed.set())
    editor.service.cancel_operation(future)
    assert freed.wait(10) and future.cancelled()
    assert editor.service.busy_operation is None
    # The attempt itself goes on, and what it gets is used.
    editor.online = True
    editor.answer.set()
    assert editor.start("program", DownloadScope.FULL).result(timeout=20) > 0


def test_a_download_without_network_says_what_is_missing(editor: _Editor) -> None:
    for attempts in (1, 2):
        with pytest.raises(MasterDataRequired) as caught:
            editor.start("program", DownloadScope.FULL).result(timeout=20)
        assert editor.fetches == attempts
        text = OperationsService.program_error_text(caught.value)
        assert text == S.MASTER_DATA_REQUIRED
    assert editor.service.busy_operation is None
    # Back online, the same device downloads without a restart.
    editor.online = True
    assert editor.start("program", DownloadScope.FULL).result(timeout=20) > 0


def test_only_a_procedure_of_the_mask_needs_the_master_data(
    editor: _Editor, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[bool] = []

    async def done(*_: object, **__: object) -> None:
        """An operation that needs nothing."""

    monkeypatch.setattr(programming, "download_device", done)

    def load_master(needed: bool) -> Future[None]:
        asked.append(needed)
        future: Future[None] = Future()
        future.set_result(None)
        return future

    editor.service.load_master = load_master
    own = SimpleNamespace(
        id="M-0083_A-0001-10-0000",
        program=None,
        load_procedure_style=LoadProcedureStyle.PRODUCT_PROCEDURE,
    )
    merged, editor.device.app = editor.device.app, own
    for app, scope in (
        (merged, DownloadScope.PARAMETERS),
        (own, DownloadScope.PARAMETERS),
        (own, DownloadScope.UNLOAD),
    ):
        editor.device.app = app
        editor.start("program", scope).result(timeout=20)
    assert asked == [True, False, True]
