"""The ABB i-bus tab: operations, the panel's state and its rendering."""

from collections.abc import Mapping
from concurrent.futures import Future
from types import SimpleNamespace

import pytest
from imgui_bundle import imgui

from editor_gui.plugins.project.abb_ibus.strings import S, label, yes_no
from editor_gui.plugins.project.ui.abb_ibus import (
    AbbIbusPanel,
    action_text,
    param_text,
    value_text,
)
from editor_gui.programming_abb_ibus import (
    DESCRIPTIONS_FILE,
    keep_descriptions,
    prepare_operation,
    report_text,
    restore_descriptions,
)
from packages.vendor.tests.test_ibus_epos import Fn, description_files
from xknxeditor.vendor.ibus import _epos, missing_descriptions, ngfc, sahs
from xknxeditor.vendor.ibus.model import (
    Action,
    Choice,
    Column,
    Device,
    Field,
    IbusError,
    Label,
    Page,
    PageState,
    Param,
    ParamValue,
    Product,
    Report,
    ReportPart,
    Row,
    Table,
    Values,
)

APP = "M-0002_A-A0AB-14-D37B"

_STATUS = Page(
    "status",
    "Status",
    (
        Values(
            "info",
            "Information",
            (Field("count", "Count"), Field("temp", "Temperature", "°C")),
        ),
    ),
    (
        Action("reset", "Reset", confirm="Reset the device?"),
        Action(
            "blink",
            "Blink",
            (Param("times", "Times", minimum=1, maximum=5, default=2),),
            changes=False,
        ),
    ),
)
_ITEMS = Page(
    "items",
    "Items",
    (
        Table(
            "rows",
            "Rows",
            (
                Column(
                    "level", "Level", "%", edit=Param("level", "Level", maximum=100)
                ),
                Column("on", "On", edit=Param("on", "On", "bool", default=False)),
                Column("kind", "Kind"),
            ),
            actions=(
                Action("switch", "Switch", changes=False),
                Action("identify", "Identify"),
                Action("swap", "Swap", renumbers=True),
                Action("forget", "Forget", confirm="Forget the lamp?"),
            ),
            apply=Action("write", "Write Levels"),
        ),
    ),
)
_DETAIL = Page(
    "detail",
    "Detail",
    (Values("item", "Item", (Field("value", "Value"),)),),
    (Action("set", "Set", (Param("level", "Level", "float", maximum=1.5),)),),
    item=Param(
        "item", "Item", "choice", choices=(Choice(0, "First"), Choice(1, "Second"))
    ),
)

_GROUPS = Page(
    "groups",
    "Groups",
    (
        Table(
            "members",
            "Members",
            (
                Column("level", "Level", edit=Param("level", "Level", maximum=100)),
                Column(
                    "factor",
                    "Factor",
                    edit=Param("factor", "Factor", "float", maximum=2),
                ),
                Column(
                    "mode",
                    "Mode",
                    edit=Param(
                        "mode",
                        "Mode",
                        "choice",
                        choices=(Choice(1, "A"), Choice(2, "B")),
                    ),
                ),
            ),
            apply=Action("store", "Store"),
        ),
    ),
    (Action("renumber", "Renumber"),),
    item=Param(
        "group", "Group", "choice", choices=(Choice(0, "First"), Choice(1, "Second"))
    ),
)

REPORT_PAGE = Page(
    "report",
    "Report",
    (
        _STATUS.blocks[0],
        Table("rows", "Rows", (Column("level", "Level", "%"), Column("kind", "Kind"))),
    ),
    (Action("save_report", "Save Report…", changes=False),),
)
REPORT = Report(
    "Report_1",
    (
        ReportPart(
            Label("Output A"),
            REPORT_PAGE,
            PageState(
                values={"info": {"count": 3, "temp": 21.5}},
                rows={
                    "rows": [
                        Row("0", 1, {"level": 40, "kind": Label("Lamp")}),
                        Row("11", 12, {"level": 100, "kind": None}),
                    ]
                },
                notes=[Label("Check the lamps")],
            ),
        ),
    ),
)


