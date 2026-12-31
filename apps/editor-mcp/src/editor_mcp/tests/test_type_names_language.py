"""An MCP client gets the same datapoint type names whatever the language of the window, and an
export of the group addresses is the same file."""

from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.server import build_server
from editor_mcp.tests.lookup_filters_support import _project_with_device
from editor_mcp.tests.server_support import _FIXTURE, _build_ctx, _data
from editor_mcp.tools.project import com_object_dict
from xknxeditor.app import i18n
from xknxeditor.app.device import ComObject, ComObjectFlags
from xknxeditor.app.dpt import dpt_from_token
from xknxeditor.app.dpt_formats import shown_master_names
from xknxeditor.prod import parse_master_xml

pytestmark = pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")


async def test_names_and_exports_do_not_follow_the_language_of_the_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = _build_ctx(tmp_path)
    with zipfile.ZipFile(_FIXTURE) as archive:
        master = parse_master_xml(archive.read("knx_master.xml"))
    ctx.api.connection.master = master
    answers: list[Any] = []
    async with Client(build_server(ctx)) as client:
        node_id = await _project_with_device(client, tmp_path)
        await _data(
            client, "project_create_group_address", address="1/1/1", dpt="DPST-1-1"
        )
        for locale, name in (("en", "switch"), ("de", "Schalten")):
            monkeypatch.setattr(i18n, "_current_locale", locale)
            assert shown_master_names(master)["DPST-1-1"] == name
            objects = await _data(client, "project_list_com_objects", node_id=node_id)
            dest = tmp_path / f"{locale}.csv"
            await _data(
                client,
                "project_export_group_addresses",
                dest=str(dest),
                file_format="csv",
            )
            answers.append((objects, dest.read_bytes()))
    assert any(o["dpt_name"] == "Switch" for o in answers[0][0]["items"])
    assert b"DPST-1-1" in answers[0][1]
    assert answers[0] == answers[1]


def test_a_type_xknx_does_not_know_keeps_its_text() -> None:
    dpt = dpt_from_token("DPST-20-111")
    found = com_object_dict(ComObject("o", "Fan", dpt, ComObjectFlags()))
    assert (found["dpt"], found["dpt_name"]) == ("20.111", "DPT 20.111")
