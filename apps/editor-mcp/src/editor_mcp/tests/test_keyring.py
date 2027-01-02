"""MCP tools for the keyring in memory: load, status, export and clear, and that neither their
results nor the log give a password or a key away."""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _project_with_device,
)
from xknxeditor.app.plugins.keyring.tests.rings import (
    PASSWORD,
    PROJECT,
    material,
    secrets_in,
    write_keyring,
)
from xknxeditor.app.plugins.logger.service import log_text
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.datasecure import load_and_decrypt
from xknxeditor.proj.core.addressing import GroupAddressStyle
from xknxeditor.proj.core.fdsk import Fdsk

_NOTHING = {"loaded": False, "path": None, "project": None, "group_addresses": []}


@dataclass
class _Bench:
    client: Client
    ctx: Any
    ring: Path
    # All that the client got: results and error messages.
    answers: list[str] = field(default_factory=list[str])

    async def call(self, tool: str, **args: Any) -> Any:
        result = await self.client.call_tool(tool, args)
        self.answers.append(json.dumps(result.structured_content, ensure_ascii=False))
        self.answers.append(str(result.content))
        return result.data

    async def error(self, tool: str, match: str | None, **args: Any) -> None:
        with pytest.raises(Exception, match=match) as raised:
            await self.client.call_tool(tool, args)
        self.answers.append(str(raised.value))

    async def load(self) -> dict[str, Any]:
        """Load the keyring; returns its status."""
        await self.call("keyring_load", path=str(self.ring), password=PASSWORD)
        return await self.call("keyring_status")


@asynccontextmanager
async def _bench(
    tmp_path: Path, project: ProjectService | None = None
) -> AsyncIterator[_Bench]:
    ctx = _build_ctx(tmp_path)
    if project is not None:
        project.set_logger(Logger(ctx.api.log, "project"))
        ctx.api.project = project
    async with Client(build_server(ctx)) as client:
        yield _Bench(client, ctx, write_keyring(tmp_path / "house.knxkeys"))


async def test_a_keyring_is_loaded_and_cleared(tmp_path: Path) -> None:
    async with _bench(tmp_path) as bench:
        assert await bench.call("keyring_status") == _NOTHING
        assert await bench.call(
            "keyring_load", path=str(bench.ring), password=PASSWORD
        ) == {"loaded": True, "path": str(bench.ring)}
        assert bench.ctx.keyring.device_security("1.0.5") is not None
        assert await bench.call("keyring_status") == {
            "loaded": True,
            "path": str(bench.ring),
            "project": PROJECT,
            "group_addresses": [{"address": "1/0/1", "in_project": False}],
        }
        assert await bench.call("keyring_clear") == {"status": "cleared"}
        assert await bench.call("keyring_status") == _NOTHING
        assert bench.ctx.keyring.device_security("1.0.5") is None
        assert bench.ring.exists()
        # Also without one.
        assert await bench.call("keyring_clear") == {"status": "cleared"}


async def test_a_keyring_is_exported_under_another_password(tmp_path: Path) -> None:
    async with _bench(tmp_path) as bench:
        await bench.load()
        out = tmp_path / "out.knxkeys"
        out.write_text("replaced")
        assert await bench.call(
            "keyring_export", path=str(out), password="new-Password"
        ) == {"exported": True, "path": str(out)}
        assert material(load_and_decrypt(out, "new-Password")) == material(
            load_and_decrypt(bench.ring, PASSWORD)
        )


def _wrong_password(ring: Path) -> str:
    return "wrong-Password"


def _damaged(ring: Path) -> str:
    ring.write_bytes(ring.read_bytes()[:-40])
    return PASSWORD


def _missing(ring: Path) -> str:
    ring.unlink()
    return PASSWORD


@pytest.mark.parametrize(
    ("spoil", "message"),
    [
        (_wrong_password, "wrong password or altered content"),
        (_damaged, "keyring_load.*line"),
        (_missing, "No such file"),
    ],
)
async def test_a_keyring_that_cannot_be_loaded(
    tmp_path: Path, spoil: Callable[[Path], str], message: str
) -> None:
    async with _bench(tmp_path) as bench:
        other = write_keyring(tmp_path / "other.knxkeys")
        password = spoil(other)
        await bench.error("keyring_load", message, path=str(other), password=password)
        assert await bench.call("keyring_status") == _NOTHING

        status = await bench.load()
        await bench.error("keyring_load", message, path=str(other), password=password)
        assert await bench.call("keyring_status") == status
        assert bench.ctx.keyring.device_security("1.0.5") is not None


