"""The open project in Home Assistant's KNX integration: linking, updates, the integration's
answers."""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, replace
from types import SimpleNamespace
from typing import Any, cast

import pytest

from xknxeditor.app.plugins.project.project_model import BuiltProjectModel
from xknxeditor.app.plugins.project.service import (
    BusInterfaceInfo,
    GroupAddressInfo,
    SuggestedGroupAddresses,
)
from xknxeditor.home_assistant import service as service_module
from xknxeditor.home_assistant.service import (
    DEBOUNCE_SECONDS,
    HomeAssistantService,
    LinkState,
    ModelWork,
)
from xknxeditor.home_assistant.tests.service_support import (
    _Clock,
    _Link,
    _Meta,
    _ours,
    _Project,
)
from xknxeditor.proj.core.service import (
    FunctionGroupAddressInfo,
    FunctionInfo,
    SpaceInfo,
)
from xknxeditor.proj.core.xknxproject_formats import (
    INSTALLED_VERSION,
    SUPPORTED_VERSIONS,
)

_FOREIGN = {
    "name": "Old House",
    "guid": "guid-1",
    "tool_version": "Other Tool 6.3",
    "created_by": "Other Tool",
    "last_modified": "2026-03-01T08:00:00",
}


class _Env:
    def __init__(self) -> None:
        self.project = _Project()
        self.link: _Link | None = _Link()
        self.clock = _Clock()
        self.builds = 0
        self.service = HomeAssistantService(
            cast("Any", self.project),
            lambda: cast("Any", self.link),
            capture=lambda project: (
                lambda _: BuiltProjectModel(self._build(project), {})
            ),
            start_worker=lambda run: run(),
            clock=self.clock,
            persist=False,
        )

    def _build(self, _project: object) -> dict[str, Any]:
        self.builds += 1
        return {"info": {"guid": "guid-1"}, "group_addresses": {}, "devices": {}}

    def report(self, project: dict[str, Any] | None, *, loaded: bool = True) -> None:
        assert self.link is not None
        self.link.inbox.append({"type": "knx", "loaded": loaded, "project": project})
        self.service.poll()

    def answer(
        self, error: str | None = None, *, project: dict[str, Any] | None = None
    ) -> None:
        """The integration's answer to the last request: the new project first, then the result."""
        assert self.link is not None
        request = self.link.sent[-1]
        if error is None:
            self.link.inbox.append(
                {"type": "knx", "loaded": True, "project": project or _ours()}
            )
        self.link.inbox.append({"type": "result", "id": request["id"], "error": error})
        self.service.poll()


@pytest.fixture
def env() -> _Env:
    return _Env()


def test_nothing_is_known_until_the_integration_reports(env: _Env) -> None:
    env.service.poll()
    assert env.service.state is LinkState.UNAVAILABLE
    env.link = None
    env.service.poll()
    assert env.service.state is LinkState.UNAVAILABLE
    assert not env.service.send_now()


def test_without_the_knx_integration_nothing_is_sent(env: _Env) -> None:
    env.report(None, loaded=False)
    assert env.service.state is LinkState.KNX_MISSING
    assert not env.service.send_now()
    assert not env.service.wants_question()


def test_a_project_home_assistant_does_not_hold_is_only_sent_when_asked(
    env: _Env,
) -> None:
    env.report(None)
    assert env.service.state is LinkState.NOT_LINKED
    assert env.service.wants_question()
    env.clock.now += 60
    env.service.poll()
    assert env.link is not None and env.link.sent == []

    assert env.service.send_now()
    assert env.service.state is LinkState.SENDING
    request = env.link.sent[-1]
    assert request["type"] == "set_project"
    assert request["project"]["info"]["guid"] == "guid-1"
    env.answer()
    assert env.service.linked
    assert env.service.state is LinkState.UP_TO_DATE
    assert not env.service.wants_question()


def test_another_project_in_home_assistant_is_not_linked(env: _Env) -> None:
    # The same GUID uploaded from another tool, and another project of this editor.
    for held in (_FOREIGN, _ours("guid-2")):
        env.report(held)
        assert not env.service.linked
        assert env.service.state is LinkState.NOT_LINKED


def test_not_now_is_asked_again_for_another_project_only(env: _Env) -> None:
    env.report(None)
    env.service.decline()
    assert not env.service.wants_question()
    env.project.meta = _Meta(guid="guid-2")
    env.project.generation += 1
    assert env.service.wants_question()


