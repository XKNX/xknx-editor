"""The windows of manufacturer plug-ins used with the mouse and the keyboard, and their MCP tools:
fields, files, the questions before links are lost, plug-ins that fail, and another device or
project meanwhile. All configurations are made up."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastmcp import Client
from imgui_bundle import imgui

import editor_gui.settings as app_settings
from editor_gui import plugin_params
from editor_gui.plugin_blob_readers.siemens_dali import writer as siemens_writer
from editor_gui.plugin_blob_readers.siemens_dali.writer import EditError
from editor_gui.plugin_providers import busch_jaeger_rcp as rcp
from editor_gui.plugin_providers import gira_lkext as lkext
from editor_gui.plugin_providers import powertool
from editor_gui.plugins.mcp.server import build_server
from editor_gui.plugins.project.messages import S as M
from editor_gui.plugins.project.service import ProjectService
from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.tests.plugin_window import (
    Window,
    link_all,
    links,
    outcome,
    undone,
    window_open,
)
from editor_gui.plugins.project.tests.test_gira_smartsensor import (
    CHARSET,
    _png,
    application_xml,
    sensor,
)
from editor_gui.plugins.project.tests.test_powertool import native_project
from editor_gui.plugins.project.tests.test_rcp_exchange import (
    exchange_project,
    raw_project,
)
from editor_gui.strings import S as AppS
from packages.vendor.tests.rcp_fixtures import SWITCH_STATUS
from xknxeditor.prod import parse_application_xml
from xknxeditor.vendor.powertool.nrbf import Record
from xknxeditor.vendor.rcp.project import Project

from .test_server import _build_ctx, _build_project_plugin, _data

FIXTURES = Path(__file__).parents[5] / "tests/fixtures"

# A display line of the made-up sensor, with fields of every kind.
LINE = "element:110"
NAME = "gira-lkext:110/text_2"
NUMBER = "gira-lkext:110/text_x"
CHOICE = "gira-lkext:110/function"
DECIMAL = "gira-lkext:2/signal_1_tone_duration"


@dataclass
class Setup:
    ctx: Any
    project: ProjectService
    node: int
    plugin: Any = field(init=False)

    def __post_init__(self) -> None:
        self.plugin = _build_project_plugin(self.ctx.api)

    @property
    def device(self) -> Any:
        return self.project.find_device_by_node_id(self.node)

    @property
    def steps(self) -> int:
        return len(self.project.history())


@pytest.fixture(autouse=True)
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "config"
    folder.mkdir()
    monkeypatch.setattr(app_settings, "config_dir", lambda: folder)
    return folder


@pytest.fixture
def gira(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Setup:
    ctx = _build_ctx(tmp_path)
    app = parse_application_xml(application_xml(), "M-0008")[0]
    project, node = sensor(tmp_path, monkeypatch, app, ctx.api.project)
    project.setup_plugin(project.find_device_by_node_id(node))  # type: ignore[arg-type]
    return Setup(ctx, project, node)


@pytest.fixture
def button(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Setup:
    ctx = _build_ctx(tmp_path)
    return Setup(ctx, *native_project(tmp_path, monkeypatch, ctx.api.project))


@pytest.fixture
def panel(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Setup:
    ctx = _build_ctx(tmp_path)
    return Setup(ctx, *exchange_project(tmp_path, monkeypatch, ctx.api.project))


@pytest.fixture
def window(gira: Setup, monkeypatch: pytest.MonkeyPatch) -> Iterator[Window]:
    with window_open(monkeypatch, gira.plugin, gira.node) as opened:
        opened.show(LINE)
        yield opened


def _shown(setup: Setup, ref_id: str) -> str:
    return outcome(setup.project, setup.node)["shown"][ref_id]


# -- fields -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("section", "ref_id", "text"),
    [(LINE, NAME, "Kitchen"), (LINE, NUMBER, "7"), ("element:2", DECIMAL, "2")],
)
def test_a_value_entered_changes_only_its_field(
    gira: Setup, window: Window, section: str, ref_id: str, text: str
) -> None:
    window.show(section)
    before = outcome(gira.project, gira.node)["shown"]
    after = undone(gira.project, gira.node, lambda: window.enter(ref_id, text))
    changed = {ref for ref in before if before[ref] != after["shown"][ref]}
    assert changed == {ref_id} and after["shown"][ref_id] == text


def test_a_choice_is_one_step(gira: Setup, window: Window) -> None:
    after = undone(gira.project, gira.node, lambda: window.choose(CHOICE, "Date"))
    assert after["shown"][CHOICE] == "2"


@pytest.mark.parametrize(
    ("ref_id", "text"), [(NUMBER, "99"), (NUMBER, "x"), (NUMBER, ""), (NAME, "x" * 200)]
)
def test_a_value_refused_is_told_and_changes_nothing(
    gira: Setup, window: Window, ref_id: str, text: str
) -> None:
    before, steps = outcome(gira.project, gira.node), gira.steps
    window.enter(ref_id, text)
    assert outcome(gira.project, gira.node) == before and gira.steps == steps
    assert window.panel._edit_errors[gira.node] in window.texts
    # The next value stored ends the message.
    window.enter(NUMBER, "7")
    assert gira.node not in window.panel._edit_errors


def test_an_empty_text_is_stored_as_empty(gira: Setup, window: Window) -> None:
    undone(gira.project, gira.node, lambda: window.enter(NAME, ""))
    assert _shown(gira, NAME) == ""


def test_text_typed_is_stored_when_the_field_is_left_and_not_after_escape(
    gira: Setup, window: Window
) -> None:
    steps = gira.steps
    window.type(NAME, "Bath")
    assert gira.steps == steps
    window.key(imgui.Key.escape)
    window.screen.leave_field()
    assert gira.steps == steps
    undone(
        gira.project,
        gira.node,
        lambda: (window.type(NAME, "Bath"), window.screen.leave_field()),
    )
    assert _shown(gira, NAME) == "Bath"


def test_escape_keeps_a_value_changed_elsewhere_meanwhile(
    gira: Setup, window: Window
) -> None:
    window.type(NAME, "Bath")
    gira.project.edit_plugin_parameter(gira.device, NAME, "Elsewhere")
    steps = gira.steps
    window.screen.frames(3)
    window.key(imgui.Key.escape)
    window.screen.leave_field()
    assert _shown(gira, NAME) == "Elsewhere" and gira.steps == steps


def test_a_value_changed_elsewhere_is_shown(gira: Setup, window: Window) -> None:
    gira.project.edit_plugin_parameter(gira.device, NAME, "Elsewhere")
    window.click(f"##val_{NAME}")
    # The text continues from the new value.
    window.key(imgui.Key.end)
    window.screen.type("!")
    window.key(imgui.Key.enter)
    assert _shown(gira, NAME) == "Elsewhere!"


# -- the question before links are lost --------------------------------------------------------


def _lose_by_function(window: Window) -> None:
    window.choose("powertool:0:function", "Rocker Dimming")


@pytest.mark.parametrize("answer", [S.DALI_CONTINUE, S.BTN_CANCEL])
def test_an_edit_that_removes_links_asks_first(
    button: Setup, monkeypatch: pytest.MonkeyPatch, answer: str
) -> None:
    button.project.setup_plugin(button.device)
    assert link_all(button.project, button.node)
    before, steps = outcome(button.project, button.node), button.steps
    with window_open(monkeypatch, button.plugin, button.node) as window:
        _lose_by_function(window)
        assert window.asks_about_links
        assert any("3/1/1 Group 1" in text for text in window.texts)
        assert outcome(button.project, button.node) == before and button.steps == steps
        if answer == S.BTN_CANCEL:
            window.click(answer)
            assert outcome(button.project, button.node) == before
            assert button.steps == steps
        else:
            after = undone(button.project, button.node, lambda: window.click(answer))
            assert len(after["links"]) < len(before["links"])
        assert not window.asks_about_links


def test_the_question_ends_when_the_project_changes(
    button: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    button.project.setup_plugin(button.device)
    link_all(button.project, button.node)
    with window_open(monkeypatch, button.plugin, button.node) as window:
        _lose_by_function(window)
        assert window.asks_about_links
        assert button.project.create_group_address("5/0/1", "Meanwhile")
        assert not window.asks_about_links


def test_a_plugin_question_and_the_links_are_both_asked(
    gira: Setup, window: Window
) -> None:
    count = link_all(gira.project, gira.node)
    before, steps = outcome(gira.project, gira.node), gira.steps
    window.show("element:1")
    window.click(f"{M.GIRA_LKEXT_RESET}##0")
    assert M.GIRA_LKEXT_RESET_QUESTION in window.texts
    window.click(f"{S.BTN_NO}##plugin_confirm_no")
    assert outcome(gira.project, gira.node) == before and gira.steps == steps
    window.click(f"{M.GIRA_LKEXT_RESET}##0", f"{S.BTN_YES}##plugin_confirm_yes")
    assert window.asks_about_links
    assert len(links(gira.project, gira.node)) == count
    undone(gira.project, gira.node, lambda: window.click(S.DALI_CONTINUE))
    assert not links(gira.project, gira.node)


# -- files ------------------------------------------------------------------------------------


@dataclass
class _Exchange:
    """The files a device's window takes: the buttons, and the made-up device."""

    fixture: str
    import_: str
    export: str
    suffix: str


