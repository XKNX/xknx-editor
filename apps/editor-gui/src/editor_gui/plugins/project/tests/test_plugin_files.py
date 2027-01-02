"""Plugin Config's rows of file buttons with their explanations, and the product data import's
progress and result."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui import file_dialogs
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui.native_plugin import NativePluginPanel
from editor_gui.plugins.project.ui.plugin_files import ButtonRows, PluginFilesPanel
from editor_gui.strings import S as AppS

_DEVICE: Any = SimpleNamespace(node_id=4)
_PROJECT: Any = SimpleNamespace(generation=2)
ROWS = (
    (("Download Product Data", "Import Product Data…"), "first"),
    (("Folder…",), "second"),
)


@pytest.fixture
def context() -> Iterator[None]:
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1200, 600)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield
    imgui.destroy_context(ctx)


class _Files:
    """Presses one button of the rows and answers the file dialog it opens."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self._pressed = ""
        self._answer: Any = None
        for name in ("open_file", "save_file", "select_folder"):
            monkeypatch.setattr(file_dialogs, name, self._open)
        monkeypatch.setattr(
            ButtonRows, "button", lambda _rows, label: self._button(label)
        )
        monkeypatch.setattr(ButtonRows, "explain", lambda *_: None)

    def _open(self, *_args: Any, **_options: Any) -> Any:
        self._answer = None
        return SimpleNamespace(
            ready=lambda *_: self._answer is not None, result=lambda: self._answer
        )

    def _button(self, label: str) -> bool:
        pressed = label == self._pressed
        if pressed:
            self._pressed = ""
        return pressed

    def press(self, label: str) -> None:
        self._pressed = label

    def answer(self, answer: list[str] | str) -> None:
        self._answer = answer


def _in_window(draw: Callable[[], object]) -> None:
    imgui.new_frame()
    imgui.begin("Rows")
    draw()
    imgui.end()
    imgui.end_frame()


def _products(panel: PluginFilesPanel, provider: Any) -> None:
    capabilities: Any = SimpleNamespace(
        product_data_import=True,
        product_data_url="",
        product_data_filter=(),
        product_data_hint="",
        product_data_folder_hint="",
    )
    _in_window(lambda: panel.render_products(provider, capabilities, ButtonRows()))


def _frame(rows: ButtonRows, width: float) -> list[tuple[imgui.ImVec2, imgui.ImVec2]]:
    """(right bottom of a row's last button, left top of its explanation) per row."""
    imgui.new_frame()
    imgui.set_next_window_pos(imgui.ImVec2(0, 0))
    imgui.set_next_window_size(imgui.ImVec2(width, 400))
    imgui.begin("Rows")
    spots: list[tuple[imgui.ImVec2, imgui.ImVec2]] = []
    rows.frame()
    for labels, text in ROWS:
        for label in labels:
            rows.button(label)
        button = imgui.get_item_rect_max()
        rows.explain(text)
        spots.append((button, imgui.get_item_rect_min()))
    imgui.end()
    imgui.end_frame()
    return spots


def test_explanations_line_up_beside_the_widest_row(context: None) -> None:
    rows = ButtonRows()
    _frame(rows, 1100)
    (first_button, first), (second_button, second) = _frame(rows, 1100)
    assert first.x == second.x > first_button.x > second_button.x
    assert first.y < first_button.y and second.y < second_button.y


def test_explanations_go_below_their_row_where_they_do_not_fit(context: None) -> None:
    rows = ButtonRows()
    _frame(rows, 260)
    for button, explanation in _frame(rows, 260):
        assert explanation.y >= button.y


