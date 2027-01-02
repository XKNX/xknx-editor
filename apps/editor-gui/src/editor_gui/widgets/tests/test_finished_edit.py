"""Escape leaves a newer value alone when it changed while the field was being edited."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from editor_mcp.tests.server_support import _build_ctx
from imgui_bundle import imgui

from editor_gui import settings_window, theme
from editor_gui.plugins.backups.plugin import BackupsPlugin
from editor_gui.plugins.project.ui import (
    configure,
    ip_secure_section,
    ip_settings_section,
)
from editor_gui.plugins.project.ui.carel import CarelPanel
from editor_gui.tests.mcp.server_support import _build_project_plugin
from editor_gui.widgets import parameter_widgets, value_pickers
from editor_gui.widgets.strings import S
from editor_gui.widgets.tests._field_input import Fields, fields
from editor_gui.widgets.typed_numbers import use_system_decimal_separator
from packages.vendor.tests.carel_fixtures import synthetic
from xknxeditor.app import settings
from xknxeditor.app.device_info import (
    serial_from_project,
    serial_text,
    serial_to_project,
)
from xknxeditor.app.plugins.backups.settings import BackupSettings
from xknxeditor.app.plugins.project.tests.application_change_tunnels_support import (
    _HW,
    _OLD,
    _application,
    _program,
)
from xknxeditor.app.plugins.project.tests.smarttouch_support import project_with
from xknxeditor.app.regional import RegionalFormat
from xknxeditor.app.settings_model import Setting
from xknxeditor.namespaces import intermediate as knx
from xknxeditor.prod.parser_v2 import ui
from xknxeditor.vendor.carel import gateway

__all__ = ["fields"]


@pytest.fixture(params=[imgui.Key.escape, imgui.Key.enter], ids=["Escape", "Enter"])
def key(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> imgui.Key:
    monkeypatch.setattr(settings, "config_dir", lambda: tmp_path)
    return request.param


_COLOR = ui.ColorWidget(knx.ParameterTypeTypeColorSpace.RGB)
_TIME = ui.TimeWidget(
    knx.ParameterTypeTypeTimeUnit.SECONDS,
    60,
    7200,
    knx.ParameterTypeTypeTimeUihint.DURATION_HHMMSS,
)
_NUMBER = ui.NumberWidget(min=0, max=100)
_FLOAT = ui.FloatWidget(0, 10, knx.ParameterTypeTypeFloatEncoding.IEEE_754_SINGLE)
_DATE = ui.DateWidget(knx.ParameterTypeTypeDateEncoding.DPT_11)


@pytest.mark.parametrize(
    ("widget", "initial", "typed", "other", "expected", "mode"),
    [
        (ui.TextWidget(), "A", "Typed", "B", "Typed", ""),
        (ui.TextWidget(), "A", "Typed", "B", "Typed", "different"),
        (_NUMBER, "1", "5", "7", "5", ""),
        (_NUMBER, "1", "5", "7", "5", "different"),
        (_FLOAT, "1", "2.5", "7", "2.5", ""),
        (_TIME, "3600", "01:01:01", "120", "3661", ""),
        (_COLOR, "#FF0000", "#00b050", "#0000FF", "#00B050", ""),
        (_COLOR, "#FF0000", "#00b050", "#0000FF", "#00B050", "popup"),
        (_DATE, "2026-12-24", "29.02.2028", "2026-12-25", "2028-02-29", ""),
    ],
    ids=[
        "text",
        "different-text",
        "number",
        "different-number",
        "float",
        "time",
        "color",
        "hex",
        "date",
    ],
)
def test_parameter(
    fields: Fields,
    key: imgui.Key,
    monkeypatch: pytest.MonkeyPatch,
    widget: Any,
    initial: str,
    typed: str,
    other: str,
    expected: str,
    mode: str,
) -> None:
    regional = RegionalFormat(
        decimal=".", group=",", short_date="dd.MM.yyyy", day_month="d. MMMM"
    )
    for module in (parameter_widgets, value_pickers):
        monkeypatch.setattr(module, "regional_format", lambda: regional)
    fields.show(widget, initial, differs=mode == "different")
    if mode == "popup":
        fields.click("##color_open_p0")
        fields.click(S.COLOR_ADVANCED)
    fields.edit("##color_hex" if mode == "popup" else "##p0")
    fields.type(typed)
    fields.store("p0", other)
    fields.frames(3)
    fields.key(key)
    fields.frames(3)
    assert fields.stored == ([other] if key == imgui.Key.escape else [other, expected])


@pytest.mark.parametrize(
    ("section", "item", "typed", "change", "read"),
    [
        (
            "_address_input",
            "##individual_address",
            "1.1.3",
            lambda p, d: p.set_device_individual_address(
                d.node_id, d.individual_address, "1.1.20"
            ),
            lambda p, d: d.individual_address,
        ),
        (
            "_serial_input",
            "##serial_number",
            "00FA:00000003",
            lambda p, d: p.set_device_commissioning(
                d.node_id,
                serial_number=serial_to_project(bytes.fromhex("00FA00000002")),
            ),
            lambda p, d: serial_text(
                serial_from_project(p.get_device_info(d.node_id).serial_number)
            ),
        ),
        (
            "_ip_settings",
            "##ip_assigned",
            "10.0.0.3",
            lambda p, d: p.set_ip_settings(d.node_id, ip_address="10.0.0.2"),
            lambda p, d: p.ip_settings(d.node_id).ip_address,
        ),
        (
            "_render_additional_addresses",
            "##additional_name:1",
            "Typed",
            lambda p, d: p.set_additional_address_name(d.node_id, 1, "Elsewhere"),
            lambda p, d: p.get_device_info(d.node_id).additional_addresses[0].name,
        ),
        (
            "_ip_secure",
            "##ip_secure_authentication_code",
            "TypedValue",
            lambda p, d: p.set_ip_secure_settings(d, authentication_code="Elsewhere"),
            lambda p, d: p.ip_secure_settings(d).authentication_code,
        ),
        (
            "",
            "##project_name",
            "Typed",
            lambda p, d: p.set_project_name("Elsewhere"),
            lambda p, d: p.get_project_metadata().name,
        ),
    ],
)
def test_project_field(
    fields: Fields,
    key: imgui.Key,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    section: str,
    item: str,
    typed: str,
    change: Callable[[Any, Any], object],
    read: Callable[[Any, Any], str | None],
) -> None:
    ctx = _build_ctx(tmp_path)
    app = _application(_OLD)
    for name, answer in (
        ("get_application", {_OLD: app}.get),
        ("get_program_application_id", {_program(_OLD).id: _OLD}.get),
        ("hardware_is_ip_enabled", lambda _: True),
        ("ip_config", lambda _: "Tool"),
    ):
        monkeypatch.setattr(ctx.api.catalog, name, answer)
    for module in (configure, ip_secure_section, ip_settings_section):
        monkeypatch.setattr(module, "collapsing_header", lambda *_: True)
    project: Any = ctx.api.project
    project.new(tmp_path / "p.xknx")
    node = project.add_device(f"{_HW}_P-1", _program(_OLD).id, "IP", app)
    plugin: Any = _build_project_plugin(ctx.api)

    def device() -> Any:
        return project.find_device_by_node_id(node)

    if section == "_ip_secure":
        project.set_project_password("test-only")
        assert project.set_secure_commissioning(device(), True)
    if section == "_render_additional_addresses":
        project.set_additional_address_name(node, 1, "Original")

    def draw() -> None:
        panel = plugin._configure_panel
        if not section:
            plugin._project_info_panel.render()
        elif section in ("_ip_settings", "_ip_secure"):
            getattr(panel, section).render(device(), panel._label_w)
        else:
            getattr(panel, section)(device())

    fields.draw = draw
    fields.frames(12)
    fields.edit(item)
    fields.type(typed)
    change(project, device())
    fields.frames(3)
    other = read(project, device())
    assert other and other != typed
    history = len(project.history())
    fields.key(key)
    fields.frames(3)
    if key == imgui.Key.escape:
        assert read(project, device()) == other
        assert len(project.history()) == history
    else:
        assert read(project, device()) == typed


def test_carel(
    fields: Fields, key: imgui.Key, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, node = project_with(tmp_path, monkeypatch, synthetic())
    panel = CarelPanel()
    fields.draw = lambda: panel.render(
        project.find_device_by_node_id(node), project, {}
    )
    fields.frames(12)
    fields.edit(f"##{gateway.SLAVE_ADDRESS}")
    fields.type("12")
    project.carel_set_general(node, gateway.SLAVE_ADDRESS, 22)
    fields.frames(3)
    fields.key(key)
    assert project.carel(node).general.slave_address == (
        22 if key == imgui.Key.escape else 12
    )


def test_setting(fields: Fields, key: imgui.Key) -> None:
    values = ["192.0.2.1"]
    setting = Setting(
        "gateway_ip",
        lambda: "",
        "text",
        get=lambda: values[-1],
        set=values.append,
        applied_when_done=True,
    )
    fields.draw = lambda: settings_window._render_text_applied_when_done(
        setting, values[-1], 0
    )
    fields.frames(3)
    fields.edit("##value")
    fields.type("192.0.2.3")
    values.append("192.0.2.2")
    fields.frames(3)
    fields.key(key)
    assert values[-1] == ("192.0.2.2" if key == imgui.Key.escape else "192.0.2.3")


def test_backup_folder(fields: Fields, key: imgui.Key, tmp_path: Path) -> None:
    ctx = _build_ctx(tmp_path)
    panel = BackupsPlugin(ctx.api, service=ctx.backups)
    panel.service.set_settings(BackupSettings(folder=str(tmp_path / "original")))
    fields.draw = panel._render_folder
    fields.frames(3)
    fields.edit("##backup_folder")
    fields.type(str(tmp_path / "typed"))
    panel.service.set_settings(BackupSettings(folder=str(tmp_path / "other")))
    fields.frames(3)
    fields.key(key)
    assert panel.service.settings.folder == str(
        tmp_path / ("other" if key == imgui.Key.escape else "typed")
    )


@pytest.mark.parametrize("theme_window", [False, True])
def test_font_scale(fields: Fields, key: imgui.Key, theme_window: bool) -> None:
    # As the editor does: a test before may have set the system's number format.
    use_system_decimal_separator()
    fields.draw = (
        theme.ThemeWindow()._render_rendering
        if theme_window
        else theme.FontScaleSlider().render
    )
    fields.frames(12)
    fields.edit_slider("##font_scale_main" if theme_window else "##font_scale")
    fields.type("1.5" if theme_window else "150")
    theme.set_font_scale(1.25)
    fields.frames(3)
    fields.key(key)
    fields.frames(3)
    expected = 1.25 if key == imgui.Key.escape else 1.5
    assert imgui.get_style().font_scale_main == theme.saved_font_scale() == expected