CONFIG = _Exchange("button", S.PLUGIN_NATIVE_IMPORT, S.PLUGIN_NATIVE_EXPORT, ".json")
RCP = _Exchange(
    "panel", S.SMARTTOUCH_BTN_IMPORT_PROJECT, S.SMARTTOUCH_BTN_EXPORT_PROJECT, ".rcp"
)
RBG = _Exchange(
    "gira", S.SMARTTOUCH_BTN_IMPORT_PROJECT, S.SMARTTOUCH_BTN_EXPORT_PROJECT, ".rbg"
)
EXCHANGES = pytest.mark.parametrize(
    "exchange", [CONFIG, RCP, RBG], ids=["config", "rcp", "rbg"]
)


def _set_up(request: pytest.FixtureRequest, exchange: _Exchange) -> Setup:
    setup: Setup = request.getfixturevalue(exchange.fixture)
    if exchange is CONFIG:
        setup.project.setup_plugin(setup.device)
    elif exchange is RCP:
        setup.project.import_stored_plugin_config(setup.device)
    return setup


def _errors(window: Window) -> list[str]:
    native = window.plugin._native_plugin_panel
    return [*native._errors.values(), *native._files._errors.values()]


@EXCHANGES
def test_an_exported_file_brings_the_same_configuration_back(
    request: pytest.FixtureRequest,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    exchange: _Exchange,
) -> None:
    setup = _set_up(request, exchange)
    file = tmp_path / f"file{exchange.suffix}"
    exported = outcome(setup.project, setup.node)
    with window_open(monkeypatch, setup.plugin, setup.node) as window:
        steps = setup.steps
        window.click(exchange.export)
        window.answer(None)
        window.click(exchange.export)
        window.answer(file)
        assert file.stat().st_size and setup.steps == steps
        if exchange is CONFIG:
            setup.project.edit_plugin_parameter(
                setup.device, "powertool:0:function", "dim_rocker"
            )
        elif exchange is RBG:
            setup.project.edit_plugin_parameter(setup.device, NAME, "Other")
        else:
            co = next(c for c in setup.device.com_objects if c.object_size == "1 Byte")
            link = setup.project.get_links_for_com_object(co.db_id)[0]
            setup.project.unlink_com_object_from_ga(co.db_id, link.group_address_id)
        assert outcome(setup.project, setup.node) != exported
        steps = setup.steps
        window.click(exchange.import_)
        window.answer([file])
        assert not _errors(window) and setup.steps == steps + 1
        back = outcome(setup.project, setup.node)
        assert back["shown"] == exported["shown"]
        assert back["links"] == exported["links"]


