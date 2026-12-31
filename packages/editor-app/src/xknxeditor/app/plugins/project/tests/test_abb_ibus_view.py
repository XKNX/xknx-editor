"""What the ABB i-bus tab shows, as a user interface gets it."""

import json
from dataclasses import asdict
from types import SimpleNamespace

import pytest

from xknxeditor.app import i18n
from xknxeditor.app.plugins.project.abb_ibus.strings import S
from xknxeditor.app.plugins.project.abb_ibus.view import page_view, tab_view
from xknxeditor.app.plugins.project.tab_blocks import ChoiceView, Notice
from xknxeditor.app.plugins.project.tests.abb_ibus_support import (
    APP,
    FakeDevice,
    ibus_sessions,
)
from xknxeditor.vendor.ibus.model import Label, PageState, Row


@pytest.fixture
def session(monkeypatch):
    found = FakeDevice()
    monkeypatch.setattr(
        "xknxeditor.app.programming_abb_ibus.device_for",
        lambda app_id: found if app_id == APP else None,
    )
    calls = []
    session = ibus_sessions(lambda *args: calls.append(args)).of(
        SimpleNamespace(
            node_id=3,
            name="Gateway",
            app=SimpleNamespace(id=APP),
            individual_address="1.1.20",
        )
    )
    session.pages[("status", 0, None)] = PageState(
        values={"info": {"count": 3, "temp": 21.5}}, notes=[Label("Check the lamps")]
    )
    session.pages[("items", 0, None)] = PageState(
        rows={
            "rows": [
                Row("0", 1, {"level": 40, "on": True, "kind": Label("Lamp")}),
                Row("1", 2, {"level": None, "on": False}),
            ]
        }
    )
    return session


def _page(session, key, connected=True):
    return page_view(session, key, connected=connected)


def _enabled(page):
    found = {a.key: a.enabled for a in page.actions}
    for block in page.blocks:
        for action in (
            *getattr(block, "actions", ()),
            *filter(None, [getattr(block, "apply", None)]),
        ):
            found[action.key] = action.enabled
    return found


def test_the_tab_around_the_pages(session):
    tab = tab_view(session, connected=True)
    assert tab.about.startswith("XY/S 1.1: ") and not tab.descriptions_needed
    assert (tab.channels, tab.channel, tab.busy) == (("A", "B"), 0, False)
    assert tab.pages[0] == ("status", "Status") and not tab.notices
    assert tab.labels.read == S.READ
    session.error = "no answer"
    session.outdated.add(0)
    assert tab_view(session, connected=False).notices == (
        Notice("hint", S.CONNECT_FIRST),
        Notice("error", "no answer"),
        Notice("warning", S.ADDRESSES_CHANGED),
    )
    session.error = S.ADDRESSES_CHANGED
    assert len(tab_view(session, connected=True).notices) == 1  # not told twice
    session.device.individual_address = ""
    assert tab_view(session, connected=True).notices[0].text == S.NO_ADDRESS
    session.allow(True)
    session.run("status", "reset", seen=session.seen)
    first = tab_view(session, connected=True).question
    assert first is not None and first.text == "Reset the device?"
    session.run("status", "reset", seen=session.seen)
    second = tab_view(session, connected=True).question
    # The same words, but another question.
    assert second is not None and second.number != first.number


def test_a_page_of_values(session):
    page = _page(session, "status")
    assert page.blocks[0].lines == (("Count", "3"), ("Temperature", "21.5 °C"))
    assert page.notes == ("Check the lamps",) and not page.hint
    blink = page.actions[1]
    assert (blink.text, blink.inputs[0].text, blink.inputs[0].value) == (
        "Blink",
        "Times",
        2,
    )
    assert page.actions[0].text == "Reset…"
    session.pages.clear()
    page = _page(session, "status")
    assert page.hint == S.READ_FIRST and not page.blocks and page.actions


def test_a_page_with_a_table(session):
    table = _page(session, "items").blocks[0]
    assert [(c.key, c.text) for c in table.columns] == [
        ("level", "Level (%)"),
        ("on", "On"),
        ("kind", "Kind"),
    ]
    assert [c.column for c in table.rows[0].cells] == ["level", "on", "kind"]
    level, on, kind = table.rows[0].cells
    assert (level.input.value, on.input.kind, kind.text) == (40, "bool", "Lamp")
    # A cell without a value has nothing to change.
    assert table.rows[1].cells[0].input is None
    assert table.selection == S.SELECT_ROW and table.selected is None
    session.select("items", "rows", "1", seen=session.seen)
    session.allow(True)
    session.edit("items", "rows", "0", "level", 50, seen=session.seen)
    table = _page(session, "items").blocks[0]
    assert table.rows[0].cells[0].input.value == 50 and table.can_discard
    assert [r.selected for r in table.rows] == [False, True]
    assert table.selected == "1" and table.selection == S.SELECTED_ROW.format(row="2")