class FakeDevice(Device):
    def __init__(self) -> None:
        super().__init__(Product("XY/S 1.1", ("A", "B")), 0x14)
        self.calls: list[tuple[object, ...]] = []

    def pages(self) -> tuple[Page, ...]:
        return (_STATUS, _ITEMS, _DETAIL, _GROUPS)

    async def identify(self, bus, number, version, manufacturers=()):
        self.calls.append(("identify", number, version))

    async def read(self, bus, page, channel, *, item=None):
        self.calls.append(("read", page, channel, item))
        if page == "items":
            return PageState(
                rows={
                    "rows": [
                        Row("0", 1, {"level": 40, "on": True, "kind": Label("Lamp")}),
                        Row("1", 2, {"level": 0, "on": False, "kind": None}),
                    ]
                }
            )
        return PageState(
            values={"info": {"count": 3, "temp": 21.5}, "item": {"value": item}},
            notes=[Label("Check the lamps")],
        )

    async def run(
        self,
        bus,
        page,
        action,
        channel,
        args: Mapping[str, ParamValue],
        *,
        row=None,
        edits=None,
        item=None,
    ):
        self.calls.append(("run", page, action, channel, dict(args), row, edits, item))
        if action == "write":
            return PageState(rows={"rows": [Row("0", 1, {"level": 50})]})
        if action == "renumber":
            return PageState(rows={"members": [Row("0", 1, {"level": 0})]})
        if action == "save_report":
            return REPORT
        if action == "swap" and row == "1":
            raise IbusError("No answer after the swap")
        return None


