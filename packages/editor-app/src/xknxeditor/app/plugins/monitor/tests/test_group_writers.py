"""Who wrote to which group address in the Group Monitor: read incrementally, writes and
responses from the bus only, rebuilt when the log is cleared or trimmed."""

from __future__ import annotations

from typing import Any

from xknx.cemi import CEMIFrame, CEMILData, CEMIMessageCode
from xknx.dpt import DPTBinary
from xknx.telegram import GroupAddress, IndividualAddress, Telegram
from xknx.telegram.apci import GroupValueRead, GroupValueResponse, GroupValueWrite

from xknxeditor.app.plugins.monitor.service import MonitorKind, MonitorService


def _raw(
    dst: str,
    payload: Any,
    src: str,
    code: CEMIMessageCode = CEMIMessageCode.L_DATA_IND,
) -> bytes:
    telegram = Telegram(destination_address=GroupAddress(dst), payload=payload)
    data = CEMILData.init_from_telegram(telegram, src_addr=IndividualAddress(src))
    return CEMIFrame(code=code, data=data).to_knx()


def _service() -> MonitorService:
    return MonitorService(connection=object())  # type: ignore[arg-type]


def _ga(text: str) -> int:
    return GroupAddress(text).raw


def _ia(text: str) -> int:
    return IndividualAddress(text).raw


def test_writes_and_responses_from_the_bus_count_reads_and_own_telegrams_not() -> None:
    svc = _service()
    assert svc.group_writers() == (0, {})
    svc.on_raw_cemi(_raw("1/2/3", GroupValueWrite(DPTBinary(1)), "1.1.250"))
    svc.on_raw_cemi(_raw("1/2/4", GroupValueResponse(DPTBinary(1)), "1.1.5"))
    svc.on_raw_cemi(_raw("1/2/5", GroupValueRead(), "1.1.250"))
    # The app's own telegram, confirmed by its interface.
    svc.on_raw_cemi(
        _raw(
            "1/2/6",
            GroupValueWrite(DPTBinary(1)),
            "1.1.251",
            CEMIMessageCode.L_DATA_CON,
        )
    )
    version, writers = svc.group_writers()
    assert writers == {_ga("1/2/3"): {_ia("1.1.250")}, _ga("1/2/4"): {_ia("1.1.5")}}
    # Nothing new: the same version; a known pair again: the same version.
    assert svc.group_writers()[0] == version
    svc.on_raw_cemi(_raw("1/2/3", GroupValueWrite(DPTBinary(0)), "1.1.250"))
    assert svc.group_writers()[0] == version
    # A new writer: a new version.
    svc.on_raw_cemi(_raw("1/2/3", GroupValueWrite(DPTBinary(0)), "1.1.7"))
    version2, writers = svc.group_writers()
    assert version2 > version
    assert writers[_ga("1/2/3")] == {_ia("1.1.250"), _ia("1.1.7")}


def test_a_cleared_log_forgets_the_writers() -> None:
    svc = _service()
    svc.on_raw_cemi(_raw("1/2/3", GroupValueWrite(DPTBinary(1)), "1.1.250"))
    version, _ = svc.group_writers()
    svc.clear_log(MonitorKind.GROUP)
    version2, writers = svc.group_writers()
    assert writers == {}
    assert version2 > version
    svc.on_raw_cemi(_raw("1/2/4", GroupValueWrite(DPTBinary(1)), "1.1.250"))
    assert svc.group_writers()[1] == {_ga("1/2/4"): {_ia("1.1.250")}}


def test_a_trimmed_log_is_read_again() -> None:
    svc = _service()
    log = svc.channel(MonitorKind.GROUP).log
    log.set_max_records(10)
    svc.on_raw_cemi(_raw("1/2/3", GroupValueWrite(DPTBinary(1)), "1.1.250"))
    assert _ga("1/2/3") in svc.group_writers()[1]
    # Eleven more records trim the oldest ones away (and the 1/2/3 write with them).
    for _ in range(11):
        svc.on_raw_cemi(_raw("1/2/4", GroupValueWrite(DPTBinary(1)), "1.1.5"))
    assert svc.group_writers()[1] == {_ga("1/2/4"): {_ia("1.1.5")}}
