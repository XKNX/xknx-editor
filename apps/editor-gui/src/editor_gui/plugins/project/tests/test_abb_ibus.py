"""The ABB i-bus tab: operations, the tab's rendering and dialogs."""

from concurrent.futures import Future
from types import SimpleNamespace

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.tests.abb_ibus_support import APP
from editor_gui.plugins.project.ui.abb_ibus import AbbIbusPanel
from packages.vendor.tests.ibus_epos_support import Fn, description_files
from xknxeditor.app.plugins.project.abb_ibus.session import (
    DescriptionLoader,
)
from xknxeditor.app.plugins.project.abb_ibus.strings import S, label, yes_no
from xknxeditor.app.plugins.project.abb_ibus.view import (
    action_text,
    param_text,
    value_text,
)
from xknxeditor.app.plugins.project.tests.abb_ibus_support import (
    _DETAIL,
    _GROUPS,
    _ITEMS,
    _STATUS,
    REPORT,
    REPORT_PAGE,
    FakeDevice,
    ibus_sessions,
)
from xknxeditor.app.programming_abb_ibus import (
    DESCRIPTIONS_FILE,
    report_text,
)
from xknxeditor.vendor.ibus import _epos, missing_descriptions, sahs
from xknxeditor.vendor.ibus.model import (
    Action,
    Label,
    Page,
    PageState,
    Param,
    Row,
    Table,
    Values,
)


@pytest.fixture
def fake(monkeypatch):
    found = FakeDevice()
    monkeypatch.setattr(
        "xknxeditor.app.programming_abb_ibus.device_for",
        lambda app_id: found if app_id == APP else None,
    )
    return found


def device(app_id=APP):
    return SimpleNamespace(
        node_id=3,
        name="Gateway",
        app=SimpleNamespace(id=app_id),
        individual_address="1.1.20",
    )


def _panel(run, folder=None, **options):
    loader = None if folder is None else DescriptionLoader(lambda: folder)
    return AbbIbusPanel(ibus_sessions(run, **options), loader)


async def _finish(calls):
    result = await calls[-1][1](object())
    calls[-1][3]()
    return result


def test_showing_values_changes_nothing(fake, monkeypatch):
    monkeypatch.setattr(fake, "pages", lambda: (_GROUPS,))
    panel = _panel(lambda *args: None)
    target = device()
    state = panel.sessions.of(target)
    state.allow_changes = True
    state.pages[("groups", 0, 0)] = PageState(
        rows={"members": [Row("0", 1, {"level": 3, "factor": 0.1, "mode": 7})]}
    )
    _render(panel, target)
    assert not state.edits


def test_a_reading_that_is_no_number_is_no_change(fake, monkeypatch):
    monkeypatch.setattr(fake, "pages", lambda: (_GROUPS,))
    panel = _panel(lambda *args: None)
    target = device()
    state = panel.sessions.of(target)
    state.allow_changes = True
    state.pages[("groups", 0, 0)] = PageState(
        rows={"members": [Row("0", 1, {"level": 3, "factor": float("nan")})]}
    )
    _render(panel, target)
    assert not state.edits


def test_the_tooltip_says_why_a_button_is_off(fake, monkeypatch):
    monkeypatch.setattr(fake, "pages", lambda: (_STATUS,))
    told = []
    monkeypatch.setattr(imgui, "is_item_hovered", lambda *_: True)
    monkeypatch.setattr(imgui, "set_tooltip", told.append)
    panel = _panel(lambda *args: None)
    _render(panel, device())
    assert S.ALLOW_FIRST in told  # Reset; Blink needs no consent
    told.clear()
    panel.sessions.of(device()).allow(True)
    _render(panel, device())
    assert not told


def test_a_device_without_an_individual_address_is_not_read(fake):
    calls = []
    panel = _panel(lambda *args: calls.append(args), clock=lambda: 100.0)
    target = device()
    target.individual_address = ""
    state = panel.sessions.of(target)
    state.auto_refresh = True
    state.page = "status"
    _render(panel, target)
    assert not calls


