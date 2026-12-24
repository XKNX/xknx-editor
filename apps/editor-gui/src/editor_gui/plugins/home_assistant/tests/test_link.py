"""The open project and what the user asks for over a real connection to a simulated Home Assistant:
the connection ends at each point and comes back, a second one replaces it, Home Assistant is older
or newer, and no key goes out that is not meant to."""

from __future__ import annotations

import base64
import json
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from editor_gui import host
from editor_gui.host import HostOptions
from editor_gui.plugins.base import Logger
from editor_gui.plugins.catalog.tests.test_delete_product import _project_with_device  # pyright: ignore[reportPrivateUsage]
from editor_gui.plugins.home_assistant.areas import AreaRow, AreaState, PlannedSpace
from editor_gui.plugins.home_assistant.entities import EntityCandidate
from editor_gui.plugins.home_assistant.service import (
    DEBOUNCE_SECONDS,
    EntityRow,
    HomeAssistantService,
    LinkState,
)
from editor_gui.plugins.home_assistant.tests.integration import (
    Integration,
    Server,
    wait_until,
)
from editor_gui.plugins.home_assistant.tests.test_service import (
    _Clock,  # pyright: ignore[reportPrivateUsage]
    _ours,  # pyright: ignore[reportPrivateUsage]
    _Project,  # pyright: ignore[reportPrivateUsage]
)
from editor_gui.plugins.keyring.tests.rings import secrets_in
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.project.project_model import BuiltProjectModel
from editor_gui.plugins.project.service import ProjectService
from xknxeditor.datasecure import load_and_decrypt
from xknxeditor.proj.core.fdsk import Fdsk


@pytest.fixture(scope="module")
def server(tmp_path_factory: pytest.TempPathFactory) -> Server:
    return Server(tmp_path_factory.mktemp("web"))


@pytest.fixture(autouse=True)
def inside_home_assistant() -> Iterator[None]:
    host.set_current(HostOptions(home_assistant=True))
    yield
    host.set_current(HostOptions())


@dataclass
class _HouseProject(_Project):
    def export_keyring(self, path: Path, _password: str) -> int:
        path.write_bytes(b"keyring")
        return 0


class _Editor:
    """The service, polled as the app does each frame."""

    def __init__(self, server: Server) -> None:
        self.server = server
        self.project = _HouseProject()
        self.clock = _Clock()
        self.log = LogService()
        self.told: list[object] = []
        self.service = HomeAssistantService(
            cast("Any", self.project),
            lambda: server.link,
            capture=lambda _project: (
                lambda _cancel: BuiltProjectModel(
                    {"info": {"guid": "guid-1"}, "group_addresses": {}, "devices": {}},
                    {},
                )
            ),
            start_worker=lambda run: run(),
            clock=self.clock,
            persist=False,
        )
        self.service.set_logger(Logger(self.log, "home_assistant"))
        self.service.on_done = self.told.append
        self.service.on_history = self.told.append
        self.service.on_areas_applied = self.told.append
        self.service.on_entities_created = self.told.append

    def until(self, done: Callable[[], object], what: str) -> None:
        def polled() -> object:
            self.service.poll()
            return done()

        wait_until(polled, what)

    def knows(self, state: LinkState) -> None:
        self.until(
            lambda: self.service.state is state, f"{state} ({self.service.state})"
        )


@dataclass(frozen=True)
class _Request:
    """Something the user asks Home Assistant for: how, whether the editor waits for the answer,
    and what an answer without an error has."""

    ask: Callable[[HomeAssistantService], bool | None]
    waits: Callable[[HomeAssistantService], bool]
    answer: Mapping[str, object] = field(default_factory=dict[str, object])
    # Whether somebody is told of the answer.
    tells: bool = True


_AREA = AreaRow(
    PlannedSpace("guid-1:1", 1, "area", "Kitchen", "Kitchen"), AreaState.NEW
)
_ENTITY = EntityRow(
    EntityCandidate("guid-1:function:1", 1, "Lamp", "light", {}, (), "", "guid-1:1"),
    area_id=None,
    existing=(),
    check=None,
    created=None,
)
_REQUESTS = {
    "set_project": _Request(
        lambda s: s.send_now(), lambda s: s.state is LinkState.SENDING, tells=False
    ),
    "apply_areas": _Request(
        lambda s: s.apply_areas([_AREA]), lambda s: s.areas_applying, {"changed": 1}
    ),
    "check_entities": _Request(
        lambda s: s.check_entities([_ENTITY]),
        lambda s: s.entities_checking,
        {"checks": {}},
        tells=False,
    ),
    "create_entities": _Request(
        lambda s: s.create_entities([_ENTITY]),
        lambda s: s.entities_creating,
        {"created": {"guid-1:function:1": "light.lamp"}, "errors": {}},
    ),
    "update_entities": _Request(
        lambda s: s.update_entities([_ENTITY]),
        lambda s: s.requesting,
        {"updated": ["light.lamp"], "errors": {}},
    ),
    "delete_entities": _Request(
        lambda s: s.remove_entities(["guid-1:function:1"]),
        lambda s: s.requesting,
        {"removed": ["light.lamp"], "errors": {}},
    ),
    "set_time_server": _Request(
        lambda s: s.set_time_server({"time": "1/0/1"}), lambda s: s.requesting
    ),
    "set_keyring": _Request(lambda s: s.send_keys(), lambda s: s.requesting),
    "telegram_history": _Request(
        lambda s: s.request_history(), lambda s: s.history_loading, {"telegrams": []}
    ),
}


