"""What an import leaves out is told: links to group addresses that are not in the project by their
group object, and anything else by comparing the numbers in the file with those stored."""

from __future__ import annotations

import re
import zipfile
from collections.abc import Callable
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest
from sqlalchemy.orm import Session

from packages.proj.tests.project_model_fixture import (
    knxproj_fixture,
    knxproj_variant,
    with_trades_and_tree,
)
from xknxeditor.namespaces import SUPPORTED_VERSIONS
from xknxeditor.proj import export_knxproj, import_knxproj
from xknxeditor.proj.core import import_notes, knxproj_import
from xknxeditor.proj.core.import_counts import (
    BUILDING_PARTS,
    DEVICES,
    FUNCTIONS,
    GROUP_ADDRESSES,
    LINKS,
    CountDifference,
    count_in_file,
    count_stored,
)
from xknxeditor.proj.core.import_notes import (
    DIFFERENT_COUNTS,
    DROPPED_DUPLICATE_LINES,
    MISSING_LINK_ADDRESSES,
    SKIPPED_DEVICES,
    UNASSIGNED_DEVICES,
    ImportLoss,
)
from xknxeditor.proj.db import make_engine, url_for
from xknxeditor.proj.models import Project

_COUNTS = {
    DEVICES: 1,
    GROUP_ADDRESSES: 7,
    LINKS: 7,
    BUILDING_PARTS: 1,
    FUNCTIONS: 0,
}


_LAST_LINE = (
    '<Line Id="P-01D2-0_L-9" Address="{address}" Name="Other" MediumTypeRefId="MT-0" '
    'Puid="80">{devices}</Line></Area></Topology>'
)


def _device(number: int, links: str = "", *, address: int | None = 9) -> str:
    """A device with one group object linked to ``links``."""
    place = "" if address is None else f' Address="{address}"'
    return (
        f'<DeviceInstance Id="P-01D2-0_DI-{number}"{place} Name="Spare" Puid="{80 + number}" '
        'ProductRefId="M-0002_H-2CDG.20110.20121.20R0011-1_P-2CDG.20110.20121.20R0011" '
        'Hardware2ProgramRefId="M-0002_H-2CDG.20110.20121.20R0011-1_HP-A066-14-550B">'
        "<ComObjectInstanceRefs>"
        f'<ComObjectInstanceRef RefId="O-40_R-1433" Links="{links}" />'
        "</ComObjectInstanceRefs></DeviceInstance>"
    )


def _with_line(address: int, *devices: str) -> Callable[[str], str]:
    """Adds a line with ``address`` and ``devices`` to the last area."""
    line = _LAST_LINE.format(address=address, devices="".join(devices))
    return lambda text: re.sub(r"</Area>\s*</Topology>", line, text)


def _changed(source: Path, dest: Path, change: Callable[[str], str]) -> Path:
    """``source`` with ``change`` made to its ``0.xml``."""
    with zipfile.ZipFile(source) as original, zipfile.ZipFile(dest, "w") as copy:
        for name in original.namelist():
            data = original.read(name)
            if name.endswith("/0.xml"):
                text = data.decode("utf-8")
                changed = change(text)
                assert changed != text
                data = changed.encode("utf-8")
            copy.writestr(name, data)
    return dest


def _imported(source: Path) -> tuple[list[ImportLoss], dict[str, int]]:
    dest = source.with_suffix(".xknx")
    import_knxproj(source, dest)
    engine = make_engine(url_for(dest))
    try:
        with Session(engine) as session:
            notes = import_notes.loads(session.query(Project).one().import_notes)
            return notes, count_stored(session)
    finally:
        engine.dispose()


def _different(kind: str, in_file: int, stored: int) -> ImportLoss:
    return CountDifference(kind, in_file, stored).loss()


def _without_address(text: str, number: int) -> str:
    """``text`` without the group address with the id ``GA-number``."""
    return re.sub(rf'<GroupAddress Id="P-01D2-0_GA-{number}"[^>]*/>', "", text)


