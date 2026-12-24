"""The contrast of texts and what they are drawn on (WCAG 2, from 1 to 21) in the light and the
dark theme and the two with the strongest colors: the editor has no high contrast theme of its
own. What is below 4.5, the least for normal text, is listed here: a color that gets worse, or
better, changes the list."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace

import pytest
from imgui_bundle import hello_imgui, imgui

from editor_gui import theme

# pyright: reportPrivateUsage=false

_LEAST = 4.5
_THEMES = {
    "light": theme.LIGHT_THEME,
    "dark": theme.DARK_THEME,
    "black": hello_imgui.ImGuiTheme_.black_is_black,
    "white": hello_imgui.ImGuiTheme_.white_is_white,
}
# What a page, a list or a table is drawn on, and the marks on it.
_PAGES = ("WindowBg", "ChildBg", "PopupBg", "FrameBg", "TableRowBg", "TableRowBgAlt")
_OTHERS = (
    *("MenuBarBg", "TitleBg", "TitleBgActive", "TitleBgCollapsed"),
    *("FrameBgHovered", "FrameBgActive", "Button", "ButtonHovered", "ButtonActive"),
    *("HeaderHovered", "HeaderActive", "Tab", "TabHovered", "TabSelected"),
    *("TabDimmed", "TabDimmedSelected", "TableHeaderBg", "TextSelectedBg"),
)
_LOW = {
    "light": {
        "TextDisabled on WindowBg": 3.7,
        "TextDisabled on ChildBg": 3.58,
        "TextDisabled on PopupBg": 4.0,
        "TextDisabled on FrameBg": 4.0,
        "TextDisabled on TableRowBg": 4.0,
        "TextDisabled on TableRowBgAlt": 3.87,
        "TextDisabled on Header": 3.33,
        "warning on WindowBg": 4.29,
        "warning on ChildBg": 4.15,
        "warning on TableRowBgAlt": 4.49,
        "Text on TitleBgCollapsed": 1.16,
        "disabled button": 1.32,
    },
    "dark": {
        "TextDisabled on Header": 2.97,
        "TextLink on Header": 3.51,
        "error on TableRowBgAlt": 4.23,
        "Text on FrameBgHovered": 3.74,
        "Text on HeaderHovered": 3.74,
        "Text on TabHovered": 4.15,
        "disabled button": 2.18,
    },
    "black": {
        "TextDisabled on FrameBg": 4.45,
        "TextDisabled on Header": 2.62,
        "TextLink on Header": 4.31,
    },
    "white": {
        "TextDisabled on WindowBg": 4.0,
        "TextDisabled on ChildBg": 4.0,
        "TextDisabled on PopupBg": 4.0,
        "TextDisabled on FrameBg": 3.92,
        "TextDisabled on TableRowBg": 4.0,
        "TextDisabled on TableRowBgAlt": 3.87,
        "TextDisabled on Header": 3.33,
        "warning on TableRowBgAlt": 4.49,
        "Text on TitleBgCollapsed": 1.19,
        "disabled button": 1.32,
    },
}

_Color = tuple[float, float, float]


@pytest.fixture(autouse=True)
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    yield
    imgui.destroy_context(ctx)


def _over(color: imgui.ImVec4, below: _Color) -> _Color:
    """``color`` as it is drawn on ``below``."""
    alpha = min(max(color.w, 0.0), 1.0)
    r, g, b = (
        min(max(c, 0.0), 1.0) * alpha + under * (1.0 - alpha)
        for c, under in zip((color.x, color.y, color.z), below, strict=True)
    )
    return r, g, b


def _luminance(color: _Color) -> float:
    r, g, b = (
        c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in color
    )
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(text: imgui.ImVec4, below: _Color) -> float:
    lighter, darker = sorted(
        (_luminance(_over(text, below)), _luminance(below)), reverse=True
    )
    return (lighter + 0.05) / (darker + 0.05)


def test_black_on_white_is_the_most() -> None:
    white, black = (1.0, 1.0, 1.0), imgui.ImVec4(0.0, 0.0, 0.0, 1.0)
    assert _contrast(black, white) == pytest.approx(21.0)
    assert _contrast(imgui.ImVec4(1.0, 1.0, 1.0, 1.0), white) == pytest.approx(1.0)
    # The gray known to be just enough on white.
    gray = imgui.ImVec4(*[0x76 / 255] * 3, 1.0)
    assert _contrast(gray, white) == pytest.approx(4.54, abs=0.01)
    # Half transparent black is gray.
    assert _contrast(imgui.ImVec4(0.0, 0.0, 0.0, 0.5), white) < 4.0


def _low(monkeypatch: pytest.MonkeyPatch, name: str) -> dict[str, float]:
    tweaked = hello_imgui.ImGuiTweakedTheme()
    tweaked.theme = _THEMES[name]
    params = SimpleNamespace(imgui_window_params=SimpleNamespace(tweaked_theme=tweaked))
    monkeypatch.setattr(hello_imgui, "get_runner_params", lambda: params)
    theme.apply_theme(tweaked)
    style = imgui.get_style()
    colors = {
        imgui.get_style_color_name(index): style.color_(index)
        for index in range(int(imgui.Col_.count))
    }
    window = _over(colors["WindowBg"], (0.0, 0.0, 0.0))
    below = {name: _over(colors[name], window) for name in (*_PAGES, *_OTHERS)}
    # Selected text is marked in its field, and a selected row in its table.
    below["TextSelectedBg"] = _over(colors["TextSelectedBg"], below["FrameBg"])
    below["Header"] = _over(colors["Header"], below["TableRowBg"])
    found = {
        f"{text} on {where}": _contrast(colors[text], below[where])
        for text in ("Text", "TextDisabled", "TextLink")
        for where in (*_PAGES, "Header")
    }
    found |= {
        f"{kind} on {where}": _contrast(theme.status_color(kind), below[where])
        for kind in ("info", "warning", "error", "success")
        for where in _PAGES
    }
    found |= {
        f"Text on {where}": _contrast(colors["Text"], below[where]) for where in _OTHERS
    }
    disabled = theme._disabled_button
    if disabled:
        found["disabled button"] = _contrast(
            disabled[imgui.Col_.text], _over(disabled[imgui.Col_.button], window)
        )
    return {k: round(ratio, 2) for k, ratio in found.items() if ratio < _LEAST}


@pytest.mark.parametrize("name", _THEMES)
def test_texts_with_little_contrast_are_the_known_ones(
    monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    assert _low(monkeypatch, name) == pytest.approx(_LOW[name], abs=0.02)
