import pytest
from editor_mcp.tests.mdt_firmware_support import _client
from editor_mcp.tests.mdt_firmware_support import editor as editor
from editor_mcp.tests.server_support import _data
from fastmcp.exceptions import ToolError

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests._mdt_firmware_bus import FirmwareWindow
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.program_queue import OperationState
from xknxeditor.app.plugins.project.tests._mdt_firmware_bus import ADDRESS


@pytest.fixture
def window(editor, monkeypatch):
    made = FirmwareWindow(editor, monkeypatch)
    yield made
    made.close()


def _healthy(editor):
    pass


def _without_identity(editor):
    editor.device.identity = None


def _identity_breaks_off(editor):
    editor.device.fail("hang up", 6)


def _without_version(editor):
    editor.device.properties[15] = b""


def _damaged_catalog(editor):
    editor.store_catalog(b"{")


def _another_product(editor):
    """An AKH-0800.02 answers instead of the AKD-0424R.02."""
    editor.device.properties[15] = bytes.fromhex("2230383030ffff020f31")
    editor.device.identity = None


@pytest.mark.parametrize(
    "prepare",
    [
        _healthy,
        _without_identity,
        _identity_breaks_off,
        _without_version,
        _damaged_catalog,
        _another_product,
    ],
)
async def test_a_read_over_mcp_gives_what_the_window_reads(
    editor, window, tmp_path, prepare
):
    prepare(editor)
    window.click(M.MDT_FIRMWARE_READ)
    item = window.item()
    editor.wait_for(item)
    assert item.state is OperationState.FINISHED
    in_window = window.draw()
    by_window = editor.project.mdt_firmware(editor.node)
    editor.device.work()
    prepare(editor)
    async with _client(editor, tmp_path) as client:
        view = await _data(client, "project_read_mdt_firmware", node_id=editor.node)
        # Only a read is an operation.
        assert view.pop("operation_id")
        assert view == await _data(
            client, "project_get_mdt_firmware", device_address=ADDRESS
        )
    other = prepare is _another_product
    assert view["other_product"] is other
    assert view["reported_product"] == ("0800" if other else None)
    # The time it was read is the only difference.
    assert view["read_at"] != by_window["read_at"]
    assert {**view, "read_at": None} == {**by_window, "read_at": None}

    def without_time(texts):
        return [t for t in texts if not t.startswith(S.MDT_FIRMWARE_READ_AT)]

    assert without_time(window.draw()) == without_time(in_window)


@pytest.mark.parametrize(
    "prepare",
    [
        lambda e: e.device.fail("silent", 1),
        lambda e: e.device.fail("silent", 2),
        lambda e: e.device.properties.update({12: b"\x00\x07"}),
        lambda e: e.connection.set_connection(None, None),
    ],
    ids=["silent", "silent later", "other manufacturer", "no bus"],
)
async def test_a_failed_read_over_mcp_tells_what_the_window_shows(
    editor, window, tmp_path, prepare
):
    editor.read()
    before = editor.project.mdt_firmware(editor.node)
    prepare(editor)
    window.click(M.MDT_FIRMWARE_READ)
    message = editor.wait_for(window.item()).message
    assert message in window.draw()
    if editor.device.failure:
        prepare(editor)
    async with _client(editor, tmp_path) as client:
        with pytest.raises(ToolError) as error:
            await _data(client, "project_read_mdt_firmware", node_id=editor.node)
        assert message in str(error.value)
        assert before == await _data(
            client, "project_get_mdt_firmware", node_id=editor.node
        )
