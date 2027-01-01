"""Using an ABB i-bus Tool device without a user interface: its operations and the session."""

from types import SimpleNamespace

import pytest

from packages.vendor.tests.ibus_epos_support import Fn, description_files
from xknxeditor.app.plugins.project.abb_ibus.session import ChangesNotAllowed
from xknxeditor.app.plugins.project.abb_ibus.strings import S
from xknxeditor.app.plugins.project.messages import S as PROJECT
from xknxeditor.app.plugins.project.program_queue import OperationState, QueueItem
from xknxeditor.app.plugins.project.tests.abb_ibus_support import (
    APP,
    REPORT,
    REPORT_PAGE,
    FakeDevice,
    ibus_sessions,
)
from xknxeditor.app.programming_abb_ibus import (
    DESCRIPTIONS_FILE,
    keep_descriptions,
    prepare_operation,
    report_text,
    restore_descriptions,
)
from xknxeditor.vendor.ibus import _epos, missing_descriptions, ngfc, sahs
from xknxeditor.vendor.ibus.model import IbusError, PageState, Row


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


_READ = PageState(
    rows={"rows": [Row("0", 1, {"level": 40}), Row("1", 2, {"level": 0})]}
)


def _session(run):
    """A session with the consent to changes."""
    session = ibus_sessions(run).of(device())
    session.allow(True)
    return session


async def _finish(calls):
    result = await calls[-1][1](object())
    calls[-1][3]()
    return result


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


async def test_reading_writing_edits_and_running_row_actions(fake):
    calls = []
    session = _session(lambda *args: calls.append(args))
    session.channel = 1
    session.read("items")
    assert calls[-1][4:] == (True, False)  # writes, not in the background
    await _finish(calls)
    assert [r.key for r in session.pages[("items", 1, None)].rows["rows"]] == ["0", "1"]
    assert not session.busy
    session.edits[("items", 1, None, "rows")] = {"0": {"level": 50}}
    session.edits[("items", 0, None, "rows")] = {"0": {"level": 10}}  # another channel
    session.run("items", "write", seen=session.seen)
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
    assert ("items", 1, None, "rows") not in session.edits
    assert session.edits[("items", 0, None, "rows")] == {"0": {"level": 10}}
    session.run("items", "switch", "1", seen=session.seen)
    await _finish(calls)
    assert fake.calls[-1][5] == "1"


async def test_edits_of_rows_gone_are_dropped(fake):
    calls = []
    session = _session(lambda *args: calls.append(args))
    session.edits[("items", 0, None, "rows")] = {"0": {"level": 5}, "7": {"level": 5}}
    session.read("items")
    await _finish(calls)
    assert session.edits[("items", 0, None, "rows")] == {"0": {"level": 5}}


async def test_a_failed_operation_keeps_the_edits_and_shows_the_error(fake):
    async def fail(*args, **kwargs):
        raise RuntimeError("no answer")

    fake.run = fail
    calls = []
    session = _session(lambda *args: calls.append(args))
    session.edits[("items", 0, None, "rows")] = {"0": {"level": 50}}
    session.run("items", "write", seen=session.seen)
    with pytest.raises(RuntimeError):
        await calls[-1][1](object())
    calls[-1][3]()
    assert session.error == "no answer" and session.edits == {
        ("items", 0, None, "rows"): {"0": {"level": 50}}
    }
    assert not session.busy


@pytest.mark.parametrize(
    ("state", "message", "answered", "shown"),
    [
        (OperationState.FINISHED, None, False, ""),
        (OperationState.CANCELED, "Canceled by you", False, "Canceled by you"),
        (OperationState.CANCELED, "Canceled by you", True, "Canceled by you"),
        (OperationState.CANCELED, None, True, PROJECT.OPERATION_CANCELED),
        (OperationState.FAILED, "Not connected", False, "Not connected"),
        (OperationState.FAILED, "Not connected", True, "no answer"),
        (OperationState.FAILED, None, False, PROJECT.OPERATION_FAILED),
    ],
)
async def test_an_operation_that_did_not_finish_says_why(
    fake, state, message, answered, shown
):
    calls = []
    item = QueueItem(3, "1.1.20", "Gateway", None)

    def run(*args):
        calls.append(args)
        return item

    session = _session(run)
    session.run("status", "blink", seen=session.seen)
    if answered:

        async def fail(*args, **kwargs):
            raise IbusError("no answer")

        fake.run = fake.read = fail
        with pytest.raises(IbusError):
            await calls[-1][1](object())
    calls[-1][3]()
    item.state, item.message = state, message
    session.update()
    assert session.error == shown


