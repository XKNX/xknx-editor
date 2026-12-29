"""The encoding of a group address CSV: Unicode is recognized, another one is assumed or given."""

from pathlib import Path

import pytest

from xknxeditor.proj.core.ga_export import (
    GaCsvError,
    GaExport,
    import_ga_export,
    read_group_address_file,
)

_POLISH = "Światło łazienka"
_RUSSIAN = "Свет кухня"


def _file(tmp_path: Path, name: str, encoding: str) -> Path:
    path = tmp_path / "in.csv"
    path.write_bytes(f'"{name}";"1/0/1"\r\n'.encode(encoding))
    return path


def _name_and_encoding(export: GaExport) -> tuple[str, str | None]:
    (address,) = export.addresses
    return address.name, export.encoding


@pytest.mark.parametrize(
    ("name", "written", "used"),
    [
        ("Licht", "ascii", "utf-8"),
        (_POLISH, "utf-8", "utf-8"),
        (_RUSSIAN, "utf-8-sig", "utf-8"),
        (_RUSSIAN, "utf-16", "utf-16"),
        ("Küche „Süd“", "cp1252", "cp1252"),
    ],
)
def test_files_are_read_as_before_without_an_encoding(
    tmp_path: Path, name: str, written: str, used: str
) -> None:
    export = read_group_address_file(_file(tmp_path, name, written))
    assert _name_and_encoding(export) == (name, used)


@pytest.mark.parametrize(
    ("name", "code_page"),
    [(_POLISH, "cp1250"), (_RUSSIAN, "cp1251"), ("Φως κουζίνα", "cp1253")],
)
def test_the_assumed_encoding_counts_only_for_a_file_that_is_not_unicode(
    tmp_path: Path, name: str, code_page: str
) -> None:
    path = _file(tmp_path, name, code_page)
    export = read_group_address_file(path, assumed_encoding=code_page)
    assert _name_and_encoding(export) == (name, code_page)
    path = _file(tmp_path, name, "utf-8")
    export = read_group_address_file(path, assumed_encoding=code_page)
    assert _name_and_encoding(export) == (name, "utf-8")


def test_the_encoding_given_counts_before_the_assumed_one(tmp_path: Path) -> None:
    path = _file(tmp_path, _RUSSIAN, "cp1251")
    export = read_group_address_file(path, encoding="cp1251", assumed_encoding="cp1250")
    assert _name_and_encoding(export) == (_RUSSIAN, "cp1251")


def test_the_encoding_given_counts_when_the_text_happens_to_be_utf8(
    tmp_path: Path,
) -> None:
    path = _file(tmp_path, "\u0420°", "cp1251")
    assert _name_and_encoding(read_group_address_file(path)) == ("\u0430", "utf-8")
    export = read_group_address_file(path, encoding="cp1251")
    assert _name_and_encoding(export) == ("\u0420°", "cp1251")


def test_a_byte_order_mark_counts_before_the_encoding_given(tmp_path: Path) -> None:
    path = _file(tmp_path, _POLISH, "utf-8-sig")
    export = read_group_address_file(path, encoding="cp1251")
    assert _name_and_encoding(export) == (_POLISH, "utf-8")


def test_a_failure_tells_the_encoding_the_file_was_read_with(tmp_path: Path) -> None:
    path = tmp_path / "in.csv"
    path.write_bytes("Свет;Кухня;1/0/1\r\n".encode("cp1251"))
    with pytest.raises(GaCsvError) as failed:
        read_group_address_file(path, assumed_encoding="cp1251")
    assert failed.value.encoding == "cp1251"


def test_a_new_project_is_made_with_the_encoding(tmp_path: Path) -> None:
    path = _file(tmp_path, _POLISH, "cp1250")
    dest = tmp_path / "new.xknx"
    assert import_ga_export(path, dest).encoding == "cp1252"
    assert import_ga_export(path, dest, assumed_encoding="cp1250").encoding == "cp1250"
    assert import_ga_export(path, dest, encoding="cp1251").encoding == "cp1251"


@pytest.mark.parametrize(
    ("text", "sample"),
    [
        ("Hall;1/0/1\nKüche;1/0/2\nBüro;1/0/3\n", "Küche"),
        ("Küche;1/-/-\nHall;1/0/1\n", "Küche"),
        ("Hall;1/-/-\nBüro;1/2/-\nLamp;1/2/1\n", "Büro"),
        ("Hall;1/0/1;;;Tür\n", None),
    ],
)
def test_a_name_to_judge_the_encoding_by(
    tmp_path: Path, text: str, sample: str | None
) -> None:
    path = tmp_path / "in.csv"
    path.write_bytes(text.encode("cp1252"))
    assert read_group_address_file(path).sample == sample
    path.write_text(text, encoding="utf-8")
    assert read_group_address_file(path).sample is None
