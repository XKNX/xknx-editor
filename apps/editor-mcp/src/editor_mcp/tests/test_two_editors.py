"""Two editors with the same project open: project_open tells it, and an edit is refused once the
other editor has changed the project, until it is opened again."""

from __future__ import annotations

import base64
import os
from collections.abc import AsyncIterator, Callable
from concurrent.futures import Future
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _FIXTURE, _build_ctx, _data
from xknxeditor.app import instances
from xknxeditor.app.plugins.connection.service import ConnectionService
from xknxeditor.download.download import DownloadResult
from xknxeditor.download.errors import PartialDownloadError
from xknxeditor.proj.core.service import DeviceKeys


def _other_editor(folder: Path, project: Path) -> instances.Registry:
    """Another running editor with ``project`` open."""
    registry = instances.Registry("desktop", "", lambda _: None, folder)
    registry.set_project(str(project))
    return registry


async def test_open_tells_that_another_editor_has_the_project_open(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    entries = tmp_path / "instances"
    monkeypatch.setattr(instances, "_folder", lambda: entries)
    path, elsewhere = tmp_path / "house.xknx", tmp_path / "elsewhere.xknx"
    async with Client(build_server(_build_ctx(tmp_path))) as client:
        for project in (path, elsewhere):
            await _data(client, "project_new", path=str(project))
        other = _other_editor(entries, path)
        try:
            # The other editor is this process here, which does not count itself.
            pid = os.getpid()
            monkeypatch.setattr(instances.os, "getpid", lambda: pid + 1)
            opened = await _data(client, "project_open", path=str(path))
            (notice,) = opened["notices"]
            assert "house.xknx is already open in another XKNX Editor" in notice
            opened = await _data(client, "project_open", path=str(elsewhere))
            assert opened["notices"] == []
        finally:
            other.close()
        assert (await _data(client, "project_open", path=str(path)))["notices"] == []


async def test_an_edit_is_refused_after_another_editor_has_changed_the_project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folders = [tmp_path / name for name in ("a", "b")]
    for folder in folders:
        folder.mkdir()
    path = str(tmp_path / "house.xknx")
    servers = [build_server(_build_ctx(folder)) for folder in folders]
    async with Client(servers[0]) as ours, Client(servers[1]) as theirs:
        await _data(ours, "catalog_import_product", path=str(_FIXTURE))
        product = (await _data(ours, "catalog_list_products"))["items"][0]
        await _data(ours, "project_new", path=path)
        await _data(
            ours, "project_add_device", product_ref_id=product["product_ref_id"]
        )
        await _data(theirs, "project_open", path=path)
        await _data(theirs, "project_create_group_address", name="theirs")
        for tool, arguments in (
            ("project_create_group_address", {"name": "ours"}),
            ("project_undo", {}),
            ("project_redo", {}),
        ):
            with pytest.raises(ToolError, match="another editor has changed"):
                await _data(ours, tool, **arguments)
        # A batch says so too, and has nothing to take back.
        batch = await _data(
            ours,
            "project_batch",
            operations=[{"op": "create_group_address", "params": {"name": "ours"}}],
        )
        assert "another editor has changed" in batch["results"][0]["error"]

        # Reading goes on, and no device is written.
        assert (await _data(ours, "project_status"))["open"]
        monkeypatch.setattr(ConnectionService, "xknx", property(lambda self: object()))
        (device,) = (await _data(ours, "project_list_devices"))["items"]
        for tool, arguments in (
            ("connection_program_device", {}),
            ("connection_assign_individual_address", {}),
            ("connection_master_reset_device", {"reset": "RESET_LINKS"}),
        ):
            with pytest.raises(ToolError, match="another editor has changed"):
                await _data(ours, tool, node_id=device["node_id"], **arguments)

        await _data(ours, "project_open", path=path)
        await _data(ours, "project_create_group_address", name="ours")
        listed = await _data(ours, "project_list_group_addresses")
        assert [ga["name"] for ga in listed["items"]] == ["theirs", "ours"]


async def test_the_tool_key_of_a_download_is_stored_when_the_rest_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The other editor changes the project while the download runs."""
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
    path = str(tmp_path / "house.xknx")
    ctx, other = _build_ctx(tmp_path / "a"), _build_ctx(tmp_path / "b")
    async with Client(build_server(ctx)) as ours, Client(build_server(other)) as theirs:
        await _data(ours, "catalog_import_product", path=str(_FIXTURE))
        product = (await _data(ours, "catalog_list_products"))["items"][0]
        await _data(ours, "project_new", path=path)
        ctx.api.project.set_project_password("secret")
        node_id = (
            await _data(
                ours, "project_add_device", product_ref_id=product["product_ref_id"]
            )
        )["node_id"]
        await _data(
            ours, "project_set_secure_commissioning", node_id=node_id, activated=True
        )
        await _data(theirs, "project_open", path=path, password="secret")

        def program(*_args: Any, **_kwargs: Any) -> Future[Any]:
            other.api.project.create_group_address("1/1/1", "theirs")
            done: Future[Any] = Future()
            done.set_result(DownloadResult(tool_key_loaded=True, secured=True))
            return done

        monkeypatch.setattr(ConnectionService, "xknx", property(lambda self: object()))
        monkeypatch.setattr(ctx.api.connection, "program_device", program)
        with pytest.raises(ToolError, match="another editor has changed"):
            await _data(ours, "connection_program_device", node_id=node_id)

        project = ctx.api.project
        device = project.find_device_by_node_id(node_id)
        assert device is not None
        keys = project.device_keys(device)
        assert keys is not None and keys.loaded_tool_key == keys.tool_key is not None


@dataclass
class _Editors:
    """Two editors with one project open; ours downloads its secured device (simulated)."""

    ours: Any
    ctx: Any
    other: Any
    node_id: int
    path: str
    # What the other editor does while the download runs, and how the download ends.
    meanwhile: Callable[[], object] = lambda: None
    ends: DownloadResult | Exception = field(
        default_factory=lambda: DownloadResult(
            tool_key_loaded=True, secured=True, sequence_number=7
        )
    )
    # The Tool Key each download wrote.
    written: list[bytes] = field(default_factory=list[bytes])

    def program(self, *_args: Any, tool_key: bytes, **_kwargs: Any) -> Future[Any]:
        self.written.append(tool_key)
        self.meanwhile()
        done: Future[Any] = Future()
        if isinstance(self.ends, Exception):
            done.set_exception(self.ends)
        else:
            done.set_result(self.ends)
        return done

    async def download(self) -> str:
        """Download; the error it ends with."""
        with pytest.raises(ToolError) as caught:
            await _data(self.ours, "connection_program_device", node_id=self.node_id)
        return str(caught.value)

    def keys(self) -> DeviceKeys:
        """The device's keys, as the project file has them now."""
        self.read_again()
        project = self.ctx.api.project
        keys = project._svc.device_keys(project._pid, self.node_id)
        assert keys is not None
        return keys

    def read_again(self) -> None:
        """Our editor has nothing of the project left in memory."""
        project = self.ctx.api.project
        project._svc._state(project._pid).session.expire_all()

    def theirs(self, step: str, *args: Any, **kwargs: Any) -> Any:
        """A step of the other editor, whose catalog lacks the product."""
        project = self.other.api.project
        return getattr(project._svc, step)(project._pid, *args, **kwargs)

    def new_key(self) -> None:
        for activated in (False, True):
            self.theirs("set_secure_commissioning", self.node_id, activated)

    def reopen(self) -> None:
        self.ctx.api.project.open(Path(self.path), "secret")


@pytest.fixture
async def editors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[_Editors]:
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
    path = str(tmp_path / "house.xknx")
    ctx, other = _build_ctx(tmp_path / "a"), _build_ctx(tmp_path / "b")
    async with Client(build_server(ctx)) as ours, Client(build_server(other)) as theirs:
        await _data(ours, "catalog_import_product", path=str(_FIXTURE))
        product = (await _data(ours, "catalog_list_products"))["items"][0]
        await _data(ours, "project_new", path=path)
        ctx.api.project.set_project_password("secret")
        node_id = (
            await _data(
                ours, "project_add_device", product_ref_id=product["product_ref_id"]
            )
        )["node_id"]
        await _data(
            ours, "project_set_secure_commissioning", node_id=node_id, activated=True
        )
        await _data(theirs, "project_open", path=path, password="secret")
        made = _Editors(ours, ctx, other, node_id, path)
        monkeypatch.setattr(ConnectionService, "xknx", property(lambda self: object()))
        monkeypatch.setattr(ctx.api.connection, "program_device", made.program)
        # The product of the test has no KNX Data Secure of its own.
        monkeypatch.setattr(
            ctx.api.project,
            "download_tool_key",
            lambda _device: made.keys().tool_key,
        )
        yield made


async def test_the_key_written_is_loaded_when_the_device_got_another_one_meanwhile(
    editors: _Editors,
) -> None:
    editors.meanwhile = editors.new_key
    assert "another editor has changed" in await editors.download()
    (written,) = editors.written
    keys = editors.keys()
    assert keys.loaded_tool_key == written
    assert keys.tool_key not in (written, None)
    new = keys.tool_key
    # The next download reaches the device with the key it has, and gives it the new one.
    editors.meanwhile = lambda: None
    editors.reopen()
    assert editors.keys().loaded_tool_key == written
    await _data(editors.ours, "connection_program_device", node_id=editors.node_id)
    assert editors.written == [written, new]
    assert editors.keys().loaded_tool_key == new


_INTERRUPTED = [
    PartialDownloadError("failed after ...", tool_key_loaded=True),
    # Not confirmed, but the project knows no other key the device could have.
    PartialDownloadError("failed after ...", tool_key_sent=True),
]


@pytest.mark.parametrize("ends", [None, *_INTERRUPTED])
@pytest.mark.parametrize(
    ("activated", "read_again"), [(True, False), (False, False), (False, True)]
)
async def test_the_key_written_is_loaded_however_the_download_ends(
    editors: _Editors, ends: Exception | None, activated: bool, read_again: bool
) -> None:
    """The other editor gives the device a new key, or turns its secure commissioning off."""
    if ends is not None:
        editors.ends = ends

    def meanwhile() -> None:
        if activated:
            editors.new_key()
        else:
            editors.theirs("set_secure_commissioning", editors.node_id, False)
        if read_again:
            editors.read_again()

    editors.meanwhile = meanwhile
    assert "another editor has changed" in await editors.download()
    keys = editors.keys()
    assert keys.loaded_tool_key == editors.written[0]
    assert (keys.tool_key is not None) == activated
    assert keys.tool_key != keys.loaded_tool_key


@pytest.mark.parametrize("ends", _INTERRUPTED)
async def test_an_interrupted_download_records_the_key_without_another_change(
    editors: _Editors, ends: Exception
) -> None:
    editors.ends = ends
    assert "failed after" in await editors.download()
    assert editors.keys().loaded_tool_key == editors.written[0]


@pytest.mark.parametrize("activated", [True, False])
async def test_a_key_sent_without_an_answer_is_noted_besides_the_one_before(
    editors: _Editors, activated: bool
) -> None:
    """Also when the other editor gives the device a third one, or none, meanwhile."""
    await _data(editors.ours, "connection_program_device", node_id=editors.node_id)
    editors.other.api.project.open(Path(editors.path), "secret")
    editors.new_key()
    editors.reopen()
    editors.ends = PartialDownloadError("failed after ...", tool_key_sent=True)
    editors.meanwhile = lambda: (
        editors.new_key()
        if activated
        else editors.theirs("set_secure_commissioning", editors.node_id, False)
    )
    assert "another editor has changed" in await editors.download()
    first, second = editors.written
    keys = editors.keys()
    assert keys.held == (first, second)
    assert keys.tool_key not in keys.held and (keys.tool_key is None) != activated


async def test_a_download_ended_before_the_key_was_sent_records_none(
    editors: _Editors,
) -> None:
    editors.ends = PartialDownloadError("failed after ...")
    editors.meanwhile = editors.new_key
    await editors.download()
    assert editors.keys().loaded_tool_key is None


@pytest.mark.parametrize("ends", [None, *_INTERRUPTED])
async def test_the_key_of_a_device_removed_meanwhile_is_not_lost_silently(
    editors: _Editors, ends: Exception | None, capfd: pytest.CaptureFixture[str]
) -> None:
    if ends is not None:
        editors.ends = ends
    editors.meanwhile = lambda: editors.theirs("remove_device", editors.node_id)
    message = await editors.download()
    assert "The Tool Key the device has now could not be stored" in message
    # What the message says gives it back.
    assert editors.theirs("undo")
    (written,) = editors.written
    assert editors.keys().tool_key == written
    shown = message + "".join(capfd.readouterr())
    shown += repr(editors.ctx.api.log.__dict__) + repr(editors.other.api.log.__dict__)
    for key in (written.hex(), base64.b64encode(written).decode(), repr(written)):
        assert key not in shown
