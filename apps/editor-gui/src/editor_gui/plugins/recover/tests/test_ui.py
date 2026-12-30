"""The recovery results remain usable with desktop and narrow browser viewports."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.tests._clicks import Clicks
from editor_gui.plugins.recover import ui
from editor_gui.plugins.recover.strings import S
from editor_gui.plugins.recover.ui import RecoverPanel
from xknxeditor.app.plugins.recover.matching import OnlineVersion
from xknxeditor.app.plugins.recover.service import RecoverEntry, RecoverService
from xknxeditor.app.plugins.recover.tests.matching_support import (
    Catalog,
    identify,
    master_data,
    product,
)
from xknxeditor.recover import (
    RecoveredDevice,
    RecoveredParameters,
    RecoveryEffort,
    devices_from_snapshot,
)

from ._panel import draw, recovery

__all__ = ["recovery"]


@pytest.mark.parametrize("width", [400, 1100])
@pytest.mark.parametrize("variants", [1, 2])
def test_results_render_candidates_without_changing_selection(
    width: int, variants: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    context = imgui.create_context()
    try:
        io = imgui.get_io()
        io.display_size = imgui.ImVec2(width, 600)
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        io.set_ini_filename("")
        service, entry = identify(
            Catalog(*(product(str(i)) for i in range(variants))), master=master_data()
        )
        service._api.project = SimpleNamespace(is_open=False)
        service.fetch_error = "alternative catalog: offline"
        service.kept_products = "Kept from a project: Actuator"
        wrapped: list[str] = []
        text_wrapped = imgui.text_wrapped
        monkeypatch.setattr(
            ui.imgui,
            "text_wrapped",
            lambda text: (wrapped.append(text), text_wrapped(text)),
        )
        panel = RecoverPanel(service)
        for _ in range(3):
            imgui.new_frame()
            imgui.set_next_window_size(imgui.ImVec2(width, 550))
            imgui.begin("Recovery")
            panel._render_status()
            panel._render_results()
            imgui.end()
            imgui.end_frame()
        assert {service.fetch_error, service.kept_products} <= set(wrapped)
        assert entry.selected == (variants == 1)
        assert len(entry.catalog_candidates) == variants
    finally:
        imgui.destroy_context(context)


@pytest.mark.parametrize("width", [320, 1100])
def test_other_versions_dialog_fits_and_keeps_device_deselected(width: int) -> None:
    context = imgui.create_context()
    try:
        io = imgui.get_io()
        io.display_size = imgui.ImVec2(width, 600)
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        io.set_ini_filename("")
        service, entry = identify(Catalog(), master=master_data())
        entry.online_versions = (
            OnlineVersion("v2", "Actuator", "SA/S", 0x20),
            OnlineVersion("v3", "Actuator", "SA/S", 0x30),
        )
        panel = RecoverPanel(service)
        panel._versions_address = entry.address
        panel._versions_requested = True
        for _ in range(4):
            imgui.new_frame()
            imgui.set_next_window_size(imgui.ImVec2(width, 550))
            imgui.begin("Recovery")
            panel._render_results()
            panel._render_other_versions()
            assert imgui.is_popup_open("###recover_other_versions")
            imgui.end()
            imgui.end_frame()
        assert not entry.selected and entry.recovered is None and not service.busy
    finally:
        imgui.destroy_context(context)


def _device() -> RecoverEntry:
    device = RecoveredDevice(
        "1.1.5",
        "M-0002_A-6322-23-0000",
        0x1105,
        [],
        [],
        {},
        RecoveredParameters(values={}, unknown=[]),
    )
    return RecoverEntry(device.address, 0x13, selected=True, recovered=device)


@pytest.mark.parametrize("export", [False, True])
def test_report_snapshot_file_errors(
    recovery: tuple[RecoverPanel, RecoverService],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    export: bool,
) -> None:
    panel, service = recovery
    entry = _device()
    service.entries = [entry]
    path = tmp_path / "missing" / "site.json"
    service.apply_status = "Previous success"
    service.apply_error = "Previous error"
    monkeypatch.setattr(
        service, "import_snapshot", lambda *args: pytest.fail("No file to parse")
    )
    button = S.BTN_EXPORT_SNAPSHOT if export else S.BTN_IMPORT_SNAPSHOT
    dialog = SimpleNamespace(
        ready=lambda: True, result=lambda: str(path) if export else [str(path)]
    )
    monkeypatch.setattr(
        ui.file_dialogs, "save_file" if export else "open_file", lambda *args: dialog
    )
    monkeypatch.setattr(imgui, "button", lambda label, *args: label == button)
    draw(panel)
    monkeypatch.setattr(imgui, "button", lambda *args: False)
    shown: list[str] = []
    monkeypatch.setattr(imgui, "text_colored", lambda color, text: shown.append(text))
    draw(panel)
    assert not service.apply_status
    assert repr(str(path)) in service.apply_error
    assert service.apply_error in shown
    assert "no recovery snapshot" not in service.apply_error
    assert service.chosen() == [entry]


def test_offline_export_saves_only_selected_devices(
    recovery: tuple[RecoverPanel, RecoverService],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    panel, service = recovery
    other = _device()
    other.selected = False
    service.entries = [_device(), other]
    path = tmp_path / "offline"
    dialog = SimpleNamespace(ready=lambda: True, result=lambda: str(path))
    monkeypatch.setattr(ui.file_dialogs, "save_file", lambda *args: dialog)
    monkeypatch.setattr(
        imgui, "button", lambda label, *args: label == S.BTN_EXPORT_SNAPSHOT
    )
    draw(panel)
    monkeypatch.setattr(imgui, "button", lambda *args: False)
    draw(panel)
    devices = devices_from_snapshot(
        path.with_suffix(".json").read_text(encoding="utf-8")
    )
    assert [device.address for device in devices] == ["1.1.5"]


def test_scan_range_effort_and_progress(
    recovery: tuple[RecoverPanel, RecoverService], monkeypatch: pytest.MonkeyPatch
) -> None:
    panel, service = recovery
    scans: list[tuple[str, str]] = []
    monkeypatch.setattr(service, "connected", lambda: True)
    monkeypatch.setattr(
        service, "start_scan", lambda start, end: scans.append((start, end))
    )
    monkeypatch.setattr(
        imgui,
        "input_text",
        lambda label, value: (True, "2.2.1" if "start" in label else "2.2.9"),
    )
    monkeypatch.setattr(
        ui,
        "combo",
        lambda label, index, options: (True, options.index(S.EFFORT_MAXIMUM)),
    )
    monkeypatch.setattr(imgui, "button", lambda label, *args: label == S.BTN_SCAN)
    draw(panel)
    assert scans == [("2.2.1", "2.2.9")]
    assert service.effort == RecoveryEffort.MAXIMUM

    service.phase = "scanning"
    service.scan_total = 9
    service.scan_done = 4
    service.scan_current = "2.2.4"
    shown: list[str] = []
    monkeypatch.setattr(imgui, "button", lambda *args: False)
    monkeypatch.setattr(imgui, "text_disabled", shown.append)
    draw(panel)
    assert (
        S.STATUS_SCAN_PROGRESS % {"address": "2.2.4", "done": 4, "total": 9, "found": 0}
        in shown
    )


def test_choose_product_and_select_only_readable_devices(
    recovery: tuple[RecoverPanel, RecoverService], monkeypatch: pytest.MonkeyPatch
) -> None:
    service, entry = identify(Catalog(product("a"), product("b")), master=master_data())
    monkeypatch.setattr(service, "connected", lambda: False)
    monkeypatch.setattr(service, "has_project", lambda: False)
    unknown = RecoverEntry("1.1.6", 0x13, selected=False)
    service.entries.append(unknown)
    panel = RecoverPanel(service)
    clicks = Clicks(monkeypatch, ui)
    choice = entry.catalog_candidates[1]
    clicks.combos.add("##product0")
    clicks.items.add(f"{choice.label}##1")
    draw(panel)
    assert entry.product_ref_id == choice.product_ref_id
    assert not entry.selected

    def toggle_all(label: str, value: bool, **kwargs: bool) -> tuple[bool, bool]:
        if label == "##recover_all":
            return True, not value
        return False, value

    monkeypatch.setattr(ui, "checkbox", toggle_all)
    draw(panel)
    assert entry.selected and not unknown.selected
    draw(panel)
    assert not entry.selected and not unknown.selected