def _replace(integration: Integration) -> None:
    Integration(integration.server)


@pytest.mark.parametrize("end", [Integration.close, Integration.cut, _replace])
@pytest.mark.parametrize("kind", _REQUESTS)
def test_a_connection_that_ends_before_the_answer(
    server: Server, kind: str, end: Callable[[Integration], None]
) -> None:
    """Nothing waits for the answer any more and nothing is sent again on its own; asked for
    again, it works."""
    request = _REQUESTS[kind]
    editor = _Editor(server)
    first = Integration(server)
    first.send({"type": "knx", "loaded": True, "project": None})
    editor.knows(LinkState.NOT_LINKED)
    request.ask(editor.service)
    asked = first.take()
    assert asked["type"] == kind
    assert request.waits(editor.service)

    end(first)
    editor.knows(LinkState.UNAVAILABLE)
    assert not request.waits(editor.service)
    # Without a connection nothing can be asked for.
    request.ask(editor.service)
    assert not request.waits(editor.service)

    second = Integration(server)
    second.send({"type": "knx", "loaded": True, "project": None})
    editor.knows(LinkState.NOT_LINKED)
    editor.clock.now += 60
    # An answer to the connection before, out of its time.
    late = {"type": "result", "id": asked["id"], "error": None, **request.answer}
    second.send(late, {"type": "knx", "loaded": False, "project": None})
    editor.knows(LinkState.KNX_MISSING)
    assert second.waiting() == []
    assert editor.told == []

    second.send({"type": "knx", "loaded": True, "project": None})
    editor.knows(LinkState.NOT_LINKED)
    request.ask(editor.service)
    again = second.take()
    assert again["type"] == kind and again["id"] != asked["id"]
    # The late answer is not taken for the one to the new request.
    second.send(late, {"type": "usage", "group_addresses": {"2049": {}}})
    editor.until(lambda: editor.service.usage, "the usage")
    assert request.waits(editor.service)
    answer = {"type": "result", "id": again["id"], "error": None, **request.answer}
    # The same answer twice counts once.
    second.send(answer, answer)
    editor.until(lambda: not request.waits(editor.service), "the answer")
    second.send({"type": "knx", "loaded": False, "project": None})
    editor.knows(LinkState.KNX_MISSING)
    assert len(editor.told) == (1 if request.tells else 0)
    assert editor.log.get_records() == [] or kind == "set_project"
    second.close()


@pytest.mark.parametrize("changed", [False, True])
@pytest.mark.parametrize(
    "reached", ["nothing", "hello", "knx", "project sent", "project taken", "answered"]
)
def test_a_linked_project_goes_out_once_for_each_connection(
    server: Server, reached: str, changed: bool
) -> None:
    """The connection ends after each step of sending the linked project. Once it is back, Home
    Assistant gets the project as it is now, once."""
    editor = _Editor(server)
    steps = ("nothing", "hello", "knx", "project sent", "project taken", "answered")
    until = steps.index(reached)
    knx = {"type": "knx", "loaded": True, "project": _ours()}

    def talk(integration: Integration, until: int) -> None:
        if until >= 1:
            integration.send({"type": "hello", "protocol": 1, "xknxproject": "3.12.0"})
        if until >= 2:
            integration.send(knx)
            editor.until(
                lambda: editor.service.connected, "the state of Home Assistant"
            )
            editor.clock.now += DEBOUNCE_SECONDS
            editor.knows(LinkState.SENDING)
        if until >= 3:
            request = integration.take()
            assert request["type"] == "set_project"
            if until >= 4:
                integration.send(knx)
            if until >= 5:
                integration.send({"type": "result", "id": request["id"], "error": None})
                editor.knows(LinkState.UP_TO_DATE)
        editor.service.poll()

    first = Integration(server)
    talk(first, until)
    first.cut()
    wait_until(lambda: not server.link.connected, "the end of the connection")
    editor.knows(LinkState.UNAVAILABLE)
    if changed:
        editor.project.revision += 1
    editor.clock.now += 60
    editor.service.poll()

    second = Integration(server)
    talk(second, len(steps) - 1)
    editor.clock.now += 60
    editor.service.poll()
    assert second.waiting() == []
    assert editor.service.state is LinkState.UP_TO_DATE
    second.close()