def test_a_device_gone_before_queuing_does_not_stay_busy():
    from editor_gui.plugins.project.plugin import ProjectPlugin

    ended = []
    plugin = SimpleNamespace(
        operations=SimpleNamespace(enqueue_action=lambda *args, **kwargs: None)
    )
    ProjectPlugin._run_abb_ibus(
        plugin, device(), object(), "read", lambda: ended.append(True), True
    )
    assert ended == [True]


def test_value_text():
    assert value_text(None) == ""
    assert value_text(True) == yes_no(True) and value_text(False) == yes_no(False)
    assert value_text(21.50, "°C") == "21.5 °C"
    assert value_text(3.0) == "3"
    assert value_text(0.001, "kWh") == "0.001 kWh"
    assert value_text(1234.567) == "1234.567"
    assert value_text(Label("Lamp")) == "Lamp"
    assert value_text("1.2") == "1.2"


def _render(panel, target, width=800, frames=3, connected=True):
    context = imgui.create_context()
    try:
        io = imgui.get_io()
        io.display_size = imgui.ImVec2(width, 700)
        io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
        for _ in range(frames):
            imgui.new_frame()
            imgui.set_next_window_size(imgui.ImVec2(width, 700))
            imgui.begin("ABB i-bus")
            panel.render(target, connected)
            imgui.end()
            imgui.end_frame()
    finally:
        imgui.destroy_context(context)


def _filled(panel, target):
    state = panel.sessions.of(target)
    state.pages[("status", 0, None)] = PageState(
        values={"info": {"count": 3, "temp": 21.5}}, notes=[Label("Check the lamps")]
    )
    state.pages[("items", 0, None)] = PageState(
        rows={"rows": [Row("0", 1, {"level": 40, "on": True, "kind": Label("Lamp")})]}
    )
    state.pages[("detail", 0, 0)] = PageState(values={"item": {"value": 1}})
    state.edits[("items", 0, None, "rows")] = {"0": {"level": 10}}
    state.selected[("items", 0, None, "rows")] = "0"
    return state


@pytest.mark.parametrize("width", [360, 1100])
@pytest.mark.parametrize("connected", [True, False])
@pytest.mark.parametrize("page", [_STATUS, _ITEMS, _DETAIL])
def test_panel_renders_every_block_in_narrow_and_wide_windows(
    fake, monkeypatch, width, connected, page
):
    # A device with one page shows it without tabs.
    monkeypatch.setattr(fake, "pages", lambda: (page,))
    panel = _panel(lambda *args: None)
    target = device()
    state = _filled(panel, target)
    state.allow_changes = True
    state.error = "no answer"
    _render(panel, target, width, connected=connected)
    assert state.page == page.key


def test_panel_renders_the_real_dali_gateway_pages():
    panel = _panel(lambda *args: None)
    target = device()
    _render(panel, target)


def _examples():
    from xknxeditor.vendor.ibus import families

    return [
        pytest.param(
            example, page, id=f"{example.product.name}-{example.version:02X}-{page.key}"
        )
        for family in families()
        for example in family.examples()
        for page in example.pages()
    ]


def _filled_state(page: Page) -> PageState:
    """Every field and cell of ``page`` with a value, editable cells with their default."""
    state = PageState(notes=[Label("Check the lamps")])
    for block in page.blocks:
        if isinstance(block, Values):
            state.values[block.key] = {f.key: 1 for f in block.fields}
        else:
            state.rows[block.key] = [
                Row(
                    str(n),
                    n + 1,
                    {
                        c.key: c.edit.default if c.edit is not None else Label("Lamp")
                        for c in block.columns
                    },
                )
                for n in range(2)
            ]
    return state


