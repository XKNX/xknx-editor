"""The anti-aliasing of the whole window, too slow for a CPU that draws without a GPU."""

from __future__ import annotations

import pytest
from imgui_bundle import hello_imgui

from editor_gui.classic import set_anti_aliasing


def _samples() -> int | None:
    # As main sets it, in the options of the window.
    params = hello_imgui.RunnerParams()
    set_anti_aliasing(params.renderer_backend_options.open_gl_options)
    return params.renderer_backend_options.open_gl_options.anti_aliasing_samples


def test_software_rendering_draws_one_sample_per_pixel(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("XKNX_SOFTWARE_GL", "1")
    assert _samples() == 0


def test_with_a_graphics_card_the_window_keeps_the_default(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.delenv("XKNX_SOFTWARE_GL", raising=False)
    assert _samples() is None
