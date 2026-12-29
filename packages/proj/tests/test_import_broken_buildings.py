"""A function that refers to a group address the project does not have, and a building part of an
unknown type, do not stop the import: only the reference or the type is lost, and a note names it."""

from __future__ import annotations

import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from sqlalchemy.orm import Session
from xknxproject.exceptions import InvalidPasswordException, UnexpectedFileContent

from packages.proj.tests.project_model_fixture import (
    knxproj_fixture,
    knxproj_variant,
    with_trades_and_tree,
)
from xknxeditor.proj import export_knxproj, import_knxproj
from xknxeditor.proj.core import import_notes, knxproj_import
from xknxeditor.proj.core.import_notes import (
    MISSING_FUNCTION_ADDRESSES,
    UNKNOWN_SPACE_TYPES,
    ImportLoss,
)
from xknxeditor.proj.db import make_engine, url_for
from xknxeditor.proj.models import Function, Project, Space

_EMPTY = b'<Space Type="Building" Id="P-01D2-0_BP-1" Name="Test2" Puid="6" />'
_DEVICE = '<DeviceInstanceRef RefId="P-01D2-0_DI-1" />'


def _ref(number: int, address: str | None) -> str:
    ref_id = "" if address is None else f' RefId="{address}"'
    return f'<GroupAddressRef Id="P-01D2-0_GF-{number}" Role="r{number}"{ref_id} />'


def _function(number: int, name: str, *refs: str) -> str:
    return (
        f'<Function Id="P-01D2-0_F-{number}" Name="{name}" Type="FT-1" Puid="{70 + number}">'
        f"{''.join(refs)}</Function>"
    )


def _space(number: int, space_type: str | None, name: str, *content: str) -> str:
    kind = "" if space_type is None else f' Type="{space_type}"'
    return (
        f'<Space{kind} Id="P-01D2-0_BP-{number}" Name="{name}" Puid="{60 + number}">'
        f"{''.join(content)}</Space>"
    )


def _with_buildings(source: Path, dest: Path, *spaces: str) -> Path:
    """``source`` with ``spaces`` in the place of its only, empty building."""
    with zipfile.ZipFile(source) as original, zipfile.ZipFile(dest, "w") as copy:
        for name in original.namelist():
            data = original.read(name)
            if name.endswith("/0.xml"):
                assert _EMPTY in data
                data = data.replace(_EMPTY, "".join(spaces).encode())
            copy.writestr(name, data)
    return dest


@dataclass
class _Imported:
    notes: list[ImportLoss]
    # The type, the parent's name and the number of devices of each building part, by its name.
    spaces: dict[str, tuple[str, str | None, int]] = field(
        default_factory=dict[str, tuple[str, str | None, int]]
    )
    # The building part and the roles and raw group addresses of each function, by its name.
    functions: dict[str, tuple[str, list[tuple[str, int]]]] = field(
        default_factory=dict[str, tuple[str, list[tuple[str, int]]]]
    )


def _imported(source: Path) -> _Imported:
    dest = source.with_suffix(".xknx")
    import_knxproj(source, dest)
    engine = make_engine(url_for(dest))
    try:
        with Session(engine) as session:
            notes = import_notes.loads(session.query(Project).one().import_notes)
            result = _Imported(notes)
            for space in session.query(Space):
                result.spaces[space.name] = (
                    space.space_type,
                    space.parent.name if space.parent is not None else None,
                    len(space.devices),
                )
            for function in session.query(Function):
                result.functions[function.name] = (
                    function.space.name,
                    [
                        (link.role, link.group_address.address)
                        for link in function.group_addresses
                    ],
                )
            return result
    finally:
        engine.dispose()


def test_only_the_missing_group_address_of_a_function_is_left_out(
    tmp_path: Path,
) -> None:
    source = _with_buildings(
        knxproj_fixture(),
        tmp_path / "p.knxproj",
        _space(
            1,
            "Room",
            "Hall",
            _DEVICE,
            _function(
                1,
                "Light",
                _ref(1, "P-01D2-0_GA-1"),
                _ref(2, "P-01D2-0_GA-99"),
                _ref(3, "P-01D2-0_GA-2"),
            ),
        ),
    )
    result = _imported(source)
    assert result.spaces == {"Hall": ("Room", None, 1)}
    assert result.functions == {"Light": ("Hall", [("r1", 4102), ("r3", 2053)])}
    assert result.notes == [
        ImportLoss(MISSING_FUNCTION_ADDRESSES, 1, "Hall / Light (GA-99)")
    ]


def test_a_part_of_an_unknown_type_becomes_a_general_one(tmp_path: Path) -> None:
    source = _with_buildings(
        with_trades_and_tree(tmp_path),
        tmp_path / "p.knxproj",
        _space(
            1,
            "Building",
            "House",
            _space(
                2,
                "UnknownPartType",
                "Annex",
                '<DeviceInstanceRef RefId="P-01D2-0_DI-2" />',
                _space(3, "Room", "Hall", _DEVICE),
                _function(1, "Light", _ref(1, "P-01D2-0_GA-1")),
            ),
        ),
    )
    result = _imported(source)
    assert result.spaces == {
        "House": ("Building", None, 0),
        "Annex": ("BuildingPart", "House", 1),
        "Hall": ("Room", "Annex", 1),
    }
    assert result.functions == {"Light": ("Annex", [("r1", 4102)])}
    assert result.notes == [
        ImportLoss(UNKNOWN_SPACE_TYPES, 1, "Annex (UnknownPartType)")
    ]