@pytest.mark.parametrize(("example", "page"), _examples())
def test_panel_renders_every_page_of_every_device(monkeypatch, example, page):
    monkeypatch.setattr(example, "pages", lambda: (page,))
    monkeypatch.setattr(
        "xknxeditor.app.programming_abb_ibus.device_for", lambda app_id: example
    )
    panel = _panel(lambda *args: None)
    target = device()
    state = panel.sessions.of(target)
    state.allow_changes = True
    item = None if page.item is None else page.item.default
    state.pages[(page.key, 0, item)] = _filled_state(page)
    for table in page.blocks:
        if isinstance(table, Table):
            state.selected[(page.key, 0, item, table.key)] = "0"
    _render(panel, target, 420)
    # Showing the values changes nothing.
    assert state.page == page.key and not state.edits


def test_panel_for_another_application_shows_nothing(fake):
    calls = []
    panel = _panel(lambda *args: calls.append(args))
    _render(panel, device("M-0002_A-1234-14-0000"))
    assert not calls and not list(panel.sessions)


def _click(monkeypatch, text, *, dialog=None, title="abb_ibus_confirm"):
    """Press the button ``text`` (and the button ``dialog`` of the dialog ``title``) in the
    next frame."""
    monkeypatch.setattr(imgui, "button", lambda label, *_: label == text)
    prefix = "editor_gui.plugins.project.ui.abb_ibus"
    for module in (prefix, "editor_gui.widgets.question"):
        monkeypatch.setattr(
            f"{module}.begin_dialog",
            lambda name, **_: dialog is not None and name.endswith(title),
        )
        monkeypatch.setattr(f"{module}.dialog_buttons", lambda *_: dialog)
        monkeypatch.setattr(f"{module}.end_dialog", lambda: None)
    monkeypatch.setattr(f"{prefix}.begin_tab_bar", lambda *_: False)


def test_actions_that_change_the_installation_need_the_consent(fake, monkeypatch):
    calls = []
    panel = _panel(lambda *args: calls.append(args))
    target = device()
    _click(monkeypatch, "Blink")
    monkeypatch.setattr(fake, "pages", lambda: (_STATUS,))
    _render(panel, target, frames=1)
    # Blink changes nothing: it runs without the consent.
    assert len(calls) == 1 and calls[0][2] == "Blink"
    calls.clear()
    panel.sessions.of(target).busy = False
    _click(monkeypatch, "Reset…", dialog=0)
    _render(panel, target, frames=1)
    assert not calls and panel.sessions.of(target).question is None


def test_a_confirmed_action_runs_after_the_dialog(fake, monkeypatch):
    calls = []
    panel = _panel(lambda *args: calls.append(args))
    target = device()
    state = panel.sessions.of(target)
    state.allow_changes = True
    monkeypatch.setattr(fake, "pages", lambda: (_STATUS,))
    # A button that asks first ends with "…".
    _click(monkeypatch, "Reset…")
    _render(panel, target, frames=1)
    assert not calls and state.question is not None
    _click(monkeypatch, "", dialog=0)
    _render(panel, target, frames=1)
    assert len(calls) == 1 and calls[0][2] == "Reset" and state.question is None


def test_a_periodic_refresh_waits_for_an_open_connection(fake, monkeypatch):
    calls = []
    open_ = [False]
    panel = _panel(
        lambda *args: calls.append(args),
        clock=lambda: 100.0,
        connection_open=lambda: open_[0],
    )
    target = device()
    state = panel.sessions.of(target)
    state.auto_refresh = True
    monkeypatch.setattr(fake, "pages", lambda: (_STATUS,))
    _render(panel, target, frames=1)
    assert not calls
    open_[0] = True
    _render(panel, target, frames=1)
    assert len(calls) == 1


def test_inputs_and_buttons_tell_their_units_and_dialogs():
    assert param_text(Param("time", "Time", unit="min")) == "Time (min)"
    assert param_text(Param("times", "Times")) == "Times"
    assert action_text(Action("reset", "Reset", confirm="Reset?")) == "Reset…"
    assert (
        action_text(Action("save", "Save Report…", confirm="Save?")) == "Save Report…"
    )
    assert action_text(Action("blink", "Blink")) == "Blink"


