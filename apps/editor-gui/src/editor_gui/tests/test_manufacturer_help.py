"""Help is obtained from user product data and opened through the shared file handler."""

from types import SimpleNamespace
from zipfile import ZipFile

import pytest

from editor_gui import os_open, web
from editor_gui.plugins.project.strings import S
from xknxeditor.app import manufacturer_help
from xknxeditor.app.plugins.project.messages import S as M


@pytest.mark.parametrize(
    "language,files,expected",
    [
        ("de-DE", ("en", "de"), "de"),
        ("en", ("en", "de"), "en"),
        ("fr", ("en", "de"), "en"),
        ("de", ("en",), "en"),
        ("en", ("de",), "de"),
    ],
)
def test_help_uses_language_and_fallback(
    tmp_path, monkeypatch, language, files, expected
):
    monkeypatch.setattr(manufacturer_help, "cache_dir", lambda: tmp_path / "cache")
    archive = tmp_path / "product.knxprod"
    names = {"en": "sample-en.chm", "de": "sample-de.chm"}
    with ZipFile(archive, "w") as content:
        for code in files:
            content.writestr(
                f"M-0008/Baggages/{names[code]}", b"sample " + code.encode()
            )
    result = manufacturer_help.extract_help((str(archive), "M-0008"), names, language)
    assert result.path is not None and result.language == expected
    assert result.path.read_bytes() == b"sample " + expected.encode()
    assert result.path.is_relative_to(tmp_path / "cache")
    assert not result.error


def test_missing_archive_baggage_and_corrupt_archive(tmp_path, monkeypatch):
    monkeypatch.setattr(manufacturer_help, "cache_dir", lambda: tmp_path / "cache")
    archive = tmp_path / "product.knxprod"
    names = {"en": "sample.chm"}
    for source in (None, (str(archive), "M-0008")):
        result = manufacturer_help.extract_help(source, names, "en")
        assert (
            result.path is None and result.error == M.MANUFACTURER_HELP_ARCHIVE_MISSING
        )
    with ZipFile(archive, "w") as content:
        content.writestr("M-0008/Baggages/unrelated.txt", b"sample")
    result = manufacturer_help.extract_help((str(archive), "M-0008"), names, "en")
    assert result.path is None and result.error == M.MANUFACTURER_HELP_FILE_MISSING
    archive.write_bytes(b"invalid archive")
    result = manufacturer_help.extract_help((str(archive), "M-0008"), names, "en")
    assert result.path is None and result.error


@pytest.mark.parametrize("browser", [False, True])
def test_panel_help_opens_file_on_desktop_or_offers_download(
    tmp_path, monkeypatch, browser
):
    from editor_gui.plugins.project.ui import gira_gateway

    path = tmp_path / "sample.chm"
    path.write_bytes(b"sample")
    offered = []
    opened = []
    monkeypatch.setattr(
        gira_gateway, "help_file", lambda *_: manufacturer_help.HelpFile(path, "en")
    )
    monkeypatch.setattr(
        web,
        "active_hub",
        SimpleNamespace(offer_file=lambda p, **kw: offered.append((p, kw)))
        if browser
        else None,
    )
    monkeypatch.setattr(
        os_open.webbrowser, "open", lambda uri: opened.append(uri) or True
    )
    panel = SimpleNamespace(project=object())
    state = SimpleNamespace(error="Previous failure")
    gira_gateway.GiraGatewayPanel._help(panel, object(), state)
    assert state.error == ""
    assert offered == ([(path, {"download": True})] if browser else [])
    assert opened == ([] if browser else [path.resolve().as_uri()])


def test_panel_reports_open_failure(tmp_path, monkeypatch):
    from editor_gui.plugins.project.ui import gira_gateway

    monkeypatch.setattr(
        gira_gateway,
        "help_file",
        lambda *_: manufacturer_help.HelpFile(tmp_path / "sample.chm", "en"),
    )
    monkeypatch.setattr(web, "active_hub", None)
    monkeypatch.setattr(os_open, "open_path", lambda _: False)
    state = SimpleNamespace(error="")
    gira_gateway.GiraGatewayPanel._help(
        SimpleNamespace(project=object()), object(), state
    )
    assert state.error == S.MANUFACTURER_HELP_OPEN_FAILED


def test_panel_reports_missing_help(monkeypatch):
    from editor_gui.plugins.project.ui import gira_gateway

    monkeypatch.setattr(
        gira_gateway,
        "help_file",
        lambda *_: manufacturer_help.HelpFile(error=M.MANUFACTURER_HELP_FILE_MISSING),
    )
    state = SimpleNamespace(error="")
    gira_gateway.GiraGatewayPanel._help(
        SimpleNamespace(project=object()), object(), state
    )
    assert state.error == M.MANUFACTURER_HELP_FILE_MISSING