@pytest.fixture
def fake(monkeypatch):
    found = FakeDevice()
    monkeypatch.setattr(
        "editor_gui.programming_abb_ibus.device_for",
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


async def _finish(calls):
    result = await calls[-1][1](object())
    calls[-1][3]()
    return result


@pytest.mark.parametrize(
    "kwargs",
    [
        {"page": "nothing"},
        {"page": "status", "channel": 2},
        {"page": "status", "action": "nothing"},
        {"page": "status", "action": "blink", "args": {"times": 6}},
        {"page": "status", "action": "blink", "args": {"times": 1.5}},
        {"page": "status", "action": "blink", "args": {"other": 1}},
        {"page": "items", "action": "switch"},
        {"page": "items", "action": "write"},
        {"page": "items", "action": "write", "edits": {"0": {"kind": 1}}},
        {"page": "items", "action": "write", "edits": {"0": {"level": 101}}},
        {"page": "items", "action": "write", "edits": {"0": {"on": 1}}},
        {"page": "detail", "item": 2},
        {"page": "status", "item": 0},
        {"page": "status", "args": {"times": 2}},
        {"page": "items", "row": "0"},
        {"page": "status", "action": "blink", "row": "0"},
        {"page": "status", "action": "blink", "edits": {"0": {"level": 1}}},
        {"page": "items", "action": "switch", "row": "0", "edits": {"0": {"level": 1}}},
        {
            "page": "items",
            "action": "write",
            "row": "0",
            "edits": {"0": {"level": 50}},
        },
        {"page": "detail", "action": "set", "args": {"level": float("nan")}},
    ],
)
def test_invalid_operations_are_refused(fake, kwargs):
    page = kwargs.pop("page")
    with pytest.raises(ValueError):
        prepare_operation(APP, page, **kwargs)


def test_other_applications_are_refused(fake):
    with pytest.raises(ValueError, match="i-bus"):
        prepare_operation("M-0002_A-1234-14-0000", "status")


def test_operation_checks_and_keeps_its_arguments(fake):
    blink = prepare_operation(APP, "status", channel=1, action="blink")
    # Every request is written into the device, reads too.
    assert blink.writes and blink.args == {"times": 2} and blink.channel == 1
    # The device has to run the application of a manufacturer that has it.
    assert blink.manufacturers == {0x0002, 0x0007}
    switch = prepare_operation(APP, "items", action="switch", row="1")
    assert switch.row == "1"
    write = prepare_operation(
        APP,
        "items",
        action="write",
        edits={"0": {"level": 50.0, "on": True}},
    )
    assert write.row is None and write.edits == {"0": {"level": 50, "on": True}}
    detail = prepare_operation(APP, "detail")
    assert detail.item == 0


async def test_panel_reads_writes_edits_and_runs_row_actions(fake):
    calls = []
    panel = AbbIbusPanel(lambda *args: calls.append(args))
    target = device()
    state = panel._state(target)
    state.channel = 1
    panel.start(target, "items", "read")
    assert calls[-1][4:] == (True, False)  # writes, not in the background
    await _finish(calls)
    assert [r.key for r in state.pages[("items", 1, None)].rows["rows"]] == ["0", "1"]
    assert not state.busy
    state.edits[("items", 1, None, "rows")] = {"0": {"level": 50}}
    state.edits[("items", 0, None, "rows")] = {"0": {"level": 10}}  # another channel
    panel.start(target, "items", "write", action="write")
    await _finish(calls)
    assert fake.calls[-1] == (
        "run",
        "items",
        "write",
        1,
        {},
        None,
        {"0": {"level": 50}},
        None,
    )
    assert ("items", 1, None, "rows") not in state.edits
    assert state.edits[("items", 0, None, "rows")] == {"0": {"level": 10}}
    panel.start(target, "items", "switch", action="switch", row="1")
    await _finish(calls)
    assert fake.calls[-1][5] == "1"


async def test_edits_of_rows_gone_are_dropped(fake):
    calls = []
    panel = AbbIbusPanel(lambda *args: calls.append(args))
    target = device()
    state = panel._state(target)
    state.edits[("items", 0, None, "rows")] = {"0": {"level": 5}, "7": {"level": 5}}
    panel.start(target, "items", "read")
    await _finish(calls)
    assert state.edits[("items", 0, None, "rows")] == {"0": {"level": 5}}


async def test_a_failed_operation_keeps_the_edits_and_shows_the_error(fake):
    async def fail(*args, **kwargs):
        raise RuntimeError("no answer")

    fake.run = fail
    calls = []
    panel = AbbIbusPanel(lambda *args: calls.append(args))
    target = device()
    state = panel._state(target)
    state.edits[("items", 0, None, "rows")] = {"0": {"level": 50}}
    panel.start(target, "items", "write", action="write")
    with pytest.raises(RuntimeError):
        await calls[-1][1](object())
    calls[-1][3]()
    assert state.error == "no answer" and state.edits == {
        ("items", 0, None, "rows"): {"0": {"level": 50}}
    }
    assert not state.busy


async def test_edits_belong_to_the_item_they_were_made_for(fake):
    calls = []
    panel = AbbIbusPanel(lambda *args: calls.append(args))
    target = device()
    state = panel._state(target)
    state.edits[("groups", 0, 0, "members")] = {"0": {"level": 5}}
    state.items["groups"] = 1
    panel.start(target, "groups", "store", action="store")
    assert not calls and "No changes" in state.error
    state.items["groups"] = 0
    panel.start(target, "groups", "store", action="store")
    await _finish(calls)
    assert fake.calls[-1][6] == {"0": {"level": 5}} and fake.calls[-1][7] == 0


async def test_written_changes_are_dropped_also_without_a_new_state(fake):
    calls = []
    panel = AbbIbusPanel(lambda *args: calls.append(args))
    target = device()
    state = panel._state(target)
    state.pages[("groups", 0, 0)] = PageState()
    state.edits[("groups", 0, 0, "members")] = {"0": {"level": 5}}
    panel.start(target, "groups", "store", action="store")
    assert await _finish(calls) is None
    # What was shown before the write is no longer what the device has.
    assert not state.edits and ("groups", 0, 0) not in state.pages


async def test_a_page_action_with_a_new_state_drops_the_edits_and_the_selection(fake):
    calls = []
    panel = AbbIbusPanel(lambda *args: calls.append(args))
    target = device()
    state = panel._state(target)
    state.allow_changes = True
    state.edits[("groups", 0, 0, "members")] = {"0": {"level": 5}}
    state.selected[("groups", 0, 0, "members")] = "0"
    state.edits[("groups", 0, 1, "members")] = {"0": {"level": 7}}
    panel.start(target, "groups", "renumber", action="renumber")
    await _finish(calls)
    assert state.edits == {("groups", 0, 1, "members"): {"0": {"level": 7}}}
    assert not state.selected and state.pages[("groups", 0, 0)].rows["members"]


def test_showing_values_changes_nothing(fake, monkeypatch):
    monkeypatch.setattr(fake, "pages", lambda: (_GROUPS,))
    panel = AbbIbusPanel(lambda *args: None)
    target = device()
    state = panel._state(target)
    state.allow_changes = True
    state.pages[("groups", 0, 0)] = PageState(
        rows={"members": [Row("0", 1, {"level": 3, "factor": 0.1, "mode": 7})]}
    )
    _render(panel, target)
    assert not state.edits


def test_a_device_without_an_individual_address_is_not_read(fake):
    calls = []
    panel = AbbIbusPanel(lambda *args: calls.append(args), _clock=lambda: 100.0)
    target = device()
    target.individual_address = ""
    state = panel._state(target)
    state.auto_refresh = True
    state.page = "status"
    _render(panel, target)
    assert not calls


def test_an_invalid_start_shows_the_error_and_queues_nothing(fake):
    calls = []
    panel = AbbIbusPanel(lambda *args: calls.append(args))
    target = device()
    panel.start(target, "items", "write", action="write")
    assert not calls and "No changes" in panel._state(target).error


def test_a_failed_queuing_frees_the_panel(fake):
    def refuse(*args):
        raise RuntimeError("queue full")

    panel = AbbIbusPanel(refuse)
    target = device()
    panel.start(target, "status", "read")
    state = panel._state(target)
    assert state.error == "queue full" and not state.busy


def test_panel_refuses_an_operation_while_one_runs(fake):
    calls = []
    panel = AbbIbusPanel(lambda *args: calls.append(args))
    target = device()
    panel.start(target, "status", "read")
    panel.start(target, "status", "read")
    assert len(calls) == 1


def test_panel_states_follow_the_project_generation(fake):
    generation = [1]
    panel = AbbIbusPanel(lambda *args: None, _generation=lambda: generation[0])
    target = device()
    panel._state(target).pages[("status", 0, None)] = PageState()
    generation[0] = 2
    assert not panel._state(target).pages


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
    state = panel._state(target)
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
    panel = AbbIbusPanel(lambda *args: None)
    target = device()
    state = _filled(panel, target)
    state.allow_changes = True
    state.error = "no answer"
    _render(panel, target, width, connected=connected)
    assert state.page == page.key


def test_panel_renders_the_real_dali_gateway_pages():
    panel = AbbIbusPanel(lambda *args: None)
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
        "editor_gui.programming_abb_ibus.device_for", lambda app_id: example
    )
    panel = AbbIbusPanel(lambda *args: None)
    target = device()
    state = panel._state(target)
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
    panel = AbbIbusPanel(lambda *args: calls.append(args))
    _render(panel, device("M-0002_A-1234-14-0000"))
    assert not calls and not panel._states


