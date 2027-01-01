from __future__ import annotations

from concurrent.futures import Future
from typing import Any

from xknx.cemi import CEMIFrame, CEMILData, CEMIMessageCode
from xknx.telegram import GroupAddress, IndividualAddress, Telegram

from xknxeditor.app.plugins.connection.service import LinkInfo


def _raw(dst: str, payload: Any, src: str = "1.1.1") -> bytes:
    telegram = Telegram(destination_address=GroupAddress(dst), payload=payload)
    data = CEMILData.init_from_telegram(telegram, src_addr=IndividualAddress(src))
    return CEMIFrame(code=CEMIMessageCode.L_DATA_IND, data=data).to_knx()


class FakeXknx:
    def __init__(self, address: str) -> None:
        self.current_address = IndividualAddress(address)


class FakeConnection:
    """The parts of ConnectionService the monitor service uses."""

    def __init__(self) -> None:
        self.xknx: FakeXknx | None = None
        self.link_info = LinkInfo(
            "IP Tunneling", "10.0.0.2", 3671, "IpTunneling", "Udp"
        )
        self.busmonitor_link = self.link_info
        self.sent: list[bytes] = []
        self.busmonitor_requests: list[str] = []

    def writes_refused(self, _op: str) -> bool:
        return False

    # the reason group telegrams are not sent while the connection reaches only a USB
    # interface's own device ("": they are sent)
    local_reason = ""

    def local_device_refusal(self, *_addresses: str, reaches: str | None = None) -> str:
        return self.local_reason

    def local_device_refused(
        self, _op: str, *_addresses: str, reaches: str | None = None
    ) -> bool:
        return bool(self.local_reason)

    def send_cemi(self, raw: bytes) -> None:
        self.sent.append(raw)

    def cancel_operation(self, future: Future[Any]) -> None:
        future.cancel()

    # why a group telegram the connection sends secured is not sent ("": it is)
    secure_reason = ""

    def secure_sender_refusal(self, _address: str, *, write: bool) -> str:
        return self.secure_reason

    # the group addresses that are sent secured
    secured: frozenset[str] = frozenset()

    def is_secured(self, address: GroupAddress) -> bool:
        return str(address) in self.secured

    def start_busmonitor(self) -> None:
        self.busmonitor_requests.append("start")

    def stop_busmonitor(self) -> None:
        self.busmonitor_requests.append("stop")

    def log_and_tell(self, log: Any, event: str, _text: str, **fields: Any) -> None:
        log(event, **fields)
