"""The notes on an unavailable manufacturer plugin: one sentence for one point, one note listing the
points when there are several."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import pytest

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui import configure
from editor_gui.plugins.project.ui.configure import ConfigurePanel


def _notices(
    monkeypatch: pytest.MonkeyPatch,
    *,
    app_id: str | None = None,
    **plugins: Any,
) -> list[str]:
    shown: list[str] = []
    flags = {
        "download_required": False,
        "user_interface": False,
        "download": False,
        "data_handler": False,
        "external_software": False,
        "configuration_app": None,
    } | plugins
    monkeypatch.setattr(
        configure, "device_plugins", lambda _d: SimpleNamespace(**flags)
    )
    monkeypatch.setattr(configure.imgui, "text_wrapped", shown.append)
    monkeypatch.setattr(configure.imgui, "bullet", lambda: shown.append("•"))
    monkeypatch.setattr(configure.imgui, "same_line", lambda *_a: None)
    monkeypatch.setattr(configure.imgui, "push_style_color", lambda *_a: None)
    monkeypatch.setattr(configure.imgui, "pop_style_color", lambda *_a: None)
    # The notes are a warning; its color comes from the theme, which needs no context here.
    kinds: list[str] = []
    monkeypatch.setattr(configure, "status_color", kinds.append)
    panel = cast(Any, ConfigurePanel.__new__(ConfigurePanel))
    app = SimpleNamespace(id=app_id, program=None) if app_id is not None else None
    panel._render_plugin_notices(SimpleNamespace(app=app))
    assert kinds == (["warning"] if shown else [])
    return shown


def test_one_point_is_one_sentence(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _notices(monkeypatch, user_interface=True) == [S.PLUGIN_USER_INTERFACE]


def test_several_points_are_one_note(monkeypatch: pytest.MonkeyPatch) -> None:
    shown = _notices(
        monkeypatch,
        user_interface=True,
        download=True,
        data_handler=True,
        external_software=True,
    )
    assert shown == [
        S.PLUGIN_NOTICES_HEADING,
        "•",
        S.PLUGIN_ITEM_USER_INTERFACE,
        "•",
        S.PLUGIN_ITEM_DOWNLOAD,
        "•",
        S.PLUGIN_ITEM_DATA_HANDLER,
        S.PLUGIN_EXTERNAL_SOFTWARE,
    ]


def test_without_plugins_nothing_is_shown(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _notices(monkeypatch) == []


@pytest.mark.parametrize(
    ("app_id", "name", "ported"),
    [
        ("M-0008_A-C030-22-8D1A-O000A", "DALI Gateway Colour DCA", True),
        ("M-0008_A-C031-21-1234", "DALI Gateway Colour DCA", True),
        ("M-0083_A-0154-40-0F69-O00EF", "MDT DALI DCA", True),
        ("M-0001_A-9A1B-03-0000", "Siemens DALI DCA", True),
        ("M-0008_A-9999-10-0000", "Unknown DCA", False),
    ],
)
def test_configuration_app_ported_notice(
    monkeypatch: pytest.MonkeyPatch,
    app_id: str,
    name: str,
    ported: bool,
) -> None:
    expected = (
        S.PLUGIN_CONFIGURATION_APP_PORTED if ported else S.PLUGIN_CONFIGURATION_APP
    ).format(name=name)
    assert _notices(monkeypatch, app_id=app_id, configuration_app=name) == [expected]


def test_smarttouch_points_to_plugin_config(monkeypatch: pytest.MonkeyPatch) -> None:
    expected = S.PLUGIN_CONFIGURATION_APP_PLUGIN_CONFIG.format(
        name="BJE Touch DCA", tab=S.EDITOR_TAB_PLUGIN_PARAMS
    )
    assert _notices(
        monkeypatch,
        app_id="M-0007_A-6136-32-8B05",
        configuration_app="BJE Touch DCA",
    ) == [expected]