def _click(monkeypatch, text, *, dialog=None, title="abb_ibus_confirm"):
    """Press the button ``text`` (and the button ``dialog`` of the dialog ``title``) in the
    next frame."""
    monkeypatch.setattr(imgui, "button", lambda label, *_: label == text)
    prefix = "editor_gui.plugins.project.ui.abb_ibus"
    monkeypatch.setattr(
        f"{prefix}.begin_dialog",
        lambda name, **_: dialog is not None and name.endswith(title),
    )
    monkeypatch.setattr(f"{prefix}.dialog_buttons", lambda *_: dialog)
    monkeypatch.setattr(f"{prefix}.end_dialog", lambda: None)
    monkeypatch.setattr(f"{prefix}.begin_tab_bar", lambda *_: False)


def test_actions_that_change_the_installation_need_the_consent(fake, monkeypatch):
    calls = []
    panel = AbbIbusPanel(lambda *args: calls.append(args))
    target = device()
    _click(monkeypatch, "Blink")
    monkeypatch.setattr(fake, "pages", lambda: (_STATUS,))
    _render(panel, target, frames=1)
    # Blink changes nothing: it runs without the consent.
    assert len(calls) == 1 and calls[0][2] == "Blink"
    calls.clear()
    panel._state(target).busy = False
    _click(monkeypatch, "Reset", dialog=0)
    _render(panel, target, frames=1)
    assert not calls and panel._state(target).pending is None