def test_what_can_be_used(session):
    everything = {"switch", "identify", "swap", "forget", "write"}

    def usable(**options):
        return {k for k, v in _enabled(_page(session, "items", **options)).items() if v}

    assert not usable()
    session.select("items", "rows", "0", seen=session.seen)
    # The others change the installation.
    assert usable() == {"switch"}
    assert not _page(session, "items").blocks[0].rows[0].cells[0].editable
    session.allow(True)
    assert usable() == everything - {"write"}
    session.edit("items", "rows", "0", "level", 50, seen=session.seen)
    assert usable() == everything
    session.edit("items", "rows", "0", "level", None, seen=session.seen)
    assert usable() == everything - {"write"}
    assert not usable(connected=False)
    session.busy = True
    page = _page(session, "items")
    assert not usable() and not page.can_read and not page.can_choose
    assert not page.blocks[0].rows[0].cells[0].editable
    session.busy = False
    session.device.individual_address = ""
    assert not usable()


def test_why_an_action_cannot_be_used(session):
    def why(action, key="items", **options):
        page = _page(session, key, **options)
        table = page.blocks[0] if key == "items" else None
        actions = page.actions if table is None else (*table.actions, table.apply)
        (found,) = [a for a in actions if a.key == action]
        assert found.enabled is not bool(found.reason)
        return found.reason

    assert why("switch") == S.SELECT_ROW
    session.select("items", "rows", "0", seen=session.seen)
    assert why("switch") == ""
    assert why("identify") == S.ALLOW_FIRST == 'Turn on "Allow changes" first.'
    session.allow(True)
    assert (why("identify"), why("write")) == ("", S.NOTHING_CHANGED)
    session.edit("items", "rows", "0", "level", 101, seen=session.seen)
    assert why("write") == S.VALID_FIRST
    level = _page(session, "items").blocks[0].rows[0].cells[0].input
    assert (level.value, level.error) == (None, "Enter a number from 0 to 100.")
    session.edit("items", "rows", "0", "level", 50, seen=session.seen)
    assert why("write") == ""
    assert _page(session, "items").blocks[0].rows[0].cells[0].input.error == ""
    session.enter("status", "blink", "times", 9)
    assert why("blink", "status") == S.VALID_FIRST
    assert why("switch", connected=False) == S.CONNECT_FIRST
    session.device.individual_address = ""
    assert why("switch", connected=False) == S.NO_ADDRESS
    session.busy = True
    assert why("switch", connected=False) == S.BUSY


def test_an_item_that_is_no_valid_number(session):
    session.pages[("detail", 0, 0)] = PageState(values={"item": {"value": 1}})
    page = _page(session, "detail")
    assert page.item.choices == (ChoiceView(0, "First"), ChoiceView(1, "Second"))
    assert page.can_read and page.blocks
    session.choose_item("detail", None)
    page = _page(session, "detail")
    assert page.can_choose and not page.can_read
    assert not page.blocks and not page.actions and not page.hint


def test_a_value_that_is_no_choice_is_kept(session):
    session.pages[("groups", 0, 0)] = PageState(
        rows={"members": [Row("0", 1, {"level": 3, "factor": 0.1, "mode": 7})]}
    )
    mode = _page(session, "groups").blocks[0].rows[0].cells[2].input
    assert mode.value == 7 and mode.choices[-1] == ChoiceView(7, "7")


def test_it_can_be_sent_as_json(session, monkeypatch):
    sent = json.loads(json.dumps(asdict(_page(session, "items"))))
    assert sent["blocks"][0]["rows"][0]["cells"][0]["input"]["value"] == 40
    assert sent["blocks"][0]["kind"] == "table"
    assert asdict(_page(session, "status"))["blocks"][0]["kind"] == "values"
    # A reading that is no number is none in JSON either; it can be replaced.
    session.pages[("groups", 0, 0)] = PageState(
        rows={"members": [Row("0", 1, {"level": 3, "factor": float("nan")})]}
    )
    page = json.dumps(asdict(_page(session, "groups")), allow_nan=False)
    factor = json.loads(page)["blocks"][0]["rows"][0]["cells"][1]["input"]
    assert factor["value"] is None and factor["kind"] == "float"
    monkeypatch.setattr(i18n, "_current_locale", "de")
    sent = json.loads(json.dumps(asdict(tab_view(session, connected=True))))
    assert sent["labels"]["cancel"] == "Abbrechen"
