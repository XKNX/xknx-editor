"""Characters XML cannot hold: an export leaves them out of the texts and names them, and never
reports success for a file that cannot be read again."""

from __future__ import annotations

import logging
import zipfile
from pathlib import Path
from typing import Any
from xml.etree import ElementTree as ET

import pytest
from sqlalchemy.orm import Session

from packages.proj.tests.named_elements_support import _TEXTS, _imported, _set
from packages.proj.tests.project_store_serialize_support import (
    INSTALLER_GUID,
    PID,
    _project,
    _session,
)
from xknxeditor.proj import ProjectService, export_knxproj, import_knxproj
from xknxeditor.proj.core.control_characters import UnwritableText
from xknxeditor.proj.core.ga_export import (
    GaCsvNoAddresses,
    read_ga_csv,
    read_ga_export,
    write_ga_export,
)
from xknxeditor.proj.core.knxproj_signing import verify_directory_signature
from xknxeditor.proj.core.project_secrets import ProjectCipher
from xknxeditor.proj.core.project_store_serialize import write_project_store
from xknxeditor.proj.db import make_engine, url_for
from xknxeditor.proj.models import (
    Device,
    GroupAddress,
    Installation,
    Parameter,
    Project,
)

_CHARACTERS = ["\x00", "\x0b", "\x1f", "\ufffe"]


def _column(path: Path, model: Any, column: str) -> list[Any]:
    with Session(make_engine(url_for(path))) as session:
        return [getattr(row, column) for row in session.query(model).all()]


@pytest.mark.parametrize("character", _CHARACTERS)
def test_each_text_can_be_read_again_and_is_named(
    tmp_path: Path, character: str
) -> None:
    path = _imported(tmp_path)
    texts = [
        *_TEXTS,
        ("description", Device, "description"),
        ("description", GroupAddress, "description"),
        ("comment", Device, "comment"),
        ("comment", Project, "comment"),
        ("name", Project, "name"),
    ]
    written: list[str] = []
    for number, (_kind, model, column) in enumerate(texts):
        _set(path, model, column, f"Text{character}{number}")
        written.append(f"Text {number}")
    dest = tmp_path / "out.knxproj"

    result = export_knxproj(path, dest, schema="23")

    # Every one the file has (the import does not keep them all).
    assert {text.text for text in result.cleaned_texts} == set(written)
    assert result.project_name == f"Text{character}{len(texts) - 1}"
    again = tmp_path / "again.xknx"
    import_knxproj(dest, again)
    assert _column(again, GroupAddress, "description")[0].startswith("Text ")
    assert _column(again, Device, "name")[0].startswith("Text ")
    assert _column(again, Project, "name") == [written[-1]]


def test_the_signature_fits_the_content_written(tmp_path: Path) -> None:
    path = _imported(tmp_path)
    _set(path, GroupAddress, "name", "Licht\x0bKüche")
    dest = tmp_path / "out.knxproj"
    export_knxproj(path, dest)
    with zipfile.ZipFile(dest) as archive:
        signature = next(
            n
            for n in archive.namelist()
            if n.startswith("P-") and n.endswith(".signature")
        )
        folder = signature.removesuffix(".signature") + "/"
        files = {
            name.removeprefix(folder): archive.read(name)
            for name in archive.namelist()
            if name.startswith(folder)
        }
        assert b'"Licht K\xc3\xbcche"' in files["0.xml"]
        assert verify_directory_signature(files, archive.read(signature))


def test_line_breaks_and_tabs_stay(tmp_path: Path) -> None:
    path = _imported(tmp_path)
    text = "one\ttwo\nthree\r\nfour"
    _set(path, Device, "comment", text)
    _set(path, GroupAddress, "description", text)
    dest = tmp_path / "out.knxproj"
    result = export_knxproj(path, dest)
    assert result.cleaned_texts == []
    again = tmp_path / "again.xknx"
    import_knxproj(dest, again)
    assert text in _column(again, Device, "comment")
    assert text in _column(again, GroupAddress, "description")


def test_an_export_without_such_characters_is_written_as_it_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def unexpected(_root: object) -> None:
        raise AssertionError("searched a tree that has none")

    monkeypatch.setattr(
        "xknxeditor.proj.core.control_characters.invalid_xml_attributes", unexpected
    )
    with caplog.at_level(logging.INFO):
        result = export_knxproj(_imported(tmp_path), tmp_path / "out.knxproj")
    assert result.cleaned_texts == []
    assert not [m for m in caplog.messages if "control characters" in m]


@pytest.mark.parametrize("character", _CHARACTERS)
def test_a_parameter_value_is_not_changed_but_named(
    tmp_path: Path, character: str
) -> None:
    path = _imported(tmp_path)
    device = _set(path, Device, "name", "Display")
    value = f"Hello{character}World"
    with Session(make_engine(url_for(path))) as session:
        session.add_all(
            Parameter(device_id=device, ref_id=f"M-0001_A-1_P-{n}_R-{n}", value=value)
            for n in range(1, 8)
        )
        session.commit()
    dest = tmp_path / "out.knxproj"
    dest.write_bytes(b"the file before")

    with pytest.raises(UnwritableText) as raised:
        export_knxproj(path, dest)

    assert dest.read_bytes() == b"the file before"
    assert [v.device_id for v in raised.value.values] == [device] * 7
    assert raised.value.values[0].value == value
    message = str(raised.value)
    assert 'Display: "Hello World"' in message
    assert "and 2 more" in message
    # The address tells devices of the same name apart.
    assert raised.value.values[0].device[0].isdigit()


