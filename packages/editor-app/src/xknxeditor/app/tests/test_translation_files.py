"""The .mo files are not in Git: they are compiled from the .po files where they are needed."""

from __future__ import annotations

import gettext
import logging
import os
import sys
from pathlib import Path

import pytest

from xknxeditor.app import translation_files

_PO = """msgid ""
msgstr ""
"Language: de\\n"
"Content-Type: text/plain; charset=UTF-8\\n"

msgid "Open"
msgstr "Öffnen"
"""


@pytest.fixture
def po(tmp_path: Path) -> Path:
    """A .po file of a package in a repository."""
    path = (
        tmp_path
        / "packages/editor-app/src/xknxeditor/app/locales/de/LC_MESSAGES/shop.po"
    )
    path.parent.mkdir(parents=True)
    path.write_text(_PO, "utf-8")
    return path


def _open(po: Path) -> str:
    with po.with_suffix(".mo").open("rb") as stream:
        return gettext.GNUTranslations(stream).gettext("Open")


def _from_checkout(monkeypatch: pytest.MonkeyPatch, module: Path) -> None:
    monkeypatch.setattr(translation_files, "__file__", str(module))


def test_a_missing_or_older_file_is_compiled(tmp_path: Path, po: Path) -> None:
    translation_files.compile_outdated(tmp_path)
    assert _open(po) == "Öffnen"
    assert sorted(path.name for path in po.parent.iterdir()) == ["shop.mo", "shop.po"]

    compiled = po.with_suffix(".mo").stat().st_mtime_ns
    translation_files.compile_outdated(tmp_path)
    assert po.with_suffix(".mo").stat().st_mtime_ns == compiled

    po.write_text(_PO.replace("Öffnen", "Aufmachen"), "utf-8")
    later = po.with_suffix(".mo").stat().st_mtime + 10
    os.utime(po, (later, later))
    translation_files.compile_outdated(tmp_path)
    assert _open(po) == "Aufmachen"


def test_a_file_with_the_same_texts_is_up_to_date_again(po: Path) -> None:
    """Else every start would compile it once more."""
    assert translation_files.compile_file(po)
    mo = po.with_suffix(".mo")
    before = mo.read_bytes()
    os.utime(mo, (0, 0))
    assert translation_files.is_outdated(po)
    assert not translation_files.compile_file(po)
    assert not translation_files.is_outdated(po)
    assert mo.read_bytes() == before
    # No time of compiling in it: two builds give the same file.
    assert b"POT-Creation-Date: 2000-01-01 00:00+0000" in before


def test_a_package_and_the_repository_have_the_same_files(
    tmp_path: Path, po: Path
) -> None:
    assert translation_files.po_files(tmp_path) == [po]
    assert translation_files.po_files(tmp_path / "packages/editor-app") == [po]


def test_an_editor_started_from_a_checkout_compiles(
    monkeypatch: pytest.MonkeyPatch, po: Path
) -> None:
    _from_checkout(monkeypatch, po.parents[3] / "translation_files.py")
    translation_files.compile_for_checkout()
    assert _open(po) == "Öffnen"


def test_an_installed_editor_compiles_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, po: Path
) -> None:
    installed = tmp_path / "lib/python3.13/site-packages/xknxeditor/app"
    _from_checkout(monkeypatch, installed / "translation_files.py")
    translation_files.compile_for_checkout()
    assert not po.with_suffix(".mo").exists()


def test_an_editor_without_babel_still_starts(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, po: Path
) -> None:
    _from_checkout(monkeypatch, po.parents[3] / "translation_files.py")
    for module in [name for name in sys.modules if name.startswith("babel")]:
        monkeypatch.delitem(sys.modules, module)
    monkeypatch.setitem(sys.modules, "babel", None)
    with caplog.at_level(logging.WARNING):
        translation_files.compile_for_checkout()
    assert "Translations not compiled" in caplog.text
    assert not po.with_suffix(".mo").exists()


def test_a_mistake_in_one_file_stops_neither_the_start_nor_the_others(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, po: Path
) -> None:
    _from_checkout(monkeypatch, po.parents[3] / "translation_files.py")
    faulty = po.with_name("faulty.po")
    faulty.write_text('msgid "a"\nmsgid_plural "b"\nmsgstr[x] "c"\n', "utf-8")
    with caplog.at_level(logging.WARNING):
        translation_files.compile_for_checkout()
    assert str(faulty) in caplog.text
    assert _open(po) == "Öffnen"