def test_an_untitled_project_is_not_asked_about_until_saved_under_a_name(
    env: _Env,
) -> None:
    env.project.is_untitled = True
    env.report(None)
    assert env.service.state is LinkState.NOT_LINKED
    assert env.service.question is None
    assert not env.service.wants_question()
    # Editing it still does not ask.
    env.project.revision += 1
    env.clock.now += 60
    env.service.poll()
    assert env.service.question is None
    assert not env.service.wants_question()
    assert env.link is not None and env.link.sent == []

    # Declining while untitled does not stop the question after Save As.
    env.service.decline()
    env.project.is_untitled = False
    env.project.generation += 1
    assert env.service.question == ("guid-1",)
    assert env.service.wants_question()


def test_an_untitled_project_can_still_be_used_and_updated_when_linked(
    env: _Env,
) -> None:
    env.project.is_untitled = True
    env.report(None)
    assert env.service.send_now()
    env.answer()
    assert env.service.linked
    assert env.service.state is LinkState.UP_TO_DATE

    # Once linked, edits update Home Assistant as for any other project.
    env.project.revision += 1
    env.service.poll()
    assert env.service.state is LinkState.PENDING
    env.clock.now += DEBOUNCE_SECONDS
    env.service.poll()
    assert env.builds == 2
    env.answer()
    assert env.service.state is LinkState.UP_TO_DATE


def test_a_linked_project_is_sent_a_moment_after_the_last_change(env: _Env) -> None:
    env.report(_ours())
    # The integration's state is not known to match this editor's run yet: sent once.
    env.clock.now += DEBOUNCE_SECONDS
    env.service.poll()
    env.answer()
    assert env.service.state is LinkState.UP_TO_DATE
    assert env.builds == 1

    env.project.revision += 1
    env.service.poll()
    assert env.service.state is LinkState.PENDING
    env.clock.now += DEBOUNCE_SECONDS / 2
    env.project.revision += 1
    env.service.poll()
    env.clock.now += DEBOUNCE_SECONDS / 2
    env.service.poll()
    # Changed again meanwhile: still waiting.
    assert env.builds == 1
    env.clock.now += DEBOUNCE_SECONDS
    env.service.poll()
    assert env.builds == 2
    env.answer()
    assert env.service.state is LinkState.UP_TO_DATE


def test_without_automatic_updates_changes_wait(env: _Env) -> None:
    env.service.set_auto_update(False)
    env.report(_ours())
    env.clock.now += 60
    env.service.poll()
    assert env.service.state is LinkState.PENDING
    assert env.builds == 0
    assert env.service.send_now()
    env.answer()
    assert env.service.state is LinkState.UP_TO_DATE


def test_a_refused_project_is_tried_again_with_the_next_change(env: _Env) -> None:
    env.report(_ours())
    env.clock.now += DEBOUNCE_SECONDS
    env.service.poll()
    env.answer("disk full")
    assert env.service.state is LinkState.FAILED
    assert env.service.error == "disk full"
    env.clock.now += 60
    env.service.poll()
    assert env.builds == 1

    env.project.revision += 1
    env.service.poll()
    env.clock.now += DEBOUNCE_SECONDS
    env.service.poll()
    assert env.builds == 2


def test_a_project_that_cannot_be_built_is_reported(env: _Env) -> None:
    callbacks: list[Callable[[], None]] = []
    wake = threading.Event()

    def broken(_project: object) -> dict[str, Any]:
        raise ValueError("no application")

    env.service = HomeAssistantService(
        cast("Any", env.project),
        lambda: cast("Any", env.link),
        capture=lambda project: lambda _: BuiltProjectModel(broken(project), {}),
        start_worker=callbacks.append,
        wake=wake.set,
        clock=env.clock,
        persist=False,
    )
    env.report(None)
    assert env.service.send_now()
    assert env.service.state is LinkState.BUILDING
    assert not wake.is_set()
    callbacks.pop()()
    assert wake.is_set()
    env.service.poll()
    assert env.service.state is LinkState.FAILED
    assert env.service.error == "no application"


def test_send_builds_off_the_calling_thread(env: _Env) -> None:
    caller = threading.current_thread()
    started = threading.Event()
    release = threading.Event()
    workers: list[threading.Thread] = []

    def start_worker(run: Callable[[], None]) -> None:
        thread = threading.Thread(target=run)
        workers.append(thread)
        thread.start()

    def build(project: object) -> dict[str, Any]:
        assert threading.current_thread() is not caller
        started.set()
        assert release.wait(60)
        return env._build(project)

    env.service = HomeAssistantService(
        cast("Any", env.project),
        lambda: cast("Any", env.link),
        capture=lambda project: lambda _: BuiltProjectModel(build(project), {}),
        start_worker=start_worker,
        clock=env.clock,
        persist=False,
    )
    env.report(None)
    try:
        assert env.service.send_now()
        assert started.wait(60)
        assert env.service.state.value == "building"
    finally:
        release.set()
        for thread in workers:
            thread.join(60)
            assert not thread.is_alive()