def test_a_row_without_a_button_shows_no_explanation(
    context: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = ButtonRows()
    shown: list[str] = []
    monkeypatch.setattr(imgui, "text_wrapped", shown.append)
    imgui.new_frame()
    imgui.begin("Rows")
    rows.frame()
    rows.explain("nothing to explain")
    imgui.end()
    imgui.end_frame()
    assert shown == []


def test_import_shows_progress_then_success_and_the_products(
    context: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    reported, release = threading.Event(), threading.Event()
    entries: list[dict[str, Any]] = []

    def import_product_data(paths: tuple[str, ...], progress: Any) -> list[Any]:
        assert paths == ("tool.zip",)
        progress(1, 2)
        reported.set()
        release.wait(60)
        entries.extend(
            [
                {
                    "order_number": "6136/30M-101",
                    "version": "1.0.1.0",
                    "supported": True,
                },
                {"order_number": "6136/30M", "version": "1.0.0.3", "supported": False},
            ]
        )
        return entries

    provider = SimpleNamespace(
        import_product_data=import_product_data, product_data_status=lambda: entries
    )
    project = SimpleNamespace(refresh_plugin_product_data=lambda: None)
    capabilities = SimpleNamespace(product_data_import=True)
    lines: list[str] = []
    monkeypatch.setattr(imgui, "text_unformatted", lines.append)
    monkeypatch.setattr(imgui, "text_wrapped", lines.append)
    monkeypatch.setattr(imgui, "text_colored", lambda _color, text: lines.append(text))
    panel = PluginFilesPanel()
    files = _Files(monkeypatch)
    files.press(S.PLUGIN_PRODUCT_IMPORT)
    _products(panel, provider)
    files.answer(["tool.zip"])
    panel.poll(project)
    assert reported.wait(60)
    panel.render_status(_DEVICE, _PROJECT, provider, capabilities)
    assert lines == [S.PLUGIN_PRODUCT_IMPORTING_PROGRESS.format(done=1, total=2)]
    release.set()
    future = panel._future
    assert future is not None
    future.result(60)
    panel.poll(project)
    lines.clear()
    panel.render_status(_DEVICE, _PROJECT, provider, capabilities)
    assert lines == [
        S.PLUGIN_PRODUCT_IMPORTED,
        S.PLUGIN_PRODUCT_LIST.format(products="6136/30M-101 (1.0.1.0)"),
        S.PLUGIN_PRODUCT_UNSUPPORTED.format(products="6136/30M (1.0.0.3)"),
    ]


def test_a_failed_import_shows_its_error(
    context: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    def import_product_data(paths: tuple[str, ...], progress: Any) -> list[Any]:
        raise ValueError("Import at least one main RCP product database")

    provider = SimpleNamespace(
        import_product_data=import_product_data, product_data_status=lambda: []
    )
    lines: list[str] = []
    monkeypatch.setattr(imgui, "text_colored", lambda _color, text: lines.append(text))
    panel = PluginFilesPanel()
    files = _Files(monkeypatch)
    files.press(AppS.URL_PROMPT_BROWSE_FOLDER)
    _products(panel, provider)
    files.answer("folder")
    panel.poll(SimpleNamespace())
    future = panel._future
    assert future is not None
    with pytest.raises(ValueError):
        future.result(60)
    panel.poll(SimpleNamespace())
    panel.render_status(
        _DEVICE, _PROJECT, provider, SimpleNamespace(product_data_import=True)
    )
    assert lines == ["Import at least one main RCP product database"]


@pytest.mark.parametrize("choice", ["create", "none", "cancel"])
def test_missing_group_addresses_ask_how_to_import(
    context: None, monkeypatch: pytest.MonkeyPatch, choice: str
) -> None:
    from xknxeditor.app.plugins.project.service import MissingGroupAddresses

    calls: list[str] = []
    device = SimpleNamespace(node_id=4)

    def import_plugin_project(
        _device: Any, data: bytes, *, group_addresses: str
    ) -> list[Any]:
        assert data == b"file"
        calls.append(group_addresses)
        if group_addresses == "link":
            raise MissingGroupAddresses(
                "Group addresses missing from the project: 1/2/3", [0x0A03]
            )
        return []

    project = SimpleNamespace(
        generation=2,
        revision=1,
        refuse_removed_links=nullcontext,
        find_device_by_node_id=lambda node_id: device if node_id == 4 else None,
        import_plugin_project=import_plugin_project,
    )
    panel = PluginFilesPanel()
    panel._import_project(project, (2, 4), b"file")  # type: ignore[arg-type]
    assert calls == ["link"]
    assert panel._missing is not None and not panel._errors
    label = {
        "create": S.PLUGIN_IMPORT_CREATE_GROUP_ADDRESSES,
        "none": S.PLUGIN_IMPORT_WITHOUT_GROUP_ADDRESSES,
        "cancel": S.BTN_CANCEL,
    }[choice]
    button = imgui.button
    monkeypatch.setattr(
        imgui, "button", lambda text, *a: button(text, *a) or text == label
    )
    lines: list[str] = []
    monkeypatch.setattr(imgui, "text_wrapped", lines.append)
    imgui.new_frame()
    imgui.begin("Files")
    # Another device does not show the question.
    capabilities = SimpleNamespace(import_without_links=True)
    panel.render_missing_group_addresses(
        SimpleNamespace(node_id=5), project, capabilities
    )  # type: ignore[arg-type]
    assert not lines
    panel.render_missing_group_addresses(device, project, capabilities)  # type: ignore[arg-type]
    imgui.end()
    imgui.end_frame()
    assert lines == [
        S.PLUGIN_IMPORT_MISSING_GROUP_ADDRESSES.format(
            message="Group addresses missing from the project: 1/2/3"
        )
    ]
    assert calls == ["link"] + ([] if choice == "cancel" else [choice])
    assert panel._missing is None


def test_the_missing_group_addresses_question_ends_with_its_project(
    context: None,
) -> None:
    panel = PluginFilesPanel()
    panel._missing = ((2, 4), b"file", "message")
    panel.render_missing_group_addresses(  # type: ignore[arg-type]
        SimpleNamespace(node_id=4),
        SimpleNamespace(generation=3),
        SimpleNamespace(import_without_links=True),
    )
    assert panel._missing is None


def test_import_without_links_is_offered_only_where_the_provider_can(
    context: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    panel = PluginFilesPanel()
    panel._missing = ((2, 4), b"file", "message")
    buttons: list[str] = []
    monkeypatch.setattr(imgui, "button", lambda text, *a: buttons.append(text) or False)
    lines: list[str] = []
    monkeypatch.setattr(imgui, "text_wrapped", lines.append)
    imgui.new_frame()
    imgui.begin("Files")
    panel.render_missing_group_addresses(  # type: ignore[arg-type]
        SimpleNamespace(node_id=4),
        SimpleNamespace(generation=2),
        SimpleNamespace(import_without_links=False),
    )
    imgui.end()
    imgui.end_frame()
    assert buttons == [S.PLUGIN_IMPORT_CREATE_GROUP_ADDRESSES, S.BTN_CANCEL]
    assert lines == [
        S.PLUGIN_IMPORT_CREATE_MISSING_GROUP_ADDRESSES.format(message="message")
    ]
    assert panel._missing is not None


@pytest.mark.parametrize("switched", [False, True])
def test_the_project_file_chosen_goes_to_the_device_it_was_asked_for(
    context: None, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, switched: bool
) -> None:
    source = tmp_path / "panel.prj"
    source.write_bytes(b"panel")
    imported: list[bytes] = []
    project: Any = SimpleNamespace(
        generation=2,
        find_device_by_node_id=lambda _node_id: _DEVICE,
        refuse_removed_links=nullcontext,
        import_plugin_project=lambda _device, data, **_options: (
            imported.append(data) or []
        ),
    )
    capabilities: Any = SimpleNamespace(
        project_file_extension=".prj", compiled_file_import=False, configured=False
    )
    files = _Files(monkeypatch)
    panel = PluginFilesPanel()
    files.press(S.SMARTTOUCH_BTN_IMPORT_PROJECT)
    _in_window(lambda: panel.render_files(_DEVICE, project, capabilities, ButtonRows()))
    panel.poll(project)
    assert imported == []
    if switched:
        project.generation += 1
    files.answer([str(source)])
    panel.poll(project)
    assert imported == ([] if switched else [b"panel"])


def test_the_project_file_is_written_where_it_was_chosen(
    context: None, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    saved: list[str] = []
    monkeypatch.setattr(file_dialogs, "saved", saved.append)
    project: Any = SimpleNamespace(
        generation=2, export_plugin_project=lambda _device: b"panel"
    )
    capabilities: Any = SimpleNamespace(
        project_file_extension=".prj",
        compiled_file_import=False,
        compiled_file_extension="",
        configured=True,
        project_file_export=True,
    )
    files = _Files(monkeypatch)
    panel = PluginFilesPanel()
    files.press(S.SMARTTOUCH_BTN_EXPORT_PROJECT)
    _in_window(lambda: panel.render_files(_DEVICE, project, capabilities, ButtonRows()))
    target = str(tmp_path / "out.prj")
    files.answer(target)
    panel.poll(project)
    assert Path(target).read_bytes() == b"panel"
    assert saved == [target]


def test_a_configuration_file_is_read_and_written_where_it_was_chosen(
    context: None, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source, target = tmp_path / "in.json", tmp_path / "out.json"
    source.write_bytes(b"in")
    imported: list[bytes] = []
    project: Any = SimpleNamespace(
        generation=2,
        find_device_by_node_id=lambda _node_id: _DEVICE,
        refuse_removed_links=nullcontext,
        import_plugin_config=lambda _device, data, **_options: (
            imported.append(data) or []
        ),
        export_plugin_config=lambda _device: b"out",
    )
    capabilities: Any = SimpleNamespace(configured=True)
    files = _Files(monkeypatch)
    panel = NativePluginPanel()

    def choose(button: str, answer: list[str] | str) -> None:
        files.press(button)
        _in_window(
            lambda: panel._config_files(
                _DEVICE, project, capabilities, ButtonRows(), "tool"
            )
        )
        files.answer(answer)
        panel._dialogs.poll()

    choose(S.PLUGIN_NATIVE_EXPORT, str(target))
    assert target.read_bytes() == b"out" and imported == []
    choose(S.PLUGIN_NATIVE_IMPORT, [str(source)])
    assert imported == [b"in"]