@pytest.mark.parametrize(("button", "allowed"), [(0, True), (1, False)])
def test_the_consent_is_asked_for(fake, monkeypatch, button, allowed):
    panel = _panel(lambda *args: None)
    target = device()
    state = panel.sessions.of(target)
    monkeypatch.setattr(
        imgui, "checkbox", lambda text, value: (text == S.ALLOW_CHANGES_OPTION, True)
    )
    _click(monkeypatch, "", dialog=None)
    _render(panel, target, frames=1)
    assert state.allow_changes is False
    _click(monkeypatch, "", dialog=button, title="abb_ibus_allow")
    _render(panel, target, frames=1)
    assert state.allow_changes is allowed


def test_auto_refresh_reads_the_page_again(fake, monkeypatch):
    calls = []
    now = [100.0]
    panel = _panel(lambda *args: calls.append(args), clock=lambda: now[0])
    target = device()
    state = panel.sessions.of(target)
    state.auto_refresh = True
    state.finished = 98.0
    monkeypatch.setattr(fake, "pages", lambda: (_STATUS,))
    _render(panel, target, frames=1)
    assert not calls
    now[0] = 103.5
    _render(panel, target, frames=1)
    assert len(calls) == 1 and calls[0][2] == S.READ
    assert calls[0][5] is True  # a periodic refresh
    calls[0][3]()
    assert state.finished == 103.5


@pytest.fixture
def lacking(monkeypatch):
    """A device that needs device descriptions of the i-bus Tool, none loaded."""
    found = sahs.examples()[0]
    monkeypatch.setattr(
        "xknxeditor.app.programming_abb_ibus.device_for",
        lambda app_id: found if app_id == APP else None,
    )
    _epos.clear_descriptions()
    yield found
    _epos.clear_descriptions()


def _files(definition):
    return description_files(sahs.FAMILY, definition, (Fn(0xE001),), {1: (0xE001,)})


class _Chosen:
    def __init__(self, paths):
        self.paths = paths

    def ready(self, timeout=0):
        return True

    def result(self):
        return self.paths


def _load(monkeypatch, panel, target, read):
    """Press Load Device Descriptions, choose a file and let ``read`` read it."""
    prefix = "editor_gui.plugins.project.ui.abb_ibus"
    session = "xknxeditor.app.plugins.project.abb_ibus.session"
    monkeypatch.setattr(
        f"{prefix}.file_dialogs.open_file", lambda *_, **__: _Chosen(["tool.msi"])
    )
    monkeypatch.setattr(f"{session}.read_descriptions", read)

    def now(work):
        future = Future()
        try:
            future.set_result(work())
        except Exception as exc:
            future.set_exception(exc)
        return future

    monkeypatch.setattr(f"{session}._in_thread", now)
    _click(monkeypatch, S.LOAD_DESCRIPTIONS)
    _render(panel, target, frames=1)
    monkeypatch.setattr(imgui, "button", lambda *_: False)
    _render(panel, target, frames=1)


def test_the_descriptions_a_device_lacks_are_loaded_and_kept(
    lacking, monkeypatch, tmp_path
):
    panel = _panel(lambda *args: None, folder=tmp_path)
    target = device()
    state = panel.sessions.of(target)
    state.pages[("dali", 0, None)] = PageState(notes=[sahs.DESCRIPTIONS_NEEDED])
    _load(monkeypatch, panel, target, lambda path: _files(lacking.definition))
    assert missing_descriptions(lacking) is None
    # What was read without them is gone.
    assert not state.pages and not state.lacking
    assert (tmp_path / DESCRIPTIONS_FILE).is_file()


def test_a_file_without_descriptions_shows_why(lacking, monkeypatch, tmp_path):
    panel = _panel(lambda *args: None, folder=tmp_path)

    def refuse(path):
        raise ValueError("No device descriptions of ABB's i-bus Tool found")

    _load(monkeypatch, panel, device(), refuse)
    assert panel._loader.failed
    assert panel._loader.message == S.DESCRIPTIONS_FAILED.format(
        error="No device descriptions of ABB's i-bus Tool found"
    )
    assert missing_descriptions(lacking) is not None
    assert not (tmp_path / DESCRIPTIONS_FILE).exists()