@EXCHANGES
@pytest.mark.parametrize("kind", ["empty", "damaged", "cut", "foreign", "missing"])
def test_a_file_refused_changes_nothing_and_is_told(
    request: pytest.FixtureRequest,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    exchange: _Exchange,
    kind: str,
) -> None:
    setup = _set_up(request, exchange)
    device = setup.device
    own = (
        setup.project.export_plugin_config(device)
        if exchange is CONFIG
        else setup.project.export_plugin_project(device)
    )
    data = {
        "empty": b"",
        "damaged": b"\xffbroken" * 50,
        "cut": own.rstrip(b"\0")[: len(own.rstrip(b"\0")) // 2],
        "foreign": b'{"name": "x"}' if exchange is RCP else raw_project(12),
    }.get(kind)
    file = tmp_path / f"file{exchange.suffix}"
    if data is not None:
        file.write_bytes(data)
    before, steps = outcome(setup.project, setup.node), setup.steps
    with window_open(monkeypatch, setup.plugin, setup.node) as window:
        window.click(exchange.import_)
        window.answer(None)
        assert not _errors(window)
        window.click(exchange.import_)
        window.answer([file])
        assert outcome(setup.project, setup.node) == before and setup.steps == steps
        (error,) = _errors(window)
        assert error and error in window.texts


@EXCHANGES
@pytest.mark.parametrize("meanwhile", ["device", "project", "deleted"])
def test_a_file_chosen_is_not_for_what_is_opened_meanwhile(
    request: pytest.FixtureRequest,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    exchange: _Exchange,
    meanwhile: str,
) -> None:
    setup = _set_up(request, exchange)
    project, app = setup.project, setup.device.app
    file = tmp_path / f"file{exchange.suffix}"
    # A file that is refused shows where its message goes; the others have to be good ones, as
    # only those could change something.
    if meanwhile == "device":
        file.write_bytes(b"broken")
    elif exchange is CONFIG:
        file.write_bytes(project.export_plugin_config(setup.device))
    else:
        file.write_bytes(project.export_plugin_project(setup.device))
    other = project.add_device("P-1", "HP-1", "Other", app)
    assert other is not None
    with window_open(monkeypatch, setup.plugin, setup.node) as window:
        window.click(exchange.import_)
        if meanwhile == "project":
            project.new(tmp_path / "second.xknx")
            first = project.add_device("P-1", "HP-1", "First", app)
            assert first == setup.node
        else:
            window.node_id = other
            if meanwhile == "deleted":
                project.remove_device(setup.node)
        shown = window.node_id
        before, steps = outcome(project, shown), setup.steps
        window.answer([file])
        assert outcome(project, shown) == before and setup.steps == steps
        errors = _errors(window)
        assert not any(error in window.texts for error in errors)
        # Shown with the device the file was for.
        if meanwhile == "device":
            window.node_id = setup.node
            assert len(errors) == 1 and errors[0] in window.texts


def test_an_imported_file_that_removes_links_asks_first(
    panel: Setup, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project = panel.project
    project.import_stored_plugin_config(panel.device)
    co = next(c for c in panel.device.com_objects if c.object_size == "1 Byte")
    extra = project.create_group_address("6/0/1", "Extra")
    assert extra and co.db_id
    assert project.link_com_object_to_ga(co.db_id, extra)
    file = tmp_path / "panel.rcp"
    file.write_bytes(raw_project())
    before, steps = outcome(project, panel.node), panel.steps
    with window_open(monkeypatch, panel.plugin, panel.node) as window:
        for _ in range(2):
            window.click(RCP.import_)
            window.answer([file])
            assert window.asks_about_links
            assert any("6/0/1 Extra" in text for text in window.texts)
            assert outcome(project, panel.node) == before and panel.steps == steps
            window.click(S.BTN_CANCEL)
            assert outcome(project, panel.node) == before and panel.steps == steps
        window.click(RCP.import_)
        window.answer([file])
        after = undone(project, panel.node, lambda: window.click(S.DALI_CONTINUE))
        assert all(address != "6/0/1" for _, address, _ in after["links"])


def test_creating_the_missing_group_addresses_waits_for_the_question(
    panel: Setup, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The file links a group address the project lacks, in place of one linked now."""
    project = panel.project
    project.import_stored_plugin_config(panel.device)
    incoming = Project(raw_project())
    for value in incoming.document.objects.values():
        if (
            isinstance(value, Record)
            and value.type_name.endswith(".Action")
            and value.members.get("groupAddress") == SWITCH_STATUS
        ):
            value.members["groupAddress"] = 0x3001
    file = tmp_path / "panel.rcp"
    file.write_bytes(incoming.stream())
    before, steps = outcome(project, panel.node), panel.steps
    with window_open(monkeypatch, panel.plugin, panel.node) as window:
        window.click(RCP.import_)
        window.answer([file])
        window.click(S.BTN_CANCEL)
        assert outcome(project, panel.node) == before and panel.steps == steps
        window.click(RCP.import_)
        window.answer([file])
        window.click(S.PLUGIN_IMPORT_CREATE_GROUP_ADDRESSES)
        assert window.asks_about_links
        # The group address created for it is gone again.
        assert outcome(project, panel.node) == before and panel.steps == steps
        after = undone(project, panel.node, lambda: window.click(S.DALI_CONTINUE))
        assert "6/0/1" in after["addresses"]
        assert any(address == "6/0/1" for _, address, _ in after["links"])


def test_a_picture_is_added_from_a_file_and_exported(
    gira: Setup, window: Window, tmp_path: Path
) -> None:
    file = tmp_path / "Arrow.png"
    file.write_bytes(_png(10, 10))
    window.show("pictures")
    add = next(
        a
        for s in lkext.PROVIDER.sections(gira.device)
        for a in s.actions
        if a.edit == {"action": "picture_add"}
    )
    window.click(f"{add.label}##0")
    undone(gira.project, gira.node, lambda: window.answer([file]))
    window.show("picture:arrow")
    export = next(
        a
        for s in lkext.PROVIDER.sections(gira.device)
        for a in s.actions
        if a.save is not None
    )
    steps = gira.steps
    window.click(f"{export.label}##0")
    # A folder that does not exist: told, with the device.
    window.answer(tmp_path / "none" / "arrow.bmp")
    assert window.panel._edit_errors[gira.node] in window.texts
    window.click(f"{export.label}##0")
    window.answer(tmp_path / "arrow.bmp")
    assert (tmp_path / "arrow.bmp").stat().st_size == 1022 and gira.steps == steps


def test_a_picture_file_too_large_is_refused(
    gira: Setup, window: Window, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from editor_gui.plugins.project.ui import plugin_params_panel

    monkeypatch.setattr(plugin_params_panel, "_ACTION_FILE_LIMIT", 10)
    file = tmp_path / "Arrow.png"
    file.write_bytes(_png(10, 10))
    window.show("pictures")
    steps = gira.steps
    window.click(next(label for label in window.screen.rects if label.endswith("…##0")))
    window.answer([file])
    assert gira.steps == steps
    assert any(M.PLUGIN_ACTION_FILE_TOO_LARGE in text for text in window.texts)


def test_a_failed_export_is_not_told_in_another_project(
    gira: Setup, window: Window, tmp_path: Path
) -> None:
    app = gira.device.app
    gira.project.edit_plugin_actions(
        gira.device, [{"action": "picture_add", "name": "arrow", "data": _png(10, 10)}]
    )
    window.show("picture:arrow")
    window.click(next(label for label in window.screen.rects if label.endswith("##0")))
    (dialog,) = window.dialogs
    gira.project.new(tmp_path / "second.xknx")
    assert gira.project.add_device("P-1", "HP-1", "First", app) == gira.node
    gira.project.setup_plugin(gira.device)
    window.screen.frames(2)
    dialog.choose(str(tmp_path / "none" / "arrow.bmp"))
    window.screen.frames(2)
    assert gira.node not in window.panel._edit_errors


# -- product data ------------------------------------------------------------------------------


def _finish_import(window: Window) -> None:
    files = window.plugin._native_plugin_panel._files
    if files._future is not None:
        files._future.exception(30)
    window.screen.frames(2)


def test_the_character_set_is_imported_from_a_file_and_a_folder(
    gira: Setup, window: Window, tmp_path: Path, config: Path
) -> None:
    stored = config / lkext.CHARSET_FILE
    folder = tmp_path / "tool"
    folder.mkdir()
    (folder / "CharsetSmartSensor.ezs").write_bytes(CHARSET)
    before, steps = outcome(gira.project, gira.node), gira.steps
    for data in (b"", b"broken"):
        (tmp_path / "bad.ezs").write_bytes(data)
        window.click(S.PLUGIN_PRODUCT_IMPORT)
        window.answer([tmp_path / "bad.ezs"])
        _finish_import(window)
        assert M.GIRA_LKEXT_NO_CHARSET in window.texts and not stored.exists()
    window.click(S.PLUGIN_PRODUCT_IMPORT)
    window.answer(None)
    assert not stored.exists()
    window.click(AppS.URL_PROMPT_BROWSE_FOLDER)
    window.answer(folder)
    _finish_import(window)
    assert stored.read_bytes() == CHARSET
    assert S.PLUGIN_PRODUCT_IMPORTED in window.texts
    assert M.GIRA_LKEXT_NO_CHARSET not in window.texts
    assert gira.steps == steps
    assert outcome(gira.project, gira.node)["links"] == before["links"]


# -- a plug-in that is missing or fails ----------------------------------------------------------


def _boom(*args: Any, **kwargs: Any) -> Any:
    raise KeyError("boom")


def test_an_import_of_product_data_that_fails_ends_and_is_told(
    gira: Setup, window: Window, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = tmp_path / "tool.ezs"
    file.write_bytes(CHARSET)
    with monkeypatch.context() as broken:
        broken.setattr(lkext, "_charset_of", _boom)
        window.click(S.PLUGIN_PRODUCT_IMPORT)
        window.answer([file])
        _finish_import(window)
        assert any("KeyError" in text for text in window.texts)
    # It can be tried again.
    window.click(S.PLUGIN_PRODUCT_IMPORT)
    window.answer([file])
    _finish_import(window)
    assert S.PLUGIN_PRODUCT_IMPORTED in window.texts


@pytest.mark.parametrize("method", ["sections", "capabilities"])
def test_a_plugin_that_fails_says_so_and_the_other_devices_go_on(
    gira: Setup, window: Window, monkeypatch: pytest.MonkeyPatch, method: str
) -> None:
    project = gira.project
    with monkeypatch.context() as broken:
        broken.setattr(type(lkext.PROVIDER), method, _boom)
        project.refresh_plugin_product_data()
        assert any("KeyError" in text for text in window.texts)
        window.node_id = _foreign(gira, monkeypatch)
        assert not any("KeyError" in text for text in window.texts)
    window.node_id = gira.node
    project.refresh_plugin_product_data()
    window.show(LINE)
    window.enter(NAME, "Again")
    assert _shown(gira, NAME) == "Again"


def test_an_edit_or_a_file_a_plugin_fails_on_is_told(
    gira: Setup, window: Window, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    file = tmp_path / "file.rbg"
    file.write_bytes(b"x")
    before, steps = outcome(gira.project, gira.node), gira.steps
    monkeypatch.setattr(type(lkext.PROVIDER), "_edit", _boom)
    monkeypatch.setattr(type(lkext.PROVIDER), "import_project", _boom)
    monkeypatch.setattr(type(lkext.PROVIDER), "export_project", _boom)
    window.enter(NAME, "Kitchen")
    assert "KeyError" in window.panel._edit_errors[gira.node]
    for label in (RBG.import_, RBG.export):
        window.click(label)
        if label == RBG.import_:
            window.answer([file])
        assert any("KeyError" in error for error in _errors(window))
        window.plugin._native_plugin_panel._files._errors.clear()
    assert outcome(gira.project, gira.node) == before and gira.steps == steps


def test_a_missing_plugin_says_so(
    button: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A device holds a plug-in's configuration, but no plug-in for it is registered."""
    button.project.setup_plugin(button.device)
    monkeypatch.setattr(plugin_params, "mapping_for_device", lambda _: None)
    button.project.refresh_plugin_product_data()
    with window_open(monkeypatch, button.plugin, button.node) as window:
        assert any("no matching" in text for text in window.texts)
    assert powertool.BLOB_NAME in outcome(button.project, button.node)["data"]


# -- MCP ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("ref_id", "value"), [(NAME, "Kitchen"), (NUMBER, "7"), (CHOICE, "2")]
)
async def test_a_sensor_edit_over_mcp_is_the_one_of_the_window(
    gira: Setup, window: Window, ref_id: str, value: str
) -> None:
    start = outcome(gira.project, gira.node)
    if ref_id == CHOICE:
        window.choose(ref_id, "Date")
    else:
        window.enter(ref_id, value)
    by_hand = outcome(gira.project, gira.node)
    assert by_hand != start and gira.project.undo()
    steps = gira.steps
    async with Client(build_server(gira.ctx)) as client:
        element, _, key = ref_id.removeprefix("gira-lkext:").partition("/")
        edit = {"action": "set", "element": int(element), "field": key, "value": value}
        result = await _data(
            client, "project_gira_smartsensor_edit", node_id=gira.node, edits=[edit]
        )
    # The step takes the place of the one undone.
    assert result == {"lost_links": []} and gira.steps == steps
    assert outcome(gira.project, gira.node) == by_hand


def _foreign(setup: Setup, monkeypatch: pytest.MonkeyPatch) -> int:
    """A device of an application without a plug-in."""
    app = parse_application_xml(
        application_xml().replace(b"M-0008_A-5012-01", b"M-0008_A-9999-01"), "M-0008"
    )[0]
    own = setup.device.app
    monkeypatch.setattr(
        setup.project,
        "_resolve_app",
        lambda program, *args: app if program == "HP-2" else own,
    )
    node = setup.project.add_device("P-2", "HP-2", "No plug-in", app)
    assert node is not None
    return node


async def _refused(client: Any, tool: str, **arguments: Any) -> str:
    result = await client.call_tool(tool, arguments, raise_on_error=False)
    assert result.is_error
    return result.content[0].text


async def test_what_the_sensor_tools_refuse_changes_nothing(
    gira: Setup, button_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before, steps = outcome(gira.project, gira.node), gira.steps
    edit = {"action": "set", "element": 110, "field": "text_x", "value": "7"}
    foreign = _foreign(gira, monkeypatch)
    steps = gira.steps
    out = tmp_path / "out.bin"
    missing = tmp_path / "missing" / "out.bin"
    prefix = "project_gira_smartsensor_"
    async with Client(build_server(gira.ctx)) as client:
        for edits in (
            [{**edit, "value": "99"}],
            [{**edit, "value": ""}],
            [{**edit, "element": 9999}],
            [{**edit, "field": "nothing"}],
            [{"action": "unknown"}],
            # The first one alone would be fine.
            [edit, {**edit, "value": "99"}],
        ):
            await _refused(client, prefix + "edit", node_id=gira.node, edits=edits)
        for path in (button_file, tmp_path / "none.rbg"):
            await _refused(client, prefix + "import", node_id=gira.node, path=str(path))
        await _refused(
            client,
            prefix + "import",
            node_id=gira.node,
            path=str(button_file),
            group_addresses="other",
        )
        await _refused(client, "gira_smartsensor_charset_import", paths=[str(out)])
        for tool in ("export", "compile"):
            await _refused(client, prefix + tool, node_id=gira.node, path=str(missing))
        for tool, arguments in (
            ("edit", {"edits": [edit]}),
            ("import", {"path": str(button_file)}),
            ("export", {"path": str(out)}),
            ("compile", {"path": str(out)}),
            ("picture_export", {"path": str(out), "name": "x"}),
        ):
            text = await _refused(client, prefix + tool, node_id=foreign, **arguments)
            assert M.GIRA_LKEXT_NOT_A_SENSOR in text
    assert not out.exists() and gira.steps == steps
    assert outcome(gira.project, gira.node) == before


@pytest.fixture
def button_file(tmp_path: Path) -> Path:
    """A file no sensor and no panel takes."""
    file = tmp_path / "foreign.bin"
    file.write_bytes(b"foreign")
    return file


async def test_a_sensor_import_over_mcp_names_the_links_the_window_asks_about(
    gira: Setup, window: Window, tmp_path: Path
) -> None:
    file = tmp_path / "file.rbg"
    file.write_bytes(gira.project.export_plugin_project(gira.device))
    count = link_all(gira.project, gira.node)
    window.click(RBG.import_)
    window.answer([file])
    assert window.asks_about_links
    window.click(S.DALI_CONTINUE)
    by_hand = outcome(gira.project, gira.node)
    assert not by_hand["links"] and gira.project.undo()
    steps = gira.steps
    async with Client(build_server(gira.ctx)) as client:
        result = await _data(
            client,
            "project_gira_smartsensor_import",
            node_id=gira.node,
            path=str(file),
        )
    assert len(result["lost_links"]) == count and gira.steps == steps
    assert outcome(gira.project, gira.node) == by_hand


async def test_a_sensor_import_over_mcp_creates_or_leaves_out_group_addresses(
    gira: Setup, tmp_path: Path
) -> None:
    project, node = gira.project, gira.node
    count = link_all(project, node)
    file = tmp_path / "file.rbg"
    file.write_bytes(project.export_plugin_project(gira.device))
    for group in list(project.group_addresses):
        project.remove_group_address(group.id)
    before, steps = outcome(project, node), gira.steps
    assert not before["addresses"]
    arguments = {"node_id": node, "path": str(file)}
    async with Client(build_server(gira.ctx)) as client:
        tool = "project_gira_smartsensor_import"
        assert "3/1/1" in await _refused(client, tool, **arguments)
        assert outcome(project, node) == before and gira.steps == steps
        await _data(client, tool, **arguments, group_addresses="none")
        assert gira.steps == steps + 1
        assert outcome(project, node)["addresses"] == []
        await _data(client, tool, **arguments, group_addresses="create")
        assert gira.steps == steps + 2
    after = outcome(project, node)
    assert len(after["links"]) == len(after["addresses"]) == count


async def test_what_the_panel_tools_refuse_changes_nothing(
    panel: Setup, button_file: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    foreign = _foreign(panel, monkeypatch)
    before, steps = outcome(panel.project, panel.node), panel.steps
    out = tmp_path / "out.bin"
    missing = tmp_path / "missing" / "out.bin"
    node: dict[str, Any] = {"node_id": panel.node}
    async with Client(build_server(panel.ctx)) as client:
        for tool, arguments in (
            ("project_rcp_import", {"path": str(button_file)}),
            ("project_rcp_import", {"path": str(tmp_path / "none.rcp")}),
            ("project_rcp_export", {"path": str(missing)}),
            # No product data is imported.
            ("project_rcp_compile", {"path": str(out)}),
            ("project_rcp_edit_options", {"channel": "Device+Channel"}),
            ("project_rcp_recovery", {}),
            ("project_rcp_edit", {"edits": [{"action": "name", "name": "x"}]}),
        ):
            await _refused(client, tool, **node, **arguments)
        for tool, arguments in (
            ("project_rcp_import", {"path": str(button_file)}),
            ("project_rcp_export", {"path": str(out)}),
            ("project_rcp_compile", {"path": str(out)}),
            ("project_rcp_edit", {"edits": []}),
        ):
            text = await _refused(client, tool, node_id=foreign, **arguments)
            assert M.RCP_NOT_A_PANEL in text
        await _refused(client, "rcp_product_data_import", paths=[str(button_file)])
        await _refused(client, "rcp_product_data_import", paths=[])
        assert await _data(client, "rcp_product_data_status") == {"products": []}
    assert not out.exists() and panel.steps == steps
    assert outcome(panel.project, panel.node) == before


async def test_the_panel_tools_do_what_the_window_does(
    panel: Setup, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, by_window = tmp_path / "in.rcp", tmp_path / "window.rcp"
    source.write_bytes(raw_project())
    with window_open(monkeypatch, panel.plugin, panel.node) as window:
        window.click(RCP.import_)
        window.answer([source])
        by_hand = outcome(panel.project, panel.node)
        window.click(RCP.export)
        window.answer(by_window)
    assert by_hand["links"] and panel.project.undo()
    by_tool = tmp_path / "tool.rcp"
    async with Client(build_server(panel.ctx)) as client:
        await _data(client, "project_rcp_import", node_id=panel.node, path=str(source))
        assert outcome(panel.project, panel.node) == by_hand
        await _data(client, "project_rcp_export", node_id=panel.node, path=str(by_tool))
    assert by_tool.read_bytes() == by_window.read_bytes()


async def test_a_product_data_error_is_refused_over_mcp(
    panel: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    def status() -> Any:
        raise ValueError("The product data is damaged")

    monkeypatch.setattr(rcp.PROVIDER, "_cache", lambda: SimpleNamespace(status=status))
    async with Client(build_server(panel.ctx)) as client:
        text = await _refused(client, "rcp_product_data_status")
    assert "damaged" in text


# -- configurations kept as the plug-in's own data (Siemens DALI, triton displays) ----------------


@pytest.fixture
def siemens(button: Setup, monkeypatch: pytest.MonkeyPatch) -> Setup:
    mapping = plugin_params.PluginMapping((), "DALI", (), blob_reader="siemens_dali")
    monkeypatch.setattr(plugin_params, "mapping_for_device", lambda _: mapping)
    button.project.persist_device_blob(
        button.device,
        "BLOB_PARA",
        (FIXTURES / "siemens_n141_blob_para.dat").read_bytes(),
    )
    return button


def _sections(setup: Setup) -> list[Any]:
    mapping = setup.project.plugin_mapping(setup.device)
    assert mapping is not None
    return setup.project.plugin_sections(setup.device, mapping)


def _sensors(setup: Setup) -> Any:
    return next(
        s
        for s in _sections(setup)
        if s.collection and s.collection.container_tag == "SensorList"
    )


def test_a_siemens_value_typed_is_one_step_and_a_refused_one_is_told(
    siemens: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    row = next(
        p
        for s in _sections(siemens)
        for p in s.parameters
        if p.writable and p.value.isdigit() and not p.choices
    )
    with window_open(monkeypatch, siemens.plugin, siemens.node) as window:
        window.panel._filter = row.label
        undone(siemens.project, siemens.node, lambda: window.enter(row.ref_id, "123"))
        assert _shown(siemens, row.ref_id) == "123"
        steps = siemens.steps

        def refuse(*args: Any) -> bytes:
            raise EditError("Not this value")

        monkeypatch.setattr(siemens_writer, "apply_edit", refuse)
        window.enter(row.ref_id, "124")
        assert any("Not this value" in text for text in window.texts)
        assert siemens.steps == steps and _shown(siemens, row.ref_id) == "123"


def test_siemens_sensors_are_added_and_removed_until_none_fits(
    siemens: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    section = _sensors(siemens)
    add = f"{S.PLUGIN_PARAMS_ADD}##add_{section.section}"
    names = {p.label for p in section.parameters}
    with window_open(monkeypatch, siemens.plugin, siemens.node) as window:
        window.panel._filter = "no such parameter"
        undone(siemens.project, siemens.node, lambda: window.click(add))
        (added,) = [
            p.label for p in _sensors(siemens).parameters if p.label not in names
        ]
        window.panel._filter = section.section
        remove = f"{S.PLUGIN_PARAMS_REMOVE}##{section.section}_{added}"
        undone(siemens.project, siemens.node, lambda: window.click(remove))
        assert {p.label for p in _sensors(siemens).parameters} == names
        window.panel._filter = "no such parameter"
        kind = section.collection.item_types[0][0]
        for _ in range(100):
            steps = siemens.steps
            siemens.plugin.add_plugin_collection_item(
                siemens.device, section.collection, kind, "Sensor"
            )
            if siemens.steps == steps:
                break
        before = outcome(siemens.project, siemens.node)
        window.click(add)
        error = window.panel._edit_errors[siemens.node]
        assert error in window.texts and siemens.steps == steps
        assert outcome(siemens.project, siemens.node) == before


async def test_mcp_gets_why_a_siemens_change_is_refused(
    siemens: Setup, monkeypatch: pytest.MonkeyPatch
) -> None:
    section = _sensors(siemens)
    row = next(p for s in _sections(siemens) for p in s.parameters if p.writable)
    kind = section.collection.item_types[0][0]
    item = plugin_params.collection_item_id(section.parameters[0].label)

    def refuse(*args: Any) -> bytes:
        raise EditError("technical", M.SIEMENS_LIST_FULL)

    for name in ("apply_edit", "add_item", "remove_item"):
        monkeypatch.setattr(siemens_writer, name, refuse)
    steps = siemens.steps
    of_section = {"node_id": siemens.node, "section": section.section}
    async with Client(build_server(siemens.ctx)) as client:
        for tool, arguments in (
            (
                "project_set_plugin_parameter",
                {"node_id": siemens.node, "ref_id": row.ref_id, "value": row.value},
            ),
            (
                "project_add_plugin_item",
                {**of_section, "name": "Sensor", "item_type": kind},
            ),
            ("project_remove_plugin_item", {**of_section, "item_id": item}),
        ):
            assert M.SIEMENS_LIST_FULL in await _refused(client, tool, **arguments)
    assert siemens.steps == steps


def test_a_triton_display_is_set_up_exported_and_imported(
    button: Setup, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mapping = plugin_params.PluginMapping((), "triton", (), blob_reader="triton_lcd")
    monkeypatch.setattr(plugin_params, "mapping_for_device", lambda _: mapping)
    refused: list[str] = []
    monkeypatch.setattr(button.plugin._api, "warn", refused.append)
    project, node = button.project, button.node
    load = f"{S.PLUGIN_PARAMS_LOAD_PRJ}##triton_prj_{node}"
    save = f"{S.PLUGIN_PARAMS_EXPORT_PRJ}##triton_prj_export_{node}"
    file, broken = tmp_path / "display.prj", tmp_path / "broken.prj"
    broken.write_bytes(b"broken")
    with window_open(monkeypatch, button.plugin, node) as window:
        undone(
            project,
            node,
            lambda: window.click(
                f"{S.PLUGIN_PARAMS_SETUP_BUTTON}##triton_setup_{node}"
            ),
        )
        configured, steps = outcome(project, node), button.steps
        window.click(save)
        window.answer(file)
        assert file.stat().st_size and button.steps == steps
        for chosen in (None, [broken], [tmp_path / "none.prj"]):
            window.click(load)
            window.answer(chosen)
            assert outcome(project, node) == configured and button.steps == steps
        assert len(refused) == 2
        row = next(
            p
            for s in _sections(button)
            for p in s.parameters
            if p.writable and not p.choices
        )
        window.panel._filter = row.label
        undone(project, node, lambda: window.enter(row.ref_id, "7"))
        window.panel._filter = ""
        window.click(load)
        undone(project, node, lambda: window.answer([file]))
        assert outcome(project, node)["shown"] == configured["shown"]
        # A file chosen for the project closed meanwhile.
        window.panel._filter = row.label
        window.enter(row.ref_id, "8")
        window.panel._filter = ""
        window.click(load)
        app = button.device.app
        project.new(tmp_path / "second.xknx")
        assert project.add_device("P-1", "HP-1", "First", app) == node
        before, steps = outcome(project, node), button.steps
        window.answer([file])
        assert outcome(project, node) == before and button.steps == steps


def test_a_device_deleted_meanwhile_is_refused_with_a_reason(button: Setup) -> None:
    button.project.setup_plugin(button.device)
    deleted = button.device
    data = button.project.export_plugin_config(deleted)
    button.project.remove_device(button.node)
    steps = button.steps
    with pytest.raises(ValueError, match="No device"):
        button.project.import_plugin_config(deleted, data)
    assert button.steps == steps