def test_a_key_is_not_changed(tmp_path: Path) -> None:
    path = _imported(tmp_path)
    _set(path, GroupAddress, "security_mode", "On")
    _set(path, GroupAddress, "security_key", "secret\x0bkey")
    with pytest.raises(UnwritableText) as raised:
        export_knxproj(path, tmp_path / "out.knxproj")
    assert "secret" not in str(raised.value)
    assert not (tmp_path / "out.knxproj").exists()


def test_a_decrypted_secret_is_checked_too(tmp_path: Path) -> None:
    path = _imported(tmp_path)
    svc = ProjectService()
    pid = svc.open(path)
    svc.set_project_password(pid, "Password-1")
    svc.close(pid)
    with Session(make_engine(url_for(path))) as session:
        project = session.query(Project).one()
        assert project.password_salt
        cipher = ProjectCipher.derive("Password-1", project.password_salt)
        address = session.query(GroupAddress).first()
        assert address is not None
        address.security_mode = "On"
        address.security_key = cipher.seal_attribute("secret\x0bkey")
        session.commit()
    with pytest.raises(UnwritableText):
        export_knxproj(path, tmp_path / "out.knxproj", password="Password-1")


def test_the_project_store_has_clean_texts_too(tmp_path: Path) -> None:
    with _session() as session:
        project, installation = _project(session)
        device = session.query(Device).one()
        device.name = "Taster\x0bKüche"
        store = tmp_path / PID
        built = write_project_store(store, project, installation, INSTALLER_GUID)
        assert [text.text for text in built.cleaned_texts] == ["Taster Küche"]
        for data in built.streams.values():
            if data:
                ET.fromstring(data.decode("utf-8-sig"))

        device.parameters[0].value = "a\x00b"
        session.flush()
        before = {p: p.read_bytes() for p in store.rglob("*") if p.is_file()}
        with pytest.raises(UnwritableText) as raised:
            write_project_store(store, project, installation, INSTALLER_GUID)
        assert [value.device for value in raised.value.values] == ["1.1.1 Taster Küche"]
        assert {p: p.read_bytes() for p in store.rglob("*") if p.is_file()} == before


def test_a_device_on_no_line_is_named_without_an_address(tmp_path: Path) -> None:
    with _session() as session:
        project, installation = _project(session)
        device = Device(name="Loose", product_ref_id="M-0083_H-1_P-X")
        device.parameters = [Parameter(ref_id="M-0083_A-1_P-1_R-1", value="\x01")]
        session.add(device)
        session.flush()
        session.query(Parameter).filter(Parameter.device_id != device.id).update(
            {Parameter.value: "\x02"}
        )
        session.expire_all()
        with pytest.raises(UnwritableText) as raised:
            write_project_store(tmp_path / PID, project, installation, INSTALLER_GUID)
        assert "Loose" in [value.device for value in raised.value.values]


def test_the_xml_of_the_group_addresses(tmp_path: Path) -> None:
    path = tmp_path / "p.xknx"
    svc = ProjectService()
    pid = svc.create(path, "P-0C01")
    svc.create_group_address(pid, 0, 2049, "Licht\x0bKüche")
    svc.create_group_address(pid, 0, 2050, "Tab\there")
    svc.close(pid)
    dest = tmp_path / "ga.xml"
    cleaned: list[Any] = []
    assert write_ga_export(path, dest, cleaned) == 2
    assert [(t.element, t.attribute, t.text) for t in cleaned] == [
        ("GroupAddress", "Name", "Licht Küche")
    ]
    names = [a.name for a in read_ga_export(dest).addresses]
    assert names == ["Licht Küche", "Tab\there"]
    # Also for a caller that does not ask.
    assert write_ga_export(path, dest) == 2


def test_a_csv_brings_none_into_the_project(tmp_path: Path) -> None:
    path = tmp_path / "ga.csv"
    # In the first cell of the file: the separator is found all the same.
    path.write_text(
        '"Licht\x0bKüche";"1/1/1";"";"";"\x1fHell\ufffe";"";"Auto"\n'
        '"Flur";"1/1/2";"";"";"";"";"Auto"\n',
        encoding="utf-8",
    )
    first, second = read_ga_csv(path).addresses
    assert (first.address, first.name, first.description) == (
        2305,
        "Licht Küche",
        "Hell",
    )
    assert second.name == "Flur"


def test_a_csv_with_a_nul_is_refused(tmp_path: Path) -> None:
    path = tmp_path / "ga.csv"
    path.write_bytes(b'"Licht\x00";"1/1/1";"";"";"";"";"Auto"\n')
    with pytest.raises(GaCsvNoAddresses):
        read_ga_csv(path)


def test_a_long_text_is_shown_shortened(tmp_path: Path) -> None:
    path = _imported(tmp_path)
    _set(path, Installation, "name", "x\x0b" + "y" * 60)
    (text,) = export_knxproj(path, tmp_path / "out.knxproj").cleaned_texts
    assert str(text) == "x " + "y" * 38 + "…"
