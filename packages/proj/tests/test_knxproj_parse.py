"""What the ``.knxproj`` import takes from xknxproject's parser: the loaded project, not the
project data built from it, and the devices without an address where they can be read."""

from collections.abc import Callable
from pathlib import Path
from zipfile import ZipFile

import pytest
from sqlalchemy.orm import Session
from xknxproject.xml import XMLParser

from xknxeditor.proj import import_knxproj
from xknxeditor.proj.db import make_engine, url_for
from xknxeditor.proj.models import Device, GroupAddress, GroupRange

_SOURCE = Path(__file__).parent / "fixtures" / "xknx_test_project_no_password.knxproj"
_PROJECT = "P-01D2/0.xml"
_APPLICATION = "M-0002/M-0002_A-A066-14-550B.xml"


def _archive(
    path: Path, edit: Callable[[bytes], bytes], *, without: str | None = None
) -> Path:
    """The bundled project with ``edit`` applied to its ``0.xml``, ``without`` left out."""
    with ZipFile(_SOURCE) as source, ZipFile(path, "w") as archive:
        assert without is None or without in source.namelist()
        for member in source.infolist():
            if member.filename == without:
                continue
            body = source.read(member)
            if member.filename == _PROJECT:
                edited = edit(body)
                assert edited != body
                body = edited
            archive.writestr(member, body)
    return path


def test_the_project_data_of_xknxproject_is_not_built(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The import does not use it, and building it takes time with the square of the project size.
    built: list[XMLParser] = []

    def build(self: XMLParser) -> dict[str, object]:
        built.append(self)
        return {}

    monkeypatch.setattr(XMLParser, "_transform", build)
    dest = tmp_path / "p.xknx"
    import_knxproj(_SOURCE, dest)
    assert built == []
    with Session(make_engine(url_for(dest))) as session:
        assert session.query(Device).count() == 1
        assert session.query(GroupAddress).count() == 7


@pytest.mark.parametrize(
    "comment",
    [
        # A byte the code page does not have, and a character set Python does not know.
        r"{\rtf1\ansi\ansicpg1252 \'81}",
        r"{\rtf1{\fonttbl{\f0\fcharset78 Osaka;}}\f0 \'88\'c0}",
    ],
)
def test_a_comment_xknxproject_cannot_read_does_not_stop_the_import(
    tmp_path: Path, comment: str
) -> None:
    attribute = f' Comment="{comment}" '.encode()

    def add_comments(body: bytes) -> bytes:
        body = body.replace(b"<GroupAddress ", b"<GroupAddress" + attribute, 1)
        return body.replace(b"<GroupRange ", b"<GroupRange" + attribute, 1)

    source = _archive(tmp_path / "comment.knxproj", add_comments)
    dest = tmp_path / "p.xknx"
    import_knxproj(source, dest)
    with Session(make_engine(url_for(dest))) as session:
        addresses = [a.comment for a in session.query(GroupAddress) if a.comment]
        ranges = [r.comment for r in session.query(GroupRange) if r.comment]
    assert addresses == [comment]
    assert ranges == [comment]


@pytest.mark.parametrize("readable", [True, False])
def test_a_device_without_an_address_is_imported_even_when_it_cannot_be_read(
    tmp_path: Path, caplog: pytest.LogCaptureFixture, readable: bool
) -> None:
    # Without its application the parser fails on the device: a second attempt leaves the device
    # out, which then comes from the raw XML.
    source = _archive(
        tmp_path / "unaddressed.knxproj",
        lambda body: body.replace(
            b' Id="P-01D2-0_DI-1" Address="1"', b' Id="P-01D2-0_DI-1"'
        ),
        without=None if readable else _APPLICATION,
    )
    dest = tmp_path / "p.xknx"
    import_knxproj(source, dest)
    fell_back = "could not read the devices without individual address" in caplog.text
    assert fell_back is not readable
    with Session(make_engine(url_for(dest))) as session:
        (device,) = session.query(Device).all()
        assert device.address is None
        assert device.order_number == "2CDG 110 121 R0011"
        assert session.query(GroupAddress).count() == 7
