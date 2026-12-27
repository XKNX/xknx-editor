from __future__ import annotations

from typing import Any, cast

import pytest
from xknx.cemi.cemi_frame import CEMIFrame, CEMILData
from xknx.cemi.const import CEMIMessageCode
from xknx.io.knxip_interface import KNXIPInterface
from xknx.telegram import GroupAddress, IndividualAddress, apci, tpci

from xknxeditor.app.plugins.connection.interface import ObservableKNXIPInterface

_DEVICE = IndividualAddress("1.1.5")


def _frame(payload: apci.APCI | None, transport: tpci.TPCI | None = None) -> CEMIFrame:
    destination = (
        GroupAddress("1/2/3")
        if isinstance(
            payload,
            apci.GroupValueRead | apci.GroupValueWrite | apci.GroupValueResponse,
        )
        else _DEVICE
    )
    return CEMIFrame(
        code=CEMIMessageCode.L_DATA_REQ,
        data=CEMILData(
            src_addr=IndividualAddress("0.0.0"),
            dst_addr=destination,
            tpci=transport or tpci.TDataIndividual(),
            payload=payload,
        ),
    )


def _interface(
    blocked: list[bool], monkeypatch: pytest.MonkeyPatch
) -> tuple[Any, list[CEMIFrame]]:
    sent: list[CEMIFrame] = []

    async def _send(_self: Any, cemi: CEMIFrame) -> None:
        sent.append(cemi)

    monkeypatch.setattr(KNXIPInterface, "send_cemi", _send)
    interface = cast(Any, object.__new__(ObservableKNXIPInterface))
    interface._raw_cemi_callback = None
    interface._sent_cemi_callback = None
    interface._writes_blocked = lambda: blocked[0]
    return interface, sent
