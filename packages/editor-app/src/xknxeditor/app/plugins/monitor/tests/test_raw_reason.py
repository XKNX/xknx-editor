"""Why a value is shown only as its raw octets stands behind them (#2103)."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from xknx.cemi import CEMIFrame, CEMILData, CEMIMessageCode
from xknx.dpt import DPTArray, DPTBinary
from xknx.dpt.payload import DPTArray as Array
from xknx.dpt.payload import DPTBinary as Binary
from xknx.secure.data_secure import DataSecure
from xknx.telegram import GroupAddress, IndividualAddress, Telegram
from xknx.telegram.apci import GroupValueRead, GroupValueWrite

from xknxeditor.app.i18n import get_locale, set_locale
from xknxeditor.app.plugins.monitor import frames
from xknxeditor.app.plugins.monitor.formatting import (
    COLUMN_INDEX,
    ProjectIndex,
    build_index,
    explained_value,
    record_cells,
)
from xknxeditor.app.plugins.monitor.raw_reason import RawReason
from xknxeditor.app.plugins.monitor.records import MonitorRecord, RecordKind
from xknxeditor.app.plugins.monitor.tests.formatting_support import _Ga
from xknxeditor.app.plugins.monitor.xmlio import export_xml
from xknxeditor.app.word_search import has_words, search_words

_ADDRESS = GroupAddress("1/0/1")
_WARM = DPTArray((0x0C, 0x1A))
_KEY = bytes(range(16))


@pytest.fixture(autouse=True)
def _state() -> Iterator[None]:
    keys, locale = frames.secure_group_keys, get_locale()
    frames.secure_group_keys = None
    yield
    frames.secure_group_keys = keys
    set_locale(locale)


def _record(
    payload: Array | Binary | None = _WARM,
    destination: GroupAddress | IndividualAddress = _ADDRESS,
    *,
    secured: bool = False,
) -> MonitorRecord:
    apci = GroupValueRead() if payload is None else GroupValueWrite(payload)
    data = CEMILData.init_from_telegram(
        Telegram(destination_address=destination, payload=apci),
        src_addr=IndividualAddress("1.1.5"),
    )
    if secured:
        sender = DataSecure(
            group_key_table={_ADDRESS: _KEY}, individual_address_table={}
        )
        data = sender.outgoing_cemi(data)
    raw = CEMIFrame(code=CEMIMessageCode.L_DATA_IND, data=data).to_knx()
    return MonitorRecord(kind=RecordKind.TELEGRAM, ticks=0, raw=raw)


def _index(
    dpt: str | None = None, *, differing: bool = False, is_open: bool = True
) -> ProjectIndex:
    return build_index(
        revision=1,
        group_addresses=[_Ga(7, "1/0/1", "Hall", dpt, _ADDRESS.raw)],
        devices=[],
        spaces=[],
        differing=[7] if differing else [],
        project_open=is_open,
    )


def _shown(
    record: MonitorRecord, index: ProjectIndex, key: object = None
) -> tuple[str, RawReason | None]:
    cells = record_cells(record, index, key or object())
    return cells[COLUMN_INDEX["info"]], record.raw_reason


def test_each_reason_stands_behind_the_octets() -> None:
    empty = ProjectIndex(project_open=True)
    assert _shown(_record(), empty) == (
        "0C 1A – Address not in the project",  # noqa: RUF001
        RawReason.NOT_IN_PROJECT,
    )
    for index, text, reason in (
        (_index(), "No data type", RawReason.NO_TYPE),
        (
            _index(differing=True),
            "The linked group objects have different data types",
            RawReason.OBJECTS_DIFFER,
        ),
        (_index("DPST-999-1"), "Data type not supported", RawReason.NOT_SUPPORTED),
    ):
        assert _shown(_record(), index) == (f"0C 1A – {text}", reason)  # noqa: RUF001
    # An hour of 31.
    assert _shown(_record(DPTArray((0x1F, 0, 0))), _index("DPST-10-1")) == (
        "1F 00 00 – Not a valid value of the data type",  # noqa: RUF001
        RawReason.NOT_VALID,
    )


@pytest.mark.parametrize(
    ("dpt", "payload", "text"),
    [
        ("DPST-9-1", DPTArray((0x0C, 0x1A, 0)), "0C 1A 00|3 bytes|2 bytes"),
        ("DPST-5-1", DPTArray((1, 2)), "01 02|2 bytes|1 byte"),
        ("DPST-1-1", DPTArray((1,)), "$01|1 byte|1 bit"),
        ("DPST-3-7", DPTArray((1,)), "$01|1 byte|4 bits"),
        ("DPST-9-1", DPTBinary(1), "$01|at most 6 bits|2 bytes"),
        # Sent in the six bits of the telegram, which do not say how many of them count.
        ("DPST-1-1", DPTBinary(2), "$02|2 bits|1 bit"),
        # A main type whose values are written in a subtype.
        ("DPT-10", DPTArray((1,)), "$01|1 byte|3 bytes"),
        ("DPST-285-1", DPTArray((1, 2)), "01 02|2 bytes|16 bytes"),
    ],
)
def test_a_wrong_length_names_both_lengths(
    dpt: str, payload: Array | Binary, text: str
) -> None:
    raw, received, needed = text.split("|")
    assert _shown(_record(payload), _index(dpt)) == (
        f"{raw} – Wrong length: {received} received, {needed} needed",  # noqa: RUF001
        RawReason.WRONG_LENGTH,
    )


def test_an_encrypted_telegram_says_so_until_its_key_is_there() -> None:
    text, reason = _shown(_record(secured=True), _index("DPST-9-1"))
    assert text.endswith(" – Encrypted, the key is missing or wrong")  # noqa: RUF001
    assert reason is RawReason.ENCRYPTED
    # The address does not matter, as the type is not what is missing.
    record = _record(secured=True)
    assert _shown(record, ProjectIndex(project_open=True))[1] is RawReason.ENCRYPTED
    frames.secure_group_keys = lambda: {_ADDRESS.raw: _KEY}
    assert _shown(_record(secured=True), _index("DPST-9-1"))[1] is None


def test_what_is_decoded_or_has_no_value_has_no_reason() -> None:
    text, reason = _shown(_record(), _index("DPST-9-1"))
    assert (text.replace(",", "."), reason) == ("21.00 °C", None)
    assert _shown(_record(None), _index()) == ("", None)
    # An empty text is a value of its type.
    assert _shown(_record(DPTArray((0,) * 14)), _index("DPST-16-0")) == (
        "00 " * 13 + "00",
        None,
    )


@pytest.mark.parametrize("dpt", [None, "DPST-9-1", "DPST-5-1", "DPST-999-1"])
@pytest.mark.parametrize("secured", [False, True])
def test_without_a_project_there_is_no_reason(dpt: str | None, secured: bool) -> None:
    text, reason = _shown(_record(secured=secured), _index(dpt, is_open=False))
    assert reason is None
    assert "–" not in text  # noqa: RUF001


def test_the_reason_goes_with_the_project() -> None:
    record = _record()
    assert _shown(record, _index(), "a")[1] is RawReason.NO_TYPE
    assert _shown(record, _index("DPST-9-1"), "b")[1] is None
    assert _shown(record, _index("DPST-5-1"), "c")[1] is RawReason.WRONG_LENGTH
    assert _shown(record, _index("DPST-5-1", is_open=False), "d") == ("0C 1A", None)


def test_the_filter_finds_the_reason_in_both_languages() -> None:
    set_locale("de")
    short, encrypted = _record(), _record(secured=True)
    index = _index("DPST-5-1")
    assert _shown(short, index)[0] == (
        "0C 1A – Falsche Länge: 2 Bytes empfangen, 1 Byte nötig"  # noqa: RUF001
    )
    _shown(encrypted, index)

    def found(words: str) -> list[MonitorRecord]:
        searched = search_words(words)
        return [r for r in (short, encrypted) if has_words(searched, r.haystack)]

    assert found("falsche länge") == found("wrong length") == [short]
    assert found("schlüssel fehlt") == found("key is missing") == [encrypted]


def test_the_export_does_not_have_it() -> None:
    records = [_record(), _record(secured=True)]
    before = export_xml(records)
    for record in records:
        assert _shown(record, _index())[1] is not None
    assert export_xml(records) == before


def test_a_value_has_a_text_or_a_reason() -> None:
    payloads = [DPTBinary(value) for value in (0, 1, 63)]
    payloads += [DPTArray((octet,) * n) for n in range(17) for octet in (1, 0xFF)]
    for main in (*range(1, 30), 200, 206, 217, 232, 235, 251, 275, 285, 999):
        for token in (f"DPT-{main}", f"DPST-{main}-1", f"DPST-{main}-600"):
            for payload in payloads:
                value = explained_value(payload, token, {}, ".")
                assert bool(value.text) is (value.reason is None), (token, payload)
                assert value.reason is not RawReason.NO_TYPE
