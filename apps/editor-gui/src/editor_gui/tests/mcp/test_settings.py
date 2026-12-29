from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest
from editor_mcp.server import build_server
from editor_mcp.tests.server_support import _build_ctx, _data
from fastmcp import Client
from imgui_bundle import imgui

from editor_gui.classic import KnxGuiApp
from xknxeditor.app import settings
from xknxeditor.app.settings import load_settings
from xknxeditor.app.settings_model import SettingsModel, SettingsPage


async def test_the_font_scale_is_read_and_changed_in_percent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "config_dir", lambda: tmp_path)
    general = [
        s
        for s in KnxGuiApp._general_settings(MagicMock())  # pyright: ignore[reportPrivateUsage]
        if s.key == "font_scale"
    ]
    ctx = _build_ctx(tmp_path)
    ctx.settings = SettingsModel(
        lambda: [SettingsPage("general", lambda: "General", general)]
    )
    context = imgui.create_context()
    try:
        async with Client(build_server(ctx)) as client:
            found = await _data(client, "settings_get", query="font scale")
            (entry,) = found["pages"][0]["settings"]
            assert (entry["kind"], entry["value"]) == ("int", 100)
            assert (entry["min"], entry["max"]) == (50, 200)
            assert entry["writable"]
            changed = await _data(client, "settings_set", key="font_scale", value=130)
            assert changed["value"] == 130
            assert imgui.get_style().font_scale_main == pytest.approx(1.3)
            assert load_settings("app")["font_scale"] == 1.3
            # Kept within the slider's range; 100 is the size without a change.
            changed = await _data(client, "settings_set", key="font_scale", value=900)
            assert changed["value"] == 200
            await _data(client, "settings_set", key="font_scale", value=100)
            assert load_settings("app")["font_scale"] == 1.0
    finally:
        imgui.destroy_context(context)


async def test_mcp_changes_language_even_with_settings_open(tmp_path: Path) -> None:
    app = MagicMock()
    app._settings_window.is_open.return_value = True
    language = next(
        s
        for s in KnxGuiApp._general_settings(app)  # pyright: ignore[reportPrivateUsage]
        if s.key == "language"
    )
    ctx = _build_ctx(tmp_path)
    ctx.settings = SettingsModel(
        lambda: [SettingsPage("general", lambda: "General", [language])]
    )
    async with Client(build_server(ctx)) as client:
        await _data(client, "settings_set", key="language", value="de")
    app._choose_language.assert_called_once_with("de", ask=False)