# The devices without an individual address fail to be read in one case: everything is read a
# second time then, and each place is named once all the same.
@pytest.mark.parametrize("twice", [False, True])
def test_every_place_is_named_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, twice: bool
) -> None:
    source = _with_buildings(
        knxproj_fixture(),
        tmp_path / "p.knxproj",
        _space(
            1,
            "Pool",
            "Garden",
            _space(
                2,
                None,
                "Shed",
                _function(
                    1, "Pump", _ref(1, "P-01D2-0_GA-98"), _ref(2, "P-01D2-0_GA-99")
                ),
            ),
            # Without a reference at all, and one that is no id of a project.
            _function(2, "", _ref(3, None), _ref(4, "odd"), _ref(5, "P-01D2-0_GA-7")),
        ),
        _space(3, "Room", "Hall", _function(3, "Light", _ref(6, "P-01D2-0_GA-98"))),
    )
    reads: list[bool] = []
    if twice:
        parse = knxproj_import._ProjectParser.parse  # pyright: ignore[reportPrivateUsage]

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
        # A device without an address was there.
        with_addressless = tmp_path / "addressless.knxproj"
        with (
            zipfile.ZipFile(source) as original,
            zipfile.ZipFile(with_addressless, "w") as copy,
        ):
            for name in original.namelist():
                data = original.read(name)
                if name.endswith("/0.xml"):
                    changed = data.replace(
                        b"</Line>",
                        b'<DeviceInstance Id="P-01D2-0_DI-9" Puid="99" /></Line>',
                        1,
                    )
                    assert changed != data
                    data = changed
                copy.writestr(name, data)
        source = with_addressless
    result = _imported(source)
    assert len(reads) == (2 if twice else 0)
    assert result.spaces["Garden"] == ("BuildingPart", None, 0)
    assert result.spaces["Shed"] == ("BuildingPart", "Garden", 0)
    assert result.functions == {
        "Pump": ("Shed", []),
        "": ("Garden", [("r5", 2048)]),
        "Light": ("Hall", []),
    }
    assert [note for note in result.notes if "device" not in note.code] == [
        ImportLoss(
            MISSING_FUNCTION_ADDRESSES,
            3,
            "Garden / F-2 (P-01D2-0_GF-3, odd), Shed / Pump (GA-98, GA-99), "
            "Hall / Light (GA-98)",
        ),
        ImportLoss(UNKNOWN_SPACE_TYPES, 2, "Garden (Pool), Shed"),
    ]


def test_buildings_without_such_places_get_no_note(tmp_path: Path) -> None:
    source = _with_buildings(
        knxproj_fixture(),
        tmp_path / "p.knxproj",
        _space(
            1,
            "Building",
            "House",
            _space(
                2,
                "Room",
                "Hall",
                _DEVICE,
                _function(
                    1, "Light", _ref(1, "P-01D2-0_GA-1"), _ref(2, "P-01D2-0_GA-7")
                ),
            ),
        ),
    )
    result = _imported(source)
    assert result.notes == []
    assert result.spaces == {
        "House": ("Building", None, 0),
        "Hall": ("Room", "House", 1),
    }
    assert result.functions == {"Light": ("Hall", [("r1", 4102), ("r2", 2048)])}


def test_what_was_imported_can_be_exported_and_imported_again(tmp_path: Path) -> None:
    source = _with_buildings(
        knxproj_fixture(),
        tmp_path / "p.knxproj",
        _space(
            1,
            "Pool",
            "Garden",
            _function(1, "Pump", _ref(1, "P-01D2-0_GA-99"), _ref(2, "P-01D2-0_GA-1")),
        ),
    )
    first = _imported(source)
    exported = tmp_path / "out.knxproj"
    result = export_knxproj(source.with_suffix(".xknx"), exported, schema="23")
    assert result.import_notes == first.notes
    again = _imported(exported)
    assert again.notes == []
    assert again.spaces == first.spaces == {"Garden": ("BuildingPart", None, 0)}
    # The export writes a role of its own.
    ((space, [(_role, address)]),) = again.functions.values()
    assert (space, address) == ("Garden", 4102)


def test_a_damaged_archive_and_a_wrong_password_are_told_as_before(
    tmp_path: Path,
) -> None:
    broken = _space(
        1, "Pool", "Garden", _function(1, "Pump", _ref(1, "P-01D2-0_GA-99"))
    )
    cut = _with_buildings(knxproj_fixture(), tmp_path / "cut.knxproj", broken[:-9])
    with pytest.raises(UnexpectedFileContent, match="damaged or incomplete"):
        import_knxproj(cut, tmp_path / "cut.xknx")
    protected = knxproj_variant(tmp_path / "protected.knxproj", password="secret")
    for password in (None, "wrong"):
        with pytest.raises(InvalidPasswordException):
            import_knxproj(protected, tmp_path / "p.xknx", password=password)
