"""Messages of Home Assistant that are not as agreed: each part missing, of another kind or out of
range. The editor goes on, its windows can still be drawn, and the next right message counts."""

from __future__ import annotations

import copy
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast

import pytest
from imgui_bundle import imgui

from editor_gui import host
from editor_gui.host import HostOptions
from editor_gui.plugins.base import Logger
from editor_gui.plugins.home_assistant.imports import HomeAssistantSpace
from editor_gui.plugins.home_assistant.service import LinkState
from editor_gui.plugins.home_assistant.strings import S
from editor_gui.plugins.home_assistant.tests.test_window import (
    _Env as _Window,  # pyright: ignore[reportPrivateUsage]
)
from editor_gui.plugins.logger.service import LogService, log_text

_VALUES: tuple[object, ...] = (
    None,
    True,
    -1,
    1.5,
    float("inf"),
    10**30,
    "",
    "text",
    "\0",
    [],
    [None],
    ["text"],
    [[1]],
    {},
    {"text": None},
    {"text": []},
    {"-1": {}, "0": {}, "65536": {}, "1" * 30: {}},
)


@pytest.fixture
def window(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[_Window]:
    host.set_current(HostOptions(home_assistant=True))
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(1200, 1000)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    window = _Window(monkeypatch, tmp_path)
    yield window
    window.project.close()
    imgui.destroy_context(ctx)
    host.set_current(HostOptions())


def _messages(window: _Window) -> list[dict[str, Any]]:
    """One right message of each kind, with every part the editor reads."""
    room = window.space("Room", "Kitchen")
    light = window.light(room, "Lamp", 0x0901)
    function_id = light.rpartition(":")[2]
    telegram = {
        "destination": "1/1/1",
        "source": "1.1.7",
        "telegramtype": "GroupValueWrite",
        "payload": 1,
        "timestamp": "2026-11-06T10:00:00+01:00",
    }
    return [
        {"type": "hello", "protocol": 1, "home_assistant": "2026.12.1"},
        {
            "type": "knx",
            "loaded": True,
            "project": {
                "name": "House",
                "guid": window.guid,
                "created_by": "XKNX Editor",
                "last_modified": "2026-11-06T10:00:00+00:00",
            },
            "connection": {"type": "tunneling", "host": "192.0.2.1", "port": 3671},
            "time_server": {"time": "1/1/1", "date": None, "datetime": None},
            "keyring_refused": None,
            "function_suggestions": True,
        },
        {
            "type": "usage",
            "group_addresses": {
                "2305": {
                    "users": [
                        {
                            "kind": "entity",
                            "name": "Lamp",
                            "entity_id": "light.lamp",
                            "platform": "light",
                            "state": "on",
                            "ui": True,
                            "disabled": False,
                        }
                    ],
                    "sends": True,
                    "dpt": "1.001",
                },
                "2306": {"users": [{"kind": "expose", "name": "Sun"}]},
            },
        },
        {
            "type": "areas",
            "floors": [{"floor_id": "ground", "name": "Ground", "level": 0}],
            "areas": [{"area_id": "hall", "name": "Hall", "floor_id": "ground"}],
            "links": {room: "kitchen"},
            "location_name": "Home",
        },
        {
            "type": "entity_links",
            "links": {light: "light.lamp"},
            "configs": {"light.lamp": {"ga_switch": {"write": "1/1/1"}}},
        },
        {"type": "values", "telegrams": [telegram]},
        {"type": "telegram", "telegram": telegram},
        {
            "type": "result",
            "id": 0,
            "error": None,
            "suggestions": [
                {
                    "id": f"fn_{function_id}",
                    "suggested_name": "Lamp",
                    "platform_options": ["light"],
                    "suggestions": {
                        "light": {
                            "knx": {"ga_switch": {"write": "1/1/1"}},
                            "matched_group_addresses": [{"address": "1/1/1"}],
                            "unmatched": [],
                        }
                    },
                }
            ],
            "hints": {},
        },
    ]


def _changed(value: Any) -> Iterator[Any]:
    """``value`` with each of its parts, at any depth, missing or replaced by each of ``_VALUES``."""
    if isinstance(value, dict):
        items = cast("dict[str, Any]", value)
        for key in items:
            yield {k: v for k, v in items.items() if k != key}
            for changed in (*_VALUES, *_changed(items[key])):
                yield {**items, key: changed}
    elif isinstance(value, list) and value:
        first, *rest = cast("list[Any]", value)
        for changed in (*_VALUES, *_changed(first)):
            yield [changed, *rest]


_KINDS = (
    "hello",
    "knx",
    "usage",
    "areas",
    "entity_links",
    "values",
    "telegram",
    "function_suggestions",
)


@pytest.mark.parametrize("kind", _KINDS)
def test_a_message_with_a_strange_part_changes_nothing_else(
    window: _Window, kind: str
) -> None:
    log = LogService()
    service = window.service
    service.set_logger(Logger(log, "home_assistant"))
    right = _messages(window)
    index = _KINDS.index(kind)
    service.set_auto_update(False)

    def say(*messages: dict[str, Any]) -> None:
        window.link.inbox.extend(copy.deepcopy(messages))
        service.poll()

    say(*right[:-1])
    assert [m["type"] for m in window.link.sent] == ["function_suggestions"]
    asked = window.link.sent[-1]["id"]
    say({**right[-1], "id": asked})
    ga = 0x0901

    def view() -> tuple[object, ...]:
        """What the windows and the MCP tools show."""
        return (
            service.state,
            service.home_assistant_version,
            service.project_guid(),
            service.connection_target(),
            service.time_server,
            service.keyring_refused,
            service.usage,
            service.senders(),
            service.addresses_to_add(),
            service.area_rows(),
            service.spaces_to_add(),
            service.entity_rows(),
            service.orphans(),
            service.function_suggestion_hints,
        )

    expected = view()
    assert service.uses_function_suggestions
    assert len(service.entity_rows()) == len(service.addresses_to_add()) == 1

    changes = 0
    for message in _changed({k: v for k, v in right[index].items() if k != "type"}):
        changes += 1
        if kind == "function_suggestions":
            # Asked for again, as for another state of the project.
            private = cast("Any", service)
            private._suggested_for = None
            service.poll()
            message = {**message, "id": window.link.sent[-1]["id"]}
        say({"type": right[index]["type"], **message})
        view()
        window.screen.show_menu()
        imgui.new_frame()
        window.plugin.render_group_address(ga)
        imgui.end_frame()
        # The next right message counts.
        if kind == "function_suggestions":
            private = cast("Any", service)
            private._suggested_for = None
            service.poll()
            say({**right[-1], "id": window.link.sent[-1]["id"]})
        else:
            say(right[index])
            if service._suggestion_request is not None:  # pyright: ignore[reportPrivateUsage]
                say({**right[-1], "id": window.link.sent[-1]["id"]})
        assert view() == expected, message
    assert changes > 15
    # None was only caught at the last moment.
    assert "not understood" not in log_text(log.get_records())


@pytest.mark.parametrize(
    "menu",
    [S.MENU_AREAS, S.MENU_ENTITIES, S.MENU_ADDRESSES, S.MENU_TIME_SERVER, S.MENU_KEYS],
)
def test_the_windows_can_be_drawn_with_strange_messages(
    window: _Window, menu: str
) -> None:
    right = _messages(window)
    window.service.set_auto_update(False)
    window.link.inbox.extend(copy.deepcopy(right[:-1]))
    window.screen.frames()
    window.screen.choose_in_menu(menu)
    dialog = window.screen.dialog()
    assert dialog is not None
    for message in right[1:5]:
        for changed in _changed({k: v for k, v in message.items() if k != "type"}):
            window.link.inbox.append(
                {"type": message["type"], **copy.deepcopy(changed)}
            )
            window.screen.frames()
        window.link.inbox.append(copy.deepcopy(message))
        window.screen.frames()
    assert window.screen.dialog() == dialog


# --- answers ----------------------------------------------------------------------------


@pytest.mark.parametrize("id_", [None, [1], {}, "1", 1.0, True, -1, 10**30])
def test_an_answer_to_nothing_is_ignored(window: _Window, id_: object) -> None:
    window.connect()
    window.service.entity_checks = {"key": ""}
    window.report("result", id=id_, error="refused", checks={}, changed=3)
    window.report("result")
    assert window.service.entity_checks == {"key": ""}
    assert window.service.entity_errors == {}
    assert window.service.areas_error is None
    assert window.service.history_error is None
    assert window.service.error is None
    assert window.told == []


@pytest.mark.parametrize("value", _VALUES, ids=repr)
def test_a_strange_answer_ends_the_waiting(window: _Window, value: Any) -> None:
    room = window.space("Room", "Kitchen")
    window.light(room, "Lamp", 0x0901)
    window.connect()
    service = window.service
    log = LogService()
    service.set_logger(Logger(log, "home_assistant"))
    rows = service.entity_rows()
    parts = (
        "changed",
        "checks",
        "created",
        "updated",
        "removed",
        "errors",
        "telegrams",
        "suggestions",
        "hints",
    )
    for ask, waits in (
        (
            lambda: service.apply_areas(service.area_rows()),
            lambda: service.areas_applying,
        ),
        (lambda: service.check_entities(rows), lambda: service.entities_checking),
        (lambda: service.create_entities(rows), lambda: service.entities_creating),
        (lambda: service.update_entities(rows), lambda: service.requesting),
        (lambda: service.remove_entities(["key"]), lambda: service.requesting),
        (lambda: service.set_time_server({}), lambda: service.requesting),
        (lambda: service.request_history(), lambda: service.history_loading),
    ):
        ask()
        assert waits()
        window.answer(error=None, **dict.fromkeys(parts, value))
        assert not waits()
    assert "not understood" not in log_text(log.get_records())
    assert service.send_now()
    assert service.state is LinkState.SENDING
    window.answer(error=value)
    assert service.state is (
        LinkState.UP_TO_DATE if value is None else LinkState.FAILED
    )
    window.screen.show_menu()


def test_a_message_that_fails_does_not_stop_the_editor(window: _Window) -> None:
    """Whatever goes wrong with one message: it is logged, and the next ones count."""
    log = LogService()
    window.service.set_logger(Logger(log, "home_assistant"))

    def broken(_telegram: dict[str, Any], _log: bool) -> None:
        raise ValueError("secret payload")

    window.service.on_telegram = broken
    window.link.inbox.append({"type": "telegram", "telegram": {"payload": 1}})
    window.connect()
    assert window.service.connected
    text = log_text(log.get_records())
    assert "not understood" in text and "ValueError" in text
    # What was in it is not written to the log.
    assert "secret payload" not in text


def test_a_link_to_a_floor_with_a_strange_number_is_left_out(window: _Window) -> None:
    window.connect()
    floors = [{"floor_id": "attic", "name": "Attic"}]
    links = {f"{window.guid}:\N{SUPERSCRIPT TWO}": "attic"}
    window.report("areas", floors=floors, areas=[], links=links)
    hall = HomeAssistantSpace("area", "hall", "Hall", floor_id="attic")
    assert window.service.add_spaces([hall]) == 1
