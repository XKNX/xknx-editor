"""What connection_evaluate_device says a test of the programming found: the same result as the
window's, also when the project changes while the test runs."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from concurrent.futures import Future
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from fastmcp import Client

from editor_gui.plugins.connection.service import ConnectionService
from editor_gui.plugins.mcp.server import build_server
from editor_gui.plugins.mcp.tests.test_server import _FIXTURE, _build_ctx, _data
from editor_gui.plugins.project.program_queue import (
    OperationState,
    QueueItem,
    TestView,
)
from xknxeditor.download.load_state import LoadState
from xknxeditor.download.preflight import (
    FunctionCall,
    LoadablePart,
    PartLoadState,
    PreflightReport,
    PropertyDiff,
    SegmentDiff,
)

pytestmark = pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")

_SAME = SegmentDiff(address=0x100, current=b"\x01", planned=b"\x01")
_OTHER = SegmentDiff(address=0x200, current=b"\x00\x05", planned=b"\x01\x05")
_SHORT = SegmentDiff(address=0x300, current=b"\x07", planned=b"\x07\x00\x00")
_UNTOLD = PropertyDiff(object_index=4, property_id=9, current=b"", planned=b"\x00")
_CALL = FunctionCall(70, object_index=5)
_DRIVEN = {0x200: 0x01}


class _Queue:
    """Ends every test at once, with ``report`` or in ``state``."""

    def __init__(self) -> None:
        self.report = PreflightReport((), ())
        self.state = OperationState.FINISHED
        self.message: str | None = None
        self.driven = _DRIVEN
        self.state_key: Callable[[], str] = str
        self.during: Callable[[], object] = lambda: None
        self.on_program: Callable[..., QueueItem] = self.program

    def program(self, node_id: int, scope: Any, **options: Any) -> QueueItem:
        item = QueueItem(node_id, "1.1.5", "D", scope, ended=Future(), **options)
        item.test_view = TestView(set(), self.driven, self.state_key())
        self.during()
        item.state, item.message = self.state, self.message
        if self.state is OperationState.FINISHED:
            item.result = self.report
        assert item.ended is not None
        item.ended.set_result(item)
        return item


@pytest_asyncio.fixture
async def evaluate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[tuple[_Queue, Any, Callable[[], Any]]]:
    ctx = _build_ctx(tmp_path)
    monkeypatch.setattr(ConnectionService, "xknx", property(lambda self: object()))
    queue = _Queue()
    queue.state_key = ctx.api.project.state_key
    ctx.api.queue_program = lambda *args, **options: queue.on_program(*args, **options)
    async with Client(build_server(ctx)) as client:
        await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
        await _data(client, "catalog_import_product", path=str(_FIXTURE))
        product = (await _data(client, "catalog_list_products"))["items"][0]
        added = await _data(
            client, "project_add_device", product_ref_id=product["product_ref_id"]
        )
        node_id = added["node_id"]
        await _data(
            client, "project_set_individual_address", node_id=node_id, address="1.1.5"
        )

        async def run() -> Any:
            return await _data(client, "connection_evaluate_device", node_id=node_id)

        yield queue, ctx.api.project, run


async def test_each_outcome_has_a_result_of_its_own(evaluate: Any) -> None:
    queue, _project, run = evaluate
    unloaded = (PartLoadState(LoadablePart.ADDRESS_TABLE, LoadState.UNLOADED),)
    for report, result in (
        (PreflightReport((_SAME,), ()), "match"),
        (PreflightReport((_SAME, _OTHER), (_UNTOLD,)), "different"),
        (PreflightReport((_SAME, _SHORT), (_UNTOLD,)), "incomplete"),
        (PreflightReport((_SAME,), (), function_calls=(_CALL,)), "incomplete"),
        (PreflightReport((), ()), "nothing_compared"),
        (PreflightReport((), (), function_calls=(_CALL,)), "nothing_compared"),
        (PreflightReport((_SAME,), (), load_states=unloaded), "not_loaded"),
    ):
        queue.report = report
        evaluated = await run()
        assert (evaluated["result"], evaluated["project_changed"]) == (result, False)
    queue.driven = {}
    queue.report = PreflightReport((_SAME, _OTHER), ())
    assert (await run())["result"] == "only_benign"


async def test_a_filter_table_that_is_not_loaded_is_no_match(evaluate: Any) -> None:
    queue, _project, run = evaluate
    for state, result, told, not_loaded in (
        (LoadState.LOADING, "not_loaded", "loading", ["filter_table"]),
        (LoadState.LOADED, "match", "loaded", []),
        (None, "match", "unknown", []),
    ):
        states = (PartLoadState(LoadablePart.FILTER_TABLE, state),)
        queue.report = PreflightReport((_SAME,), (), load_states=states)
        evaluated = await run()
        assert evaluated["result"] == result
        assert evaluated["load_states"] == {"filter_table": told}
        assert evaluated["not_loaded"] == not_loaded


async def test_what_was_not_compared_is_listed(evaluate: Any) -> None:
    queue, _project, run = evaluate
    queue.report = PreflightReport((_SAME, _SHORT), (_UNTOLD,), function_calls=(_CALL,))
    evaluated = await run()
    assert evaluated["changed_bytes"] == 0 and evaluated["locations"] == []
    assert evaluated["not_compared"] == [
        {"memory": "0x0300", "size": 3, "unread_bytes": 2},
        {"object": "4", "property": 9, "size": 1, "unread_bytes": 1},
        {"object": "5", "property": 70, "function_property": True},
    ]
    assert "object 5 function property 70" in evaluated["summary"]
    queue.report = PreflightReport((_SAME,), ())
    assert (await run())["not_compared"] == []


async def test_a_change_while_the_test_runs_is_told(evaluate: Any) -> None:
    queue, project, run = evaluate
    queue.report = PreflightReport((_SAME, _OTHER), ())
    node_id = project.devices[0].node_id
    queue.during = lambda: project.set_device_name(node_id, "", "Renamed")
    evaluated = await run()
    assert evaluated["project_changed"] is True
    # Classified with the parameters the test started with, not those of now.
    assert (evaluated["result"], evaluated["config_bytes"]) == ("different", 1)
    queue.during = lambda: None
    assert (await run())["project_changed"] is False


@pytest.mark.parametrize(
    ("state", "message"),
    [
        (OperationState.FAILED, "The device does not respond"),
        (OperationState.FAILED, "Another application is loaded"),
        (OperationState.CANCELED, "Canceled by user."),
    ],
)
async def test_without_a_result_the_tool_says_why(
    evaluate: Any, state: OperationState, message: str
) -> None:
    queue, _project, run = evaluate
    queue.state, queue.message = state, message
    with pytest.raises(Exception, match=message):
        await run()


async def test_edits_the_device_does_not_hold_are_told(evaluate: Any) -> None:
    """The test runs, to preview them, and says why the editor's window would refuse it."""
    from editor_gui.plugins.project.messages import S

    _queue, project, run = evaluate
    assert (await run())["not_downloaded"] == S.PREFLIGHT_NOT_DOWNLOADED
    (device,) = project.devices
    project.record_download(device.node_id, "full")
    project.create_group_address("1/2/3", "Light")
    assert (await run())["not_downloaded"] is None