def _with_connectors(text: str) -> str:
    """``text`` with the links written as up to project/14, each in an element of its own."""

    def connectors(match: re.Match[str]) -> str:
        first, *others = match["links"].split()
        links = [f'<Send GroupAddressRefId="P-01D2-0_{first}" />'] + [
            f'<Receive GroupAddressRefId="P-01D2-0_{other}" />' for other in others
        ]
        return (
            f"<ComObjectInstanceRef{match['before']}{match['after']}>"
            f"<Connectors>{''.join(links)}</Connectors></ComObjectInstanceRef>"
        )

    return re.sub(
        r'<ComObjectInstanceRef(?P<before>[^>]*?) Links="(?P<links>[^"]+)"(?P<after>[^>]*?) */>',
        connectors,
        text,
    )


def _in_schema(tmp_path: Path, schema: int) -> Path:
    """The fixture as a project of ``schema`` writes links and building parts."""
    source = knxproj_variant(tmp_path / "schema.knxproj", schema=schema)
    if schema >= 20:
        return source
    if schema <= 11:
        # ETS 4 writes the name of this file with a capital letter.
        renamed = tmp_path / "ets4.knxproj"
        with (
            zipfile.ZipFile(source) as original,
            zipfile.ZipFile(renamed, "w") as copy,
        ):
            for name in original.namelist():
                copy.writestr(
                    name.replace("/project.xml", "/Project.xml"), original.read(name)
                )
        source = renamed

    def older(text: str) -> str:
        text = _with_connectors(text)
        if schema < 14:
            text = re.sub(r"<(/?)Locations\b", r"<\1Buildings", text)
            text = re.sub(r"<(/?)Space\b", r"<\1BuildingPart", text)
        return text

    return _changed(source, tmp_path / "older.knxproj", older)


@pytest.mark.parametrize("schema", sorted(map(int, SUPPORTED_VERSIONS)))
def test_nothing_is_said_about_a_whole_project(tmp_path: Path, schema: int) -> None:
    assert _imported(_in_schema(tmp_path, schema)) == ([], _COUNTS)


@pytest.mark.parametrize("schema", sorted(map(int, SUPPORTED_VERSIONS)))
def test_a_link_to_a_missing_group_address_is_named(
    tmp_path: Path, schema: int
) -> None:
    source = _changed(
        _in_schema(tmp_path, schema),
        tmp_path / "p.knxproj",
        lambda text: _without_address(text, 1),
    )
    notes, stored = _imported(source)
    assert stored == _COUNTS | {GROUP_ADDRESSES: 6, LINKS: 6}
    (note,) = notes
    assert (note.code, note.count, note.more) == (MISSING_LINK_ADDRESSES, 1, 0)
    assert note.detail == "1.1.1 / 4 Output A-X (GA-1)"


def test_the_first_group_objects_are_named_and_the_others_counted(
    tmp_path: Path,
) -> None:
    def change(text: str) -> str:
        for number in range(1, 8):
            text = _without_address(text, number)
        return _with_line(
            2, *(_device(n, "GA-1 GA-2", address=n) for n in range(2, 7))
        )(text)

    source = _changed(knxproj_fixture(), tmp_path / "p.knxproj", change)
    notes, stored = _imported(source)
    assert stored == _COUNTS | {DEVICES: 6, GROUP_ADDRESSES: 0, LINKS: 0}
    (note,) = notes
    assert (note.code, note.count, note.more) == (MISSING_LINK_ADDRESSES, 12, 2)
    assert note.detail.count(" / ") == 10
    assert "1.2.4 Spare / " in note.detail
    assert note.detail.endswith("(GA-1, GA-2)")
    assert "1.2.5" not in note.detail
    # The export repeats it, with the number of the others.
    result = export_knxproj(
        source.with_suffix(".xknx"), tmp_path / "out.knxproj", schema="23"
    )
    assert result.import_notes == notes


@pytest.mark.parametrize(
    ("text", "label"),
    [
        ("{{0:Channel A}}  Switch", "40 Channel A Switch"),
        ("{{0}} Switch", "40 Switch"),
        ("{{0}}", "40"),
    ],
)
def test_a_text_with_a_parameter_is_named_by_its_default(
    tmp_path: Path, text: str, label: str
) -> None:
    device = _device(2, "GA-99", address=2).replace(
        "<ComObjectInstanceRef ", f'<ComObjectInstanceRef Text="{text}" '
    )
    source = _changed(knxproj_fixture(), tmp_path / "p.knxproj", _with_line(2, device))
    notes, _stored = _imported(source)
    assert [note.detail for note in notes] == [f"1.2.2 Spare / {label} (GA-99)"]