def test_a_refusal_does_not_outlast_the_connection(server: Server) -> None:
    """Home Assistant refused the project, then started again: it is asked again, and the refusal
    is no longer shown."""
    editor = _Editor(server)
    knx = {"type": "knx", "loaded": True, "project": _ours()}
    first = Integration(server)
    first.send(knx)
    editor.until(lambda: editor.service.connected, "the state of Home Assistant")
    editor.clock.now += DEBOUNCE_SECONDS
    editor.knows(LinkState.SENDING)
    first.send({"type": "result", "id": first.take()["id"], "error": "disk full"})
    editor.knows(LinkState.FAILED)
    first.close()
    editor.knows(LinkState.UNAVAILABLE)

    second = Integration(server)
    second.send(knx)
    editor.knows(LinkState.SENDING)
    assert editor.service.error is None
    second.send(knx, {"type": "result", "id": second.take()["id"], "error": None})
    editor.knows(LinkState.UP_TO_DATE)
    second.close()


def test_what_a_connection_told_is_forgotten_when_another_one_replaces_it(
    server: Server,
) -> None:
    editor = _Editor(server)
    first = Integration(server)
    first.send(
        {"type": "usage", "group_addresses": {"2049": {"sends": True}}},
        {"type": "areas", "floors": [], "areas": [], "links": {}},
        {"type": "entity_links", "links": {"key": "light.lamp"}},
        {
            "type": "knx",
            "loaded": True,
            "keyring_refused": "its own",
            "project": _ours(),
        },
    )
    editor.until(lambda: editor.service.connected, "the state of Home Assistant")
    assert editor.service.usage and editor.service.entity_links
    assert editor.service.keyring_refused == "its own"

    second = Integration(server)
    assert first.end_code() == 4409
    editor.service.poll()
    service = editor.service
    assert service.state is LinkState.UNAVAILABLE
    assert (service.usage, service.entity_links) == ({}, {})
    assert (service.home_assistant_areas, service.keyring_refused) == (None, None)
    second.send({"type": "knx", "loaded": True, "project": None})
    editor.knows(LinkState.NOT_LINKED)
    second.close()


# --- an older or a newer Home Assistant ---------------------------------------------------


@pytest.mark.parametrize(
    ("hello", "stamp"),
    [
        # Older: no hello at all, or one that does not name xknxproject.
        (None, None),
        ({"protocol": 1, "integration": "0.1"}, None),
        ({"protocol": 1, "xknxproject": None}, None),
        ({"protocol": 1, "xknxproject": "3.9.1"}, "3.9.1"),
        # Newer: another protocol, and things the editor does not know.
        ({"protocol": 2, "xknxproject": "3.12.7", "new": [1]}, "3.12.7"),
    ],
)
def test_an_older_or_newer_home_assistant_gets_the_project(
    server: Server, hello: dict[str, Any] | None, stamp: str | None
) -> None:
    from xknxeditor.proj.core.xknxproject_formats import INSTALLED_VERSION

    editor = _Editor(server)
    integration = Integration(server)
    if hello is not None:
        integration.send({"type": "hello", **hello})
    integration.send(
        {"type": "not known yet", "id": 1},
        {"type": "knx", "loaded": True, "project": None, "new": {"a": 1}},
    )
    editor.knows(LinkState.NOT_LINKED)
    assert editor.service.send_now()
    info = integration.take()["project"]["info"]
    assert info["xknxproject_version"] == (stamp or INSTALLED_VERSION)
    integration.close()


@pytest.mark.parametrize("version", ["3.8.0", "4.0.0", "3.99.0", "dev"])
def test_a_home_assistant_the_editor_cannot_write_for_gets_no_project(
    server: Server, version: str
) -> None:
    editor = _Editor(server)
    integration = Integration(server)
    integration.send(
        {"type": "hello", "protocol": 1, "xknxproject": version},
        {"type": "knx", "loaded": True, "project": _ours()},
    )
    editor.knows(LinkState.UNSUPPORTED)
    editor.clock.now += 60
    editor.service.poll()
    assert not editor.service.send_now()
    assert integration.waiting() == []
    integration.close()


def test_the_version_is_that_of_the_connection_there_is(server: Server) -> None:
    """Home Assistant was updated, or its integration is an older one now."""
    editor = _Editor(server)
    first = Integration(server)
    knx = {"type": "knx", "loaded": True, "project": None}
    first.send({"type": "hello", "protocol": 1, "xknxproject": "3.8.0"}, knx)
    editor.knows(LinkState.UNSUPPORTED)
    second = Integration(server)
    second.send(knx)
    editor.knows(LinkState.NOT_LINKED)
    assert editor.service.xknxproject_version is None
    second.close()