def test_a_damaged_file_does_not_end_the_tab(lacking, monkeypatch, tmp_path):
    panel = _panel(lambda *args: None, folder=tmp_path)

    def damaged(path):
        raise IndexError("no such section")

    _load(monkeypatch, panel, device(), damaged)
    assert panel._loader.failed and "no such section" in panel._loader.message
    # Another file can be chosen.
    _load(monkeypatch, panel, device(), lambda path: _files(lacking.definition))
    assert missing_descriptions(lacking) is None


def test_descriptions_of_other_devices_are_kept_but_named(
    lacking, monkeypatch, tmp_path
):
    panel = _panel(lambda *args: None, folder=tmp_path)
    _load(monkeypatch, panel, device(), lambda path: _files("T_1_0"))
    assert not panel._loader.failed
    assert panel._loader.message == S.DESCRIPTIONS_NOT_FOR_DEVICE.format(
        families=sahs.FAMILY
    )
    assert missing_descriptions(lacking) is not None
    assert _epos.has_description(sahs.FAMILY, "T_1_0")


def test_a_device_with_its_descriptions_offers_nothing_to_load(lacking, monkeypatch):
    _epos.set_descriptions(_files(lacking.definition))
    opened = []
    monkeypatch.setattr(
        "editor_gui.plugins.project.ui.abb_ibus.file_dialogs.open_file",
        lambda *args, **kwargs: opened.append(args),
    )
    _click(monkeypatch, S.LOAD_DESCRIPTIONS)
    _render(_panel(lambda *args: None), device(), frames=1)
    assert not opened


class _Saved:
    def __init__(self, path, ready=True):
        self.path = path
        self.is_ready = ready

    def ready(self, timeout=0):
        return self.is_ready

    def result(self):
        return self.path


async def test_a_report_read_is_saved_as_text(fake, monkeypatch, tmp_path):
    monkeypatch.setattr(fake, "pages", lambda: (REPORT_PAGE,))
    calls = []
    panel = _panel(lambda *args: calls.append(args))
    target = device()
    state = panel.sessions.of(target)
    state.run("report", "save_report", seen=state.seen)
    assert await _finish(calls) is REPORT
    assert state.report is REPORT and not state.pages
    asked = []
    dialog = _Saved(str(tmp_path / "dali"))

    def save_file(title, default_path="", filters=None):
        asked.append((title, default_path, filters))
        return dialog

    monkeypatch.setattr(
        "editor_gui.plugins.project.ui.abb_ibus.file_dialogs.save_file", save_file
    )
    _render(panel, target, frames=1)
    assert asked == [(S.SAVE_REPORT, "Report_1.txt", [S.TEXT_FILES, "*.txt"])]
    saved = tmp_path / "dali.txt"
    assert saved.read_text("utf-8") == report_text(REPORT, label, "Gateway", "1.1.20")
    assert state.report is None and not panel.shown(state).saving.failed
    assert panel.shown(state).saving.message == S.REPORT_SAVED.format(path=str(saved))
    # A folder that is not there.
    dialog = _Saved(str(tmp_path / "missing" / "dali.txt"))
    state.report = REPORT
    _render(panel, target, frames=1)
    assert (
        panel.shown(state).saving.failed
        and "missing" in panel.shown(state).saving.message
    )
    # A report read while the dialog is open waits for it; a cancelled one saves nothing.
    dialog = _Saved("", ready=False)
    state.report = REPORT
    _render(panel, target, frames=1)
    state.report = REPORT
    _render(panel, target, frames=1)
    assert (
        len(asked) == 3
        and state.report is REPORT
        and not panel.shown(state).saving.message
    )
    dialog.is_ready = True
    _render(panel, target, frames=1)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["dali.txt"]
    assert not panel.shown(state).saving.message and not panel.shown(state).saving.text