def test_a_group_object_the_product_does_not_have_is_named_by_its_id(
    tmp_path: Path,
) -> None:
    device = _device(2, "GA-99", address=2).replace("O-40_R-1433", "O-9999_R-1")
    source = _changed(knxproj_fixture(), tmp_path / "p.knxproj", _with_line(2, device))
    notes, _stored = _imported(source)
    assert [note.detail for note in notes] == ["1.2.2 Spare / O-9999_R-1 (GA-99)"]


def test_only_the_missing_link_of_a_group_object_is_left_out(tmp_path: Path) -> None:
    source = _changed(
        knxproj_fixture(),
        tmp_path / "p.knxproj",
        _with_line(2, _device(2, "GA-99 GA-1", address=2)),
    )
    notes, stored = _imported(source)
    assert stored == _COUNTS | {DEVICES: 2, LINKS: 8}
    (note,) = notes
    assert (note.code, note.count) == (MISSING_LINK_ADDRESSES, 1)
    assert note.detail.startswith("1.2.2 Spare / ")
    assert note.detail.endswith(" (GA-99)")


def test_a_group_address_outside_every_group_is_counted(tmp_path: Path) -> None:
    source = _changed(
        knxproj_fixture(),
        tmp_path / "p.knxproj",
        lambda text: _without_address(text, 1).replace(
            "</GroupAddresses>",
            '<GroupAddress Id="P-01D2-0_GA-1" Address="9000" Name="Lost" /></GroupAddresses>',
        ),
    )
    notes, stored = _imported(source)
    assert stored == _COUNTS | {GROUP_ADDRESSES: 6, LINKS: 6}
    # The link is told by its own note, so its number is not.
    assert [note.code for note in notes] == [MISSING_LINK_ADDRESSES, DIFFERENT_COUNTS]
    assert notes[1] == _different(GROUP_ADDRESSES, 7, 6)


def test_building_parts_and_functions_that_are_not_read_are_counted(
    tmp_path: Path,
) -> None:
    # In a project of this schema they are in ``Locations``.
    buildings = (
        '</Locations><Buildings><BuildingPart Type="Room" Id="P-01D2-0_BP-2" Name="Hall">'
        '<Function Id="P-01D2-0_F-1" Name="Light" Type="FT-1" />'
        "</BuildingPart></Buildings>"
    )
    source = _changed(
        knxproj_fixture(),
        tmp_path / "p.knxproj",
        lambda text: text.replace("</Locations>", buildings),
    )
    assert _imported(source) == (
        [_different(BUILDING_PARTS, 2, 1), _different(FUNCTIONS, 1, 0)],
        _COUNTS,
    )


def test_a_device_without_an_id_is_counted(tmp_path: Path) -> None:
    device = _device(2, address=None).replace(' Id="P-01D2-0_DI-2"', "")
    source = _changed(knxproj_fixture(), tmp_path / "p.knxproj", _with_line(2, device))
    assert _imported(source) == ([_different(DEVICES, 2, 1)], _COUNTS)


def test_what_another_note_explains_is_not_counted_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The devices of a second line 1.1 and one that fails, with their links, also a missing one.
    source = _changed(
        knxproj_fixture(),
        tmp_path / "p.knxproj",
        lambda text: _with_line(1, _device(2, "GA-1 GA-99", address=2))(text).replace(
            "</DeviceInstance>",
            f"</DeviceInstance>{_device(3, 'GA-1 GA-98', address=3)}",
            1,
        ),
    )
    build = knxproj_import._build_device  # pyright: ignore[reportPrivateUsage]

    def fail_third(
        xdevice: knxproj_import.DeviceInstance,
        state: knxproj_import._ImportState,  # pyright: ignore[reportPrivateUsage]
    ) -> object:
        device = build(xdevice, state)
        if xdevice.address == 3:
            raise ValueError("odd")
        return device

    monkeypatch.setattr(knxproj_import, "_build_device", fail_third)
    notes, stored = _imported(source)
    assert stored == _COUNTS
    assert {note.code: note.count for note in notes} == {
        DROPPED_DUPLICATE_LINES: 1,
        SKIPPED_DEVICES: 2,
    }