# --- secrets ----------------------------------------------------------------------------

_DEVICE_KEY = bytes(range(100, 116))
_PROJECT_PASSWORD = "project-Password"


@pytest.fixture
def secured(tmp_path: Path) -> Iterator[ProjectService]:
    """A project with a password, a secured device, group address and backbone."""
    _, project, _ = _project_with_device(tmp_path)
    project.set_project_name("Office")
    project.set_project_password(_PROJECT_PASSWORD)
    certificate = Fdsk(bytes.fromhex("00FA12345678"), _DEVICE_KEY)
    project.add_device_certificate(certificate.label)
    (device,) = project.devices
    project.set_secure_commissioning(device, True)
    project.set_backbone_security("On")
    group = project.create_group_address("1/0/1", "Light")
    assert group is not None
    project.set_group_address_security(group, "On")
    yield project
    project.close()


def test_the_keys_go_out_only_when_sent_and_only_encrypted(
    server: Server, secured: ProjectService, tmp_path: Path
) -> None:
    (device,) = secured.devices
    keys = secured.device_keys(device)
    backbone = secured.secure_backbone()
    tables = secured.data_secure_tables()
    assert keys is not None and keys.tool_key is not None
    assert backbone is not None and tables is not None
    group_keys = tables[0]
    assert list(group_keys) == [0x0801]
    settings = secured.ip_secure_settings(device)
    assert settings is None  # no passwords of its own
    secrets = (
        _PROJECT_PASSWORD,
        _DEVICE_KEY,
        keys.tool_key,
        backbone[0],
        *group_keys.values(),
    )
    logged: list[str] = []

    def note(event: str, **details: object) -> None:
        logged.append(f"{event} {details}")

    log = SimpleNamespace(debug=note, info=note, warning=note, error=note)
    # Built as the app does, on a worker.
    service = HomeAssistantService(secured, lambda: server.link, persist=False)
    service.set_logger(cast("Any", log))
    integration = Integration(server)

    def knows(state: LinkState) -> None:
        def reached() -> bool:
            service.poll()
            return service.state is state

        wait_until(reached, state)

    integration.send({"type": "knx", "loaded": True, "project": None})
    knows(LinkState.NOT_LINKED)
    # Connected, nothing asked for: nothing goes out.
    assert integration.waiting() == []

    assert service.send_now()
    knows(LinkState.SENDING)
    request = integration.take()
    assert request["type"] == "set_project"
    # The project itself, which says only that the group address is secured.
    (address,) = request["project"]["group_addresses"].values()
    assert (address["address"], address["data_secure"]) == ("1/0/1", True)
    assert secrets_in(json.dumps(request), *secrets) == []
    held = {**_ours(service.project_guid() or "")}
    integration.send(
        {"type": "knx", "loaded": True, "project": held},
        {"type": "result", "id": request["id"], "error": None},
    )
    knows(LinkState.UP_TO_DATE)
    assert integration.waiting() == []

    assert service.send_keys()
    message = integration.take()
    assert message["type"] == "set_keyring"
    keyring = base64.b64decode(message["keyring"])
    # What it is encrypted with goes along: Home Assistant has to open it. It is made up for this
    # message, not one of the project's.
    password = message["password"]
    assert len(password) >= 32
    assert secrets_in(password, *secrets) == []
    text = keyring.decode()
    assert secrets_in(text, *secrets, password) == []
    path = tmp_path / "sent.knxkeys"
    path.write_bytes(keyring)
    opened = load_and_decrypt(path, password)
    assert opened.backbone_key == backbone[0]
    assert opened.group_keys == group_keys
    integration.send({"type": "result", "id": message["id"], "error": None})

    def answered() -> bool:
        service.poll()
        return not service.requesting

    wait_until(answered, "the answer")
    assert service.send_keys()
    another = integration.take()
    assert another["password"] != password
    # Neither the log nor what the user is told has any of it.
    assert any("project sent" in line for line in logged)
    for shown in (*logged, str(service.request_error)):
        assert secrets_in(shown, *secrets, password, another["password"]) == []
    integration.close()


def test_keys_home_assistant_does_not_take_are_not_sent(server: Server) -> None:
    editor = _Editor(server)
    integration = Integration(server)
    integration.send(
        {"type": "knx", "loaded": True, "project": None, "keyring_refused": "its own"}
    )
    editor.knows(LinkState.NOT_LINKED)
    assert not editor.service.send_keys()
    assert integration.waiting() == []
    integration.close()
