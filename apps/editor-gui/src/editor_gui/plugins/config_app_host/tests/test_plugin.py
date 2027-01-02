from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui import web
from editor_gui.app import integrations
from editor_gui.plugins.config_app_host import plugin
from editor_gui.plugins.config_app_host.strings import S
from xknxeditor.app.device_plugins import ConfigurationApp
from xknxeditor.app.plugins.project.manufacturer_tool import Coverage, ManufacturerTool
from xknxeditor.config_app_host import service
from xknxeditor.config_app_host.cache import Refused


@pytest.fixture
def panel(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[plugin.ConfigAppPlugin, Any]]:
    monkeypatch.setattr(service, "config_dir", lambda: tmp_path)
    monkeypatch.setattr(service, "binary", lambda: tmp_path / "host")
    monkeypatch.setattr(service, "load_settings", lambda _: {})
    monkeypatch.setattr(service, "save_settings", lambda *_: True)
    project = SimpleNamespace(
        generation=1,
        is_open=False,
        subscribe=lambda *_: None,
        manufacturer_tool=lambda _: ManufacturerTool(),
        configuration_packages=lambda _=None: [],
    )
    app = SimpleNamespace(id="M-0001_A-0001-01-0000", program=None)
    device = SimpleNamespace(
        node_id=2, app=app, configuration_app=None, download_plugin_required=True
    )
    apps = service.ConfigAppService(SimpleNamespace(project=project))
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.set_ini_filename("")
    io.display_size = imgui.ImVec2(900, 700)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield plugin.ConfigAppPlugin(apps), device
    imgui.destroy_context(ctx)


