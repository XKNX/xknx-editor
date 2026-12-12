"""Scan orchestration and offline recovery previews with two real application layouts."""

from __future__ import annotations

import asyncio
from concurrent.futures import Future
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.recover import service as recovery
from editor_gui.plugins.recover.matching import rank_candidates
from editor_gui.plugins.recover.service import RecoverEntry, RecoverService
from editor_gui.plugins.recover.ui import RecoverPanel
from xknxeditor.prod.application import parse_application_xml
from xknxeditor.recover import AppId, RecoveredDevice, RecoveredParameters
from xknxeditor.recover.capture import ReadImage
from xknxeditor.recover.discovery import CandidateResult, discover

from .test_matching import Catalog, identify, master_data, product

_MASK = 0x07B0
_ADDRESS = "1.1.5"
_APP_ID = AppId("M-0002", 0x6322, 0x23)
_FIXTURE = (
    Path(__file__).parents[7]
    / "packages/prod/tests/fixtures/download_invisible_application.xml"
)


class Applications(Catalog):
    def get_application(self, app_id: str) -> Any:
        xml = _FIXTURE.read_text().replace("M-00FA_A-0002-01-0000", app_id)
        xml = xml.replace("M-00FA", "M-0002").replace(
            'ApplicationNumber="2"', 'ApplicationNumber="25378"'
        )
        return parse_application_xml(
            xml.replace('ApplicationVersion="1"', 'ApplicationVersion="35"').encode(),
            "M-0002",
        )[0]

    def factory_image(self, program_id: str) -> None:
        return None


def _service(monkeypatch: pytest.MonkeyPatch) -> tuple[RecoverService, list[str]]:
    catalog = Applications(*(product(k, mask="MV-07B0") for k in ("0001", "0002")))
    service, _ = identify(catalog, mask=_MASK)
    calls: list[str] = []
    api: Any = service._api
    api.project = SimpleNamespace(is_open=True, project_code_page=lambda: None)

    def run_async(coroutine: Any) -> Future[Any]:
        future: Future[Any] = Future()
        future.set_result(asyncio.run(coroutine))
        return future

    async def probe(*args: Any) -> Any:
        return SimpleNamespace(address=_ADDRESS, mask_version=_MASK), _APP_ID

    async def compare(*args: Any, **kwargs: Any) -> Any:
        if kwargs["xknx"] is not None:
            kwargs.update(
                xknx=None,
                image=ReadImage(
                    memory={(False, 0): bytes(range(17, 25))},
                    properties={(2, 204, 1): b"\x07"},
                    objects={(11, 0): 2},
                ),
            )
        else:
            assert kwargs["image"] is not None
        return await discover(*args, **kwargs)

    api.connection = SimpleNamespace(
        master=None,
        xknx=object(),
        interface_max_apdu_length=None,
        local_device_refusal=lambda *args: None,
        local_device_range_refusal=lambda *args: None,
        begin_operation=lambda kind, what: calls.append(what) is None,
        run_async=run_async,
        end_operation=lambda *args: calls.append("end"),
    )
    monkeypatch.setattr(recovery, "probe_and_identify", probe)
    monkeypatch.setattr(recovery, "discover", compare)
    monkeypatch.setattr(recovery, "_SETTLE_SECONDS", 0)
    monkeypatch.setattr(service, "_start_autofetch", lambda: None)
    monkeypatch.setattr(
        service, "_add_recovered", lambda *args: pytest.fail("unexpected project write")
    )
    service.auto_apply = True
    service.start_scan(_ADDRESS, _ADDRESS, automatic=True)
    return service, calls


def _finish(service: RecoverService) -> RecoverEntry:
    service.poll()
    service.poll()
    assert not service.busy and service.error is None
    (entry,) = service.entries
    assert entry.recovered is not None, entry.error
    return entry


