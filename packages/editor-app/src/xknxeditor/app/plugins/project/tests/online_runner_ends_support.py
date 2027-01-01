from __future__ import annotations

import asyncio
import importlib.util
from collections.abc import Callable, Coroutine
from concurrent.futures import Future
from pathlib import Path
from typing import Any

from xknx import XKNX
from xknx.cemi.cemi_frame import CEMILData
from xknx.telegram import tpci
from xknx.telegram.apci import APCI, MemoryWrite, Restart, UserMemoryWrite

from xknxeditor.app.cemi_diagnostics import DiagnosticCEMIHandler
from xknxeditor.app.plugins.connection.service import OperationNotStarted
from xknxeditor.app.plugins.connection.tests.simulated_device import SimulatedDevice
from xknxeditor.app.plugins.connection.write_guard import is_bus_write_telegram
from xknxeditor.download.data_secure import DeviceSecurity


def _packages() -> Path:
    for parent in Path(__file__).resolve().parents:
        if (parent / "packages" / "download").exists():
            return parent / "packages"
    raise FileNotFoundError("packages")


def _fake_device() -> Any:
    # By its path: a plain ``import conftest`` gets whichever conftest was imported first.
    spec = importlib.util.spec_from_file_location(
        "download_test_fakes", _packages() / "download" / "tests" / "conftest.py"
    )
    assert spec is not None and spec.loader is not None
    fakes = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fakes)
    return fakes.FakeDevice(descriptor=0x07B0)


_APP = "M-00FA_A-0001-01-0000"


def with_group_object(application: str) -> str:
    """The made-up application of the script tests (its XML), with a group object that is there
    only while its parameter C has its default 3."""
    flags = (
        'ReadFlag="Disabled" WriteFlag="Enabled" CommunicationFlag="Enabled" '
        'TransmitFlag="Disabled" UpdateFlag="Disabled" ReadOnInitFlag="Disabled"'
    )
    static = (
        f'</ParameterRefs><ComObjectTable><ComObject Id="{_APP}_O-1" Name="Lamp" Text="Lamp" '
        f'Number="1" FunctionText="Switch" ObjectSize="1 Bit" {flags} /></ComObjectTable>'
        f'<ComObjectRefs><ComObjectRef Id="{_APP}_O-1_R-1" RefId="{_APP}_O-1" /></ComObjectRefs>'
    )
    dynamic = (
        f'<choose ParamRefId="{_APP}_P-3_R-3"><when test="3">'
        f'<ComObjectRefRef RefId="{_APP}_O-1_R-1" /></when></choose>'
    )
    # The first ones are those of the program itself, the others of its modules.
    application = application.replace("</ParameterRefs>", static, 1)
    block = f'<ParameterBlock Id="{_APP}_PB-1" Text="Main">'
    assert block in application
    return application.replace(block, block + dynamic)


class _Device(SimulatedDevice):
    """Answers what a script asks from the model of the download tests; ``silent`` names the
    services it takes and never answers."""

    def __init__(self, xknx: XKNX, address: str) -> None:
        super().__init__(xknx, address)
        self.model = _fake_device()
        self.silent: tuple[type[APCI], ...] = ()
        self.on_request: Callable[[APCI], None] = lambda _payload: None

    @property
    def disconnects(self) -> int:
        return sum(isinstance(f.tpci, tpci.TDisconnect) for f in self.frames)

    @property
    def writes(self) -> list[CEMILData]:
        return [f for f in self.frames if is_bus_write_telegram(f.telegram())]

    def _react(self, frame: CEMILData) -> None:
        if isinstance(frame.tpci, tpci.TConnect):
            self._sequence = 0
        payload = frame.payload
        if payload is None:
            return
        self.on_request(payload)
        if not isinstance(frame.tpci, tpci.TDataConnected):
            return
        self._send(tpci.TAck(frame.tpci.sequence_number))
        if isinstance(payload, self.silent):
            return
        verify = self.model.properties.get((0, 14), b"\0")[0] & 4
        if isinstance(payload, Restart) or (
            isinstance(payload, MemoryWrite | UserMemoryWrite) and not verify
        ):
            self._run(self.model.send_data(payload))
            return
        self._answer(self._run(self.model.request(payload, None)).payload)

    @staticmethod
    def _run(coro: Coroutine[Any, Any, Any]) -> Any:
        """The model waits for nothing, so it ends at its first step."""
        try:
            coro.send(None)
        except StopIteration as done:
            return done.value
        raise AssertionError("the model waited")


class _Connection:
    """What the runner uses of the connection service."""

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop: asyncio.AbstractEventLoop | None = loop
        self.blocked = False
        self.xknx: XKNX | None = XKNX()
        self.xknx.cemi_handler = DiagnosticCEMIHandler(
            self.xknx,
            mode="tunneling",
            target="test",
            writes_blocked=lambda: self.blocked,
        )
        self.device = _Device(self.xknx, "1.1.5")
        self.master = None
        self.interface_max_apdu_length: int | None = None
        self.busy: tuple[str, str] | None = None
        self.operation_connector: Any = None
        self.security: Callable[[], DeviceSecurity | None] = lambda: None
        self.opened: Callable[[], None] = lambda: None
        self.group_keys: dict[int, bytes] = {}

    def wake_for_progress(self) -> None:
        pass

    def not_connected(self, _op: str) -> bool:
        return self.xknx is None

    def can_reach_bus(self) -> bool:
        return True

    def begin_operation(self, kind: str, address: str) -> bool:
        if self.busy is not None:
            return False
        self.busy = (kind, address)
        return True

    def end_operation(self) -> None:
        self.busy = None

    def security_for(self, _device: Any) -> DeviceSecurity | None:
        return self.security()

    def secure_group_keys(self) -> dict[int, bytes]:
        return self.group_keys

    def run_async(self, coro: Coroutine[Any, Any, Any]) -> Future[Any] | None:
        if self.loop is None:
            coro.close()
            return None
        return asyncio.run_coroutine_threadsafe(coro, self.loop)

    def connect_for_operation(
        self, op: str, start: Callable[[], Future[Any] | None]
    ) -> Future[Any]:
        """The connection opens at once; ``opened`` is what happens meanwhile."""
        self.opened()
        operation = start()
        if operation is not None:
            return operation
        failed: Future[Any] = Future()
        failed.set_exception(OperationNotStarted(f"{op} could not start"))
        return failed