def test_host_availability(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(integrations.host, "home_assistant", lambda: False)
    monkeypatch.setattr(web, "active_hub", None)
    monkeypatch.setattr(integrations, "binary", lambda: None)
    assert not integrations.config_app_enabled()
    monkeypatch.setattr(integrations, "binary", lambda: tmp_path / "host")
    assert integrations.config_app_enabled()
    monkeypatch.setattr(web, "active_hub", object())
    assert integrations.config_app_enabled()
    monkeypatch.setattr(integrations.host, "home_assistant", lambda: True)
    assert not integrations.config_app_enabled()


def test_plugin_device_can_choose_without_package(
    panel: tuple[plugin.ConfigAppPlugin, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    tab, device = panel
    assert tab.device_tab(device) == S.TAB
    labels: list[str] = []
    monkeypatch.setattr(imgui, "button", lambda text: labels.append(text) or False)
    imgui.new_frame()
    tab.render_device_tab(device)
    imgui.end_frame()
    assert S.ADD in labels and S.OPEN not in labels
    assert tab.device_tab_notice(device) is None
    monkeypatch.setattr(
        tab.service.api.project,
        "manufacturer_tool",
        lambda _: ManufacturerTool(Coverage.FULL),
    )
    assert tab.device_tab(device) == S.TAB
    device.download_plugin_required = False
    assert tab.device_tab(device) is None
    device.configuration_app = "App"
    assert tab.device_tab(device) == S.TAB


def test_device_with_a_native_tab_gets_the_tab(panel, monkeypatch):
    from xknxeditor.app.plugins.project.manufacturer_tool import ToolTab

    tab, device = panel
    device.download_plugin_required = False
    assert tab.device_tab(device) is None
    monkeypatch.setattr(
        tab.service.api.project,
        "manufacturer_tool",
        lambda _: ManufacturerTool(Coverage.PARTIAL, ToolTab.GRIESSER),
    )
    assert tab.device_tab(device) == S.TAB


def test_add_is_offered_in_the_palette_only(panel):
    tab, _ = panel
    assert not tab.in_menu_bar
    assert [action.label for action in tab.menu_actions()] == [S.ADD]


@pytest.mark.parametrize("accept", [False, True])
def test_approval_is_for_shown_bytes(
    panel: tuple[plugin.ConfigAppPlugin, Any],
    monkeypatch: pytest.MonkeyPatch,
    accept: bool,
) -> None:
    tab, device = panel
    app = ConfigurationApp("T", "Test", (device.app.id,), data=b"first")
    monkeypatch.setattr(
        tab.service.api.project, "configuration_packages", lambda _=None: [app]
    )
    package = tab.service.assigned(device)
    launched: list[str] = []
    monkeypatch.setattr(tab.service, "start", lambda _, sha: launched.append(sha))
    monkeypatch.setattr(imgui, "button", lambda label: label == S.OPEN)
    seen: list[tuple[str, ...]] = []

    def click(*buttons: str) -> int:
        seen.append(buttons)
        return 0 if accept else 1

    monkeypatch.setattr(plugin, "dialog_buttons", click)
    imgui.new_frame()
    tab.render_device_tab(device)
    imgui.end_frame()
    assert seen == [(S.TRUST, S.CANCEL)]
    assert launched == ([package.sha256] if accept else [])
    assert tab.service.assigned(device).approved is accept
    app = ConfigurationApp("T", "Test", (device.app.id,), data=b"second")
    assert not tab.service.assigned(device).approved


@pytest.mark.parametrize(
    "state",
    [
        "exporting",
        "starting",
        "open",
        "checking",
        "review",
        "blocked",
        "canceled",
        "error",
        "unchanged",
        "other",
    ],
)
def test_run_display(panel, monkeypatch, state):
    tab, device = panel
    app = ConfigurationApp("T", "Test", (device.app.id,), data=b"package")
    package = service.Package(app, None, app.sha256, True)
    stamp = ("rev", 1, 1, (1, ""))
    tab.service.api.project.config_app_stamp = lambda: stamp
    tab.service.api.project.find_device_by_node_id = lambda _: None
    tab.service.current = service.Session(
        5 if state == "other" else device.node_id,
        device.app.id,
        package,
        stamp,
        "en-US",
        {},
        status="open" if state == "other" else state,
        blocks=["SecretInProject"] if state == "blocked" else [],
        error="The app requires the type X." if state == "error" else None,
    )
    labels = []
    loading = []
    monkeypatch.setattr(imgui, "text_wrapped", labels.append)
    monkeypatch.setattr(imgui, "text_disabled", loading.append)
    imgui.new_frame()
    tab.render_device_tab(device)
    imgui.end_frame()
    shown = "open" if state == "other" else state
    # Whatever is still running turns a spinner beside its step.
    assert S.STATUS[shown] in (
        loading if shown in ("exporting", "starting", "checking") else labels
    )
    if state == "blocked":
        assert S.reason("SecretInProject") in labels
        assert "SecretInProject" not in labels
    if state == "error":
        assert labels[-2:] == [S.FAILED, "The app requires the type X."]
        assert S.STATUS["blocked"] not in labels


def test_failed_action_shows_why_and_logs_once(panel, monkeypatch, caplog):
    tab, device = panel

    def refuse(_device):
        raise ValueError("Settings unavailable")

    monkeypatch.setattr(tab.service, "assigned", refuse)
    labels = []
    monkeypatch.setattr(imgui, "text_wrapped", labels.append)
    for _ in range(3):
        imgui.new_frame()
        tab.render_device_tab(device)
        imgui.end_frame()
    assert labels[-2:] == [S.FAILED, "Settings unavailable"]
    assert [r.getMessage() for r in caplog.records if r.exc_info] == [
        "ETSApp tab failed"
    ]


@pytest.mark.parametrize(
    "coverage", [Coverage.FULL, Coverage.PARTIAL, Coverage.READ_ONLY]
)
def test_assigned_app_is_secondary(panel, monkeypatch, coverage):
    from xknxeditor.app.plugins.project.manufacturer_tool import ToolTab

    tab, device = panel
    app = ConfigurationApp("T", "Test", (device.app.id,), data=b"first")
    monkeypatch.setattr(
        tab.service.api.project,
        "manufacturer_tool",
        lambda _: ManufacturerTool(coverage, ToolTab.GRIESSER),
    )
    monkeypatch.setattr(
        tab.service.api.project, "configuration_packages", lambda _: [app]
    )
    device.download_plugin_required = False
    assert tab.device_tab(device) == S.TAB
    shown = []
    monkeypatch.setattr(imgui, "text_wrapped", shown.append)
    imgui.new_frame()
    tab.render_device_tab(device)
    imgui.end_frame()
    assert shown[0] == S.NATIVE.format(tab="Griesser")
    assert S.TAB in tab.device_tab_notice(device)


def test_add_file_runs_after_render(panel, monkeypatch, tmp_path):
    tab, _ = panel
    tasks = []
    monkeypatch.setattr(
        service.running_tasks, "start", lambda _, work, **kwargs: tasks.append(work)
    )
    path = tmp_path / "added.etsapp"
    tab._dialog = SimpleNamespace(ready=lambda _: True, result=lambda: [str(path)])
    reads = []
    tab.service.api.project.wake_ui = lambda: None
    tab.service.api.notify = reads.append
    monkeypatch.setattr(tab.service.cache, "add", reads.append)
    tab.render_window()
    assert not reads
    tasks.pop()()
    tab.render_window()
    assert reads == [path, S.ADDED]


def test_refused_file_says_why(panel, monkeypatch, tmp_path):
    import zipfile

    tab, _ = panel
    monkeypatch.setattr(
        service.running_tasks, "start", lambda _, work, **kwargs: work()
    )
    path = tmp_path / "service.etsapp"
    with zipfile.ZipFile(path, "w") as file:
        file.writestr(
            "AddInManifest.xml",
            '<Knxapp AppId="M00C9-A0001"><DisplayNames><DisplayName Name="Service"/>'
            "</DisplayNames></Knxapp>",
        )
    told = []
    tab.service.api.project.wake_ui = lambda: None
    tab.service.api.warn = told.append
    for chosen in (path, tmp_path / "missing.etsapp"):
        tab._dialog = SimpleNamespace(
            ready=lambda _: True, result=lambda c=chosen: [str(c)]
        )
        tab.render_window()
        tab.render_window()
    assert told[0] == S.refused(Refused("project", "Service"))
    assert "Service" in told[0] and "whole project" in told[0]
    assert told[1] == S.refused(Refused("unreadable"))
    assert told[0] != told[1]


def test_reason_uses_the_affected_category():
    from editor_gui.plugins.project.strings import S as project_strings

    assert project_strings.TOOLS_DIFF_GAS in S.reason("GroupAddress")
    assert project_strings.TOOLS_DIFF_PROJECT in S.reason("Project")
    assert S.CATEGORIES["BinaryData"] in S.reason("BinaryData/file")
    assert S.CATEGORIES["ParameterInstanceRef"] in S.reason("ParameterInstanceRef")
    assert S.CATEGORIES["ComObjectInstanceRef"] in S.reason("ComObjectInstanceRef")
    assert S.reason("Verification") != S.reason("project_revision")


@pytest.fixture
def stream(panel, monkeypatch, tmp_path):
    from editor_gui.web.server import WebHub
    from xknxeditor.config_app_host import messages, run
    from xknxeditor.config_app_host.stream import Stage

    tab, device = panel
    hub = WebHub(tmp_path / "files")
    imgui.get_io().config_mac_osx_behaviors = False
    monkeypatch.setattr(web, "active_hub", hub)
    app = ConfigurationApp("T", "Test", (device.app.id,), data=b"package")
    stage = Stage(hub.wake.set)
    control = run.Control(True, stage)
    tab.service.current = service.Session(
        device.node_id,
        device.app.id,
        service.Package(app, None, app.sha256, True),
        ("rev", 1, 1, (1, "")),
        "en-US",
        messages.labels(),
        control=control,
        status="open",
    )
    sent = []
    monkeypatch.setattr(
        control, "send", lambda kind, **args: sent.append(dict(kind=kind, **args))
    )
    return tab, device, hub, stage.events, sent


def test_stage_texture_and_input(stream, monkeypatch):
    from editor_gui.imgui_context import current_context
    from editor_gui.tests.web_support import _body

    tab, device, hub, events, sent = stream
    io = imgui.get_io()

    def draw():
        imgui.new_frame()
        tab.render_window()
        imgui.set_next_window_pos(imgui.ImVec2(0, 0))
        imgui.set_next_window_size(imgui.ImVec2(295, 410))
        imgui.begin("Panel")
        tab.render_device_tab(device)
        pos = imgui.get_item_rect_min()
        imgui.end()
        imgui.render()
        return pos

    pixels = bytes([0, 1, 2, 255]) * 12
    events.put(dict(question=None))
    events.put(dict(rect=[4, 3, 0, 0, 4, 3], pixels=pixels))
    pos = draw()
    assert any(m["kind"] == "size" and m["x"] <= 295 for m in sent)
    io.add_mouse_pos_event(pos.x + 15, pos.y + 20)
    io.add_mouse_button_event(0, True)
    draw()
    assert not any(m["kind"] in ("button", "move") for m in sent)
    io.add_mouse_button_event(0, False)
    draw()
    events.put(dict(question="help"))
    events.put(dict(rect=[4, 3, 1, 0, 1, 1], pixels=b"abcd"))
    events.put(dict(cursor=32513))
    events.put(dict(caret=[2, 1]))
    pos = draw()
    assert (
        _body(hub.textures.snapshot()[0])[1][32:] == pixels[:4] + b"abcd" + pixels[8:]
    )

    def resize():
        request = next(m for m in reversed(sent) if m["kind"] == "size")
        w, h = request["x"], request["y"]
        events.put(dict(rect=[w, h, 0, 0, w, h], pixels=bytes(w * h * 4)))
        return draw()

    pos = resize()
    if tab._view._requested:
        pos = resize()
    io.add_mouse_pos_event(pos.x + 30, pos.y + 50)
    io.add_key_event(imgui.Key.mod_ctrl, True)
    io.add_mouse_button_event(1, True)
    draw()
    assert imgui.get_mouse_cursor() == imgui.MouseCursor_.text_input
    assert current_context().platform_ime_data.want_visible
    assert sent.index(dict(kind="key", code=17, down=True)) < next(
        i for i, event in enumerate(sent) if event["kind"] == "button"
    )
    io.add_key_event(imgui.Key.mod_ctrl, False)
    io.add_mouse_button_event(1, False)
    draw()
    io.add_mouse_wheel_event(0, -1)
    draw()
    io.add_key_event(imgui.Key.left_arrow, True)
    draw()
    io.add_key_event(imgui.Key.left_arrow, False)
    draw()
    io.add_input_characters_utf8("ü")
    draw()
    assert [
        m.get("down", False) for m in sent if m["kind"] == "button" and m["code"] == 1
    ] == [True, False]
    assert [
        m.get("down", False) for m in sent if m["kind"] == "key" and m["code"] == 37
    ] == [True, False]
    assert any(m["kind"] == "wheel" and m["code"] == -120 for m in sent)
    assert dict(kind="text", text="ü") in sent
    monkeypatch.setattr(
        imgui, "button", lambda text: text == tab.service.current.labels["done"]
    )
    draw()
    assert sent[-1] == dict(kind="done")
    events.put(dict(question=None))
    draw()
    assert dict(kind="blur") in sent
    tab.service.close()
    tab.render_window()
    assert not hub.textures.snapshot()


def test_browser_dialogs_and_clipboard(stream, monkeypatch):
    from editor_gui.web.dialogs import WebOpenFile, WebSaveFile, WebSelectFolder

    tab, _, hub, events, sent = stream
    opened = []
    monkeypatch.setattr(hub, "open_url", opened.append)
    monkeypatch.setattr(hub, "offer_file", lambda path, **_: opened.append(path))
    monkeypatch.setattr(imgui, "set_clipboard_text", opened.append)
    root = hub.files.root
    (root / "a.txt").write_text("test")
    for kind, cls, answer, chosen in [
        ("open", WebOpenFile, dict(names=["a.txt", "../missing"]), ["a.txt"]),
        ("save", WebSaveFile, dict(name="out"), ["out.txt"]),
        ("folder", WebSelectFolder, dict(name=""), [""]),
    ]:
        events.put(
            dict(
                pick=kind,
                title="",
                name="",
                extension="txt",
                filters=["Text", "*.txt"],
                many=True,
            )
        )
        tab.render_window()
        picker = tab._view._picker
        assert isinstance(picker, cls)
        picker.answer(dict(ok=True, **answer))
        tab.render_window()
        assert sent[-1] == dict(
            kind="files", filter=1, paths=[str(root / n) for n in chosen]
        )
    events.put(dict(file=str(root / "a.txt")))
    events.put(dict(url="https://example.org"))
    events.put(dict(copy="Test"))
    tab.render_window()
    assert opened == [root / "a.txt", "https://example.org", "Test"]


def test_stage_owns_shortcuts_and_cancels_input(stream):
    from editor_gui.app.menus import MenusMixin

    tab, device, hub, events, sent = stream
    io = imgui.get_io()
    io.config_input_trickle_event_queue = False
    calls = []
    menus = SimpleNamespace(
        _progress_in_front=lambda: False,
        _undo=lambda: calls.append("undo"),
        _after_open_edit=lambda *a, **kw: calls.append("save"),
        _open_palette=lambda: calls.append("palette"),
        _project_service=SimpleNamespace(is_open=True),
    )

    def draw(width=400):
        imgui.new_frame()
        tab.render_window()
        imgui.set_next_window_pos(imgui.ImVec2(0, 0))
        imgui.set_next_window_size(imgui.ImVec2(width, 410))
        imgui.begin("Panel")
        tab.render_device_tab(device)
        pos = imgui.get_item_rect_min()
        imgui.end()
        imgui.render()
        return pos

    tab.service.current.status = "starting"
    events.put(dict(question=""))
    draw()
    size = next(m for m in sent if m["kind"] == "size")
    w, h = size["x"], size["y"]
    events.put(dict(rect=[w, h, 0, 0, w, h], pixels=bytes(w * h * 4)))
    pos = draw()
    io.add_mouse_pos_event(pos.x + 25, pos.y + 15)
    io.add_key_event(imgui.Key.mod_shift, True)
    io.add_mouse_wheel_event(0, -1)
    draw()
    assert sent.index(dict(kind="key", code=16, down=True)) < next(
        i for i, m in enumerate(sent) if m["kind"] == "wheel"
    )
    io.add_key_event(imgui.Key.mod_shift, False)
    io.add_mouse_button_event(0, True)
    draw()
    assert hub.stage_keyboard
    io.add_key_event(imgui.Key.mod_ctrl, True)
    for key in (imgui.Key.z, imgui.Key.s, imgui.Key.p):
        io.add_key_event(key, True)
        imgui.new_frame()
        MenusMixin._handle_shortcuts(menus)
        tab.render_window()
        imgui.begin("Panel")
        tab.render_device_tab(device)
        imgui.end()
        assert not imgui.is_key_pressed(key)
        imgui.render()
        io.add_key_event(key, False)
    assert not calls
    assert {m["code"] for m in sent if m["kind"] == "key" and m["down"]} >= {90, 83, 80}
    hub._release()
    io.add_focus_event(False)
    draw()
    assert not hub.stage_keyboard
    assert dict(kind="blur") in sent
    assert [m.get("down") for m in sent if m["kind"] == "button"] == [True]
    io.add_focus_event(True)
    io.add_input_characters_utf8("a")
    draw()
    assert not any(m["kind"] == "text" for m in sent)
    io.add_mouse_pos_event(pos.x + 25, pos.y + 15)
    io.add_mouse_button_event(0, True)
    draw(510)
    assert not hub.stage_keyboard
    assert sum(m["kind"] == "button" for m in sent) == 1


def test_stage_pick_format_and_download(stream, monkeypatch):
    from editor_gui.strings import S as Shared

    tab, device, hub, events, sent = stream
    root = hub.files.root
    offered = []
    monkeypatch.setattr(hub, "offer_file", lambda path, **_: offered.append(path))
    monkeypatch.setattr(type(hub), "connected", True)
    pick = dict(
        pick="save",
        title="",
        name="report",
        extension="",
        filters=["All", "*.*", "CSV", "*.csv"],
        filter=2,
    )
    events.put(pick)
    tab.render_window()
    picker = tab._view._picker
    assert picker.filter_index == 1
    picker.answer(dict(ok=True, name="report", filter=0, download=True))
    tab.render_window()
    assert sent[-1] == dict(kind="files", paths=[str(root / "report")], filter=1)
    out = root / "report.xml"
    events.put(dict(renamed=str(root / "report"), path=str(out)))
    tab.render_window()
    assert not offered
    out.write_text("done")
    monkeypatch.setattr(imgui, "button", lambda text: text == Shared.WEB_DOWNLOAD)
    imgui.new_frame()
    tab.render_device_tab(device)
    imgui.end_frame()
    assert offered == [out]
    events.put(dict(pick, completion=True))
    tab.render_window()
    tab._view._picker.answer(dict(ok=True, name="auto", filter=0, download=True))
    tab.render_window()
    path = root / "auto.pdf"
    events.put(dict(renamed=str(root / "auto"), path=str(path)))
    tab.render_window()
    path.write_bytes(b"pdf")
    assert offered == [out]
    events.put(dict(saved=str(path)))
    tab.render_window()
    assert offered == [out, path]
