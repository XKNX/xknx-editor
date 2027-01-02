"""monitor_telegrams gives the destination in the address style of the project, so that the project
tools take it; the filters read every style, and what the monitor keeps stays as it is."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastmcp import Client
from xknx.cemi import CEMIFrame, CEMILData, CEMIMessageCode
from xknx.dpt import DPTBinary
from xknx.telegram import GroupAddress, IndividualAddress, Telegram
from xknx.telegram.apci import GroupValueWrite

from editor_mcp.context import ProjectBusyError
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from xknxeditor.app.plugins.monitor.records import MonitorRecord, RecordKind
from xknxeditor.app.plugins.monitor.service import MonitorKind

# One group address in the three styles.
_THREE_LEVELS, _TWO_LEVELS, _FREE = "2/3/7", "2/775", "4871"


def _record(address: str) -> MonitorRecord:
    telegram = Telegram(
        destination_address=GroupAddress(address),
        payload=GroupValueWrite(DPTBinary(1)),
        source_address=IndividualAddress("1.1.5"),
    )
    raw = CEMIFrame(
        code=CEMIMessageCode.L_DATA_IND, data=CEMILData.init_from_telegram(telegram)
    ).to_knx()
    return MonitorRecord(RecordKind.TELEGRAM, 100, raw)


async def _destinations(client: Client, **args: object) -> list[str]:
    result = await _data(client, "monitor_telegrams", **args)
    return [item["destination"] for item in result["items"]]


@pytest.mark.parametrize(
    ("style", "expected", "unknown"),
    [
        ("ThreeLevel", _THREE_LEVELS, "2/3/8"),
        ("TwoLevel", _TWO_LEVELS, "2/776"),
        ("Free", _FREE, "4872"),
    ],
)
async def test_the_destination_is_in_the_style_of_the_project(
    tmp_path: Path, style: str, expected: str, unknown: str
) -> None:
    ctx = _build_ctx(tmp_path)
    async with Client(build_server(ctx)) as client:
        await _data(
            client,
            "project_new",
            path=str(tmp_path / "p.xknx"),
            group_address_style=style,
        )
        await _data(
            client, "project_create_group_address", address=expected, name="Light"
        )
        # The second one is not in the project.
        ctx.monitor.load(MonitorKind.GROUP, [_record(_THREE_LEVELS), _record("2/3/8")])

        assert await _destinations(client) == [expected, unknown]
        found = await _data(client, "project_get_group_address", group_address=expected)
        assert found["name"] == "Light"
        for spelling in (_THREE_LEVELS, _TWO_LEVELS, _FREE):
            only = await _destinations(client, group_addresses=[spelling])
            assert only == [expected], spelling
            others = await _destinations(client, exclude_group_addresses=[spelling])
            assert others == [unknown], spelling
        # Recordings and remembered values have the address in three levels as their key.
        kept = [record.destination for record in ctx.monitor.telegrams()]
        assert kept == [_THREE_LEVELS, "2/3/8"]


async def test_without_a_project_the_destination_has_three_levels(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ctx = _build_ctx(tmp_path)
    ctx.monitor.load(MonitorKind.GROUP, [_record(_THREE_LEVELS)])
    async with Client(build_server(ctx)) as client:
        assert await _destinations(client) == [_THREE_LEVELS]

        # Nor while the project is being opened or imported, when it cannot be read.
        await _data(
            client,
            "project_new",
            path=str(tmp_path / "p.xknx"),
            group_address_style="TwoLevel",
        )
        assert await _destinations(client) == [_TWO_LEVELS]

        def busy(_read: object) -> object:
            raise ProjectBusyError("busy")

        monkeypatch.setattr(ctx, "run_locked", busy)
        assert await _destinations(client) == [_THREE_LEVELS]
