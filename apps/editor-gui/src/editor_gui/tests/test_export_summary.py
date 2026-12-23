"""The window shown after a .knxproj export: it names the file written and stays open until it is
closed, also next to the window of an export through the installed tool (the same title)."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.main import KnxGuiApp
from editor_gui.strings import S
from xknxeditor.proj.core.knxproj_export import ExportResult


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1000, 800)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


def _app() -> Any:
    return SimpleNamespace(
        _export_summary=ExportResult(schema="23", project_name="Haus"),
        _export_summary_path="/files/Haus.knxproj",
        _export_summary_schema="project/23",
        _export_summary_at="07.12.2026 12:51",
        _export_summary_signer=None,
        _export_summary_session=1,
        _project_service=SimpleNamespace(download_generation=1),
        _export_summary_requested=True,
        _export_summary_incompat_rows=[],
        _schema_incompat_devices=lambda _products: [],
        _ets_result=None,
        _ets_result_requested=False,
    )


def _frame(app: Any) -> None:
    imgui.new_frame()
    KnxGuiApp._render_export_summary_modal(app)
    KnxGuiApp._render_ets_result_modal(app)
    imgui.end_frame()


@pytest.mark.usefixtures("context")
def test_the_summary_names_the_file_and_stays_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    texts: list[str] = []
    real = imgui.text_wrapped

    def text_wrapped(text: str, *args: object) -> None:
        texts.append(text)
        real(text, *args)  # type: ignore[arg-type]

    monkeypatch.setattr(imgui, "text_wrapped", text_wrapped)
    app = _app()
    for _ in range(4):
        texts.clear()
        _frame(app)
    assert S.EXPORT_SUMMARY_INTRO.format(name="Haus.knxproj") in texts


@pytest.mark.usefixtures("context")
@pytest.mark.parametrize("signer", [None, object()])
def test_the_summary_names_files_without_a_reliable_signature(
    monkeypatch: pytest.MonkeyPatch, signer: object | None
) -> None:
    texts: list[str] = []
    bullets: list[str] = []
    monkeypatch.setattr(imgui, "text_wrapped", lambda text: texts.append(text))
    monkeypatch.setattr(imgui, "bullet_text", lambda text: bullets.append(text))
    app = _app()
    app._export_summary_signer = signer
    files = ["P-1/UserFiles/план.pdf", "P-1/UserFiles/схема.pdf"]
    app._export_summary = ExportResult(
        schema="23", unverifiable_folders=["P-1"], unverifiable_files=files
    )
    for _ in range(4):
        texts.clear()
        bullets.clear()
        _frame(app)

    assert bullets == files
    (warning,) = [text for text in texts if S.EXPORT_SUMMARY_UNSIGNED in text]
    # a requested certificate that was left out is explained too
    assert (S.EXPORT_SUMMARY_NOT_CERTIFIED in warning) == (signer is not None)
