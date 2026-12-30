"""monitor_telegrams lists secured telegrams with the open project's keys, without a connection."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastmcp import Client
from xknx.cemi import CEMIFrame, CEMILData, CEMIMessageCode
from xknx.dpt import DPTBinary
from xknx.secure.data_secure import DataSecure
from xknx.telegram import GroupAddress, IndividualAddress, Telegram
from xknx.telegram.apci import GroupValueWrite

from editor_mcp.server import build_server
from editor_mcp.tests.server_support import (
    _build_ctx,  # pyright: ignore[reportPrivateUsage]
    _data,  # pyright: ignore[reportPrivateUsage]
)
from xknxeditor.app.plugins.monitor import frames
from xknxeditor.app.plugins.monitor.records import MonitorRecord, RecordKind
from xknxeditor.app.plugins.monitor.service import MonitorKind


async def test_secured_telegrams_are_listed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Set by the runtime: what was there before comes back after the test.
    monkeypatch.setattr(frames, "secure_group_keys", None)
    monkeypatch.setattr(frames, "group_keys_version", int)
    ctx = _build_ctx(tmp_path)
    project, path = ctx.api.project, tmp_path / "p.xknx"
    project.new(path)
    project.set_project_password("Projekt-Passwort-9")
    ga = project.create_group_address("1/0/1", "Light")
    assert ga is not None
    project.set_group_address_security(ga, "On")
    address = GroupAddress("1/0/1")
    key = project.stored_group_keys()[address.raw]
    project.close()

    sender = DataSecure(group_key_table={address: key}, individual_address_table={})
    data = sender.outgoing_cemi(
        CEMILData.init_from_telegram(
            Telegram(
                destination_address=address, payload=GroupValueWrite(DPTBinary(1))
            ),
            src_addr=IndividualAddress("1.1.5"),
        )
    )
    raw = CEMIFrame(code=CEMIMessageCode.L_DATA_IND, data=data).to_knx()
    ctx.monitor.load(MonitorKind.GROUP, [MonitorRecord(RecordKind.TELEGRAM, 100, raw)])
    async with Client(build_server(ctx)) as client:
        assert (await _data(client, "monitor_telegrams"))["items"] == []
        project.open(path, "Projekt-Passwort-9")
        # Without a frame in between.
        result = await _data(client, "monitor_telegrams")
    (item,) = result["items"]
    assert (item["source"], item["destination"]) == ("1.1.5", "1/0/1")
    assert (item["service"], item["payload"]) == ("Write", str(DPTBinary(1)))
    assert key.hex() not in str(result).lower()
    project.close()