def test_a_confirmed_action_runs_after_the_dialog(fake, monkeypatch):
    calls = []
    panel = AbbIbusPanel(lambda *args: calls.append(args))
    target = device()
    state = panel._state(target)
    state.allow_changes = True
    monkeypatch.setattr(fake, "pages", lambda: (_STATUS,))
    # A button that asks first ends with "…".
    _click(monkeypatch, "Reset…")
    _render(panel, target, frames=1)
    assert not calls and state.pending is not None
    _click(monkeypatch, "", dialog=0)
    _render(panel, target, frames=1)
    assert len(calls) == 1 and calls[0][2] == "Reset" and state.pending is None


async def _read_with_changes(panel, target, state, calls):
    for page in ("items", "status"):
        panel.start(target, page, "read")
        await _finish(calls)
    key = ("items", 0, None, "rows")
    state.edits[key] = {"0": {"level": 50}}
    state.selected[key] = "0"
    return key


@pytest.mark.parametrize("row", ["0", "1"])  # the swap fails for row 1
async def test_a_renumbering_action_forgets_what_the_rows_were(fake, row):
    calls = []
    panel = AbbIbusPanel(lambda *args: calls.append(args))
    target = device()
    state = panel._state(target)
    key = await _read_with_changes(panel, target, state, calls)
    for action in ("switch", "identify"):
        panel.start(target, "items", action, action=action, row="0")
        await _finish(calls)
    # Commands that leave the rows as they are keep what was changed and read.
    assert state.edits[key] and state.selected[key] == "0"
    assert ("items", 0, None) in state.pages
    panel.start(target, "items", "swap", action="swap", row=row)
    try:
        await _finish(calls)
    except IbusError:
        calls[-1][3]()
    # The rows may stand for other devices now, also after a swap gone wrong.
    assert key not in state.edits and key not in state.selected
    assert not state.pages


async def test_a_read_after_new_addresses_keeps_no_other_page(fake):
    """MCP gave the lamps other addresses while the read waited, and no frame was drawn since."""
    calls = []
    panel = AbbIbusPanel(lambda *args: calls.append(args))
    target = device()
    state = panel._state(target)
    key = await _read_with_changes(panel, target, state, calls)
    panel._lamps.changed(target.node_id, 1)
    panel.start(target, "status", "Read")
    await _finish(calls)
    # The other channel has lamps of its own.
    assert state.edits[key] and ("items", 0, None) in state.pages
    panel.start(target, "status", "Read")
    panel._lamps.changed(target.node_id, 0)
    await _finish(calls)
    assert list(state.pages) == [("status", 0, None)]
    assert key not in state.edits and key not in state.selected
    assert not state.outdated


@pytest.mark.parametrize("action", ["identify", "write"])
async def test_a_click_on_rows_shown_before_new_addresses_is_refused(fake, action):
    """MCP gave the lamps other addresses between the last frame and the click."""
    calls = []
    panel = AbbIbusPanel(lambda *args: calls.append(args))
    target = device()
    state = panel._state(target)
    key = await _read_with_changes(panel, target, state, calls)
    panel._lamps.changed(target.node_id, 0)
    row = "0" if action == "identify" else None
    panel.start(target, "items", action, action=action, row=row)
    with pytest.raises(ValueError, match="other addresses now"):
        await _finish(calls)
    assert not [call for call in fake.calls if call[0] == "run"]
    assert key not in state.edits and not state.pages