def test_an_upload_in_home_assistant_unlinks_the_project(env: _Env) -> None:
    env.report(None)
    env.service.send_now()
    env.answer()
    assert env.service.linked
    env.report(_FOREIGN)
    assert env.service.state is LinkState.NOT_LINKED
    # Not sent back on its own.
    env.clock.now += 60
    env.service.poll()
    assert env.builds == 1


def test_a_new_connection_sends_the_linked_project_again(env: _Env) -> None:
    env.report(_ours())
    env.clock.now += DEBOUNCE_SECONDS
    env.service.poll()
    env.answer()
    assert env.link is not None
    env.link.generation += 1
    env.service.poll()
    assert env.service.state is LinkState.UNAVAILABLE
    # Home Assistant may have started again: the project goes to it again at once.
    env.report(_ours())
    assert env.service.state is LinkState.SENDING
    assert env.builds == 2


def test_a_closed_project_is_not_sent(env: _Env) -> None:
    env.report(None)
    env.project.is_open = False
    assert env.service.state is LinkState.NO_PROJECT
    assert not env.service.send_now()
    assert env.service.project_guid() is None


def test_a_project_without_a_guid_is_known_by_its_id(env: _Env) -> None:
    env.project.meta = _Meta(guid="")
    assert env.service.project_guid() == "P-0001"


@pytest.mark.parametrize("close", [False, True])
def test_invalidated_build_cannot_send(env: _Env, close: bool) -> None:
    started = threading.Event()
    release = threading.Event()
    workers: list[threading.Thread] = []

    def capture(_project: object) -> ModelWork:
        revision = env.project.revision

        def build(cancel: threading.Event) -> BuiltProjectModel:
            if revision == 10:
                started.set()
                assert release.wait(60)
                assert cancel.is_set()
            return BuiltProjectModel(
                {"info": {"guid": "guid-1", "name": str(revision)}}, {}
            )

        return build

    def start_worker(run: Callable[[], None]) -> None:
        thread = threading.Thread(target=run)
        workers.append(thread)
        thread.start()

    env.service = HomeAssistantService(
        cast("Any", env.project),
        lambda: cast("Any", env.link),
        capture=capture,
        start_worker=start_worker,
        clock=env.clock,
        persist=False,
    )
    env.report(None)
    try:
        assert env.service.send_now()
        assert started.wait(60)
        if close:
            env.project.is_open = False
            env.project.generation += 1
        else:
            env.project.revision += 1
        env.service.poll()
    finally:
        release.set()
        for thread in workers:
            thread.join(60)
            assert not thread.is_alive()
    assert env.link is not None
    assert not env.link.sent
    env.service.poll()
    if close:
        assert not env.link.sent
        assert env.service.state is LinkState.NO_PROJECT
    else:
        workers[-1].join(60)
        env.service.poll()
        assert env.link.sent[-1]["project"]["info"]["name"] == "11"
        env.answer()
        assert env.service.state is LinkState.UP_TO_DATE


def test_a_loading_project_does_not_start_a_build(env: _Env) -> None:
    env.project.loading = True
    env.report(_ours())
    env.clock.now += DEBOUNCE_SECONDS
    env.service.poll()
    assert not env.service.send_now()
    assert env.builds == 0


def _hello(env: _Env, **fields: Any) -> None:
    assert env.link is not None
    env.link.inbox.append(
        {"type": "hello", "protocol": 1, "home_assistant": "2026.11.3", **fields}
    )


def _model(_project: object) -> dict[str, Any]:
    """A model in the editor's format, with what the formats differ in."""
    return {
        "info": {"guid": "guid-1", "xknxproject_version": INSTALLED_VERSION},
        "communication_objects": {
            "1.1.1/O-1": {"module_def": None, "text_parameter": None}
        },
        "devices": {"1.1.1": {"name": "Actuator", "serial_number": "00FA"}},
        "trades": [],
    }


