"""Tests for recover orchestration (transport retry, APDU cap and fallback)."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from xknx.exceptions import ManagementConnectionError
from xknx.telegram import IndividualAddress

import xknxeditor.recover.recover as recover_mod
from xknxeditor.download import DeviceProgrammer
from xknxeditor.download.errors import MemoryReadNotAnswered
from xknxeditor.recover.dossier import DeviceDossier
from xknxeditor.recover.native import NativeReadResult
from xknxeditor.recover.read_config import RawGroupCommunication
from xknxeditor.recover.recover import recover_device_at


class _FlakyManagement:
    """A management stub whose connect always fails with a transport error."""

    def __init__(self) -> None:
        self.connect_calls = 0

    async def connect(self, address: IndividualAddress) -> object:
        self.connect_calls += 1
        raise ManagementConnectionError("tunnel dropped")

    async def disconnect(self, address: IndividualAddress) -> None:
        pass


class _FlakyXknx:
    def __init__(self) -> None:
        self.management = _FlakyManagement()


async def test_recover_device_at_retries_then_raises() -> None:
    xknx = _FlakyXknx()
    with pytest.raises(ManagementConnectionError):
        await recover_device_at(
            xknx,  # type: ignore[arg-type]
            "1.1.9",
            object(),  # type: ignore[arg-type]  # never reached: connect fails first
            attempts=3,
            retry_delay=0.0,
        )
    # Reconnected on every attempt before giving up.
    assert xknx.management.connect_calls == 3


class _OkManagement:
    """Connect/disconnect that always succeed, handing back a dummy connection."""

    async def connect(self, address: IndividualAddress) -> object:
        return object()

    async def disconnect(self, address: IndividualAddress) -> None:
        pass


class _OkXknx:
    def __init__(self) -> None:
        self.management = _OkManagement()


@pytest.fixture
def _device_reports_55(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Make the probed device advertise a 55-octet APDU and record the length each
    recover attempt actually uses, failing the first attempt so the fallback runs."""

    async def fake_read_max_apdu_length(self: DeviceProgrammer) -> int:
        return 55

    monkeypatch.setattr(
        DeviceProgrammer, "read_max_apdu_length", fake_read_max_apdu_length
    )
    used: list[int] = []

    async def fake_recover_device(  # type: ignore[no-untyped-def]
        programmer,
        application,
        *,
        address,
        progress=None,
        project_code_page=None,
        reads_done=None,
        effort=None,
        cancel=None,
        master=None,
        factory_image=None,
        native_read=None,
        addin_read=None,
        editable_parameter_refs=(),
        parameter_candidates=(),
        segment_read=None,
        known_values=None,
        parameter_decoder=None,
        ip_device=False,
    ):
        used.append(programmer.max_apdu_length)
        if len(used) == 1:
            # The real 731 failure: a long read the interface dropped surfaces as
            # MemoryReadNotAnswered (a DownloadError, not an XKNXException).
            raise MemoryReadNotAnswered("no response to a long read")
        return object()

    monkeypatch.setattr(recover_mod, "recover_device", fake_recover_device)
    return used


async def test_first_attempt_caps_at_interface_then_falls_back_to_15(
    _device_reports_55: list[int],
) -> None:
    # No interface limit: the first attempt uses the device's 55, and because it fails the
    # retry drops to the mandatory 15 octets.
    await recover_device_at(
        _OkXknx(),  # type: ignore[arg-type]
        "1.1.9",
        object(),  # type: ignore[arg-type]
        interface_max_apdu_length=None,
        attempts=3,
        retry_delay=0.0,
    )
    assert _device_reports_55 == [55, 15]


