"""No key written to a device reaches the log or the text of an error: users copy the log and
paste it into public reports."""

from __future__ import annotations

import logging

import pytest
from xknx.telegram import IndividualAddress, Telegram
from xknx.telegram.apci import (
    APCI,
    AuthorizeRequest,
    AuthorizeResponse,
    KeyWrite,
    MemoryRead,
    PropertyExtValueWriteCon,
    PropertyExtValueWriteUnCon,
    PropertyValueResponse,
    PropertyValueWrite,
)

from xknxeditor.download.errors import CompareMismatch, DownloadError
from xknxeditor.download.log_text import data_text, payload_text, without_keys
from xknxeditor.download.programmer import DeviceProgrammer

KEY = bytes.fromhex("0123456789abcdef0123456789abcdef")
SECRET_PROPERTIES = {
    "point-to-point keys": (52, KEY + bytes(4)),
    "group keys": (53, b"\x00\x01" + KEY),
    "tool key": (56, KEY),
    "security proxy group keys": (81, b"\x00\x01" + KEY),
    "backbone key": (91, KEY),
    "device authentication code": (92, KEY),
    "password hashes": (93, KEY * 2),
}


class _Echo:
    """A device that answers each property write with ``answer`` (its data without one)."""

    def __init__(self, answer: bytes | None = None) -> None:
        self.answer = answer

    async def send_data(self, payload: APCI, wait_for_ack: bool = True) -> None: ...

    async def request(self, payload: APCI, expected: type[APCI] | None) -> Telegram:
        assert isinstance(payload, PropertyValueWrite)
        return Telegram(
            IndividualAddress("1.1.1"),
            payload=PropertyValueResponse(
                object_index=payload.object_index,
                property_id=payload.property_id,
                count=payload.count,
                start_index=payload.start_index,
                data=payload.data if self.answer is None else self.answer,
            ),
        )


def _programmer(answer: bytes | None = None) -> DeviceProgrammer:
    return DeviceProgrammer(_Echo(answer), max_apdu_length=254)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("property_id", "data"), SECRET_PROPERTIES.values(), ids=SECRET_PROPERTIES
)
async def test_a_key_written_to_a_property_is_not_logged(
    caplog: pytest.LogCaptureFixture, property_id: int, data: bytes
) -> None:
    caplog.set_level(logging.DEBUG)
    programmer = _programmer()
    await programmer.write_property(5, property_id, data)
    await programmer.write_property_ext(17, 1, property_id, data, verify=False)
    assert "property write" in caplog.text
    assert "property write response" in caplog.text
    assert "property ext write" in caplog.text
    assert KEY.hex() not in caplog.text
    assert f"<{len(data)} octets>" in caplog.text


async def test_other_properties_keep_their_data_in_the_log(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    # The same property of another object, too short for a key (the maximum APDU length).
    await _programmer().write_property(0, 56, b"\x00\xfe")
    await _programmer().write_property(3, 13, KEY)
    assert "data=00fe" in caplog.text
    assert f"data={KEY.hex()}" in caplog.text


async def test_the_error_of_a_wrong_echo_does_not_show_the_key() -> None:
    with pytest.raises(DownloadError) as caught:
        await _programmer(KEY[::-1]).write_property(5, 56, KEY)
    assert "write echo mismatch" in str(caught.value)
    assert KEY.hex() not in str(caught.value)
    assert KEY[::-1].hex() not in str(caught.value)


@pytest.mark.parametrize(
    "payload",
    [
        PropertyValueWrite(object_index=5, property_id=56, data=KEY),
        PropertyValueResponse(object_index=5, property_id=56, data=KEY),
        PropertyExtValueWriteCon(
            interface_object_type=17,
            object_instance=1,
            property_id=56,
            nr_of_elem=1,
            start_index=1,
            data=KEY,
        ),
        PropertyExtValueWriteUnCon(
            interface_object_type=11,
            object_instance=1,
            property_id=91,
            nr_of_elem=1,
            start_index=1,
            data=KEY,
        ),
        AuthorizeRequest(key=0x01234567),
        KeyWrite(level=2, key=0x01234567),
    ],
    ids=lambda payload: type(payload).__name__,
)
def test_the_text_of_a_telegram_leaves_the_key_out(payload: APCI) -> None:
    # Also where xknx puts the whole telegram into its messages, and as it logs some with %r.
    telegram = Telegram(IndividualAddress("1.1.1"), payload=payload)
    for text in (
        payload_text(payload),
        without_keys(f"timed out for {telegram}, repeated"),
        without_keys(f"Unhandled: {telegram!r}, dropped"),
    ):
        assert type(payload).__name__ in text
        assert KEY.hex() not in text
        assert repr(KEY)[2:-1] not in text
        assert str(0x01234567) not in text
        assert "0x01234567" not in text
    assert without_keys(f"for {telegram}, repeated").endswith(" />, repeated")


@pytest.mark.parametrize("start", [b"',\"", b"')\"", b"\\',\"", b"',", b"\\"])
def test_a_key_with_quotes_in_it_is_left_out_as_a_whole(start: bytes) -> None:
    """Its text has escaped quotes, which do not end it."""
    key = start.ljust(len(KEY), b"S")
    payload = PropertyValueWrite(object_index=5, property_id=56, data=key)
    text = (
        f"Unhandled: {Telegram(IndividualAddress('1.1.1'), payload=payload)!r}, dropped"
    )
    assert repr(key) in text
    assert without_keys(text) == text.replace(repr(key), "<redacted>")


def test_the_text_of_other_telegrams_is_unchanged() -> None:
    for payload in (
        MemoryRead(address=0x4000, count=4),
        AuthorizeResponse(level=2),
        PropertyValueWrite(object_index=0, property_id=56, data=b"\x00\xfe"),
    ):
        assert payload_text(payload) == str(payload)
    # The key every device has from the factory is no secret, and tells what was tried.
    assert payload_text(AuthorizeRequest(key=0xFFFFFFFF)) == str(
        AuthorizeRequest(key=0xFFFFFFFF)
    )
    assert payload_text(None) == "None"


def test_data_text() -> None:
    assert data_text(56, KEY) == "<16 octets>"
    assert data_text(5, KEY) == KEY.hex()


@pytest.mark.parametrize("name", SECRET_PROPERTIES)
def test_a_mismatch_shows_no_key(name: str) -> None:
    property_id, key = SECRET_PROPERTIES[name]
    device = bytes(byte ^ 0xFF for byte in key)
    error = CompareMismatch(
        "x", object_index=4, property_id=property_id, expected=key, read=device
    )
    hidden = f"<{len(key)} octets>"
    assert error.expected_text == error.read_text == hidden
    assert error.details == (
        f"The device reports property {property_id} of object 4 {hidden}, "
        f"the application expects {hidden}."
    )
