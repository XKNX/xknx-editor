"""Help is obtained from user product data and opened through the shared file handler."""

from types import SimpleNamespace
from zipfile import ZipFile

import pytest
from imgui_bundle import imgui

from editor_gui import os_open, web
from editor_gui.plugins.project.strings import S
from xknxeditor.app import manufacturer_help
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.tests.full_disk_support import fill_disk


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


def test_help_file_is_written_only_when_it_has_other_content(tmp_path, monkeypatch):
    monkeypatch.setattr(manufacturer_help, "cache_dir", lambda: tmp_path / "cache")
    archive = tmp_path / "product.knxprod"
    help_text = b"a page of the help " * 100
    with ZipFile(archive, "w") as content:
        content.writestr("M-0008/Baggages/sample.chm", help_text)
    source, names = (str(archive), "M-0008"), {"en": "sample.chm"}

    with monkeypatch.context() as patch:
        fill_disk(patch)
        failed = manufacturer_help.extract_help(source, names, "en")
    assert failed.path is None and "disk full" in failed.error
    assert not [f for f in (tmp_path / "cache").rglob("*") if f.is_file()]

    path = manufacturer_help.extract_help(source, names, "en").path
    assert path is not None and path.read_bytes() == help_text
    with monkeypatch.context() as patch:
        # As one a program has open on Windows: writing it again would fail.
        written = fill_disk(patch)
        again = manufacturer_help.extract_help(source, names, "en")
    assert again.path == path and not again.error and not written

    path.write_bytes(help_text[:50])
    assert manufacturer_help.extract_help(source, names, "en").path == path
    assert path.read_bytes() == help_text


def _panel(monkeypatch, path):
    """The Gira gateway panel's help with the help file ``path``: the panel, its state, what was
    opened and a function that shows the question for some frames and clicks a button of it."""
    from editor_gui.plugins.project.ui import gira_gateway

    opened = []
    monkeypatch.setattr(
        gira_gateway, "help_file", lambda *_: manufacturer_help.HelpFile(path, "en")
    )
    monkeypatch.setattr(web, "active_hub", None)
    monkeypatch.setattr(
        os_open.webbrowser, "open", lambda uri: opened.append(uri) or True
    )
    panel = gira_gateway.GiraGatewayPanel(lambda *_: None, object())
    state = gira_gateway._State(error="Previous failure")

    def answer(button):
        shown = []

        def buttons(*labels):
            shown.append(labels)
            return button if len(shown) == 2 else None

        monkeypatch.setattr(gira_gateway, "dialog_buttons", buttons)
        for _ in range(4):
            imgui.new_frame()
            panel._help_prompt(state)
            imgui.end_frame()
        return shown

    return panel, state, opened, answer


@pytest.fixture
def context():
    ctx = imgui.create_context()
    imgui.get_io().display_size = imgui.ImVec2(800, 600)
    imgui.get_io().backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


def test_panel_help_offers_download_in_the_browser(tmp_path, monkeypatch):
    path = tmp_path / "sample.chm"
    path.write_bytes(b"browser sample")
    panel, state, opened, _ = _panel(monkeypatch, path)
    offered = []
    hub = SimpleNamespace(offer_file=lambda p, **kw: offered.append((p, kw)))
    monkeypatch.setattr(web, "active_hub", hub)
    panel._help(object(), state)
    assert (state.error, state.help_path) == ("", None)
    assert offered == [(path, {"download": True})]
    assert opened == []


def test_panel_help_asks_once_per_file_before_it_opens(tmp_path, monkeypatch, context):
    path = tmp_path / "sample.chm"
    path.write_bytes(b"first sample")
    panel, state, opened, answer = _panel(monkeypatch, path)
    panel._help(object(), state)
    assert state.error == "" and opened == []
    assert len(answer(0)) == 2  # it closed with the answer
    assert opened == [path.resolve().as_uri()]
    # The same file opens at once from now on, another one of the name asks again.
    panel._help(object(), state)
    assert opened == [path.resolve().as_uri()] * 2 and answer(0) == []
    path.write_bytes(b"other sample")
    panel._help(object(), state)
    assert len(opened) == 2 and state.help_path == path


@pytest.mark.parametrize("button,folder", [(1, True), (2, False)])
def test_panel_help_not_accepted_stays_closed(
    tmp_path, monkeypatch, context, button, folder
):
    path = tmp_path / "sample.chm"
    path.write_bytes(b"sample not accepted")
    panel, state, opened, answer = _panel(monkeypatch, path)
    panel._help(object(), state)
    assert len(answer(button)) == 2
    assert opened == ([tmp_path.resolve().as_uri()] if folder else [])
    assert state.help_path is None and not manufacturer_help.is_accepted(path)


def test_panel_reports_open_failure(tmp_path, monkeypatch):
    path = tmp_path / "sample.chm"
    path.write_bytes(b"sample that fails")
    panel, state, _, _ = _panel(monkeypatch, path)
    monkeypatch.setattr(os_open, "open_path", lambda _: False)
    panel._help(object(), state)
    panel._answer_help(state, path, folder=False)
    assert state.error == S.MANUFACTURER_HELP_OPEN_FAILED
    state.error = ""
    panel._help(object(), state)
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
