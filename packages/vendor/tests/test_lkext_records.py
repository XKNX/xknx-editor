"""The 41-column record lines of the LkExt plug-in's configuration database."""

import pytest

from xknxeditor.vendor.lkext import (
    COLUMNS,
    COMPANY_LINE,
    HEADER_LINE,
    LkExtError,
    Record,
    RecordType,
)

HEADER = (
    "#Handle,Name,Typ,Parent,System,Next,"
    "Param1,Param2,Param3,Param4,Param5,Param6,Param7,Param8,Param9,Param10,"
    "Param11,Param12,Param13,Param14,Param15,Param16,Param17,Param18,Param19,"
    "Bool1,Bool2,Bool3,Bool4,Bool5,Bool6,Bool7,Bool8,Bool9,Bool10,"
    "String1,String2,String3,String4,String5,Endekennung"
)


def columns(**values: str) -> list[str]:
    """The 41 text columns of a fresh record, with some columns replaced."""
    items = [
        "1",
        "Name",
        "806",
        "0",
        "0",
        "0",
        *["0"] * 19,
        *["false"] * 10,
        *[""] * 5,
        "Ende",
    ]
    for name, value in values.items():
        items[COLUMNS.index(name)] = value
    return items


def test_header_lines() -> None:
    assert len(COLUMNS) == 41
    assert HEADER == HEADER_LINE
    assert COMPANY_LINE == "#Elka Elektronik GmbH"


def test_fresh_record_line() -> None:
    record = Record(handle=1, name="Name", record_type=RecordType.COM_OBJECT)

    assert record.to_line() == ",".join(columns())
    assert Record.from_line(record.to_line()) == record


def test_all_columns_round_trip() -> None:
    record = Record(
        handle=5,
        name="Objekt 0",
        record_type=RecordType.COM_OBJECT,
        parent=3,
        system=1,
        next=6,
        params=tuple(range(-1, 18)),
        bools=(True, False) * 5,
        strings=("", "Schalten Ein", 'Say "hi"', "a,b", "Grün"),
    )

    line = record.to_line()

    assert line == (
        '5,"Objekt 0",806,3,1,6,-1,0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,'
        "true,false,true,false,true,false,true,false,true,false,"
        ',"Schalten Ein","Say ""hi""","a,b",Grün,Ende'
    )
    assert Record.from_line(line) == record


def test_empty_name_comes_back_as_two_quotes() -> None:
    record = Record(handle=7, name="", record_type=RecordType.LINK)

    line = record.to_line()
    again = Record.from_line(line)

    assert line.startswith('7,"""""",903,')
    assert again.name == '""'
    assert again.to_line() == line


def test_continuation_record_is_plain_data() -> None:
    owner = Record(handle=5, name="Objekt 0", record_type=RecordType.COM_OBJECT, next=6)
    continuation = Record(
        handle=6,
        name="Next from Objekt 0 5",
        record_type=RecordType.CONTINUATION,
        parent=5,
        system=1,
        params=(0,) * 13 + (42, 3, 0, 0, 0, 9),
    )

    lines = [owner.to_line(), continuation.to_line()]

    assert [Record.from_line(line) for line in lines] == [owner, continuation]
    assert lines[1].startswith('6,"Next from Objekt 0 5",2,5,1,0,')


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("12", 12),
        ("-7", -7),
        ("+3", 3),
        ("2147483647", 2147483647),
        ("-2147483648", -2147483648),
        ("2147483648", 0),
        ("", 0),
        ("abc", 0),
        ("12x", 0),
        ("1_0", 0),
        ("1.5", 0),
        ("\u0663", 0),
        ("0000000000000042", 42),
        ("-00000000002147483648", -2147483648),
        ("9" * 5000, 0),
    ],
)
def test_numbers_parse_or_read_as_zero(text: str, value: int) -> None:
    record = Record.from_line(",".join(columns(Handle=text, Param5=text)))

    assert record.handle == value
    assert record.params[4] == value


@pytest.mark.parametrize(
    ("text", "value"), [("6331", 6331), ("-1", -1), ("70000", 4464)]
)
def test_record_type_holds_16_bits(text: str, value: int) -> None:
    assert Record.from_line(",".join(columns(Typ=text))).record_type == value


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("true", True),
        ("TRUE", True),
        ("True", False),
        ("1", False),
        ("false", False),
        ("", False),
    ],
)
def test_bool_columns(text: str, value: bool) -> None:
    assert Record.from_line(",".join(columns(Bool3=text))).bools[2] is value


def test_short_line_is_rejected() -> None:
    with pytest.raises(LkExtError, match=r"Record 9 'Kurz' has 38 columns"):
        Record.from_line(",".join(columns(Handle="9", Name="Kurz")[:38]))
    with pytest.raises(LkExtError, match="has 0 columns"):
        Record.from_line("")


def test_missing_last_columns_read_as_empty() -> None:
    record = Record.from_line(",".join(columns(String4="vier")[:39]))

    assert record.strings == ("", "", "", "vier", "")


def test_columns_after_the_last_string_are_not_checked() -> None:
    assert Record.from_line(",".join([*columns(String5="x")[:40], "Fin", "more"])) == (
        Record.from_line(",".join(columns(String5="x")))
    )


@pytest.mark.parametrize(
    "values",
    [
        {"params": (0,) * 18},
        {"bools": (False,) * 11},
        {"strings": ("",) * 4},
        {"record_type": 40000},
        {"handle": 2**31},
        {"params": (0,) * 18 + (-(2**31) - 1,)},
    ],
)
def test_invalid_records_are_rejected(values: dict[str, object]) -> None:
    with pytest.raises(ValueError, match=r"[Rr]ecord"):
        Record(**{"handle": 1, "name": "x", "record_type": 2, **values})  # type: ignore[arg-type]


def test_record_types() -> None:
    assert len(RecordType) == 69
    assert RecordType.CONTINUATION == 2
    assert RecordType.SYSTEM == 109
    assert RecordType.INTERNAL_ADDRESS == 5006
    assert RecordType.DEVICE_ROCKERS == 6352
    assert RecordType.MODULE_ROCKERS == 6353
    assert RecordType.HARDWARE_MODULE_FOLDER == 6391


@pytest.mark.parametrize("text", ["a\x00b", "a\rb", "a\nb"])
def test_text_must_fit_on_one_line(text: str) -> None:
    with pytest.raises(ValueError, match="NUL, CR or LF"):
        Record(1, text, 2).to_line()
    with pytest.raises(ValueError, match="NUL, CR or LF"):
        Record(1, "x", 2, strings=("", "", "", "", text)).to_line()


def test_numbers_are_written_as_integers() -> None:
    record = Record(
        handle=True,
        name="x",
        record_type=RecordType.LINK,
        params=(RecordType.SCENE, True) + (0,) * 17,
    )

    assert record.to_line().startswith("1,x,903,0,0,0,6386,1,0,")
