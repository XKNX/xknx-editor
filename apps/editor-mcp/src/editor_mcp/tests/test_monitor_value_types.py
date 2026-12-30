"""MCP: a value on a group address without a data type is read in the type of the linked group
objects, and the tools tell where the type comes from (#2102)."""

from __future__ import annotations

from pathlib import Path

import pytest
from xknx.cemi import CEMIFrame, CEMILData, CEMIMessageCode
from xknx.dpt.payload import DPTArray
from xknx.telegram import GroupAddress, IndividualAddress, Telegram
from xknx.telegram.apci import GroupValueWrite

from editor_mcp.tests.details_support import _device
from editor_mcp.tests.monitor_compound_values_support import ADDRESS, Editor
from editor_mcp.tests.monitor_compound_values_support import editor as editor
from editor_mcp.tests.server_support import _FIXTURE, _data
from xknxeditor.app.plugins.monitor.records import MonitorRecord, RecordKind
from xknxeditor.app.plugins.monitor.service import MonitorKind

pytestmark = pytest.mark.skipif(not _FIXTURE.exists(), reason="knxprod fixture missing")
_WARM = DPTArray((0x0C, 0x1A))


def _record(address: str) -> MonitorRecord:
    telegram = Telegram(
        destination_address=GroupAddress(address),
        payload=GroupValueWrite(_WARM),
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