async def test_an_export_that_fails(tmp_path: Path) -> None:
    async with _bench(tmp_path) as bench:
        out = tmp_path / "no folder" / "out.knxkeys"
        await bench.error(
            "keyring_export", "no keyring loaded", path=str(out), password="new"
        )
        status = await bench.load()
        await bench.error(
            "keyring_export", "No such file", path=str(out), password="new"
        )
        assert not out.exists()
        assert await bench.call("keyring_status") == status


@pytest.mark.parametrize(
    ("style", "address"),
    [
        (GroupAddressStyle.THREE_LEVEL, "1/0/1"),
        (GroupAddressStyle.TWO_LEVEL, "1/1"),
        (GroupAddressStyle.FREE, "2049"),
    ],
)
async def test_the_status_tells_which_addresses_are_secured_in_the_project(
    tmp_path: Path, style: GroupAddressStyle, address: str
) -> None:
    _, project, _ = _project_with_device(tmp_path)
    project.new(tmp_path / "style.xknx", group_address_style=style)
    project.set_project_password("project-Password")
    async with _bench(tmp_path, project) as bench:
        group = project.create_group_address(address, "Light")
        assert group is not None
        status = await bench.load()
        assert status["group_addresses"] == [{"address": address, "in_project": False}]
        project.set_group_address_security(group, "On")
        status = await bench.call("keyring_status")
        assert status["group_addresses"] == [{"address": address, "in_project": True}]
        assert secrets_in("\n".join(bench.answers)) == []
    project.close()


def _secured(project: ProjectService) -> tuple[bytes, ...]:
    """Secure the project's device; returns the keys that must stay secret."""
    certificate = Fdsk(bytes.fromhex("00FA12345678"), bytes(range(100, 116)))
    project.set_project_password("project-Password")
    project.add_device_certificate(certificate.label)
    (device,) = project.devices
    project.set_secure_commissioning(device, True)
    keys = project.device_keys(device)
    assert keys is not None and keys.tool_key is not None
    return certificate.key, keys.tool_key


async def test_no_password_or_key_gets_out(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, capfd: pytest.CaptureFixture[str]
) -> None:
    """Every keyring tool and the export from the project, successful and not: neither what the client gets, nor the editor's log,
    nor what the libraries log or print has a password or a key."""
    _, project, _ = _project_with_device(tmp_path)
    secret = _secured(project)
    # The MCP library's log does not reach the root logger otherwise.
    library = logging.getLogger("fastmcp")
    library.addHandler(caplog.handler)
    caplog.set_level(logging.DEBUG)
    try:
        async with _bench(tmp_path, project) as bench:
            out, blocked = tmp_path / "out.knxkeys", tmp_path / "no" / "out.knxkeys"
            await bench.load()
            await bench.call("keyring_export", path=str(out), password="new-Password")
            for path, password in (
                (bench.ring, "wrong-Password"),
                (blocked, "wrong-Password"),
            ):
                await bench.error(
                    "keyring_load", None, path=str(path), password=password
                )
            await bench.error(
                "keyring_export", None, path=str(blocked), password="new-Password"
            )
            await bench.call("keyring_clear")
            await bench.error(
                "keyring_export", None, path=str(out), password="new-Password"
            )
            result = await bench.call(
                "project_export_keyring", dest=str(out), password="new-Password"
            )
            assert result == {
                "path": str(out),
                "devices": 1,
                "without_address": [],
                "without_tunnels": [],
            }
            await bench.error(
                "project_export_keyring",
                None,
                dest=str(blocked),
                password="new-Password",
            )
            records = bench.ctx.api.log.get_records()
            answers = "\n".join(bench.answers)
    finally:
        library.removeHandler(caplog.handler)
    log = log_text(records)
    printed = "".join(capfd.readouterr())
    # It is all there, to be searched.
    assert "keyring_export" in log and "keyring loaded" in log
    assert "Error calling tool 'keyring_load'" in caplog.text
    assert "wrong password or altered content" in answers
    for text in (answers, log, caplog.text, printed):
        assert (
            secrets_in(
                text,
                "new-Password",
                "wrong-Password",
                "project-Password",
                *secret,
            )
            == []
        )
    project.close()
