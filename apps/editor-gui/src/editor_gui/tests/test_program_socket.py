"""Access to program websockets and their separation from the browser UI."""

from collections.abc import Callable
from pathlib import Path

import pytest
from starlette.testclient import TestClient
from starlette.websockets import WebSocket, WebSocketDisconnect

from editor_gui.web.program_socket import ProgramSocket
from editor_gui.web.server import WebHub


class Program:
    def __init__(self, path: str) -> None:
        self.path = path
        self.enabled = True
        self.connections = 0

    def build(self, wake: Callable[[], None]) -> ProgramSocket:
        return ProgramSocket(self.path, lambda: self.enabled, self.serve)

    async def serve(self, socket: WebSocket) -> None:
        self.connections += 1
        await socket.send_text(self.path)
        await socket.close()


def _login(client: TestClient) -> None:
    response = client.post("/login", data={"password": "test"}, follow_redirects=False)
    assert response.status_code == 303


@pytest.mark.parametrize(
    "failure", ["disabled", "no sign-in", "no session", "origin", "empty", "null"]
)
def test_refused_before_accept(tmp_path: Path, failure: str) -> None:
    program = Program("/program")
    program.enabled = failure != "disabled"
    password_value = None if failure == "no sign-in" else "test"
    hub = WebHub(
        tmp_path,
        password=password_value,
        local_only=False,
        program_sockets=(program.build,),
    )
    origins = {"origin": "http://testserver", "empty": "", "null": "null"}
    headers = {"origin": origins[failure]} if failure in origins else {}
    with TestClient(hub.app()) as client:
        if password_value and failure != "no session":
            _login(client)
        with (
            pytest.raises(WebSocketDisconnect) as refused,
            client.websocket_connect("/program", headers=headers),
        ):
            pytest.fail("accepted a refused connection")
        assert refused.value.code == 4403
        assert program.connections == 0


def test_each_program_is_checked_on_every_connection(tmp_path: Path) -> None:
    first, second = Program("/first"), Program("/second")
    hub = WebHub(
        tmp_path,
        password="test",
        local_only=False,
        program_sockets=(first.build, second.build),
    )
    with TestClient(hub.app()) as client:
        _login(client)
        for program in (first, second):
            with client.websocket_connect(program.path) as socket:
                assert socket.receive_text() == program.path
            program.enabled = False
            with (
                pytest.raises(WebSocketDisconnect) as refused,
                client.websocket_connect(program.path),
            ):
                pytest.fail("accepted a disabled program")
            assert refused.value.code == 4403
            assert program.connections == 1


def test_fixed_routes_take_precedence(tmp_path: Path) -> None:
    browser, login = Program("/ws"), Program("/login")
    hub = WebHub(
        tmp_path,
        password="test",
        local_only=False,
        program_sockets=(browser.build, login.build),
    )
    with TestClient(hub.app()) as client:
        _login(client)
        with client.websocket_connect("/ws") as socket:
            assert socket.receive_bytes()
        assert browser.connections == login.connections == 0


def test_no_program_by_default(tmp_path: Path) -> None:
    with TestClient(WebHub(tmp_path).app()) as client:
        with (
            pytest.raises(WebSocketDisconnect) as missing,
            client.websocket_connect("/host"),
        ):
            pytest.fail("unexpected program")
        assert missing.value.code == 1000


def test_duplicate_paths(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match=r"Duplicate.* /same"):
        WebHub(
            tmp_path, program_sockets=(Program("/same").build, Program("/same").build)
        )


def test_handler_failure_ends_only_its_connection(tmp_path: Path) -> None:
    async def serve(socket: WebSocket) -> None:
        if await socket.receive_text() == "fail":
            raise ValueError("failed")
        await socket.send_text("ok")
        await socket.close()

    program = ProgramSocket("/program", lambda: True, serve)
    hub = WebHub(
        tmp_path,
        password="test",
        local_only=False,
        program_sockets=(lambda wake: program,),
    )
    with TestClient(hub.app()) as client:
        _login(client)
        with client.websocket_connect("/program") as other:
            with client.websocket_connect("/program") as broken:
                broken.send_text("fail")
                with pytest.raises(WebSocketDisconnect) as closed:
                    broken.receive_text()
                assert closed.value.code == 1011
            other.send_text("continue")
            assert other.receive_text() == "ok"


def test_factory_runs_once_per_hub(tmp_path: Path) -> None:
    created: list[ProgramSocket] = []

    def build(wake: Callable[[], None]) -> ProgramSocket:
        program = Program("/program").build(wake)
        created.append(program)
        return program

    for count in (1, 2):
        hub = WebHub(tmp_path, program_sockets=(build,))
        assert len(created) == count
        program = created[-1]
        hub.app()
        hub.app()
        assert len(created) == count
        assert hub.program_sockets["/program"] is program
