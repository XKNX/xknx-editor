"""Read from Device reads the group communication tables again in standard frames when a read in
long frames gets no response (issue #95: an interface that drops frames that long)."""

from __future__ import annotations

from typing import Any, cast

import pytest

from xknxeditor.app import device_info
from xknxeditor.download import DeviceProgrammer
from xknxeditor.download.errors import MemoryReadNotAnswered, VerificationError
from xknxeditor.recover import DecodedLink
from xknxeditor.recover.read_config import RawGroupCommunication


class _Manager:
    def __init__(self) -> None:
        self.opened = 0
        self.closed = 0

    async def open(self) -> object:
        self.opened += 1
        return object()

    async def close(self) -> None:
        self.closed += 1


@pytest.fixture
def reads(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """The APDU length of every table read; a read above the standard frame gets no response."""
    lengths: list[int] = []

    async def read_group_communication(
        programmer: DeviceProgrammer, application: object, **_: object
    ) -> str:
        lengths.append(programmer.max_apdu_length)
        if programmer.max_apdu_length > 15:
            raise MemoryReadNotAnswered("no response to a 63-octet read")
        return "tables"

    monkeypatch.setattr(
        "xknxeditor.recover.read_group_communication", read_group_communication
    )
    return lengths


async def test_a_dropped_long_read_is_read_again_in_standard_frames(
    reads: list[int],
) -> None:
    manager = _Manager()
    programmer = DeviceProgrammer(cast(Any, object()), max_apdu_length=239)
    tables = await device_info._group_communication_tables(  # pyright: ignore[reportPrivateUsage]
        cast(Any, manager), programmer, None, 0
    )
    assert tables == "tables"
    assert reads == [239, 15]
    assert (manager.closed, manager.opened) == (1, 1)


async def test_standard_frames_need_no_second_read(reads: list[int]) -> None:
    manager = _Manager()
    programmer = DeviceProgrammer(cast(Any, object()), max_apdu_length=15)
    assert (
        await device_info._group_communication_tables(  # pyright: ignore[reportPrivateUsage]
            cast(Any, manager), programmer, None, 0
        )
        == "tables"
    )
    assert reads == [15]
    assert manager.opened == 0


class _SystemBProgrammer:
    """A System B device that tells its mask version and refuses everything else."""

    max_apdu_length = 15

    def __init__(self, *_: object, **__: object) -> None: ...

    async def read_device_descriptor(self) -> int:
        return 0x07B0

    def __getattr__(self, _name: str) -> Any:
        async def refuse(*_: object, **__: object) -> object:
            raise VerificationError("refused")

        return refuse


@pytest.mark.parametrize(
    ("unread", "error"),
    [
        ((), None),
        # What is linked is known all the same.
        (("group object table",), None),
        (("association table",), "the device did not give its association table"),
        (
            ("group address table", "association table", "group object table"),
            "the device did not give its group address table and association table",
        ),
    ],
)
async def test_links_the_device_does_not_give_are_not_shown_as_none(
    monkeypatch: pytest.MonkeyPatch, unread: tuple[str, ...], error: str | None
) -> None:
    links = [] if error else [DecodedLink(0x0801, 5, True)]

    async def read_group_communication(*_: object, **__: object) -> object:
        return RawGroupCommunication(None, [0x0801], links, {}, unread=unread)

    async def no_application(*_: object, **__: object) -> None:
        return None

    monkeypatch.setattr(
        "xknxeditor.recover.read_group_communication", read_group_communication
    )
    monkeypatch.setattr("xknxeditor.recover.read_application_id", no_application)
    monkeypatch.setattr("xknxeditor.download.DeviceProgrammer", _SystemBProgrammer)
    monkeypatch.setattr(
        "xknxeditor.download.session.management_session", lambda *_: _Manager()
    )
    info = await device_info.read_device_info(
        cast(Any, object()), "1.1.5", lambda _app: None, group_communication=True
    )
    assert info.group_communication_error == error
    assert info.group_objects_read is (error is None)
    assert [go.number for go in info.group_objects] == ([] if error else [5])
