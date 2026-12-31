"""The default font plus semilight (texts between parameters), bold (headlines), italic
(placeholders) and bold italic (formatted comments) variants of it, and a font of fixed width
(memory dumps)."""

from __future__ import annotations

import ctypes
import mmap
from collections.abc import Generator
from contextlib import contextmanager, suppress
from functools import cache
from pathlib import Path

from imgui_bundle import hello_imgui, imgui

from editor_gui.strings import get_locale

# XKNX Sans (Selawik and Noto Sans with the widths, kerning and stem weight of Segoe UI, Segoe UI
# Semilight and Semibold), built by tools/xknx_sans/build.py; ``text_layout`` measures text in it
# (and in the slanted variants, which keep its advance widths) as WPF does.
_DEFAULT_FONT = "fonts/XKNXSans-Regular.ttf"
_SEMILIGHT_FONT = "fonts/XKNXSans-Semilight.ttf"
_BOLD_FONT = "fonts/XKNXSans-Bold.ttf"
# Inconsolata (SIL Open Font License): every character equally wide, so the bytes, addresses and
# characters of a memory dump line up in columns. At the size of the other fonts its capitals are
# as high as theirs and each character 7 px wide.
_MONO_FONT = "fonts/Inconsolata-Medium.ttf"
# Letters 12 px high (the em of the font is 12 px; an ImGui font size counts ascent plus descent),
# the size of the 9 pt text of Windows dialogs, so labels and values written for those fit the same
# fields.
_FONT_SIZE = 14.0
# ImGuiFreeTypeLoaderFlags_LightHinting: glyphs fitted to the pixel grid vertically only, so their
# lines are crisp and their shapes keep their smooth edges. ImGui rounds their advances to whole
# pixels then; ``text_layout`` places the glyphs of wrapped text itself, as WPF does.
_FREETYPE_HINTING = 1 << 3
# ImGuiFreeTypeLoaderFlags_Oblique: slanted glyphs of the same face.
_FREETYPE_OBLIQUE = 1 << 6
# How dark each face draws its glyphs' edges: with this the text of each face is as dark in sum
# as the reference's (measured on the labels and headlines of a parameter page).
_CONTRAST = {
    _DEFAULT_FONT: 1.32,
    _SEMILIGHT_FONT: 1.12,
    _BOLD_FONT: 1.05,
    _MONO_FONT: 1.0,
}

# Chinese and Japanese characters (Noto Sans SC and JP, SIL Open Font License): fallbacks merged
# into each font. Both scripts share most characters but draw them differently, so the font of the
# UI language comes first, as in the operating systems' own font fallback.
_CJK_FONTS = {
    "sc": ("fonts/NotoSansSC-Regular.otf", "fonts/NotoSansSC-Bold.otf"),
    "jp": ("fonts/NotoSansJP-Regular.otf", "fonts/NotoSansJP-Bold.otf"),
}
# Hebrew characters (Noto Sans Hebrew, SIL Open Font License): fallback merged into each
# proportional font (regular and bold faces).
_HEBREW_FONTS = (
    "fonts/NotoSansHebrew-Regular.ttf",
    "fonts/NotoSansHebrew-Bold.ttf",
)

_ASSETS = Path(__file__).parents[1] / "assets"

# imgui-bundle represents ImFontConfig's void pointer as a nanobind capsule.
_font_data_capsule = ctypes.pythonapi.PyCapsule_New
_font_data_capsule.argtypes = (ctypes.c_void_p, ctypes.c_char_p, ctypes.c_void_p)
_font_data_capsule.restype = ctypes.py_object
# The capsule keeps a pointer to its name: a module constant outlives every capsule.
_NB_HANDLE = b"nb_handle"

_default: imgui.ImFont | None = None
_semilight: imgui.ImFont | None = None
_bold: imgui.ImFont | None = None
_italic: imgui.ImFont | None = None
_bold_italic: imgui.ImFont | None = None
_mono: imgui.ImFont | None = None
_cjk_order: tuple[str, ...] = ()


def load_fonts() -> None:
    """Load the default fonts, the bold and italic variants and the font of fixed width; the
    ``load_additional_fonts`` callback."""
    global _default, _semilight, _bold, _italic, _bold_italic, _mono, _cjk_order
    order = _wanted_cjk_order()
    config = imgui.ImFontConfig()
    config.font_loader_flags = _FREETYPE_HINTING
    config.rasterizer_multiply = _CONTRAST[_DEFAULT_FONT]
    _default = hello_imgui.load_font_ttf_with_font_awesome_icons(
        _DEFAULT_FONT, _FONT_SIZE, config
    )
    _merge_fallbacks(order, bold=False)
    _semilight = _load_variant(_SEMILIGHT_FONT)
    _merge_fallbacks(order, bold=False)
    _bold = _load_variant(_BOLD_FONT)
    _merge_fallbacks(order, bold=True)
    # XKNX Sans has no italic face: the regular one, slanted.
    _italic = _load_variant(_DEFAULT_FONT, _FREETYPE_OBLIQUE)
    _merge_fallbacks(order, bold=False, flags=_FREETYPE_OBLIQUE)
    _bold_italic = _load_variant(_BOLD_FONT, _FREETYPE_OBLIQUE)
    _merge_fallbacks(order, bold=True, flags=_FREETYPE_OBLIQUE)
    _mono = _load_variant(_MONO_FONT)
    _cjk_order = order


def follow_language() -> None:
    """Before a frame: load the fonts again when the UI language wants the other order of the
    Chinese and Japanese fonts."""
    if not _cjk_order or _wanted_cjk_order() == _cjk_order:
        return
    fonts = imgui.get_io().fonts
    for font in (_default, _semilight, _bold, _italic, _bold_italic, _mono):
        if font is not None:
            fonts.remove_font(font)
    # The regular font is the first one again, which ImGui takes as the default font.
    load_fonts()