async def test_edits_belong_to_the_item_they_were_made_for(fake):
    calls = []
    session = _session(lambda *args: calls.append(args))
    session.edits[("groups", 0, 0, "members")] = {"0": {"level": 5}}
    session.items["groups"] = 1
    session.run("groups", "store", seen=session.seen)
    assert not calls and "No changes" in session.error
    session.items["groups"] = 0
    session.run("groups", "store", seen=session.seen)
    await _finish(calls)
    assert fake.calls[-1][6] == {"0": {"level": 5}} and fake.calls[-1][7] == 0


async def test_written_changes_are_dropped_also_without_a_new_state(fake):
    calls = []
    session = _session(lambda *args: calls.append(args))
    session.pages[("groups", 0, 0)] = PageState()
    session.edits[("groups", 0, 0, "members")] = {"0": {"level": 5}}
    session.run("groups", "store", seen=session.seen)
    assert await _finish(calls) is None
    # What was shown before the write is no longer what the device has.
    assert not session.edits and ("groups", 0, 0) not in session.pages


async def test_a_page_action_with_a_new_state_drops_the_edits_and_the_selection(fake):
    calls = []
    session = _session(lambda *args: calls.append(args))
    session.edits[("groups", 0, 0, "members")] = {"0": {"level": 5}}
    session.selected[("groups", 0, 0, "members")] = "0"
    session.edits[("groups", 0, 1, "members")] = {"0": {"level": 7}}
    session.run("groups", "renumber", seen=session.seen)
    await _finish(calls)
    assert session.edits == {("groups", 0, 1, "members"): {"0": {"level": 7}}}
    assert not session.selected and session.pages[("groups", 0, 0)].rows["members"]


def test_an_invalid_start_shows_the_error_and_queues_nothing(fake):
    calls = []
    session = _session(lambda *args: calls.append(args))
    session.run("items", "write", seen=session.seen)
    assert not calls and "No changes" in session.error


def test_a_failed_queuing_frees_the_session(fake):
    def refuse(*args):
        raise RuntimeError("queue full")

    session = _session(refuse)
    session.read("status")
    assert session.error == "queue full" and not session.busy


def test_a_second_operation_is_not_started_while_one_runs(fake):
    calls = []
    session = _session(lambda *args: calls.append(args))
    session.read("status")
    session.read("status")
    assert len(calls) == 1


def test_another_project_gets_new_sessions(fake):
    sessions = ibus_sessions(lambda *args: None)
    session = sessions.of(device())
    session.allow(True)
    assert sessions.of(device()) is session
    sessions.project.generation = 2
    assert sessions.of(device()) is not session
    assert not sessions.of(device()).allow_changes


async def _read_with_changes(session, calls):
    for page in ("items", "status"):
        session.read(page)
        await _finish(calls)
    key = ("items", 0, None, "rows")
    session.edits[key] = {"0": {"level": 50}}
    session.selected[key] = "0"
    return key


@pytest.mark.parametrize("row", ["0", "1"])  # the swap fails for row 1
async def test_a_renumbering_action_forgets_what_the_rows_were(fake, row):
    calls = []
    session = _session(lambda *args: calls.append(args))
    key = await _read_with_changes(session, calls)
    for action in ("switch", "identify"):
        session.run("items", action, "0", seen=session.seen)
        await _finish(calls)
    # Commands that leave the rows as they are keep what was changed and read.
    assert session.edits[key] and session.selected[key] == "0"
    assert ("items", 0, None) in session.pages
    session.run("items", "swap", row, seen=session.seen)
    try:
        await _finish(calls)
    except IbusError:
        calls[-1][3]()
    # The rows may stand for other devices now, also after a swap gone wrong.
    assert key not in session.edits and key not in session.selected
    assert not session.pages


async def test_a_read_after_new_addresses_keeps_no_other_page(fake):
    """MCP gave the lamps other addresses while the read waited, and no frame was drawn since."""
    calls = []
    sessions = ibus_sessions(lambda *args: calls.append(args))
    session = sessions.of(device())
    session.allow(True)
    key = await _read_with_changes(session, calls)
    sessions.lamps.changed(session.device.node_id, 1)
    session.read("status")
    await _finish(calls)
    # The other channel has lamps of its own.
    assert session.edits[key] and ("items", 0, None) in session.pages
    session.read("status")
    sessions.lamps.changed(session.device.node_id, 0)
    await _finish(calls)
    assert list(session.pages) == [("status", 0, None)]
    assert key not in session.edits and key not in session.selected
    assert not session.outdated


