"""Older programs name their help and icon files by path, those of schema 20 on by id. A path left in
data of a newer schema makes the whole exported archive unreadable."""

from __future__ import annotations

import pytest

from xknxeditor.proj.core.file_references import current_file_references
from xknxeditor.proj.core.knxproj_export import (
    _heal_extra_files,  # pyright: ignore[reportPrivateUsage]
)
from xknxeditor.proj.core.packed_members import PackedMembers

_MID = "M-00FA"
_APP = f"{_MID}/{_MID}_A-0011-01-0000.xml"
_ICONS = f"{_MID}_BG-Panel.5F1-icons.2Ezip"
_MANUAL = f"{_MID}_BG--manual.2Echm"


def _knx(schema: str, body: str) -> bytes:
    return f'<KNX xmlns="http://knx.org/xml/project/{schema}">{body}</KNX>'.encode()


def _listing(schema: str = "14") -> bytes:
    return _knx(
        schema,
        f'<Baggages><Baggage TargetPath="Panel_1" Name="icons.zip" Id="{_ICONS}" />'
        f'<Baggage TargetPath="" Name="manual.chm" Id="{_MANUAL}" /></Baggages>',
    )


def _program(attributes: str = "", translation: str = "", schema: str = "14") -> bytes:
    return _knx(
        schema,
        f'<ApplicationProgram Id="A" Name="a > b"{attributes} DefaultLanguage="de">'
        "<Static /></ApplicationProgram>"
        f'<Translation AttributeName="Name" Text="HelpFile" />{translation}',
    )


def _translation(text: str, name: str = "HelpFile") -> str:
    return f'<Translation AttributeName="{name}" Text="{text}" />'


def test_a_path_without_a_listed_file_is_left_out() -> None:
    data = _program(
        r' HelpFile="6\info\berker.hlp"', _translation(r"6\info\berker.hlp")
    )
    assert current_file_references(data, _listing) == _program("", _translation(""))
    assert current_file_references(data, bytes) == _program("", _translation(""))
    assert current_file_references(data, lambda: b"<KNX") == (
        _program("", _translation(""))
    )


@pytest.mark.parametrize("path", [r"Panel_1\icons.zip", r"panel_1\Icons.ZIP"])
def test_the_path_of_a_listed_file_becomes_its_id(path: str) -> None:
    data = _program(
        f' HelpFile="manual.chm" ContextHelpFile="{path}" IconFile="{path}"',
        _translation("manual.chm") + _translation(path, "ContextHelpFile"),
    )
    assert current_file_references(data, _listing) == _program(
        f' HelpFile="{_MANUAL}" ContextHelpFile="{_ICONS}" IconFile="{_ICONS}"',
        _translation(_MANUAL) + _translation(_ICONS, "ContextHelpFile"),
    )


def test_a_translation_with_its_text_first_is_converted() -> None:
    data = _program(translation='<Translation Text="a.hlp" AttributeName="HelpFile"/>')
    assert current_file_references(data, _listing) == _program(
        translation='<Translation Text="" AttributeName="HelpFile"/>'
    )


@pytest.mark.parametrize(
    "data",
    [
        _program(),
        _program(' HelpFile=""', _translation("")),
        _program(f' IconFile="{_ICONS}"', _translation(_MANUAL)),
        # Only looks like one of the attributes.
        _program(""" Info='x HelpFile="a.hlp"'"""),
        _knx("14", r'<Parameter HelpFile="6\info\berker.hlp" />'),
    ],
)
def test_data_without_a_path_stays_and_needs_no_listing(data: bytes) -> None:
    def unread() -> bytes:
        raise AssertionError("the listing was read")

    assert current_file_references(data, unread) is data


def _exported(schema: str, source: str, target: str) -> bytes:
    members = PackedMembers(
        {
            _APP: _program(
                r' HelpFile="6\info\berker.hlp" IconFile="Panel_1\icons.zip"',
                schema=source,
            ),
            f"{_MID}/Baggages.xml": _listing(schema),
        }
    )
    _heal_extra_files(members, target, lambda: None)
    return members[_APP]


@pytest.mark.parametrize("target", ["20", "22", "23"])
@pytest.mark.parametrize("source", ["11", "13", "14"])
def test_an_export_has_ids_from_schema_20_on(source: str, target: str) -> None:
    expected = _program(f' IconFile="{_ICONS}"', schema=target)
    assert _exported(source, source, target) == expected
    # Earlier exports of this editor had the paths: a project imported from one holds such data.
    assert _exported(target, target, target) == expected


def test_an_export_of_schema_14_keeps_the_paths() -> None:
    assert _exported("14", "14", "14") == _program(
        r' HelpFile="6\info\berker.hlp" IconFile="Panel_1\icons.zip"'
    )


def test_a_path_is_left_out_without_a_listing() -> None:
    members = PackedMembers({_APP: _program(r' HelpFile="6\info\berker.hlp"')})
    _heal_extra_files(members, "23", lambda: None)
    assert members[_APP] == _program(schema="23")