@pytest.mark.parametrize(
    ("version", "objects", "trades"),
    [
        ("3.9.1", {"1.1.1/O-1": {"module": None}}, False),
        ("3.10.0", {"1.1.1/O-1": {"module": None}}, False),
        ("3.11.1", {"1.1.1/O-1": {"module_def": None, "text_parameter": None}}, True),
        ("3.12.4", {"1.1.1/O-1": {"module_def": None, "text_parameter": None}}, True),
    ],
)
def test_the_project_is_sent_in_the_format_of_home_assistants_xknxproject(
    env: _Env, version: str, objects: dict[str, Any], trades: bool
) -> None:
    env.service = HomeAssistantService(
        cast("Any", env.project),
        lambda: cast("Any", env.link),
        capture=lambda project: lambda _: BuiltProjectModel(_model(project), {}),
        start_worker=lambda run: run(),
        clock=env.clock,
        persist=False,
    )
    _hello(env, xknxproject=version)
    env.report(None)
    assert env.service.xknxproject_version == version
    assert env.service.xknxproject_supported
    assert env.service.xknxproject_format == version.rsplit(".", 1)[0]
    assert env.service.unsupported_text() is None
    assert env.service.send_now()
    assert env.link is not None
    project = env.link.sent[-1]["project"]
    # Stamped with Home Assistant's exact version, which its KNX integration checks.
    assert project["info"]["xknxproject_version"] == version
    assert project["communication_objects"] == objects
    assert ("trades" in project) is trades
    assert ("serial_number" in project["devices"]["1.1.1"]) is trades


@pytest.mark.parametrize("fields", [{}, {"xknxproject": None}])
def test_an_older_integration_gets_the_editors_own_format(
    env: _Env, fields: dict[str, Any]
) -> None:
    """An integration that does not report Home Assistant's xknxproject (or Home Assistant
    cannot tell): the editor's own version, as before."""
    _hello(env, **fields)
    env.report(None)
    assert env.service.xknxproject_version is None
    assert env.service.xknxproject_format == SUPPORTED_VERSIONS[-1]
    assert env.service.send_now()
    assert env.link is not None
    info = env.link.sent[-1]["project"]["info"]
    assert info["xknxproject_version"] == INSTALLED_VERSION


@pytest.mark.parametrize(
    ("version", "expected"),
    [
        ("3.12.0", "3.12"),
        ("3.12.3", "3.12"),
        ("3.12.0b1", "3.12"),
        ("3.11.1", "3.11"),
        ("3.10.0", "3.10"),
        ("3.9.2", "3.9"),
        # Newer or older than the editor knows.
        ("3.13.0", None),
        ("4.0.0", None),
        ("3.8.1", None),
        ("unknown", None),
        # Not known (an older integration, or Home Assistant cannot tell): the editor's own.
        (None, SUPPORTED_VERSIONS[-1]),
        ("", SUPPORTED_VERSIONS[-1]),
    ],
)
def test_the_format_follows_home_assistants_version(
    env: _Env, version: str | None, expected: str | None
) -> None:
    env.service.xknxproject_version = version
    assert env.service.xknxproject_format == expected
    adapted = env.service.adapted(_model(env.project))
    if expected is None:
        assert adapted is None
    else:
        assert adapted is not None
        assert adapted["info"]["xknxproject_version"] == (version or INSTALLED_VERSION)


def test_nothing_is_sent_for_an_xknxproject_the_editor_cannot_write(
    env: _Env,
) -> None:
    logged: list[tuple[str, dict[str, Any]]] = []
    env.service.set_logger(
        cast(
            "Any",
            SimpleNamespace(
                warning=lambda text, **kw: logged.append((text, kw)),
                info=lambda *_a, **_k: None,
                error=lambda *_a, **_k: None,
            ),
        )
    )
    _hello(env, xknxproject="3.13.0")
    env.report(_ours())
    assert env.service.state is LinkState.UNSUPPORTED
    assert not env.service.xknxproject_supported
    assert env.service.xknxproject_format is None
    assert env.service.adapted(_model(None)) is None
    text = env.service.unsupported_text()
    assert text is not None and "3.13.0" in text
    assert logged == [
        (
            "Home Assistant's xknxproject not supported",
            {"version": "3.13.0", "supported": "3.9, 3.10, 3.11, 3.12"},
        )
    ]
    # Neither when asked nor automatically, for a linked project.
    assert not env.service.send_now()
    env.clock.now += 60
    env.service.poll()
    assert env.link is not None and env.link.sent == []
    assert not env.service.wants_question()

    # A new connection, after the integration (and with it the editor) was updated.
    env.link.generation += 1
    env.service.poll()
    assert env.service.xknxproject_version is None
    _hello(env, xknxproject="3.12.0")
    env.report(_ours())
    assert env.service.state is LinkState.SENDING
    assert env.link.sent[-1]["project"]["info"]["xknxproject_version"] == "3.12.0"