@pytest.mark.parametrize("action", ["identify", "write"])
async def test_a_click_on_rows_shown_before_new_addresses_is_refused(fake, action):
    """MCP gave the lamps other addresses between the last frame and the click."""
    calls = []
    sessions = ibus_sessions(lambda *args: calls.append(args))
    session = sessions.of(device())
    session.allow(True)
    key = await _read_with_changes(session, calls)
    sessions.lamps.changed(session.device.node_id, 0)
    row = "0" if action == "identify" else None
    session.run("items", action, row, seen=session.seen)
    with pytest.raises(ValueError, match="other addresses now"):
        await _finish(calls)
    assert not [call for call in fake.calls if call[0] == "run"]
    assert key not in session.edits and not session.pages


async def test_a_page_action_that_changes_the_device_drops_what_was_read(fake):
    calls = []
    session = _session(lambda *args: calls.append(args))
    key = await _read_with_changes(session, calls)
    session.run("status", "reset", seen=session.seen)
    session.answer(session.question.number, True)
    await _finish(calls)
    # Every page may show other values now; changes not written stay.
    assert not session.pages and session.edits[key]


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


def test_what_changes_the_installation_needs_the_consent(fake):
    calls = []
    sessions = ibus_sessions(lambda *args: calls.append(args))
    session = sessions.of(device())
    for page, action, row in (
        ("status", "reset", None),
        ("items", "identify", "0"),
        ("items", "write", None),
    ):
        with pytest.raises(ChangesNotAllowed):
            session.run(page, action, row, seen=session.seen)
    assert not calls and session.question is None and not session.busy
    # Another window of the same device has a consent of its own.
    session.allow(True)
    other = ibus_sessions(lambda *args: calls.append(args)).of(device())
    with pytest.raises(ChangesNotAllowed):
        other.run("items", "identify", "0", seen=other.seen)
    # One that changes nothing runs without it.
    other.run("status", "blink", seen=other.seen)
    assert len(calls) == 1


async def test_a_question_is_answered_for_what_was_asked(fake):
    calls = []
    session = _session(lambda *args: calls.append(args))
    session.run("items", "forget", "0", seen=session.seen)
    assert not calls and session.question is not None
    asked = session.question
    assert asked.action.confirm == "Forget the lamp?"
    # Another row chosen meanwhile is not what was asked about.
    session.select("items", "rows", "1", seen=session.seen)
    session.answer(session.question.number, True)
    await _finish(calls)
    assert fake.calls[-1][:3] == ("run", "items", "forget")
    assert fake.calls[-1][5] == "0"
    # It is answered once.
    session.answer(asked.number, True)
    assert len(calls) == 1


@pytest.mark.parametrize(
    "change",
    [
        lambda session: session.answer(session.question.number, False),
        lambda session: session.allow(False),
        lambda session: session.choose_channel(1),
        lambda session: session.choose_item("groups", 1),
        lambda session: session.edit(
            "items", "rows", "0", "level", 5, seen=session.seen
        ),
        lambda session: session.discard("items", "rows", seen=session.seen),
    ],
)
def test_a_question_ends_when_its_ground_changes(fake, change):
    calls = []
    session = _session(lambda *args: calls.append(args))
    session.pages[("items", 0, None)] = _READ
    session.run("status", "reset", seen=session.seen)
    asked = session.question
    assert asked is not None
    change(session)
    assert session.question is None
    session.answer(asked.number, True)
    assert not calls


def test_new_addresses_end_a_question(fake):
    calls = []
    sessions = ibus_sessions(lambda *args: calls.append(args))
    session = sessions.of(device())
    session.allow(True)
    session.update()
    session.run("items", "forget", "0", seen=session.seen)
    sessions.lamps.changed(session.device.node_id, 0)
    session.update()
    assert session.question is None and session.outdated == {0}