async def test_interface_limit_caps_the_first_attempt(
    _device_reports_55: list[int],
) -> None:
    # The interface only carries 15 octets, so even a device advertising 55 is used at 15
    # from the first attempt (and the fallback keeps it there).
    await recover_device_at(
        _OkXknx(),  # type: ignore[arg-type]
        "1.1.9",
        object(),  # type: ignore[arg-type]
        interface_max_apdu_length=15,
        attempts=3,
        retry_delay=0.0,
    )
    assert _device_reports_55 == [15, 15]


@pytest.mark.parametrize(
    ("device", "over_couplers", "attempts", "lengths"),
    [
        # A coupler on the way may pass 55 octets without telling so.
        (254, True, 3, [239, 55, 15, 15]),
        (254, True, 1, [239]),
        # As many as before take what gets through everywhere.
        (254, True, 2, [239, 55, 15]),
        # Nothing in between when the lost frames were no longer than that.
        (55, True, 3, [55, 15, 15]),
        (254, False, 3, [239, 15, 15]),
    ],
)
async def test_the_length_of_each_attempt(
    monkeypatch: pytest.MonkeyPatch,
    device: int,
    over_couplers: bool,
    attempts: int,
    lengths: list[int],
) -> None:
    async def reported(_self: DeviceProgrammer) -> int:
        return device

    used: list[int] = []

    async def lost(programmer: DeviceProgrammer, *_args: Any, **_kwargs: Any) -> None:
        used.append(programmer.max_apdu_length)
        raise MemoryReadNotAnswered("no response to a long read")

    monkeypatch.setattr(DeviceProgrammer, "read_max_apdu_length", reported)
    monkeypatch.setattr(recover_mod, "recover_device", lost)
    with pytest.raises(MemoryReadNotAnswered):
        await recover_device_at(
            _OkXknx(),  # type: ignore[arg-type]
            "1.1.9",
            object(),  # type: ignore[arg-type]
            over_couplers=over_couplers,
            attempts=attempts,
            retry_delay=0.0,
        )
    assert used == lengths


@pytest.mark.parametrize(
    ("failures", "device", "told"),
    [
        (0, 254, []),
        (1, 254, [55]),
        (2, 254, [15]),
        (3, 254, [15]),
        # 55 failed only once, which may have been a disturbance.
        (1, 55, []),
        (2, 55, []),
        (1, 15, []),
    ],
)
async def test_the_length_that_got_through_is_told(
    monkeypatch: pytest.MonkeyPatch, failures: int, device: int, told: list[int]
) -> None:
    async def reported(_self: DeviceProgrammer) -> int:
        return device

    left = [MemoryReadNotAnswered("no response to a long read")] * failures

    async def read(*_args: Any, **_kwargs: Any) -> object:
        if left:
            raise left.pop()
        return object()

    monkeypatch.setattr(DeviceProgrammer, "read_max_apdu_length", reported)
    monkeypatch.setattr(recover_mod, "recover_device", read)
    lengths: list[int] = []
    await recover_device_at(
        _OkXknx(),  # type: ignore[arg-type]
        "1.1.9",
        object(),  # type: ignore[arg-type]
        over_couplers=True,
        got_through=lengths.append,
        retry_delay=0.0,
    )
    assert lengths == told