def test_what_home_assistant_does_with_the_group_addresses(env: _Env) -> None:
    assert env.link is not None
    env.report(None)
    env.link.inbox.append(
        {
            "type": "usage",
            "group_addresses": {
                "2563": {
                    "users": [{"kind": "entity", "entity_id": "light.kitchen"}],
                    "sends": True,
                    "dpt": "1.001",
                },
                "2564": {"users": [], "sends": False, "dpt": None},
                # Not a raw address, not an object: left out.
                "x": {"users": []},
                "2565": "text",
            },
        }
    )
    env.service.poll()
    assert set(env.service.usage) == {2563, 2564}
    assert env.service.usage[2563].users[0]["entity_id"] == "light.kitchen"
    # The datapoint type Home Assistant uses each address with.
    assert env.service.usage[2563].dpt == "1.001"
    assert env.service.usage[2564].dpt is None
    assert env.service.senders() == frozenset({2563})
    # A new connection knows nothing yet.
    env.link.generation += 1
    env.service.poll()
    assert env.service.usage == {}


def test_the_group_addresses_a_tunnel_lacks(env: _Env) -> None:
    kitchen = GroupAddressInfo(1, "1/2/3", "Kitchen", raw=2563)
    bath = GroupAddressInfo(2, "1/2/4", "Bath", raw=2564)
    env.project.group_addresses = [kitchen, bath]
    tunnel = BusInterfaceInfo("BI-1", "Tunneling", 1, "1.1.251", "", [bath])
    suggest = env.service.addresses_for_tunnel
    # Not known before the integration reports it.
    assert suggest(tunnel) is None
    env.report(None)
    assert suggest(tunnel) is None
    assert env.link is not None
    light = {"users": [{"kind": "entity", "entity_id": "light.kitchen"}]}
    usage = {"2563": light, "2564": light, "2565": light}
    env.link.inbox.append({"type": "usage", "group_addresses": usage})
    env.service.poll()
    found = suggest(tunnel)
    # 1/2/5 is not in the project.
    assert found == SuggestedGroupAddresses({1: ("light.kitchen",)}, 1)
    # Made once, as the Device panel asks every frame, and again after a change of the tunnel,
    # the project or what Home Assistant uses.
    assert suggest(tunnel) is found
    assert suggest(replace(tunnel, group_addresses=[kitchen, bath])) == (
        SuggestedGroupAddresses({}, 1)
    )
    env.project.group_addresses = [bath]
    assert suggest(tunnel) == SuggestedGroupAddresses({}, 2)
    env.link.inbox.append({"type": "usage", "group_addresses": {"2563": light}})
    env.service.poll()
    assert suggest(tunnel) == SuggestedGroupAddresses({}, 1)
    # Home Assistant is connected through a tunnel, not through a USB port.
    assert suggest(replace(tunnel, access="USB")) is None
    env.link.connected = False
    assert suggest(tunnel) is None


def test_home_assistants_telegrams_go_to_the_monitor(env: _Env) -> None:
    assert env.link is not None
    taken: list[tuple[dict[str, Any], bool]] = []
    env.service.on_telegram = lambda telegram, log: taken.append((telegram, log))
    env.link.inbox += [
        {"type": "values", "telegrams": [{"destination": "1/2/3"}, "bad"]},
        {"type": "telegram", "telegram": {"destination": "1/2/4"}},
    ]
    env.service.poll()
    assert taken == [
        ({"destination": "1/2/3"}, False),
        ({"destination": "1/2/4"}, True),
    ]


def test_the_history_is_asked_for_and_handed_on(env: _Env) -> None:
    assert env.link is not None
    loaded: list[list[dict[str, Any]]] = []
    env.service.on_history = loaded.append
    assert not env.service.request_history()
    env.report(None)
    assert env.service.request_history(hours=6)
    request = env.link.sent[-1]
    assert request == {"type": "telegram_history", "id": request["id"], "hours": 6}
    assert env.service.history_loading
    # One at a time.
    assert not env.service.request_history()
    env.link.inbox.append(
        {"type": "result", "id": request["id"], "error": None, "telegrams": [{"a": 1}]}
    )
    env.service.poll()
    assert loaded == [[{"a": 1}]]
    assert not env.service.history_loading

    assert env.service.request_history()
    env.link.inbox.append(
        {"type": "result", "id": env.link.sent[-1]["id"], "error": "store busy"}
    )
    env.service.poll()
    assert env.service.history_error == "store busy"


