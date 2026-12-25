"""An import that has to leave out whole parts of an archive says so: a schema newer than the editor
knows, and installations in files of their own next to ``0.xml``."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.orm import Session
from xknxproject.zip.extractor import extract

from packages.proj.tests.project_model_fixture import (
    knxproj_variant,
    with_trades_and_tree,
)
from xknxeditor.namespaces import SUPPORTED_VERSIONS
from xknxeditor.proj import ProjectService, export_knxproj, import_knxproj
from xknxeditor.proj.core import import_notes, knxproj_import
from xknxeditor.proj.core.import_notes import (
    INCOMPLETE_DEVICES,
    MULTIPLE_INSTALLATIONS,
    NEWER_PRODUCT_SCHEMA,
    NEWER_PROJECT_SCHEMA,
    NEWEST_SCHEMA,
    SKIPPED_DEVICES,
    SKIPPED_INSTALLATIONS,
    UNREADABLE_PRODUCTS,
    ImportLoss,
)
from xknxeditor.proj.core.knxproj_import import (
    _detect_missing_data,  # pyright: ignore[reportPrivateUsage]
)
from xknxeditor.proj.db import make_engine, url_for
from xknxeditor.proj.models import Device, GroupAddress, Project

_NEWER = NEWEST_SCHEMA + 1


def _imported(source: Path, password: str | None = None) -> list[ImportLoss]:
    """The notes stored in the project ``source`` is imported into; its devices and group
    addresses are there all the same."""
    dest = source.with_suffix(".xknx")
    import_knxproj(source, dest, password=password)
    engine = make_engine(url_for(dest))
    try:
        with Session(engine) as session:
            assert session.query(Device).count() == 1
            assert session.query(GroupAddress).count() == 7
            return import_notes.loads(session.query(Project).one().import_notes)
    finally:
        engine.dispose()


@pytest.mark.parametrize("password", [None, "secret"])
def test_a_project_in_a_newer_schema(tmp_path: Path, password: str | None) -> None:
    source = knxproj_variant(tmp_path / "p.knxproj", schema=_NEWER, password=password)
    # The master data, the hardware and the application program.
    assert _imported(source, password) == [
        ImportLoss(NEWER_PROJECT_SCHEMA, 1, str(_NEWER)),
        ImportLoss(NEWER_PRODUCT_SCHEMA, 3, str(_NEWER)),
    ]


@pytest.mark.parametrize(
    ("changed", "codes"),
    [
        (lambda name: name.startswith("P-"), [NEWER_PROJECT_SCHEMA]),
        # The catalog needs the master data for the products.
        (
            lambda name: name == "knx_master.xml",
            [NEWER_PROJECT_SCHEMA, NEWER_PRODUCT_SCHEMA],
        ),
        (lambda name: name.endswith("/Hardware.xml"), [NEWER_PRODUCT_SCHEMA]),
        (lambda name: "_A-" in name, [NEWER_PRODUCT_SCHEMA]),
    ],
    ids=["project", "master data", "hardware", "application"],
)
def test_only_some_files_in_a_newer_schema(
    tmp_path: Path, changed: Callable[[str], bool], codes: list[str]
) -> None:
    source = knxproj_variant(tmp_path / "p.knxproj", schema=_NEWER, changed=changed)
    assert _imported(source) == [ImportLoss(code, 1, str(_NEWER)) for code in codes]


@pytest.mark.parametrize("schema", sorted(map(int, SUPPORTED_VERSIONS)))
@pytest.mark.parametrize("password", [None, "secret"])
def test_nothing_is_missing_in_a_known_schema(
    tmp_path: Path, schema: int, password: str | None
) -> None:
    source = knxproj_variant(tmp_path / "p.knxproj", schema=schema, password=password)
    with extract(source, password) as contents:
        assert _detect_missing_data(contents) == []


@pytest.mark.parametrize("password", [None, "secret"])
def test_installations_in_files_of_their_own(
    tmp_path: Path, password: str | None
) -> None:
    source = knxproj_variant(
        tmp_path / "p.knxproj",
        installations=["10.xml", "2.xml", "notes.xml"],
        password=password,
    )
    notes = _imported(source, password)
    assert notes == [ImportLoss(SKIPPED_INSTALLATIONS, 2, "2.xml, 10.xml")]
    # They are not combined with the first one.
    assert MULTIPLE_INSTALLATIONS not in {note.code for note in notes}


def test_the_export_repeats_what_was_missing(tmp_path: Path) -> None:
    source = knxproj_variant(
        tmp_path / "p.knxproj", schema=_NEWER, installations=["1.xml"]
    )
    notes = _imported(source)
    assert {note.code for note in notes} == {
        NEWER_PROJECT_SCHEMA,
        NEWER_PRODUCT_SCHEMA,
        SKIPPED_INSTALLATIONS,
    }
    result = export_knxproj(
        source.with_suffix(".xknx"), tmp_path / "out.knxproj", schema="23"
    )
    assert result.import_notes == notes


def test_a_note_is_added_to_those_of_the_import(tmp_path: Path) -> None:
    source = knxproj_variant(tmp_path / "p.knxproj", installations=["1.xml"])
    (first,) = _imported(source)
    added = ImportLoss(UNREADABLE_PRODUCTS, 1, "Dimmer (1.1.1)")
    service = ProjectService()
    pid = service.open(source.with_suffix(".xknx"))
    service.add_import_note(pid, added)
    service.close(pid)
    pid = service.open(source.with_suffix(".xknx"))
    try:
        assert import_notes.loads(service.project(pid).import_notes) == [first, added]
    finally:
        service.close(pid)


def _device_notes(source: Path) -> tuple[list[int | None], list[ImportLoss]]:
    """The addresses of the devices in the project ``source`` is imported into, and its notes."""
    dest = source.with_suffix(".xknx")
    import_knxproj(source, dest)
    engine = make_engine(url_for(dest))
    try:
        with Session(engine) as session:
            devices = [device.address for device in session.query(Device)]
            return devices, import_notes.loads(
                session.query(Project).one().import_notes
            )
    finally:
        engine.dispose()


def test_a_device_that_cannot_be_read_is_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = with_trades_and_tree(tmp_path)
    build = knxproj_import._build_device  # pyright: ignore[reportPrivateUsage]

    def fail(device: Any, state: Any) -> Device:
        if device.identifier.endswith("DI-2"):
            raise ValueError("odd")
        return build(device, state)

    monkeypatch.setattr(knxproj_import, "_build_device", fail)
    devices, notes = _device_notes(source)
    assert devices == [1]
    assert notes == [ImportLoss(SKIPPED_DEVICES, 1, "1.1.2")]


def test_every_device_without_some_of_its_data_is_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_args: object) -> None:
        raise ValueError("odd")

    monkeypatch.setattr(knxproj_import, "_read_one_device_extras", fail)
    devices, notes = _device_notes(with_trades_and_tree(tmp_path))
    assert devices == [1, 2]
    assert notes == [ImportLoss(INCOMPLETE_DEVICES, 2, "1.1.1, 1.1.2")]


def test_a_device_that_is_missing_is_not_called_incomplete_too(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_args: object) -> None:
        raise ValueError("odd")

    monkeypatch.setattr(knxproj_import, "_read_one_device_extras", fail)
    monkeypatch.setattr(knxproj_import, "_build_device", fail)
    devices, notes = _device_notes(with_trades_and_tree(tmp_path))
    assert devices == []
    assert notes == [ImportLoss(SKIPPED_DEVICES, 2, "1.1.1, 1.1.2")]


@pytest.mark.parametrize(
    ("protected_with", "password", "readable"),
    [
        (None, None, True),
        ("secret", "secret", True),
        ("secret", "wrong", False),
        ("secret", None, False),
    ],
)
def test_an_archive_is_readable_with_its_password(
    tmp_path: Path, protected_with: str | None, password: str | None, readable: bool
) -> None:
    source = knxproj_variant(tmp_path / "p.knxproj", password=protected_with)
    assert knxproj_import.is_readable(source, password) is readable


def test_what_is_no_archive_is_not_readable(tmp_path: Path) -> None:
    (tmp_path / "p.knxproj").write_bytes(b"no archive")
    assert not knxproj_import.is_readable(tmp_path / "p.knxproj", None)
    assert not knxproj_import.is_readable(tmp_path / "missing.knxproj", None)
