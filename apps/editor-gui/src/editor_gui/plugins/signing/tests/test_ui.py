"""The signing dialog: its key fields wrap the long hex keys and grow with them, and a key extracted
from the chosen file fills them."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from pathlib import Path

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.signing import ui
from editor_gui.plugins.signing.strings import S
from editor_gui.plugins.signing.ui import SigningPanel, _key_field, key_field_lines
from xknxeditor.app.tests.waiting import wait_until
from xknxeditor.proj import KeyExtractionError

_KEY = "cd28eb99598cf942d776b147892659a3" * 16  # 512 hex digits: a 2048-bit modulus


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(800, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


def _field_height(text: str, width: float) -> tuple[float, str]:
    """The height of a key field showing ``text`` in a window ``width`` wide, and its text."""
    height = 0.0
    for _ in range(2):
        imgui.new_frame()
        imgui.set_next_window_size(imgui.ImVec2(width, 500))
        imgui.begin("Signing Key")
        text = _key_field("##key", text)
        height = imgui.get_item_rect_size().y
        imgui.end()
        imgui.end_frame()
    return height, text


def _lines(height: float) -> int:
    padding = imgui.get_style().frame_padding.y
    return round((height - 2 * padding) / imgui.get_text_line_height())


@pytest.mark.usefixtures("context")
def test_a_key_without_spaces_wraps() -> None:
    imgui.new_frame()
    one_line = imgui.calc_text_size(_KEY).x
    assert key_field_lines(_KEY, one_line / 4) > 2
    imgui.end_frame()


@pytest.mark.usefixtures("context")
def test_the_field_grows_with_the_key_up_to_eight_lines() -> None:
    wide, text = _field_height(_KEY, 700)
    narrow, _ = _field_height(_KEY, 300)
    assert text == _KEY
    assert 2 < _lines(wide) < _lines(narrow) == 8


@pytest.mark.usefixtures("context")
def test_an_empty_or_short_key_takes_two_lines() -> None:
    for text in ("", "10001"):
        height, _ = _field_height(text, 700)
        assert _lines(height) == 2


class _Dialog:
    """The signing dialog with the library already chosen; ``answer`` is what its extraction gives
    once ``go`` is set."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.answer: tuple[int, int, int] | Exception = (0xA1, 0xB2, 0x10001)
        self.go = threading.Event()
        self.go.set()
        self.asked: list[str] = []
        self.saved: list[tuple[int, int, int]] = []
        self.told: list[str] = []
        self.texts: list[str] = []
        self.panel = SigningPanel(self.told.append)

        def extract(path: str, *, build_dir: Path) -> tuple[int, int, int]:
            self.asked.append(path)
            assert self.go.wait(60)
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer

        class Chosen:
            ready = staticmethod(lambda: True)
            result = staticmethod(lambda: ["/x/signing.dll"])

        monkeypatch.setattr(ui, "extract_converter_key", extract)
        monkeypatch.setattr(ui, "extraction_backend", lambda: "tool")
        monkeypatch.setattr(ui, "default_dll_path", lambda: "")
        monkeypatch.setattr(ui, "signing_key_is_placeholder", lambda: True)
        monkeypatch.setattr(ui.file_dialogs, "open_file", lambda *_args: Chosen())
        monkeypatch.setattr(
            ui.signing_key, "save_key", lambda *key: self.saved.append(key)
        )
        for name, index in (("text_disabled", 0), ("text_colored", 1), ("button", 0)):
            self._record(monkeypatch, name, index)

    def _record(self, monkeypatch: pytest.MonkeyPatch, name: str, index: int) -> None:
        real = getattr(imgui, name)

        def draw(*args: object) -> object:
            self.texts.append(str(args[index]))
            return real(*args)

        monkeypatch.setattr(imgui, name, draw)

    def frame(self) -> None:
        self.texts.clear()
        imgui.new_frame()
        imgui.begin("Signing Key")
        self.panel.render_contents()
        imgui.end()
        imgui.end_frame()

    def extract(self) -> None:
        """Choose the library and draw until its extraction is over."""
        self.panel.begin_extract()
        self.frame()
        wait_until(
            lambda: S.EXTRACTING not in self.texts,
            "the end of the extraction",
            step=self.frame,
        )

    @property
    def key(self) -> tuple[str, str, str]:
        panel = self.panel
        return panel._modulus, panel._private_exponent, panel._public_exponent


@pytest.fixture
def dialog(context: None, monkeypatch: pytest.MonkeyPatch) -> _Dialog:
    return _Dialog(monkeypatch)


def test_an_extracted_key_fills_the_fields_and_is_saved(dialog: _Dialog) -> None:
    dialog.go.clear()
    dialog.panel.begin_extract()
    for _ in range(3):
        dialog.frame()
        assert S.EXTRACTING in dialog.texts and S.EXTRACT not in dialog.texts
    assert dialog.key == ("", "", "") and not dialog.saved
    dialog.go.set()
    wait_until(lambda: dialog.saved, "the key", step=dialog.frame)
    assert dialog.asked == ["/x/signing.dll"]
    assert dialog.key == ("a1", "b2", "10001")
    assert dialog.saved == [(0xA1, 0xB2, 0x10001)]
    assert dialog.told == [S.SAVED]
    assert S.SAVED in dialog.texts and S.EXTRACT in dialog.texts


def test_a_failed_extraction_is_told_and_can_be_repeated(dialog: _Dialog) -> None:
    dialog.answer = KeyExtractionError("no key inside")
    dialog.extract()
    assert "KeyExtractionError: no key inside" in dialog.texts
    assert S.EXTRACT in dialog.texts
    assert dialog.key == ("", "", "") and not dialog.saved
    dialog.answer = (1, 2, 3)
    dialog.extract()
    assert "KeyExtractionError: no key inside" not in dialog.texts
    assert dialog.saved == [(1, 2, 3)]