def test_the_knx_integrations_connection_is_known(env: _Env) -> None:
    assert env.link is not None
    env.link.inbox.append(
        {
            "type": "knx",
            "loaded": True,
            "project": None,
            "connection": {"type": "routing", "host": "224.0.23.12", "port": 3671},
        }
    )
    env.service.poll()
    assert env.service.connection == {
        "type": "routing",
        "host": "224.0.23.12",
        "port": 3671,
    }


def test_an_entity_follows_its_function_only_once_the_devices_are_downloaded() -> None:
    @dataclass
    class _Link:
        device_id: int
        group_address_id: int

    @dataclass
    class _Info:
        communication_part_loaded: bool

    loaded = {1: True, 2: False}
    project = _Project()
    project.device_links = lambda: [_Link(1, 10), _Link(2, 20), _Link(3, 30)]  # type: ignore[attr-defined]
    project.get_device_info = lambda node: (  # type: ignore[attr-defined]
        _Info(loaded[node]) if node in loaded else None
    )
    service = HomeAssistantService(cast("Any", project), lambda: None, persist=False)
    assert service.downloaded((10,))
    # A device with its links not downloaded, or one without device data.
    assert not service.downloaded((10, 20))
    assert not service.downloaded((30,))
    assert service.downloaded(())


def test_group_telegrams_over_home_assistants_connection(env: _Env) -> None:
    from xknx.dpt.payload import DPTArray, DPTBinary
    from xknx.telegram.apci import GroupValueRead, GroupValueWrite

    assert env.link is not None
    assert not env.service.send_group("1/2/3", GroupValueRead())
    env.report(None)
    assert env.service.can_send_group
    assert env.service.send_group("1/2/3", GroupValueRead())
    assert env.service.send_group("1/2/4", GroupValueWrite(DPTBinary(1)))
    assert env.service.send_group("1/2/5", GroupValueWrite(DPTArray((12, 34))))
    assert env.link.sent[-3:] == [
        {"type": "group_send", "address": "1/2/3", "read": True},
        {"type": "group_send", "address": "1/2/4", "payload": 1},
        {"type": "group_send", "address": "1/2/5", "payload": [12, 34]},
    ]
    env.report(None, loaded=False)
    assert not env.service.can_send_group


@pytest.mark.parametrize(
    ("connection", "target"),
    [
        (
            {"transport": "tunneling", "host": "192.168.1.10"},
            ("tunneling", "192.168.1.10"),
        ),
        (
            {"transport": "tunneling_tcp", "host": "192.168.1.10"},
            ("tunneling_tcp", "192.168.1.10"),
        ),
        ({"transport": "routing", "host": "224.0.23.12"}, ("routing", "224.0.23.12")),
        # Secure connections need credentials, an automatic one has no gateway.
        ({"transport": "tunneling_tcp_secure", "host": "192.168.1.10"}, None),
        ({"transport": "automatic", "host": None}, None),
        (None, None),
    ],
)
def test_connecting_like_home_assistant(
    env: _Env, connection: dict[str, Any] | None, target: tuple[str, str] | None
) -> None:
    assert env.link is not None
    env.link.inbox.append(
        {"type": "knx", "loaded": True, "project": None, "connection": connection}
    )
    env.service.poll()
    assert env.service.connection_target() == target


def _with_a_function(env: _Env) -> None:
    """The open project with a switchable light in the kitchen (imported as F-12)."""
    function = FunctionInfo(
        id=3,
        name="Ceiling",
        function_type="FT-1",
        usage_text="",
        group_addresses=[
            FunctionGroupAddressInfo(
                id=1, group_address_id=1, text="1/1/1", role="SwitchOnOff"
            )
        ],
        source_id="P-0001-0_F-12",
    )
    room = SpaceInfo(
        id=7,
        name="Kitchen",
        space_type="Room",
        number="",
        usage_text="",
        description="",
        children=[],
        devices=[],
        functions=[function],
    )
    address = SimpleNamespace(id=1, address="1/1/1", raw=0x0901, datapoint_type=None)
    project = cast("Any", env.project)
    project.get_space_tree = lambda: [room]
    project.group_addresses = [address]
    project.get_group_address = lambda ga_id: address if ga_id == 1 else None


def _report_with_suggestions(env: _Env, project: dict[str, Any] | None) -> None:
    assert env.link is not None
    env.link.inbox.append(
        {
            "type": "knx",
            "loaded": True,
            "project": project,
            "function_suggestions": True,
        }
    )
    env.service.poll()