async def test_a_page_action_that_changes_the_device_drops_what_was_read(fake):
    calls = []
    panel = AbbIbusPanel(lambda *args: calls.append(args))
    target = device()
    state = panel._state(target)
    key = await _read_with_changes(panel, target, state, calls)
    state.allow_changes = True
    panel.start(target, "status", "reset", action="reset")
    await _finish(calls)
    # Every page may show other values now; changes not written stay.
    assert not state.pages and state.edits[key]


def test_a_periodic_refresh_waits_for_an_open_connection(fake, monkeypatch):
    calls = []
    open_ = [False]
    panel = AbbIbusPanel(
        lambda *args: calls.append(args),
        _clock=lambda: 100.0,
        _connection_open=lambda: open_[0],
    )
    target = device()
    state = panel._state(target)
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


def test_the_consent_is_asked_for(fake, monkeypatch):
    panel = AbbIbusPanel(lambda *args: None)
    target = device()
    state = panel._state(target)
    monkeypatch.setattr(
        imgui, "checkbox", lambda text, value: (text == S.ALLOW_CHANGES, True)
    )
    _click(monkeypatch, "", dialog=None)
    _render(panel, target, frames=1)
    assert state.asking_changes is False and state.allow_changes is False
    monkeypatch.setattr(imgui, "checkbox", lambda text, value: (False, value))
    _click(monkeypatch, "", dialog=0, title="abb_ibus_allow")
    _render(panel, target, frames=1)
    assert state.allow_changes is True


def test_auto_refresh_reads_the_page_again(fake, monkeypatch):
    calls = []
    now = [100.0]
    panel = AbbIbusPanel(lambda *args: calls.append(args), _clock=lambda: now[0])
    target = device()
    state = panel._state(target)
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
        "editor_gui.programming_abb_ibus.device_for",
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
    monkeypatch.setattr(
        f"{prefix}.file_dialogs.open_file", lambda *_, **__: _Chosen(["tool.msi"])
    )
    monkeypatch.setattr(f"{prefix}.read_descriptions", read)

    def now(work):
        future = Future()
        try:
            future.set_result(work())
        except Exception as exc:
            future.set_exception(exc)
        return future

    monkeypatch.setattr(f"{prefix}._in_thread", now)
    _click(monkeypatch, S.LOAD_DESCRIPTIONS)
    _render(panel, target, frames=1)
    monkeypatch.setattr(imgui, "button", lambda *_: False)
    _render(panel, target, frames=1)


def test_the_descriptions_a_device_lacks_are_loaded_and_kept(
    lacking, monkeypatch, tmp_path
):
    panel = AbbIbusPanel(lambda *args: None, _folder=lambda: tmp_path)
    target = device()
    state = panel._state(target)
    state.pages[("dali", 0, None)] = PageState(notes=[sahs.DESCRIPTIONS_NEEDED])
    _load(monkeypatch, panel, target, lambda path: _files(lacking.definition))
    assert missing_descriptions(lacking) is None
    # What was read without them is gone.
    assert not state.pages and not state.lacking
    assert (tmp_path / DESCRIPTIONS_FILE).is_file()


def test_a_file_without_descriptions_shows_why(lacking, monkeypatch, tmp_path):
    panel = AbbIbusPanel(lambda *args: None, _folder=lambda: tmp_path)

    def refuse(path):
        raise ValueError("No device descriptions of ABB's i-bus Tool found")

    _load(monkeypatch, panel, device(), refuse)
    assert panel._loading.failed
    assert panel._loading.message == S.DESCRIPTIONS_FAILED.format(
        error="No device descriptions of ABB's i-bus Tool found"
    )
    assert missing_descriptions(lacking) is not None
    assert not (tmp_path / DESCRIPTIONS_FILE).exists()


