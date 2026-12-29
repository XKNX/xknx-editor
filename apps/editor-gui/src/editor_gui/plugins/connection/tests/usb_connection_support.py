from __future__ import annotations

import asyncio
import contextlib
from functools import cached_property
from types import SimpleNamespace
from typing import Any, cast

from xknx.io.connection import ConnectionType

from editor_gui.plugins.connection.plugin import ConnectionPlugin, ConnectionState
from xknxeditor.app.plugins.connection.session import ConnectionSession
from xknxeditor.app.plugins.connection.tests.conftest import FakeHIDModule
from xknxeditor.app.plugins.connection.usb import UsbTarget
from xknxeditor.app.plugins.connection.xknx_usb import USBDeviceInfo

_DEVICE = USBDeviceInfo(
    vendor_id=0x16DE,
    product_id=0x008E,
    path=b"usb-path-1",
    serial_number="00C501053FB2",
    manufacturer="KNX Manufacturer",
    product="KNX-USB Interface",
)


class _UsbSession(ConnectionSession):
    @cached_property
    def window(self) -> ConnectionPlugin:
        return ConnectionPlugin(self)


def _plugin() -> Any:
    sent: list[bytes] = []
    received: list[bytes] = []
    events: list[str] = []
    api = SimpleNamespace(
        log=None,
        notify=None,
        tell_refused=lambda _text: None,
        connection=SimpleNamespace(
            use_serial_number=True,
            keyring=None,
            busmonitor_active=False,
            log_and_tell=lambda log, event, _text, **fields: log(event, **fields),
            interrupted_for=None,
            busy_operation=None,
            block_bus_writes=False,
            writes_blocked=lambda: False,
            writes_refused=lambda op: False,
            local_device=None,
            local_device_refusal=lambda *addresses, **kwargs: None,
            dispatch_raw_cemi=received.append,
            dispatch_sent_cemi=sent.append,
            data_secure=lambda local_address=None, rf_domain_address=None: None,
            set_connection=lambda xknx, loop: events.append(
                "connection" if xknx is not None else "no connection"
            ),
            dispatch_connected=lambda: events.append("connected"),
            dispatch_disconnect_requested=lambda: events.append("disconnect requested"),
            dispatch_disconnected=lambda: events.append("disconnected"),
            dispatch_link_state=lambda up: events.append(f"link {up}"),
            interface_max_apdu_length=None,
            interface_name="",
            interface_address=None,
            link_info=None,
        ),
        project=SimpleNamespace(
            generation=0,
            data_secure_stamp=lambda: (0,),
            reading=lambda: contextlib.nullcontext(True),
            loading=False,
            is_open=False,
        ),
    )
    plugin = cast(Any, _UsbSession(cast(Any, api)))
    plugin._persist_settings = True
    plugin._use_knx_loop = True
    plugin._log = SimpleNamespace(
        info=lambda *_a, **_k: None,
        debug=lambda *_a, **_k: None,
        warning=lambda *_a, **_k: None,
        error=lambda *_a, **_k: None,
    )
    plugin._controller_ip = "192.168.1.10"
    plugin._connection_type = ConnectionType.TUNNELING_TCP
    # waiting for a lost link to come back is not part of these tests
    plugin._run_async = lambda coro: coro.close()
    plugin._state = ConnectionState.DISCONNECTED
    plugin.test_sent = sent
    plugin.test_received = received
    plugin.test_events = events
    return plugin


def _property_writes(fake_hid: FakeHIDModule) -> list[str]:
    """The M_PropWrite.req the editor sent to the interface, in hex."""
    return [cemi.hex() for cemi in fake_hid.interface.written_cemi() if cemi[0] == 0xF6]


async def _connected(fake_hid: FakeHIDModule, target: UsbTarget | None = None) -> Any:
    """A plugin connected through the simulated interface; its address changes run on the
    test's loop."""
    plugin = _plugin()
    plugin._usb_target = target or UsbTarget.of(_DEVICE)
    plugin._ensure_async_loop = asyncio.get_running_loop
    plugin._save_current_settings = lambda: None
    await plugin._connect_async()
    assert plugin._state is ConnectionState.CONNECTED, plugin._error_message
    return plugin