def test_an_invalid_number_starts_no_action(fake):
    calls = []
    session = _session(lambda *args: calls.append(args))
    session.pages[("items", 0, None)] = _READ
    session.enter("status", "blink", "times", None)
    session.run("status", "blink", seen=session.seen)
    session.edit("items", "rows", "0", "level", None, seen=session.seen)
    assert session.snapshot("items").edits == {"rows": {"0": {"level": None}}}
    session.run("items", "write", seen=session.seen)
    session.choose_item("detail", None)
    session.read("detail")
    assert not calls and not session.busy


def test_a_cell_set_back_is_no_change(fake):
    session = _session(lambda *args: None)
    session.pages[("items", 0, None)] = _READ
    table = ("items", "rows")
    session.edit(*table, "0", "level", 5, seen=session.seen)
    session.edit(*table, "1", "level", 6, seen=session.seen)
    assert session.snapshot("items").edits["rows"]["0"] == {"level": 5}
    session.edit(*table, "0", "level", 40, seen=session.seen)
    assert session.edits == {("items", 0, None, "rows"): {"1": {"level": 6}}}
    session.discard(*table, seen=session.seen)
    assert not session.edits


def test_only_a_cell_that_was_read_can_be_changed(fake):
    session = _session(lambda *args: None)
    with pytest.raises(ValueError, match="No cell"):
        session.edit("items", "rows", "0", "level", 5, seen=session.seen)
    session.pages[("items", 0, None)] = _READ
    for row, column in (("7", "level"), ("0", "nothing")):
        with pytest.raises(ValueError, match="No cell"):
            session.edit("items", "rows", row, column, 5, seen=session.seen)
    assert not session.edits


def test_the_periodic_refresh(fake):
    calls = []
    now, open_ = [100.0], [True]
    session = ibus_sessions(
        lambda *args: calls.append(args),
        clock=lambda: now[0],
        connection_open=lambda: open_[0],
    ).of(device())
    session.page = "status"
    session.refresh(connected=True)
    assert not calls  # not switched on
    session.auto_refresh = True
    session.refresh(connected=False)
    open_[0] = False
    session.refresh(connected=True)
    open_[0] = True
    session.refresh(connected=True, typing=True)
    session.refresh(connected=True)
    assert not calls
    now[0] += 5
    session.refresh(connected=True)
    assert len(calls) == 1 and calls[0][5] is True
    now[0] += 5
    session.refresh(connected=True)
    assert len(calls) == 1  # one runs


async def test_a_report_is_taken_once(fake, monkeypatch):
    monkeypatch.setattr(fake, "pages", lambda: (REPORT_PAGE,))
    calls = []
    session = ibus_sessions(lambda *args: calls.append(args)).of(device())
    session.run("report", "save_report", seen=session.seen)
    assert session.take_report() is None
    await _finish(calls)
    taken = session.take_report()
    assert taken is not None and taken[0] == "Report_1.txt"
    assert taken[1].startswith("Gateway\nIndividual Address: 1.1.20\n")
    assert session.take_report() is None


def test_a_late_answer_is_not_for_the_next_question(fake):
    calls = []
    session = _session(lambda *args: calls.append(args))
    session.run("items", "forget", "0", seen=session.seen)
    first = session.question
    session.run("status", "reset", seen=session.seen)
    second = session.question
    session.answer(first.number, True)
    assert not calls and session.question is second


@pytest.mark.parametrize(
    "change",
    [
        lambda session, sessions: sessions.lamps.changed(session.device.node_id, 0),
        lambda session, sessions: session.choose_channel(1),
        lambda session, sessions: session.choose_item("detail", 1),
    ],
)
async def test_a_click_on_a_page_drawn_before_is_refused(fake, change):
    """A browser's click can arrive after the page was read again for other lamps."""
    calls = []
    sessions = ibus_sessions(lambda *args: calls.append(args))
    session = sessions.of(device())
    session.allow(True)
    session.read("items")
    await _finish(calls)
    drawn = session.seen
    change(session, sessions)
    session.update()
    session.read("items")
    await _finish(calls)
    calls.clear()
    session.run("items", "identify", "0", seen=drawn)
    assert session.error == S.ADDRESSES_CHANGED
    session.edit("items", "rows", "0", "level", 5, seen=drawn)
    session.select("items", "rows", "0", seen=drawn)
    assert not calls and not session.edits and not session.selected
    kept = {("items", session.channel, None, "rows"): {"0": {"level": 5}}}
    session.edits.update(kept)
    session.discard("items", "rows", seen=drawn)
    assert session.edits == kept
    session.run("items", "identify", "0", seen=session.seen)
    assert len(calls) == 1 and not session.error