def test_discovery_can_switch_and_rematch_without_the_bus(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, calls = _service(monkeypatch)
    entry = _finish(service)
    assert calls == ["1.1.5..1.1.5", "end", "discovery", "end"]
    assert entry.ambiguous and not entry.selected and entry.review_only
    assert len(entry.results) == 2 and entry.can_rematch
    api: Any = service._api
    api.connection.xknx = None
    entry.verify_changed = 0
    service.choose_candidate(_ADDRESS, 1)
    assert entry.verify_changed is None and not entry.selected
    assert entry.recovered and entry.recovered.application_id.endswith("0002")
    assert entry.hardware2program_ref_id == "HP-0002"
    entry.selected = True
    service.poll()
    snapshot = service.snapshot_text()
    api.catalog.items.clear()
    assert service.import_snapshot(snapshot, "saved") == 1
    (entry,) = service.entries
    assert entry.can_rematch and not entry.recoverable and not entry.selected
    api.catalog.items.append(product("0003", mask="MV-07B0"))
    service.start_compare([entry], offline=True)
    assert service._pending is not None
    service._pending.result(timeout=10)
    entry = _finish(service)
    assert (
        entry.review_only
        and entry.recovered
        and entry.recovered.application_id.endswith("0003")
    )
    assert len(calls) == 4 and not entry.applied
    entry.applied = True
    with pytest.raises(ValueError, match="scan again"):
        service.choose_candidate(_ADDRESS, 0)
    with pytest.raises(ValueError, match="already applied"):
        service.start_compare([entry], offline=True)


def test_aliases_share_decoding_but_do_not_resolve_a_tie(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _ = _service(monkeypatch)
    api: Any = service._api
    api.catalog.items = [
        product("0001", mask="MV-07B0", ref=ref) for ref in ("P-first", "P-second")
    ]
    entry = _finish(service)
    first, second = entry.catalog_candidates
    assert entry.results[first] is entry.results[second]
    assert first.product_ref_id != second.product_ref_id
    assert entry.ambiguous and not entry.selected
    service.choose_candidate(_ADDRESS, 1)
    assert entry.product_ref_id == second.product_ref_id


def test_stop_during_catalog_fetch_skips_read_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, calls = _service(monkeypatch)
    monkeypatch.setattr(
        service, "_start_autofetch", lambda: setattr(service, "_fetch_thread", object())
    )
    service.advance()
    assert service.busy and service.phase == "scanned"
    service.stop()
    service._fetch_thread = None
    service.advance()
    assert not service.busy and calls == ["1.1.5..1.1.5", "end"]


def test_only_a_proven_unique_fit_for_the_observed_version_is_selected() -> None:
    _, entry = identify(Catalog(product("a"), product("b")), master=master_data())
    a, b = entry.catalog_candidates
    different = replace(a, match_reason="different_version", application_version=0x22)
    device = RecoveredDevice(
        _ADDRESS,
        a.application_id,
        None,
        [],
        [],
        {},
        RecoveredParameters({}, [], compared=True),
        parameter_segments={"p": b"data"},
    )
    exact = CandidateResult(device)
    partial = CandidateResult(
        replace(device, parameters=replace(device.parameters, differing_bytes=1))
    )
    unknown = CandidateResult(replace(device, parameters=RecoveredParameters({}, [])))
    assert rank_candidates({a: partial, b: exact}) == ([b, a], True)
    assert rank_candidates({a: exact, b: exact}) == ([a, b], False)
    assert rank_candidates({a: unknown, b: exact}) == ([b, a], False)
    assert rank_candidates({a: partial, different: exact}) == ([different, a], False)
    assert rank_candidates({different: exact}) == ([different], False)
    assert rank_candidates({a: CandidateResult(error="failed"), b: exact}) == (
        [b, a],
        False,
    )
    assert not CandidateResult(replace(device, parameter_segments={})).comparable


@pytest.mark.parametrize("width", [340, 1100])
def test_render_discovery_preview_offline(
    monkeypatch: pytest.MonkeyPatch, width: int
) -> None:
    service, _ = _service(monkeypatch)
    entry = _finish(service)
    api: Any = service._api
    api.connection.xknx = None
    entry.selected = True
    panel = RecoverPanel(service)
    context = imgui.create_context()
    try:
        io = imgui.get_io()
        io.display_size = imgui.ImVec2(width, 600)
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        io.set_ini_filename("")
        # The table reserves the measured height of the action rows on the following frame.
        for _ in range(5):
            imgui.new_frame()
            imgui.set_next_window_size(imgui.ImVec2(width, 550))
            imgui.begin("Discovery")
            panel.render()
            overflow = imgui.get_scroll_max_x()
            imgui.end()
            imgui.end_frame()
        assert overflow == 0
        assert entry.selected and not entry.applied
    finally:
        imgui.destroy_context(context)
