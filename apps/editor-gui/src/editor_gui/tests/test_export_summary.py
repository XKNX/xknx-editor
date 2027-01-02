"""The window shown after a .knxproj export: it names the file written and stays open until it is
closed, also next to the window of an export through the installed tool (the same title)."""

from __future__ import annotations

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui.app.knxproj_export import (
    _missing_reason,  # pyright: ignore[reportPrivateUsage]
)
from editor_gui.classic import KnxGuiApp
from editor_gui.strings import S
from editor_gui.tests.app_patch import patch_app_global
from xknxeditor.app.export_outcome import ExportTarget
from xknxeditor.app.plugins.project.messages import S as PROJECT_S
from xknxeditor.proj.core.control_characters import CleanedText
from xknxeditor.proj.core.knxproj_export import ExportResult
from xknxeditor.proj.core.missing_products import MissingProduct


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
        _export_summary_target=ExportTarget.ETS6,
        _export_summary_signer=None,
        _export_summary_requested=True,
        _export_summary_incompat_rows=[],
        _export_summary_left_out=[],
        _export_summary_damaged=[],
        _export_summary_leave_out=[],
        _export_summary_session=1,
        _project_service=SimpleNamespace(download_generation=1),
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
@pytest.mark.parametrize("placeholder", [True, False])
def test_the_summary_does_not_call_a_file_signed_that_was_exported_without_a_key(
    monkeypatch: pytest.MonkeyPatch, placeholder: bool
) -> None:
    wrapped: list[str] = []
    cells: list[str] = []
    monkeypatch.setattr(imgui, "text_wrapped", lambda text: wrapped.append(text))
    monkeypatch.setattr(imgui, "text_disabled", lambda text: cells.append(text))
    monkeypatch.setattr(imgui, "text", lambda text: cells.append(text))
    app = _app()
    app._export_summary = ExportResult(
        schema="23", signed=True, placeholder_key=placeholder
    )
    for _ in range(4):
        wrapped.clear()
        cells.clear()
        _frame(app)

    signed = cells[cells.index(S.EXPORT_SUMMARY_SIGNED) + 1]
    assert signed == (S.EXPORT_SUMMARY_NO if placeholder else S.EXPORT_SUMMARY_YES)
    warning = S.EXPORT_SUMMARY_NO_KEY.format(place=S.SIGNING_KEY_PLACE)
    assert (warning in wrapped) is placeholder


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