async def test_what_is_entered_during_a_write_is_not_lost_unnoticed(fake):
    calls = []
    session = _session(lambda *args: calls.append(args))
    session.pages[("items", 0, None)] = _READ
    table = ("items", "rows")
    session.edit(*table, "0", "level", 50, seen=session.seen)
    session.run("items", "write", seen=session.seen)
    session.edit(*table, "0", "level", 60, seen=session.seen)
    assert session.snapshot("items").edits["rows"]["0"] == {"level": 50}
    await _finish(calls)
    assert fake.calls[-1][6] == {"0": {"level": 50}}


@pytest.mark.parametrize("change", ["address", "project"])
def test_a_session_kept_too_long_reaches_no_other_device(fake, change):
    calls = []
    sessions = ibus_sessions(lambda *args: calls.append(args))
    target = device()
    sessions.project.find_device_by_node_id = lambda _node_id: target
    session = sessions.of(target)
    session.allow(True)
    session.run("items", "identify", "0", seen=session.seen)
    calls[-1][1].validate_device(target)
    calls[-1][3]()
    if change == "address":
        target.individual_address = "1.1.21"
    else:
        sessions.project.generation = 2
    session.run("items", "identify", "0", seen=session.seen)
    with pytest.raises(ValueError, match="changed"):
        calls[-1][1].validate_device(target)
    assert sessions.of(target) is not session
    assert not sessions.of(target).allow_changes


def test_what_an_input_does_not_take_is_not_valid(fake):
    calls = []
    session = _session(lambda *args: calls.append(args))
    session.pages[("items", 0, None)] = _READ
    for value in (6, 1.5, float("nan"), "2", True):
        session.enter("status", "blink", "times", value)
        session.run("status", "blink", seen=session.seen)
    session.edit("items", "rows", "0", "level", 101, seen=session.seen)
    session.run("items", "write", seen=session.seen)
    session.choose_item("detail", 7)
    session.read("detail")
    assert not calls and session.item("detail") is None
    with pytest.raises(ValueError, match="no input"):
        session.enter("status", "blink", "nothing", 1)
    with pytest.raises(ValueError, match="not about one item"):
        session.choose_item("status", 1)


@pytest.mark.parametrize("change", ["address", "application"])
def test_a_click_for_the_device_that_was_there_before_is_refused(
    fake, monkeypatch, change
):
    monkeypatch.setattr(
        "xknxeditor.app.programming_abb_ibus.device_for", lambda app_id: fake
    )
    calls = []
    sessions = ibus_sessions(lambda *args: calls.append(args))
    target = device()
    drawn = sessions.of(target).seen
    if change == "address":
        target.individual_address = "1.1.21"
    else:
        target.app = SimpleNamespace(id="M-0002_A-A0AB-15-0000")
    session = sessions.of(target)
    session.run("status", "blink", seen=drawn)
    assert not calls and session.error == S.ADDRESSES_CHANGED
    session.run("status", "blink", seen=session.seen)
    assert len(calls) == 1


def test_the_consent_is_not_back_with_the_old_address(fake):
    sessions = ibus_sessions(lambda *args: None)
    target, beside = device(), device()
    beside.node_id = 4
    first, other = sessions.of(target), sessions.of(beside)
    first.allow(True)
    other.allow(True)
    first.select("items", "rows", "0", seen=first.seen)
    target.individual_address = "1.1.21"
    assert not sessions.of(target).allow_changes
    target.individual_address = "1.1.20"
    again = sessions.of(target)
    assert again is not first and not again.allow_changes and not again.selected
    # One kept beyond that has no consent either; another device keeps its own.
    assert not first.allow_changes
    assert sessions.of(beside) is other and other.allow_changes


def test_an_answer_for_the_device_that_was_there_before_is_refused(fake):
    calls = []
    sessions = ibus_sessions(lambda *args: calls.append(args))
    target = device()
    session = sessions.of(target)
    session.allow(True)
    session.run("status", "reset", seen=session.seen)
    asked = session.question
    target.individual_address = "1.1.21"
    session = sessions.of(target)
    session.allow(True)
    session.run("status", "reset", seen=session.seen)
    session.answer(asked.number, True)
    assert not calls and session.question is not None
    session.answer(session.question.number, True)
    assert len(calls) == 1