_SUGGESTION = {
    "id": "fn_F-12",
    "source": "fn",
    "suggested_name": "Kitchen Ceiling",
    "platform_options": ["light"],
    "suggestions": {
        "light": {
            "knx": {"ga_switch": {"write": "1/1/1", "state": None, "passive": []}},
            "matched_group_addresses": [{"address": "1/1/1", "name": "Ceiling"}],
            "unmatched": [],
        }
    },
}


def test_the_knx_integrations_function_suggestions_are_the_candidates(
    env: _Env,
) -> None:
    _with_a_function(env)
    assert env.link is not None
    _report_with_suggestions(env, _ours())
    (request,) = [m for m in env.link.sent if m["type"] == "function_suggestions"]
    # The editor's own until they are there.
    assert not env.service.uses_function_suggestions
    assert env.service.entity_rows()[0].candidate.source == "editor"
    env.link.inbox.append(
        {
            "type": "result",
            "id": request["id"],
            "error": None,
            "suggestions": [_SUGGESTION, "not one"],
            "hints": {"state": "ok"},
        }
    )
    env.service.poll()

    assert env.service.uses_function_suggestions
    assert env.service.function_suggestion_hints == {"state": "ok"}
    (row,) = env.service.entity_rows()
    assert (row.candidate.name, row.candidate.source) == (
        "Kitchen Ceiling",
        "home_assistant",
    )
    assert row.candidate.knx == _SUGGESTION["suggestions"]["light"]["knx"]
    # Asked once for each state of the project Home Assistant holds.
    env.service.poll()
    asked = [m for m in env.link.sent if m["type"] == "function_suggestions"]
    assert len(asked) == 1
    _report_with_suggestions(env, {**_ours(), "last_modified": "2026-11-06T11:00:00"})
    asked = [m for m in env.link.sent if m["type"] == "function_suggestions"]
    assert len(asked) == 2
    # Not those of the project it held before.
    assert not env.service.uses_function_suggestions
    # Another project in Home Assistant: the editor's own.
    _report_with_suggestions(env, _FOREIGN)
    assert not env.service.uses_function_suggestions
    assert env.service.entity_rows()[0].candidate.source == "editor"


def test_without_function_suggestions_the_editors_own_candidates(env: _Env) -> None:
    _with_a_function(env)
    assert env.link is not None
    # An older integration or KNX integration.
    env.report(_ours())
    assert not [m for m in env.link.sent if m["type"] == "function_suggestions"]
    assert env.service.entity_rows()[0].candidate.source == "editor"
    # Suggestions that cannot be read: the editor's own, not asked again for that project.
    _report_with_suggestions(env, _ours())
    request = env.link.sent[-1]
    env.link.inbox.append(
        {"type": "result", "id": request["id"], "error": "not supported"}
    )
    env.service.poll()
    assert env.service.suggestions_error == "not supported"
    assert not env.service.uses_function_suggestions
    env.service.poll()
    assert [m["type"] for m in env.link.sent].count("function_suggestions") == 1
    # A new connection forgets them.
    env.link.generation += 1
    env.service.poll()
    assert not env.service.function_suggestions_supported


def _theirs(last_modified: str) -> dict[str, Any]:
    return {**_ours(), "last_modified": last_modified}