async def test_the_connection_is_closed_before_the_decoding(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Decoding a large application takes seconds; the device would close the idle
    # connection meanwhile, and closing it afterwards failed (issue #207).
    events: list[str] = []

    class Management:
        async def connect(self, address: IndividualAddress) -> object:
            events.append("connect")
            return object()

        async def disconnect(self, address: IndividualAddress) -> None:
            events.append("disconnect")

    class Xknx:
        management = Management()

    async def read(*_args: Any, **_kwargs: Any) -> Any:
        events.append("read")
        return SimpleNamespace(
            device_address=None,
            group_addresses=[],
            links=[],
            group_objects={},
            unread=(),
        )

    async def read_properties(*_args: Any, **_kwargs: Any) -> dict[Any, bytes]:
        events.append("read")
        return {}

    async def descriptor(_self: DeviceProgrammer) -> int:
        return 0x07B0

    def decode(*_args: Any, **_kwargs: Any) -> tuple[Any, dict[int, str]]:
        events.append("decode")
        return SimpleNamespace(values={}, unknown=[]), {}

    monkeypatch.setattr(DeviceProgrammer, "read_device_descriptor", descriptor)
    for name in (
        "read_dossier",
        "read_group_communication",
        "read_parameter_memory",
    ):
        monkeypatch.setattr(recover_mod, name, read)
    monkeypatch.setattr(recover_mod, "read_property_values", read_properties)
    monkeypatch.setattr(recover_mod, "_decode_configuration", decode)
    await recover_device_at(
        Xknx(),  # type: ignore[arg-type]
        "1.1.41",
        SimpleNamespace(id="M-0083_A-008A-28-7B00"),  # type: ignore[arg-type]
        negotiate_apdu=False,
    )
    assert events == ["connect", "read", "read", "read", "read", "disconnect", "decode"]


@pytest.mark.parametrize("native", [False, True])
@pytest.mark.parametrize("ip_device", [False, True])
async def test_the_name_of_an_ip_device_is_read_last(
    monkeypatch: pytest.MonkeyPatch, ip_device: bool, native: bool
) -> None:
    # A device that fails the name read keeps everything read before it.
    events: list[str] = []

    def step(event: str, result: Any) -> Any:
        async def run(*_args: Any, **_kwargs: Any) -> Any:
            events.append(event)
            return result

        return run

    def decode(*_args: Any, **_kwargs: Any) -> tuple[Any, dict[int, str]]:
        return SimpleNamespace(values={}, unknown=[]), {}

    communication = RawGroupCommunication(None, [1], [], {})
    dossier = DeviceDossier(serial_number="00")
    monkeypatch.setattr(recover_mod, "read_dossier", step("dossier", dossier))
    monkeypatch.setattr(
        recover_mod, "read_group_communication", step("read", communication)
    )
    monkeypatch.setattr(recover_mod, "read_parameter_memory", step("read", {}))
    monkeypatch.setattr(recover_mod, "read_property_values", step("read", {}))
    monkeypatch.setattr(recover_mod, "read_friendly_name", step("name", "Router"))
    monkeypatch.setattr(recover_mod, "_decode_configuration", decode)
    native_result = NativeReadResult(b"image", communication, ())

    device = await recover_mod.recover_device(
        SimpleNamespace(read_device_descriptor=step("descriptor", 0x07B0)),  # type: ignore[arg-type]
        SimpleNamespace(id="test"),  # type: ignore[arg-type]
        address="1.1.1",
        native_read=step("native", native_result) if native else None,
        reads_done=step("done", None),
        ip_device=ip_device,
    )

    reads = ["native"] if native else ["read"] * 3
    name = ["name"] if ip_device else []
    assert events == ["descriptor", "dossier", *reads, *name, "done"]
    assert device.dossier == replace(
        dossier, friendly_name="Router" if ip_device else None
    )


async def test_addin_read_finishes_before_disconnect_and_survives_search(monkeypatch):
    from xknxeditor.recover import RecoveredParameters, search_again

    events = []

    class Management(_OkManagement):
        async def disconnect(self, address):
            events.append("disconnect")

    async def read(*args, **_kwargs):
        return SimpleNamespace(
            device_address=None,
            group_addresses=[],
            links=[],
            group_objects={},
            unread=(),
        )

    async def properties(*args, **_kwargs):
        return {}

    async def descriptor(self):
        return 0x07B0

    def decode(*args, **_kwargs):
        events.append("decode")
        return RecoveredParameters(values={}, unknown=[]), {}

    async def addin(programmer):
        assert isinstance(programmer, DeviceProgrammer)
        events.append("addin")
        return {"test": {"pixels": b"\x01\xff"}}

    monkeypatch.setattr(DeviceProgrammer, "read_device_descriptor", descriptor)
    for name in ("read_dossier", "read_group_communication", "read_parameter_memory"):
        monkeypatch.setattr(recover_mod, name, read)
    monkeypatch.setattr(recover_mod, "read_property_values", properties)
    monkeypatch.setattr(recover_mod, "_decode_configuration", decode)
    app = SimpleNamespace(id="test")
    device = await recover_device_at(
        SimpleNamespace(management=Management()),
        "1.1.1",
        app,
        negotiate_apdu=False,
        addin_read=addin,
    )
    assert events == ["addin", "disconnect", "decode"]
    assert device.addin_data == {"test": {"pixels": b"\x01\xff"}}
    assert (
        search_again(device, app, recover_mod.RecoveryEffort.FAST).addin_data
        == device.addin_data
    )


async def test_the_factory_image_is_searched_with_and_kept_to_search_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # So are the indices of the objects the load procedure addresses by type, located
    # once a property was read.
    from xknxeditor.download.factory_image import FactoryImage
    from xknxeditor.recover.recover import search_again

    class Management:
        async def connect(self, address: IndividualAddress) -> object:
            return object()

        async def disconnect(self, address: IndividualAddress) -> None:
            pass

    class Xknx:
        management = Management()

    async def read(*_args: Any, **_kwargs: Any) -> Any:
        return SimpleNamespace(
            device_address=None,
            group_addresses=[],
            links=[],
            group_objects={},
            unread=(),
        )

    async def read_properties(*_args: Any, **_kwargs: Any) -> dict[Any, bytes]:
        return {(52, None, 51, 0): b""}

    async def read_indices(*_args: Any) -> dict[tuple[int, int], int]:
        return {(9, 0): 9}

    async def descriptor(_self: DeviceProgrammer) -> int:
        return 0x07B0

    searched: list[object] = []
    indices: list[object] = []

    def decode(*args: Any, **_kwargs: Any) -> tuple[Any, dict[int, str]]:
        searched.append(args[9])
        indices.append(args[-1])
        return SimpleNamespace(values={}, unknown=[]), {}

    monkeypatch.setattr(DeviceProgrammer, "read_device_descriptor", descriptor)
    for name in (
        "read_dossier",
        "read_group_communication",
        "read_parameter_memory",
    ):
        monkeypatch.setattr(recover_mod, name, read)
    monkeypatch.setattr(recover_mod, "read_property_values", read_properties)
    monkeypatch.setattr(recover_mod, "read_object_indices", read_indices)
    monkeypatch.setattr(recover_mod, "_decode_configuration", decode)
    image = FactoryImage(segments=())
    application: Any = SimpleNamespace(id="M-0083_A-008A-28-7B00")
    device = await recover_device_at(
        Xknx(),  # type: ignore[arg-type]
        "1.1.41",
        application,
        negotiate_apdu=False,
        factory_image=image,
    )
    assert device.factory_image is image
    search_again(device, application, recover_mod.RecoveryEffort.FAST)
    assert searched == [image, image]
    assert indices == [{(9, 0): 9}, {(9, 0): 9}]


def test_application_for_bcu1() -> None:
    from types import SimpleNamespace

    from xknxeditor.recover.recover import (
        _application_for_bcu1,  # pyright: ignore[reportPrivateUsage]
    )

    def application(mask_version: object) -> object:
        return SimpleNamespace(program=SimpleNamespace(mask_version=mask_version))

    assert _application_for_bcu1(application("MV-0012"))  # type: ignore[arg-type]
    assert not _application_for_bcu1(application("MV-0701"))  # type: ignore[arg-type]
    assert not _application_for_bcu1(application("MV-xyz"))  # type: ignore[arg-type]
    assert not _application_for_bcu1(application(None))  # type: ignore[arg-type]
    assert not _application_for_bcu1(object())  # type: ignore[arg-type]