def test_a_device_on_no_line_that_is_kept_as_it_is(tmp_path: Path) -> None:
    unassigned = f"<UnassignedDevices>{_device(2, 'GA-1')}</UnassignedDevices>"
    source = _changed(
        knxproj_fixture(),
        tmp_path / "p.knxproj",
        lambda text: text.replace("</Topology>", f"{unassigned}</Topology>"),
    )
    assert _imported(source) == ([ImportLoss(UNASSIGNED_DEVICES, 1)], _COUNTS)


def test_what_is_no_link_of_the_device_is_not_counted(tmp_path: Path) -> None:
    # Extra spaces, and a group object of a module the device no longer has.
    leftover = (
        '<ComObjectInstanceRef RefId="MD-1_M-1_MI-1_O-1_R-1" Links="GA-1 GA-99" />'
    )
    device = _device(2, " GA-1  GA-2 ", address=2).replace(
        "</ComObjectInstanceRefs>", f"{leftover}</ComObjectInstanceRefs>"
    )
    source = _changed(
        knxproj_fixture(),
        tmp_path / "p.knxproj",
        _with_line(2, device, _device(3, address=3)),
    )
    assert _imported(source) == ([], _COUNTS | {DEVICES: 3, LINKS: 9})


def test_the_filter_entries_of_a_line_are_no_group_addresses(tmp_path: Path) -> None:
    entries = (
        "<AdditionalGroupAddresses>"
        '<GroupAddress Address="4102" /><GroupAddress Address="99" />'
        "</AdditionalGroupAddresses>"
    )
    source = _changed(knxproj_fixture(), tmp_path / "p.knxproj", _with_line(2, entries))
    assert _imported(source) == ([], _COUNTS)


def test_the_links_of_devices_read_without_their_configuration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A device without an address, which xknxproject fails to read: it comes without its links.
    source = _changed(
        knxproj_fixture(),
        tmp_path / "p.knxproj",
        _with_line(2, _device(2, "GA-1 GA-2", address=None)),
    )
    parse = knxproj_import._ProjectParser.parse  # pyright: ignore[reportPrivateUsage]
    reads: list[bool] = []

    def parse_and_fail(self: object, language: str | None = None) -> object:
        result = parse(self, language)  # pyright: ignore[reportArgumentType]
        reads.append(True)
        if len(reads) == 1:
            raise ValueError("odd")
        return result

    monkeypatch.setattr(
        knxproj_import._ProjectParser,  # pyright: ignore[reportPrivateUsage]
        "parse",
        parse_and_fail,
    )
    assert _imported(source) == ([_different(LINKS, 9, 7)], _COUNTS | {DEVICES: 2})
    assert len(reads) == 2


def test_the_fixture_with_trades_has_no_note(tmp_path: Path) -> None:
    assert _imported(with_trades_and_tree(tmp_path)) == ([], _COUNTS | {DEVICES: 2})


def test_an_import_goes_on_when_nothing_can_be_counted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(_root: ET.Element) -> dict[str, int]:
        raise ValueError("odd")

    monkeypatch.setattr(knxproj_import, "count_in_file", fail)
    assert _imported(knxproj_variant(tmp_path / "p.knxproj")) == ([], _COUNTS)


def test_an_empty_file_has_nothing() -> None:
    assert set(count_in_file(ET.Element("KNX")).values()) == {0}


@pytest.mark.parametrize("detail", ["", "links", "links 7", "links 7 x", "a b 1 2"])
def test_another_text_is_no_difference(detail: str) -> None:
    assert CountDifference.parse(detail) is None


def test_the_note_of_a_difference_has_both_numbers() -> None:
    note = _different(LINKS, 7, 9)
    assert note == ImportLoss(DIFFERENT_COUNTS, 2, "links 7 9")
    assert CountDifference.parse(note.detail) == CountDifference(LINKS, 7, 9)