@pytest.mark.usefixtures("context")
def test_leaving_devices_out_of_the_file_says_nothing_of_their_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The project keeps the devices, and so their KNX Secure keys."""
    texts: list[str] = []
    monkeypatch.setattr(imgui, "text_wrapped", lambda text: texts.append(text))
    app = _app()
    app._export_summary = ExportResult(
        schema="20", schema_incompatible_products=["M-0001"]
    )
    app._export_summary_incompat_rows = [(7, "1.1.7"), (8, "1.1.8")]
    app._project_service.loaded_key_ids = lambda: {7}
    for _ in range(4):
        texts.clear()
        _frame(app)
    assert PROJECT_S.DELETE_LOADED_KEYS(1).format(count=1) not in texts
    (warning,) = [text for text in texts if S.EXPORT_SUMMARY_INCOMPAT in text]
    assert S.EXPORT_SUMMARY_INCOMPAT_LEAVE_OUT(2) in warning


@pytest.mark.usefixtures("context")
@pytest.mark.parametrize("rows", [[], [(7, "1.1.7")], [(7, "1.1.7"), (8, "1.1.8")]])
def test_the_summary_names_the_devices_missing_in_the_file(
    monkeypatch: pytest.MonkeyPatch, rows: list[tuple[int, str]]
) -> None:
    texts: list[str] = []
    bullets: list[str] = []
    monkeypatch.setattr(imgui, "text_wrapped", lambda text: texts.append(text))
    monkeypatch.setattr(imgui, "bullet_text", lambda text: bullets.append(text))
    app = _app()
    app._export_summary_left_out = rows
    for _ in range(4):
        texts.clear()
        bullets.clear()
        _frame(app)
    assert bullets == [label for _nid, label in rows]
    assert (S.EXPORT_SUMMARY_LEFT_OUT(len(rows)) in texts) is bool(rows)


@pytest.mark.usefixtures("context")
def test_nothing_is_offered_when_no_device_uses_the_product_data(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    labels: list[str] = []

    def buttons(*shown: str) -> None:
        labels[:] = shown

    patch_app_global(monkeypatch, "dialog_buttons", buttons)
    app = _app()
    app._export_summary = ExportResult(
        schema="20", schema_incompatible_products=["M-0001"]
    )
    for _ in range(4):
        _frame(app)
    assert labels == [S.BTN_OPEN_FOLDER, S.EXPORT_SUMMARY_CLOSE]


@pytest.mark.usefixtures("context")
def test_the_summary_names_texts_with_control_characters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    texts: list[str] = []
    bullets: list[str] = []
    monkeypatch.setattr(imgui, "text_wrapped", lambda text: texts.append(text))
    monkeypatch.setattr(imgui, "bullet_text", lambda text: bullets.append(text))
    app = _app()
    _frame(app)
    assert S.EXPORT_CLEANED_TEXTS not in texts
    app._export_summary = ExportResult(
        schema="23",
        cleaned_texts=[
            CleanedText("GroupAddress", "Name", "Licht Küche"),
            CleanedText("DeviceInstance", "Comment", "two\nlines"),
        ],
    )
    for _ in range(4):
        texts.clear()
        bullets.clear()
        _frame(app)
    assert S.EXPORT_CLEANED_TEXTS in texts
    assert bullets == ["Licht Küche", "two lines"]

    # Drawn in every frame: a very long list is cut, the log has it all.
    app._export_summary.cleaned_texts *= 200
    bullets.clear()
    _frame(app)
    assert (len(bullets), bullets[-1]) == (201, "…")


@pytest.mark.usefixtures("context")
@pytest.mark.parametrize("count", [0, 1, 2])
def test_the_summary_names_the_devices_without_their_product(
    monkeypatch: pytest.MonkeyPatch, count: int
) -> None:
    texts: list[str] = []
    bullets: list[str] = []
    monkeypatch.setattr(imgui, "text_wrapped", lambda text: texts.append(text))
    monkeypatch.setattr(imgui, "bullet_text", lambda text: bullets.append(text))
    app = _app()
    missing = [
        MissingProduct(n, f"1.1.{n} Button", f"M-0001_H-1_P-{n}", "Black", "5192 01")
        for n in range(count)
    ]
    app._export_summary = ExportResult(schema="23", missing_products=missing)
    for _ in range(4):
        texts.clear()
        bullets.clear()
        _frame(app)
    assert bullets == [f"1.1.{n} Button (Black 5192 01)" for n in range(count)]
    assert (S.EXPORT_SUMMARY_NO_PRODUCT(count) in texts) is bool(count)


def test_a_file_that_cannot_be_used_names_the_devices_too() -> None:
    result = ExportResult(
        schema="23",
        missing_references=["hardware2program M-0001_H-1_HP-1"],
        missing_products=[MissingProduct(7, "", "M-0001_H-1_P-1")],
    )
    reason = _missing_reason(result)
    assert "hardware2program M-0001_H-1_HP-1" in reason
    assert reason.endswith("- 7 (M-0001_H-1_P-1)")
    result.missing_products = []
    assert S.EXPORT_SUMMARY_NO_PRODUCT(1) not in _missing_reason(result)


@pytest.mark.usefixtures("context")
def test_the_summary_names_damaged_product_files(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    texts: list[str] = []
    bullets: list[str] = []
    monkeypatch.setattr(imgui, "text_wrapped", lambda text: texts.append(text))
    monkeypatch.setattr(imgui, "bullet_text", lambda text: bullets.append(text))
    app = _app()
    app._export_summary_damaged = ["/products/a.knxprod"]
    for _ in range(4):
        texts.clear()
        bullets.clear()
        _frame(app)
    assert S.EXPORT_DAMAGED_PRODUCTS(1) in texts
    assert bullets == ["/products/a.knxprod"]


def test_a_file_that_cannot_be_used_names_the_damaged_product_files() -> None:
    result = ExportResult(
        schema="23", missing_references=["hardware2program M-0001_H-1_HP-1"]
    )
    reason = _missing_reason(result, ["/products/a.knxprod"])
    assert reason.endswith(f"{S.EXPORT_DAMAGED_PRODUCTS(1)}\n- /products/a.knxprod")
