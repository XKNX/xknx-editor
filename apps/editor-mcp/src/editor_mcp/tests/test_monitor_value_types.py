"""MCP: a value on a group address without a data type is read in the type of the linked group
objects, and the tools tell where the type comes from (#2102)."""

from __future__ import annotations

from pathlib import Path

import pytest
from xknx.cemi import CEMIFrame, CEMILData, CEMIMessageCode
from xknx.dpt.payload import DPTArray
from xknx.telegram import GroupAddress, IndividualAddress, Telegram
from xknx.telegram.apci import GroupValueRead, GroupValueWrite

from editor_mcp.tests.details_support import _device
from editor_mcp.tests.monitor_compound_values_support import ADDRESS, Editor
from editor_mcp.tests.monitor_compound_values_support import editor as editor
from editor_mcp.tests.server_support import _FIXTURE, _data
from xknxeditor.app.plugins.monitor.records import MonitorRecord, RecordKind
from xknxeditor.app.plugins.monitor.service import MonitorKind

pytestmark = pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
_WARM = DPTArray((0x0C, 0x1A))


def _record(address: str, payload: DPTArray | None = _WARM) -> MonitorRecord:
    telegram = Telegram(
        destination_address=GroupAddress(address),
        payload=GroupValueRead() if payload is None else GroupValueWrite(payload),
        source_address=IndividualAddress("1.1.5"),
    )
    raw = CEMIFrame(
        code=CEMIMessageCode.L_DATA_IND, data=CEMILData.init_from_telegram(telegram)
    ).to_knx()
    return MonitorRecord(RecordKind.TELEGRAM, 100, raw)


async def test_the_type_of_the_group_objects_is_told(
    editor: Editor, tmp_path: Path
) -> None:
    client = editor.client
    if not editor.ctx.api.catalog.get_products():
        editor.ctx.api.catalog.import_knxprod(_FIXTURE)
    await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
    await _device(client)
    project = editor.ctx.api.project
    address = project.create_group_address(ADDRESS, "Temperature")
    assert address is not None
    device = project.devices[0]
    com_object = next(co for co in device.com_objects if co.db_id is not None)
    project.set_com_object_datapoint_type(device, com_object.id, "DPST-9-1")
    project.link_com_object_to_ga(com_object.db_id, address)
    project.set_group_address_dpt(address, None)

    editor.seen(_WARM)
    latest = await _data(client, "monitor_latest", address=ADDRESS)
    assert latest["text"] == "21,00 °C"
    assert (latest["dpt"], latest["dpt_source"]) == ("DPST-9-1", "group_objects")
    given = await _data(client, "monitor_latest", address=ADDRESS, dpt="7.001")
    assert (given["dpt"], given["dpt_source"]) == ("7.001", "argument")

    log = editor.ctx.monitor.channels[MonitorKind.GROUP].log
    log.replace([_record(ADDRESS), _record("1/2/9")])
    known, unknown = (await _data(client, "monitor_telegrams"))["items"]
    assert (known["text"], known["dpt_source"]) == ("21,00 °C", "group_objects")
    assert unknown["text"] == "0C 1A"
    assert (unknown["dpt"], unknown["dpt_source"]) == (None, None)

    # Sending takes no type from the group objects.
    assert "DPT None" in await editor.refused("21.5")

    project.set_group_address_dpt(address, "DPST-7-1")
    latest = await _data(client, "monitor_latest", address=ADDRESS)
    assert (latest["dpt"], latest["dpt_source"]) == ("DPST-7-1", "group_address")


async def test_why_a_value_is_raw_is_told(editor: Editor, tmp_path: Path) -> None:
    client = editor.client
    log = editor.ctx.monitor.channels[MonitorKind.GROUP].log
    editor.seen(_WARM)

    async def reasons(dpt: str | None = None) -> tuple[str, str | None]:
        """Of the last value, and the same of its telegram with the type of the project."""
        latest = await _data(client, "monitor_latest", address=ADDRESS, dpt=dpt)
        if dpt is None:
            log.replace([_record(ADDRESS)])
            (item,) = (await _data(client, "monitor_telegrams"))["items"]
            assert item["raw_reason"] == latest["raw_reason"]
        return latest["text"], latest["raw_reason"]

    assert await reasons() == ("0C 1A", None)  # no project
    # The type that was asked for needs none.
    assert await reasons("5.001") == ("0C 1A", "wrong_length")
    assert await reasons("nonsense") == ("0C 1A", "data_type_not_supported")
    assert await reasons("9.001") == ("21,00 °C", None)

    if not editor.ctx.api.catalog.get_products():
        editor.ctx.api.catalog.import_knxprod(_FIXTURE)
    await _data(client, "project_new", path=str(tmp_path / "p.xknx"))
    assert await reasons() == ("0C 1A", "address_not_in_project")
    project = editor.ctx.api.project
    address = project.create_group_address(ADDRESS, "Temperature")
    assert address is not None
    assert await reasons() == ("0C 1A", "no_data_type")
    for token, expected in (
        ("DPST-9-1", ("21,00 °C", None)),
        ("DPST-5-1", ("0C 1A", "wrong_length")),
        ("DPST-999-1", ("0C 1A", "data_type_not_supported")),
        ("DPST-9-1", ("21,00 °C", None)),
    ):
        project.set_group_address_dpt(address, token)
        assert await reasons() == expected, token
    project.set_group_address_dpt(address, "DPST-10-1")
    log.replace([_record(ADDRESS, DPTArray((0x1F, 0, 0))), _record(ADDRESS, None)])
    invalid, read = (await _data(client, "monitor_telegrams"))["items"]
    assert (invalid["text"], invalid["raw_reason"]) == ("1F 00 00", "invalid_value")
    assert (read["text"], read["raw_reason"]) == (None, None)

    await _device(client)
    device = project.devices[0]
    first, second = [co for co in device.com_objects if co.db_id is not None][:2]
    for com_object, token in ((first, "DPST-9-1"), (second, "DPST-7-1")):
        project.set_com_object_datapoint_type(device, com_object.id, token)
        project.link_com_object_to_ga(com_object.db_id, address)
    project.set_group_address_dpt(address, None)
    assert await reasons() == ("0C 1A", "group_objects_differ")