def _wanted_cjk_order() -> tuple[str, ...]:
    return ("jp", "sc") if get_locale() == "ja" else ("sc", "jp")


def text_font_files() -> list[Path]:
    """The files the regular font is made of in the UI language of now, in the order they are
    asked for a character; for texts drawn elsewhere, such as in a PDF."""
    cjk = [_CJK_FONTS[script][0] for script in _wanted_cjk_order()]
    return [_ASSETS / name for name in (_DEFAULT_FONT, _HEBREW_FONTS[0], *cjk)]


@cache
def _fallback_font_data(asset: str) -> ctypes.Array[ctypes.c_char]:
    # Keep the bundled fallback faces for the editor process. The atlas borrows
    # them for on-demand glyph rasterization, including after a locale or DPI change.
    # Mapped, not read: the system loads the parts with the glyphs drawn, which are few of the
    # 26 MB, and none of the Chinese and Japanese ones in most projects. Nothing writes to them,
    # but ctypes only gives the address of a writable mapping: a private one, never the file.
    with Path(hello_imgui.asset_file_full_path(asset)).open("rb") as file:
        mapped = mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_COPY)
    return (ctypes.c_char * len(mapped)).from_buffer(mapped)


def _borrowed_fallback_config(asset: str, flags: int) -> imgui.ImFontConfig:
    """A merge config for ``asset`` that borrows its mapped file instead of a copy."""
    data = _fallback_font_data(asset)
    config = imgui.ImFontConfig()
    config.font_data = _font_data_capsule(ctypes.addressof(data), _NB_HANDLE, None)
    config.font_data_size = len(data)
    config.font_data_owned_by_atlas = False
    config.merge_mode = True
    config.size_pixels = _FONT_SIZE
    config.font_loader_flags = flags | _FREETYPE_HINTING
    return config


def _merge_asset(atlas: imgui.ImFontAtlas, asset: str, flags: int) -> None:
    with suppress(OSError, RuntimeError):
        try:
            config = _borrowed_fallback_config(asset, flags)
        except (TypeError, ValueError, AttributeError):
            # An imgui-bundle that no longer takes the hand-made capsule: load the
            # file as hello_imgui does (a copy per style, but the glyphs are there).
            params = hello_imgui.FontLoadingParams()
            params.merge_to_last_font = True
            params.font_config.font_loader_flags = flags | _FREETYPE_HINTING
            hello_imgui.load_font(asset, _FONT_SIZE, params)
            return
        atlas.add_font(config)


def _merge_fallbacks(order: tuple[str, ...], *, bold: bool, flags: int = 0) -> None:
    atlas = imgui.get_io().fonts
    _merge_asset(atlas, _HEBREW_FONTS[bold], flags)
    for script in order:
        _merge_asset(atlas, _CJK_FONTS[script][bold], flags)


def _load_variant(path: str, flags: int = 0) -> imgui.ImFont | None:
    params = hello_imgui.FontLoadingParams()
    params.font_config.font_loader_flags = flags | _FREETYPE_HINTING
    params.font_config.rasterizer_multiply = _CONTRAST[path]
    try:
        return hello_imgui.load_font(path, _FONT_SIZE, params)
    except RuntimeError:
        return None


@contextmanager
def semilight(scale: float = 1.0) -> Generator[None]:
    """Draw in the semilight font (the texts between parameters) at the normal text size, or
    ``scale`` times it."""
    imgui.push_font(_semilight, imgui.get_style().font_size_base * scale)
    try:
        yield
    finally:
        imgui.pop_font()


@contextmanager
def bold(scale: float = 1.0) -> Generator[None]:
    """Draw in the bold font at the normal text size, or ``scale`` times it."""
    imgui.push_font(_bold, imgui.get_style().font_size_base * scale)
    try:
        yield
    finally:
        imgui.pop_font()


def bold_font() -> imgui.ImFont | None:
    """The bold font, for code that pushes it itself."""
    return _bold


@contextmanager
def heading() -> Generator[None]:
    """Draw in the bold font at a larger headline size (for prominent intro text)."""
    imgui.push_font(_bold, imgui.get_style().font_size_base * 1.35)
    try:
        yield
    finally:
        imgui.pop_font()


def fitted_heading(text: str, scale: float = 1.15) -> None:
    """Bold intro lines, ``scale`` times the text size or less so each line fits the width.

    Lines too wide even at the normal size wrap.
    """
    with bold():
        widest = max(imgui.calc_text_size(line).x for line in text.split("\n"))
    if widest > 0.0:
        scale = max(1.0, min(scale, imgui.get_content_region_avail().x / widest))
    with bold(scale):
        imgui.text_wrapped(text)


@contextmanager
def monospace() -> Generator[None]:
    """Draw in the font of fixed width at the normal text size (the default font if it could not
    be loaded)."""
    imgui.push_font(_mono, imgui.get_style().font_size_base)
    try:
        yield
    finally:
        imgui.pop_font()


def monospace_font() -> imgui.ImFont | None:
    """The font of fixed width, for code that pushes it itself."""
    return _mono


@contextmanager
def italic() -> Generator[None]:
    """Draw in the italic font at the normal text size."""
    imgui.push_font(_italic, imgui.get_style().font_size_base)
    try:
        yield
    finally:
        imgui.pop_font()


def styled_font(bold: bool, italic: bool) -> imgui.ImFont | None:
    """The font for text in bold and/or italic; None for the regular font (or a variant that could
    not be loaded)."""
    if bold and italic:
        return _bold_italic or _bold
    if bold:
        return _bold
    return _italic if italic else None