def test_a_damaged_file_does_not_end_the_tab(lacking, monkeypatch, tmp_path):
    panel = AbbIbusPanel(lambda *args: None, _folder=lambda: tmp_path)

    def damaged(path):
        raise IndexError("no such section")

    _load(monkeypatch, panel, device(), damaged)
    assert panel._loading.failed and "no such section" in panel._loading.message
    # Another file can be chosen.
    _load(monkeypatch, panel, device(), lambda path: _files(lacking.definition))
    assert missing_descriptions(lacking) is None


def test_descriptions_of_other_devices_are_kept_but_named(
    lacking, monkeypatch, tmp_path
):
    panel = AbbIbusPanel(lambda *args: None, _folder=lambda: tmp_path)
    _load(monkeypatch, panel, device(), lambda path: _files("T_1_0"))
    assert not panel._loading.failed
    assert panel._loading.message == S.DESCRIPTIONS_NOT_FOR_DEVICE.format(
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
    _render(AbbIbusPanel(lambda *args: None), device(), frames=1)
    assert not opened


def test_the_kept_descriptions_load_at_the_next_start(lacking, tmp_path):
    assert restore_descriptions(tmp_path) == ()
    assert keep_descriptions(_files(lacking.definition), tmp_path) == (sahs.FAMILY,)
    _epos.clear_descriptions()
    assert restore_descriptions(tmp_path) == (sahs.FAMILY,)
    assert missing_descriptions(lacking) is None
    assert missing_descriptions(ngfc.examples()[0]) is not None
    (tmp_path / DESCRIPTIONS_FILE).write_bytes(b"damaged")
    _epos.clear_descriptions()
    assert restore_descriptions(tmp_path) == ()


def test_descriptions_that_cannot_be_kept_are_not_loaded(lacking, tmp_path):
    other = ngfc.examples()[0]
    kept = description_files(
        ngfc.FAMILY, other.definition, (Fn(0xE001),), {1: (0xE001,)}
    )
    assert keep_descriptions(kept, tmp_path) == (ngfc.FAMILY,)
    with pytest.raises(OSError):
        keep_descriptions(_files(lacking.definition), tmp_path / "gone")
    # As at the next start: the descriptions kept before, not the new ones.
    assert missing_descriptions(lacking) is not None
    assert missing_descriptions(other) is None
    assert not (tmp_path / "gone").exists()


def test_report_text():
    assert report_text(REPORT, str, "Gateway", "1.1.20") == (
        "Gateway\n"
        "Individual Address: 1.1.20\n"
        "\n"
        "Output A\n"
        "Check the lamps\n"
        "\n"
        "Information\n"
        "Count: 3\n"
        "Temperature: 21.5 °C\n"
        "\n"
        "Rows\n"
        "#   Level (%)  Kind\n"
        "1   40         Lamp\n"
        "12  100\n"
    )
    # Every label goes through the translation, the values read do not.
    translated = report_text(REPORT, str.upper, "", "1.1.20").splitlines()
    assert translated[:3] == ["INDIVIDUAL ADDRESS: 1.1.20", "", "OUTPUT A"]
    assert "COUNT: 3" in translated and "1   40         LAMP" in translated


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
    panel = AbbIbusPanel(lambda *args: calls.append(args))
    target = device()
    state = panel._state(target)
    panel.start(target, "report", "Save Report…", action="save_report")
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
    assert state.report is None and not state.saving.failed
    assert state.saving.message == S.REPORT_SAVED.format(path=str(saved))
    # A folder that is not there.
    dialog = _Saved(str(tmp_path / "missing" / "dali.txt"))
    state.report = REPORT
    _render(panel, target, frames=1)
    assert state.saving.failed and "missing" in state.saving.message
    # A report read while the dialog is open waits for it; a cancelled one saves nothing.
    dialog = _Saved("", ready=False)
    state.report = REPORT
    _render(panel, target, frames=1)
    state.report = REPORT
    _render(panel, target, frames=1)
    assert len(asked) == 3 and state.report is REPORT and not state.saving.message
    dialog.is_ready = True
    _render(panel, target, frames=1)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["dali.txt"]
    assert not state.saving.message and not state.saving.text
