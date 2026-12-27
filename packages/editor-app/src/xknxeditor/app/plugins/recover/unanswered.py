"""The devices of the project that did not answer a scan, and those that answered but could not be
read."""

from __future__ import annotations

from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from xknx.core.connection_state import XknxConnectionState

from xknxeditor.app.device import address_order
from xknxeditor.recover import ProbeOutcome

if TYPE_CHECKING:
    from xknx import XKNX

    from xknxeditor.app.plugins.project.service import ProjectService


@dataclass(slots=True)
class LinkWatch:
    """How often the connection to the interface was lost since the watch began."""

    losses: int = 0


@contextmanager
def watch_link(xknx: XKNX) -> Generator[LinkWatch]:
    """Count the losses of the connection to the interface within; one already lost counts."""
    manager = xknx.connection_manager
    watch = LinkWatch(int(manager.state is not XknxConnectionState.CONNECTED))

    def changed(state: XknxConnectionState) -> None:
        if state is not XknxConnectionState.CONNECTED:
            watch.losses += 1

    unregister = manager.register_connection_state_changed_cb(changed)
    try:
        yield watch
    finally:
        unregister()


@dataclass(slots=True)
class ScanReport:
    """What a scan of ``total`` addresses found besides the devices it could read. Written on the
    bus thread, read by the window once the scan has ended."""

    total: int
    # The project session the scan ran in, None without a project.
    session: int | None
    # How many addresses it can tell something about.
    judged: int = 0
    silent: set[str] = field(default_factory=set[str])
    unreadable: set[str] = field(default_factory=set[str])
    # The connection to the interface was lost meanwhile.
    interrupted: bool = False

    @property
    def complete(self) -> bool:
        return self.judged == self.total

    def note(
        self,
        address: str,
        outcome: ProbeOutcome,
        *,
        stopped: bool,
        lost: bool,
        lost_meanwhile: bool,
        own: bool = False,
    ) -> None:
        """Take the result of one address. One without a device says nothing when the scan was
        ``stopped`` while it was asked. Once the connection to the interface was ``lost``, silence
        says nothing any more, and nor does a failed read it was lost during
        (``lost_meanwhile``). The editor's ``own`` address, which it sends from, cannot answer
        it: no device is missing there."""
        self.interrupted |= lost
        if outcome is not ProbeOutcome.ANSWERED:
            if stopped or outcome is ProbeOutcome.NOT_ASKED:
                return
            if outcome is ProbeOutcome.SILENT:
                if lost:
                    return
                if not own:
                    self.silent.add(address)
            else:
                if lost_meanwhile:
                    return
                self.unreadable.add(address)
        self.judged += 1


@dataclass(frozen=True, slots=True)
class ScannedDevice:
    """A row of one of the two lists: a device of the project, or an address it has no device
    at (without ``node_id``)."""

    address: str
    node_id: int | None = None
    name: str = ""
    # False: according to the project the device never got this address.
    programmed: bool = True


@dataclass(frozen=True, slots=True)
class ScanLists:
    silent: tuple[ScannedDevice, ...] = ()
    unreadable: tuple[ScannedDevice, ...] = ()


def scan_lists(report: ScanReport, project: ProjectService | None) -> ScanLists:
    """The lists of ``report`` with the devices ``project`` has at these addresses now; None for
    another project than the one the scan ran in."""
    at: dict[str, list[ScannedDevice]] = {}
    if project is not None:
        infos = project.get_device_infos()
        for device in (*project.devices, *project.unloaded_devices):
            address = device.individual_address
            if address in report.silent or address in report.unreadable:
                info = infos.get(device.node_id)
                at.setdefault(address, []).append(
                    ScannedDevice(
                        address,
                        device.node_id,
                        device.display_name,
                        info is not None and info.individual_address_loaded,
                    )
                )

    def rows(addresses: set[str]) -> list[str]:
        return sorted(addresses, key=address_order)

    return ScanLists(
        tuple(row for address in rows(report.silent) for row in at.get(address, ())),
        tuple(
            row
            for address in rows(report.unreadable)
            for row in at.get(address, [ScannedDevice(address)])
        ),
    )