def _send_as(env: _Env, last_modified: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """The open project, changed at ``last_modified``, gets to Home Assistant."""
    info = {"guid": "guid-1", "last_modified": last_modified}
    monkeypatch.setattr(
        env, "_build", lambda _project: {"info": info, "group_addresses": {}}
    )
    env.report(None)
    assert env.service.send_now()
    env.answer(project=_theirs(last_modified))


def test_a_newer_version_of_another_editor_after_the_own_one_was_sent(
    env: _Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    own = "2026-11-06T11:00:00Z"
    _send_as(env, own, monkeypatch)
    assert env.service.state is LinkState.UP_TO_DATE
    # Reported again as it was sent: no question.
    env.report(_theirs(own))
    assert env.service.state is LinkState.UP_TO_DATE
    assert not env.service.wants_question()

    env.report(_theirs("2026-11-06T12:00:00Z"))
    assert env.service.state is LinkState.OLDER_COPY
    assert env.service.wants_question()
    # An edit does not replace it either.
    assert env.link is not None
    sent = len(env.link.sent)
    env.project.revision += 1
    env.service.poll()
    env.clock.now += DEBOUNCE_SECONDS
    env.service.poll()
    assert len(env.link.sent) == sent
    # The user's yes does, and then it is this version again.
    assert env.service.send_now()
    env.answer(project=_theirs(own))
    assert env.service.state is LinkState.UP_TO_DATE
    assert not env.service.wants_question()


def test_a_newer_version_that_arrives_before_the_answer(
    env: _Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    own = "2026-11-06T11:00:00Z"
    _send_as(env, own, monkeypatch)
    assert env.service.send_now()
    assert env.link is not None
    for stamp in (own, "2026-11-06T12:00:00Z"):
        env.link.inbox.append(
            {"type": "knx", "loaded": True, "project": _theirs(stamp)}
        )
    env.link.inbox.append({"type": "result", "id": env.link.sent[-1]["id"]})
    env.service.poll()
    assert env.service.state is LinkState.OLDER_COPY


def test_a_time_reported_otherwise_than_it_was_sent_does_not_send_again_and_again(
    env: _Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    _send_as(env, "2026-11-06T11:00:00Z", monkeypatch)
    assert env.service.send_now()
    env.answer(project=_theirs("2026-11-06 11:00"))
    assert env.service.state is LinkState.UP_TO_DATE


def _asks_for_entities(env: _Env, rows: list[Any]) -> int:
    """The number of checks Home Assistant was asked for after a window drew ``rows``."""
    env.service.check_entities(rows)
    assert env.link is not None
    return sum(m["type"] == "check_entities" for m in env.link.sent)


@pytest.fixture
def rows(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """An entity row, as far as a check looks at it."""
    monkeypatch.setattr(
        service_module, "entity_request", lambda candidate, _area: dict(candidate)
    )
    return [SimpleNamespace(candidate={"key": "a"}, area_id=None, check=None)]


@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        ({"error": "KNX integration not loaded"}, "KNX integration not loaded"),
        ({"error": None}, "no verdict"),
        ({"checks": {"b": None}}, "no verdict"),
    ],
)
def test_a_check_without_verdicts_ends_and_can_be_repeated(
    env: _Env, rows: list[Any], answer: dict[str, Any], reason: str
) -> None:
    env.report(None)
    assert _asks_for_entities(env, rows) == 1
    assert env.service.entities_checking

    def answered(**fields: Any) -> None:
        assert env.link is not None
        env.link.inbox.append(
            {"type": "result", "id": env.link.sent[-1]["id"], **fields}
        )
        env.service.poll()

    answered(**answer)
    assert not env.service.entities_checking
    assert env.service.entity_check_error == reason
    # Not in every frame, but when the user asks for it ...
    assert _asks_for_entities(env, rows) == 1
    env.service.check_entities_again()
    assert _asks_for_entities(env, rows) == 2
    assert env.service.entity_check_error is None
    answered(**answer)
    # ... and once the KNX integration is loaded.
    env.report(None, loaded=False)
    assert env.service.entity_check_error == reason
    assert _asks_for_entities(env, rows) == 2
    env.report(None)
    assert _asks_for_entities(env, rows) == 3
    answered(checks={"a": None})
    assert env.service.entity_check_error is None
    assert env.service.entity_checks == {"a": ""}
    # A check that gave verdicts is not repeated.
    env.service.check_entities_again()
    env.report(None)
    assert _asks_for_entities(env, rows) == 3


def test_nothing_of_an_earlier_connection_is_left(env: _Env, rows: list[Any]) -> None:
    never_connected = _Env()
    never_connected.link = None
    never_connected.service.poll()
    service = env.service
    assert env.link is not None
    env.link.inbox.append(
        {"type": "hello", "home_assistant": "2026.11", "xknxproject": "3.9.0"}
    )
    env.report(_ours())
    assert service.home_assistant_version == "2026.11" and service.knx_loaded
    asked = (
        lambda: service.request_history(),
        lambda: service.check_entities(rows),
        lambda: service.create_entities(rows),
        lambda: service.set_time_server({}),
    )
    for ask in asked:
        ask()
        env.link.inbox.append(
            {"type": "result", "id": env.link.sent[-1]["id"], "error": "no"}
        )
        service.poll()
    service.areas_error = service.suggestions_error = "no"
    told = (
        "home_assistant_version",
        "xknxproject_version",
        "knx_loaded",
        "knx_project",
        "connection",
        "error",
        "history_error",
        "areas_error",
        "entity_check_error",
        "entity_errors",
        "request_error",
        "suggestions_error",
    )
    errors = [name for name in told if name.endswith(("error", "errors"))]
    assert [n for n in errors if not getattr(service, n)] == ["error"]

    env.link.connected = False
    env.link.generation += 1
    service.poll()
    assert {name: getattr(service, name) for name in told} == {
        name: getattr(never_connected.service, name) for name in told
    }
    assert not service.linked
    assert service.state is LinkState.UNAVAILABLE
