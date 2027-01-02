"""Tests of the browser UI: frame and texture encoding, key mapping, options, files, dialogs and the
server (access, uploads, downloads, control)."""

from __future__ import annotations

import asyncio
import contextlib
import html
import json
import socket
import struct
import time
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable, Coroutine, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from urllib.parse import urlencode

import httpx
import pytest
from imgui_bundle import hello_imgui, imgui, imgui_touch
from imgui_bundle import portable_file_dialogs as pfd
from starlette.requests import Request
from starlette.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from editor_gui import file_dialogs, web
from editor_gui.strings import S
from editor_gui.tests.web_support import (
    _body,
    _chromium,
    _event,
    _is_event,
    _Network,
    _parse_frame,
    _playwright,
    _receive_until,
    _serve,
    _ws,
)
from editor_gui.web import frames, server
from editor_gui.web.dialogs import (
    DownloadNotice,
    FolderNotice,
    WebOpenFile,
    WebSaveFile,
    WebSelectFolder,
    filter_pairs,
)
from editor_gui.web.files import FileFolder, safe_name, zip_folder
from editor_gui.web.keys import imgui_key
from editor_gui.web.server import WebHub
from editor_gui.widgets import dialog as app_dialog
from xknxeditor.app.ports import (
    AddressNotFoundError,
    AddressNotLocalError,
    PortInUseError,
    PortNotAllowedError,
)
from xknxeditor.app.tests.waiting import wait_until

_PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000030000000208060000009d7466"
    "1a0000001149444154789c63f8cfc0f01f86199039009b7e0bf572b0b93c0000"
    "000049454e44ae426082"
)
_PASSWORD = "secret password for the tests"


@pytest.fixture
def context() -> Iterator[imgui.IO]:
    """A Dear ImGui context whose textures this backend handles."""
    ctx = imgui.create_context()
    io = imgui.get_io()
    io.display_size = imgui.ImVec2(640, 480)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    yield io
    imgui.destroy_context(ctx)


@pytest.fixture
def hub(tmp_path: Path) -> WebHub:
    return WebHub(tmp_path / "files")


def _render(mirror: frames.TextureMirror, text: str = "Hallo ä ö ü") -> list[bytes]:
    """One frame with a window and some text; the texture messages it produced."""
    imgui.get_io().delta_time = 1 / 60
    imgui.new_frame()
    imgui.set_next_window_pos(imgui.ImVec2(10, 10))
    imgui.set_next_window_size(imgui.ImVec2(300, 200))
    imgui.begin("Window")
    imgui.text(text)
    imgui.end()
    imgui.set_next_window_pos(imgui.ImVec2(320, 10))
    imgui.set_next_window_size(imgui.ImVec2(300, 200))
    imgui.begin("Other")
    imgui.text("unchanged")
    imgui.end()
    imgui.render()
    return mirror.process(imgui.get_platform_io().textures)


# --- frames and textures ----------------------------------------------------------------------


def test_frame_round_trip(context: imgui.IO) -> None:
    mirror = frames.TextureMirror()
    created = _render(mirror)
    _render(mirror)  # a new window shows from its second frame on
    draw_data = imgui.get_draw_data()
    frame = frames.encode_frame(draw_data, int(imgui.MouseCursor_.text_input))

    parsed = _parse_frame(frame.body())
    assert parsed["cursor"] == int(imgui.MouseCursor_.text_input)
    assert parsed["index_size"] in (2, 4)
    assert parsed["display"] == (0.0, 0.0, 640.0, 480.0)
    lists = parsed["lists"]
    assert not any(item["kept"] for item in lists)
    assert sum(item["vertices"] for item in lists) == draw_data.total_vtx_count
    assert sum(item["indices"] for item in lists) == draw_data.total_idx_count
    # Every draw command uses the font atlas texture the mirror created.
    ((kind, texture),) = (_body(m) for m in created)
    assert kind == frames.KIND_TEXTURE
    atlas_id = struct.unpack_from("<I", texture)[0]
    used = {cmd[4] for item in lists for cmd in item["commands"] if cmd[7]}
    assert used == {atlas_id}


def test_unchanged_draw_lists_are_only_referenced(context: imgui.IO) -> None:
    mirror = frames.TextureMirror()
    _render(mirror)
    _render(mirror)
    first = frames.encode_frame(imgui.get_draw_data(), 0)
    _render(mirror, "Hallo Welt, geändert")
    second = frames.encode_frame(imgui.get_draw_data(), 0)

    assert not second.same_as(first)
    parsed = _parse_frame(second.body(first.hashes))
    kept = [item for item in parsed["lists"] if item["kept"]]
    sent = [item for item in parsed["lists"] if not item["kept"]]
    # The window with the changed text travels; the unchanged one is only referenced.
    assert kept and sent
    assert {item["hash"] for item in kept} <= first.hashes
    assert len(second.body(first.hashes)) < len(second.body())
    assert second.same_as(second)


def test_texture_create_and_snapshot(context: imgui.IO) -> None:
    mirror = frames.TextureMirror()
    (message,) = _render(mirror)
    kind, body = _body(message)
    texture_id, operation, width, height, x, y, w, h = struct.unpack_from(
        "<IB3xIIIIII", body
    )
    assert kind == frames.KIND_TEXTURE
    assert operation == frames.TEX_CREATE
    assert (x, y, w, h) == (0, 0, width, height)
    assert len(body) == 32 + width * height * 4
    # Handled: no request left for the next frame.
    assert _render(mirror) == []
    # A browser connecting later gets the same texture.
    assert [_body(m) for m in mirror.snapshot()] == [(kind, body)]
    assert all(
        t.status == imgui.ImTextureStatus.ok for t in imgui.get_platform_io().textures
    )
    assert texture_id > 0


def test_new_glyphs_update_the_texture(context: imgui.IO) -> None:
    mirror = frames.TextureMirror()
    _render(mirror)
    imgui.get_io().delta_time = 1 / 60
    imgui.new_frame()
    imgui.begin("Window")
    imgui.push_font(None, 41.0)
    imgui.text("Größere Schrift")
    imgui.pop_font()
    imgui.end()
    imgui.render()
    messages = mirror.process(imgui.get_platform_io().textures)
    operations = {struct.unpack_from("<IB", _body(m)[1])[1] for m in messages}
    assert operations <= {frames.TEX_UPDATE, frames.TEX_CREATE}
    assert operations
    # The snapshot carries the updated pixels.
    (snapshot,) = mirror.snapshot()
    texture = next(iter(imgui.get_platform_io().textures))
    _, body = _body(snapshot)
    assert body[32:] == texture.get_pixels_array().tobytes()


def test_encoded_image_texture() -> None:
    mirror = frames.TextureMirror()
    texture_id, message = mirror.add_encoded(_PNG, 3, 2)
    kind, body = _body(message)
    assert kind == frames.KIND_TEXTURE
    assert struct.unpack_from("<IB3xII", body) == (
        texture_id,
        frames.TEX_ENCODED,
        3,
        2,
    )
    assert body[32:] == _PNG
    assert [_body(m) for m in mirror.snapshot()] == [(kind, body)]


def test_image_sizes() -> None:
    assert frames.png_size(_PNG) == (3, 2)
    assert frames.png_size(b"GIF89a") is None
    jpeg = (
        b"\xff\xd8"
        + b"\xff\xe0\x00\x04\x00\x00"
        + b"\xff\xc0\x00\x0b\x08\x00\x07\x00\x05\x01\x01\x11\x00"
    )
    assert web._image_size(jpeg) == (5, 7)
    assert web._image_size(b"\xff\xd8\x00") is None


# --- input, options ---------------------------------------------------------------------------


def test_keys() -> None:
    assert imgui_key("KeyA") == imgui.Key.a
    assert imgui_key("Digit3") == imgui.Key._3
    assert imgui_key("Numpad7") == imgui.Key.keypad7
    assert imgui_key("ArrowLeft") == imgui.Key.left_arrow
    assert imgui_key("F12") == imgui.Key.f12
    assert imgui_key("ControlRight") == imgui.Key.right_ctrl
    # A keyboard's Back key (e.g. Back in the Bus Diagram).
    assert imgui_key("BrowserBack") == imgui.Key.app_back
    assert imgui_key("NoSuchKey") is None


def test_web_options(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert web.web_options(["app"]) is None
    assert web.web_options(["app", "--web-files=x"]) is None
    local = web.web_options(["app", "--web"])
    assert local == web.WebOptions() and local.local
    assert web.web_options(["app", "--web=9000"]) == web.WebOptions(
        port=9000, port_given=True
    )
    secret = tmp_path / "password.txt"
    secret.write_text("from the file\n")
    options = web.web_options(
        [
            "app",
            "project.xknx",
            "--web=0.0.0.0:9001",
            "--web-cert=c.pem",
            "--web-key=k.pem",
            "--web-files=/srv/knx",
            f"--web-password-file={secret}",
            "--web-trust-proxy",
            "--web-idle=2.5",
        ]
    )
    assert options == web.WebOptions(
        "0.0.0.0",
        9001,
        "c.pem",
        "k.pem",
        "/srv/knx",
        str(secret),
        True,
        2.5,
        port_given=True,
    )
    assert options is not None and not options.local
    assert options.open_browser
    assert options.password() == "from the file"
    quiet = web.web_options(["app", "--web", "--web-no-browser"])
    assert quiet is not None and not quiet.open_browser
    monkeypatch.setenv("XKNX_WEB_PASSWORD", "from the environment")
    assert web.WebOptions(host="0.0.0.0").password() == "from the environment"


@pytest.fixture
def boxes(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The texts of the message boxes shown, on a computer with a desktop."""
    shown: list[str] = []
    monkeypatch.setattr(web.sys, "platform", "darwin")
    monkeypatch.setattr(
        "imgui_bundle.portable_file_dialogs.message",
        lambda title, text, *_: (
            shown.append(text) or SimpleNamespace(result=lambda: None)
        ),
    )
    return shown


@pytest.mark.parametrize(
    "content", ["", "\nsecond line\n", "  \n", "\ufeff", "\ufeff\nsecond line\n"]
)
@pytest.mark.parametrize("host", ["127.0.0.1", "0.0.0.0"])
def test_a_password_file_without_a_password_ends_the_start(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    boxes: list[str],
    content: str,
    host: str,
) -> None:
    # The password of the environment does not stand in for the file the user named.
    monkeypatch.setenv("XKNX_WEB_PASSWORD", "from the environment")
    secret = tmp_path / "password.txt"
    secret.write_text(content, encoding="utf-8")
    with pytest.raises(SystemExit) as ended:
        web.sign_in_password(web.WebOptions(host=host, password_file=str(secret)))
    assert ended.value.code == 2
    assert str(secret) in capsys.readouterr().err
    # Started from the desktop, nobody sees the terminal.
    (box,) = boxes
    assert str(secret) in box


@pytest.mark.parametrize("line_end", ["\n", "\r\n", ""])
def test_a_byte_order_mark_is_no_part_of_the_password(
    tmp_path: Path, line_end: str
) -> None:
    # As Windows programs write it. Spaces belong to the password.
    secret = tmp_path / "password.txt"
    secret.write_bytes(b"\xef\xbb\xbf" + f" geh\u00e4im {line_end}".encode())
    options = web.WebOptions(host="0.0.0.0", password_file=str(secret))
    assert web.sign_in_password(options) == " geh\u00e4im "


@pytest.mark.parametrize("name", ["missing.txt", "folder"])
@pytest.mark.parametrize("host", ["127.0.0.1", "0.0.0.0"])
def test_a_password_file_that_cannot_be_read_ends_the_start(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    boxes: list[str],
    name: str,
    host: str,
) -> None:
    monkeypatch.setenv("XKNX_WEB_PASSWORD", "from the environment")
    (tmp_path / "folder").mkdir()
    file = str(tmp_path / name)
    with pytest.raises(SystemExit) as ended:
        web.sign_in_password(web.WebOptions(host=host, password_file=file))
    assert ended.value.code == 2
    (line,) = capsys.readouterr().err.splitlines()
    assert file in line and "does not start" in line
    (box,) = boxes
    assert file in box


@pytest.mark.parametrize(
    "given", [["--web-password-file="], ["--web-password-file", "password.txt"]]
)
def test_a_password_file_option_without_a_file_ends_the_start(
    boxes: list[str], given: list[str]
) -> None:
    options = web.web_options(["app", "--web=0.0.0.0:8080", *given])
    assert options is not None
    with pytest.raises(SystemExit) as ended:
        web.sign_in_password(options)
    assert ended.value.code == 2
    (box,) = boxes
    assert "--web-password-file=FILE" in box


@pytest.mark.parametrize(
    ("given", "form"),
    [
        *(
            ([f"--web={address}"], "--web[=[host:]port]")
            for address in (
                "abc",
                "host:abc",
                "0.0.0.0:abc",
                "localhost",
                "99999",
                "0.0.0.0:65536",
                "-1",
                "80.5",
                "8_080",
                "²",
            )
        ),
        *(
            (["--web", f"--web-idle={minutes}"], "--web-idle=MINUTES")
            for minutes in ("abc", "10min", "2,5", "nan")
        ),
    ],
)
def test_a_port_or_an_idle_time_that_is_none_ends_the_start(
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
    boxes: list[str],
    given: list[str],
    form: str,
) -> None:
    with pytest.raises(SystemExit) as ended:
        web.web_options(["app", *given])
    assert ended.value.code == 2
    (line,) = capsys.readouterr().err.splitlines()
    assert form in line and "does not start" in line
    assert form in caplog.text
    (box,) = boxes
    assert form in box


def test_a_service_with_a_wrong_port_ends_without_a_message_box(
    boxes: list[str],
) -> None:
    # Also with the option for a service after the wrong one.
    with pytest.raises(SystemExit):
        web.web_options(["app", "--web=abc", "--web-no-browser"])
    assert boxes == []


def test_the_ends_of_the_port_range_are_taken() -> None:
    for port in (0, 1, 65535):
        options = web.web_options(["app", f"--web=0.0.0.0:{port}"])
        assert options == web.WebOptions("0.0.0.0", port, port_given=True)
    # Left empty, both are the default.
    for given in (["--web="], ["--web=127.0.0.1:"], ["--web", "--web-idle="]):
        assert web.web_options(["app", *given]) == web.WebOptions()
    # Without --web nothing is served, so nothing is refused.
    assert web.web_options(["app", "--web-idle=abc"]) is None


def test_a_service_ends_without_a_message_box(boxes: list[str]) -> None:
    options = web.WebOptions(password_file="", open_browser=False)
    with pytest.raises(SystemExit) as ended:
        web.sign_in_password(options)
    assert ended.value.code == 2
    assert boxes == []


def test_an_empty_password_variable_ends_the_start_in_the_network(
    monkeypatch: pytest.MonkeyPatch, boxes: list[str]
) -> None:
    monkeypatch.setenv("XKNX_WEB_PASSWORD", "")
    with pytest.raises(SystemExit) as ended:
        web.sign_in_password(web.WebOptions(host="0.0.0.0"))
    assert ended.value.code == 2
    assert len(boxes) == 1
    # On this computer only, or behind a proxy that signs users in, no password is needed (a
    # container template passes the variable on even when it is not filled in).
    assert web.sign_in_password(web.WebOptions()) is None
    behind = web.WebOptions(host="0.0.0.0", trust_proxy=True)
    assert web.sign_in_password(behind) is None


def test_the_network_without_a_password_is_told(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.delenv("XKNX_WEB_PASSWORD", raising=False)
    assert web.sign_in_password(web.WebOptions(host="0.0.0.0")) is None
    assert "without a password" in capsys.readouterr().err
    assert "without a password" in caplog.text
    # With one, or on this computer only, there is nothing to tell.
    secret = tmp_path / "password.txt"
    secret.write_text("secret\n")
    given = web.WebOptions(host="0.0.0.0", password_file=str(secret))
    assert web.sign_in_password(given) == "secret"
    assert web.sign_in_password(web.WebOptions()) is None
    assert capsys.readouterr().err == ""


def test_without_a_port_a_free_one_is_taken() -> None:
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        sock = web.server_socket(web.WebOptions(port=port))
        with sock:
            assert sock.getsockname()[1] != port
        # A port given is not replaced by another one.
        with pytest.raises(PortInUseError):
            web.server_socket(web.WebOptions(port=port, port_given=True))


def _binding(
    monkeypatch: pytest.MonkeyPatch, errors: dict[int, OSError], other: OSError | None
) -> list[int]:
    """Taking a port fails with its error (``other`` for the rest); the ports tried."""
    tried: list[int] = []

    def bind_port(_host: str, port: int) -> socket.socket:
        tried.append(port)
        error = errors.get(port, other)
        if error is not None:
            raise error
        return cast(socket.socket, SimpleNamespace(port=port))

    monkeypatch.setattr(web, "bind_port", bind_port)
    return tried


def test_without_a_port_another_one_replaces_one_in_use_or_not_allowed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    errors: dict[int, OSError] = {
        8080: PortNotAllowedError(8080),
        8081: PortInUseError(8081),
    }
    tried = _binding(monkeypatch, errors, None)
    sock = web.server_socket(web.WebOptions())
    assert cast(Any, sock).port == 8082
    assert tried == [8080, 8081, 8082]


def test_when_no_port_can_be_used_the_first_one_is_told(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tried = _binding(monkeypatch, {8080: PortInUseError(8080)}, PortNotAllowedError(1))
    with pytest.raises(PortInUseError) as raised:
        web.server_socket(web.WebOptions())
    assert raised.value.port == 8080
    assert tried == [*range(8080, 8100), 0]


@pytest.mark.parametrize("port_given", [True, False])
@pytest.mark.parametrize(
    "error",
    [
        AddressNotLocalError("192.0.2.7"),
        AddressNotFoundError("192.0.2.7"),
        OSError("made up"),
    ],
)
def test_a_wrong_address_is_not_tried_with_other_ports(
    monkeypatch: pytest.MonkeyPatch, error: OSError, port_given: bool
) -> None:
    tried = _binding(monkeypatch, {}, error)
    with pytest.raises(OSError) as raised:
        web.server_socket(web.WebOptions(host="192.0.2.7", port_given=port_given))
    assert raised.value is error
    assert tried == [8080]


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (
            AddressNotLocalError("192.0.2.7"),
            S.SERVER_ADDRESS_NOT_LOCAL.format(host="192.0.2.7"),
        ),
        (
            AddressNotFoundError("192.0.2.7"),
            S.SERVER_ADDRESS_NOT_FOUND.format(host="192.0.2.7"),
        ),
        (PortNotAllowedError(80), S.SERVER_PORT_NOT_ALLOWED.format(port=80)),
        (OSError("made up"), "made up"),
    ],
)
def test_the_reason_the_server_cannot_listen_is_told(
    boxes: list[str],
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    error: OSError,
    reason: str,
) -> None:
    _binding(monkeypatch, {}, error)
    monkeypatch.setattr(web, "active_hub", None)
    monkeypatch.setattr(app_dialog, "nested_content", None)
    options = web.WebOptions(
        host="192.0.2.7", port=80, files=str(tmp_path), trust_proxy=True
    )
    with pytest.raises(SystemExit) as ended:
        web.enable_web_mode(hello_imgui.RunnerParams(), options)
    assert ended.value.code == 2
    text = S.WEB_START_FAILED.format(error=reason)
    assert boxes == [text]
    assert text in capsys.readouterr().err


def test_a_port_given_in_use_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(web.sys, "platform", "linux")
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    with pytest.raises(SystemExit) as ended:
        web._cannot_listen(
            web.WebOptions(port=8080, port_given=True), PortInUseError(8080)
        )
    assert ended.value.code == 2


def test_a_port_given_in_use_shows_in_a_message_box(boxes: list[str]) -> None:
    with pytest.raises(SystemExit):
        web._cannot_listen(
            web.WebOptions(port=8080, port_given=True), PortInUseError(8080)
        )
    (box,) = boxes
    assert "8080" in box


def test_the_server_serves_on_its_socket(hub: WebHub) -> None:
    sock = web.server_socket(web.WebOptions(port=0, port_given=True))
    assert sock is not None
    port = sock.getsockname()[1]
    hub.start(sock)
    deadline = time.monotonic() + 60
    while True:
        try:
            with urllib.request.urlopen(f"http://localhost:{port}/") as reply:
                assert reply.status == 200
                break
        except OSError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.1)


@pytest.mark.playwright
def test_a_mouse_press_after_a_tap_keeps_keyboard_focus(hub: WebHub) -> None:
    with _chromium() as browser:
        page = browser.new_page(has_touch=True)
        page.goto(_serve(hub))
        wait_until(lambda: hub.size is not None)
        hub.take_input()
        page.touchscreen.tap(100, 100)
        # Safari follows the touch with mouse events without another pointer press.
        page.evaluate("""() => {
          for (const type of ["pointerdown", "pointerup"]) {
            window.addEventListener(type, e => e.stopPropagation(), {capture: true, once: true});
          }
        }""")
        page.mouse.click(100, 100)
        assert page.evaluate("document.activeElement.id") == "keys"
        page.keyboard.insert_text("a")
        events: list[dict[str, Any]] = []

        def typed() -> bool:
            events.extend(hub.take_input())
            return {"t": "text", "s": "a"} in events

        wait_until(typed)
        assert [e["p"] for e in events if e["t"] == "touch"] == ["down", "up"]
        assert {"t": "focus", "f": False} not in events


@pytest.mark.playwright
@pytest.mark.parametrize(
    ("platform", "touch_points", "patterns", "generic"),
    [
        ("iPhone", 5, "*.knxproj", True),
        ("MacIntel", 5, "*.xknx *.knxproj *.xml *.csv", True),
        ("MacIntel", 5, "*.xknx", True),
        ("MacIntel", 5, "*.xml *.csv", False),
        ("MacIntel", 0, "*.knxproj", False),
        ("Linux", 5, "*.knxproj", False),
    ],
)
def test_ios_file_picker_accepts_knx_files(
    hub: WebHub, platform: str, touch_points: int, patterns: str, generic: bool
) -> None:
    with _chromium() as browser:
        page = browser.new_page(user_agent=platform)
        page.add_init_script(f"""Object.defineProperties(navigator, {{
          platform: {{value: "{platform}"}}, maxTouchPoints: {{value: {touch_points}}},
          userActivation: {{value: {{isActive: false}}}}
        }});""")
        page.goto(_serve(hub))
        wait_until(lambda: hub.size is not None)
        dialog = WebOpenFile(hub, "Open", "", ["Files", patterns])
        hub.open_dialog(dialog)
        hub.request_pick(dialog)
        with page.expect_file_chooser() as chooser:
            page.locator("#chooser .choose").click()
        expected = patterns.replace("*", "").split()
        if generic:
            expected.append("application/octet-stream")
        assert chooser.value.element.get_attribute("accept") == ",".join(expected)


@pytest.mark.playwright
def test_fractional_iframe_uses_its_device_pixel_size(hub: WebHub) -> None:
    playwright = _playwright()
    with _chromium("--force-device-scale-factor=1.25") as browser:
        url = _serve(hub)
        page = browser.new_page(no_viewport=True)
        page.route(
            f"{url}/panel",
            lambda route: route.fulfill(
                content_type="text/html",
                body='<iframe src="/" style="position:fixed;left:17.2px;top:3.7px;'
                'width:801.4px;height:601.4px;border:0"></iframe>',
            ),
        )
        page.goto(f"{url}/panel")
        canvas = page.frame_locator("iframe").locator("#ui")
        # Measure the browser's physical content box independently of client.js.
        width, height, dpr = canvas.evaluate("""canvas => new Promise(resolve => {
          const observer = new ResizeObserver(([entry]) => {
            observer.disconnect();
            const box = entry.devicePixelContentBoxSize[0];
            resolve([box.inlineSize, box.blockSize, devicePixelRatio]);
          });
          observer.observe(canvas, { box: 'device-pixel-content-box' });
        })""")
        assert dpr == 1.25
        wait_until(lambda: hub.size == (width / dpr, height / dpr))
        assert hub.scale == dpr
        playwright.expect(canvas).to_have_attribute("width", str(width))
        playwright.expect(canvas).to_have_attribute("height", str(height))


# Loses the page's drawing context, as a browser may at any time, and keeps the means to restore it.
_LOSE_CONTEXT = """() => {
  window.lose = document.getElementById("ui").getContext("webgl2").getExtension("WEBGL_lose_context");
  window.lose.loseContext();
}"""
_RESTORE_CONTEXT = "() => window.lose.restoreContext()"


_DROP_FILE = """() => {
  const dataTransfer = new DataTransfer();
  dataTransfer.items.add(new File(["project"], "Haus.xknx"));
  window.dispatchEvent(new DragEvent("drop", { dataTransfer, cancelable: true }));
}"""


def _framed_page(
    hub: WebHub, browser: Any, url: str = "", src: str = "/"
) -> tuple[Any, Any]:
    """The page in a frame, as in Home Assistant's panel, once it controls the app."""
    url = url or _serve(hub)
    page = browser.new_page()
    page.set_default_timeout(10_000)
    page.route(
        f"{url}/panel",
        lambda route: route.fulfill(
            content_type="text/html",
            body=f'<iframe name="editor" src="{src}" style="position:fixed;inset:0;'
            'width:100%;height:100%;border:0"></iframe>',
        ),
    )
    # Wait for Playwright to emit the initial socket before callers attach page.on("websocket").
    with page.expect_websocket():
        page.goto(f"{url}/panel")
    wait_until(lambda: hub.size is not None)
    return page, page.frame(name="editor")


def _publish_picture(hub: WebHub) -> None:
    """A frame that fills the window with one colour (white where it is drawn)."""
    mirror = frames.TextureMirror()
    imgui.get_io().delta_time = 1 / 60
    imgui.new_frame()
    imgui.get_foreground_draw_list().add_rect_filled(
        imgui.ImVec2(0, 0), imgui.ImVec2(640, 480), 0xFFFFFFFF
    )
    imgui.render()
    ordered = mirror.process(imgui.get_platform_io().textures)
    hub.textures = mirror
    hub.publish(ordered, frames.encode_frame(imgui.get_draw_data(), 0))


_MIDDLE_PIXEL = """() => {
  const canvas = document.getElementById("ui"), gl = canvas.getContext("webgl2");
  const pixel = new Uint8Array(4);
  gl.readPixels(canvas.width / 2, canvas.height / 2, 1, 1, gl.RGBA, gl.UNSIGNED_BYTE, pixel);
  return [...pixel];
}"""


@pytest.mark.playwright
def test_partial_texture_update_redraws_without_a_new_frame(
    context: imgui.IO, hub: WebHub
) -> None:
    with _chromium() as browser:
        _, page = _framed_page(hub, browser)
        texture, create = hub.textures.create(8, 8, bytes([255, 0, 0, 255]) * 64)
        imgui.new_frame()
        imgui.get_foreground_draw_list().add_image(
            imgui.ImTextureRef(texture), imgui.ImVec2(0, 0), context.display_size
        )
        imgui.render()
        hub.publish([create], frames.encode_frame(imgui.get_draw_data(), 0))
        wait_until(lambda: page.evaluate(_MIDDLE_PIXEL) == [255, 0, 0, 255])
        update = hub.textures.update(
            texture, (2, 2, 5, 5), bytes([0, 255, 0, 255]) * 25
        )
        hub.publish([update], None)
        wait_until(lambda: page.evaluate(_MIDDLE_PIXEL) == [0, 255, 0, 255])
        assert page.evaluate("window.xknxWebStats.frames") == 1


@pytest.mark.playwright
def test_page_comes_back_after_losing_its_drawing_context(
    context: imgui.IO, hub: WebHub
) -> None:
    with _chromium() as browser:
        _, frame = _framed_page(hub, browser)
        _publish_picture(hub)
        wait_until(lambda: frame.evaluate(_MIDDLE_PIXEL)[:3] == [255, 255, 255])

        frame.evaluate("window.before = true")
        frame.evaluate(_LOSE_CONTEXT)
        frame.locator("#lost").wait_for(state="visible")
        assert S.WEB_DRAWING_LOST in frame.locator("#lost").inner_text()
        frame.evaluate(_RESTORE_CONTEXT)

        frame.wait_for_function("() => !window.before && window.xknxWebStats?.frames")
        wait_until(lambda: frame.evaluate(_MIDDLE_PIXEL)[:3] == [255, 255, 255])
        assert not frame.locator("#lost").is_visible()


@pytest.mark.playwright
def test_no_input_passes_while_nothing_is_drawn(hub: WebHub) -> None:
    with _chromium() as browser:
        page, frame = _framed_page(hub, browser)
        hub.open_dialog(WebOpenFile(hub, "Open", "", ["All", "*"]))
        page.mouse.move(200, 200)
        page.mouse.down()
        page.keyboard.down("a")
        taken: list[dict[str, Any]] = []

        def got(kind: str) -> bool:
            taken.extend(hub.take_input())
            return any(event["t"] == kind for event in taken)

        wait_until(lambda: got("button") and got("key"))
        taken.clear()

        frame.evaluate(_LOSE_CONTEXT)
        frame.locator("#lost").wait_for(state="visible")
        # What was held down is released ...
        wait_until(lambda: got("focus"))
        assert taken[-1] == {"t": "focus", "f": False}
        taken.clear()
        # ... and nothing done now arrives.
        page.keyboard.up("a")
        page.keyboard.press("Enter")
        page.keyboard.press("ControlOrMeta+Equal")
        page.keyboard.insert_text("text")
        page.mouse.up()
        page.mouse.click(300, 300)
        page.mouse.wheel(0, 100)
        frame.evaluate(_DROP_FILE)
        page.wait_for_timeout(300)
        assert hub.take_input() == []
        assert frame.evaluate("localStorage.getItem('xknx-zoom')") is None


@pytest.mark.playwright
def test_a_context_lost_again_and_again_ends_the_reloads(hub: WebHub) -> None:
    with _chromium() as browser:
        _, frame = _framed_page(hub, browser)
        for _ in range(3):
            frame.evaluate("window.before = true")
            frame.evaluate(_LOSE_CONTEXT)
            frame.locator("#lost").wait_for(state="visible")
            frame.evaluate(_RESTORE_CONTEXT)
            frame.wait_for_function(
                "() => !window.before && window.xknxWebStats?.events"
            )
        frame.evaluate("window.before = true")
        frame.evaluate(_LOSE_CONTEXT)
        frame.locator("#lost").wait_for(state="visible")
        frame.evaluate(_RESTORE_CONTEXT)
        frame.page.wait_for_timeout(1500)
        assert frame.evaluate("window.before")
        assert frame.locator("#lost").is_visible()

        # The user decides then.
        frame.get_by_role("button", name=S.WEB_RELOAD).click()
        frame.wait_for_function("() => !window.before && window.xknxWebStats?.events")
        assert not frame.locator("#lost").is_visible()


@pytest.mark.playwright
def test_the_page_reloads_only_once_the_server_answers(hub: WebHub) -> None:
    with _chromium() as browser:
        page, frame = _framed_page(hub, browser)
        frame.evaluate("window.before = true")
        page.route("**/favicon.png", lambda route: route.fulfill(status=502))
        frame.evaluate(_LOSE_CONTEXT)
        frame.locator("#lost").wait_for(state="visible")
        with page.expect_response("**/favicon.png"):
            frame.evaluate(_RESTORE_CONTEXT)
        page.wait_for_timeout(300)
        assert frame.evaluate("window.before")
        page.unroute("**/favicon.png")
        frame.wait_for_function("() => !window.before && window.xknxWebStats?.events")


@pytest.mark.playwright
def test_a_reload_waits_for_a_file_being_sent(hub: WebHub, tmp_path: Path) -> None:
    chosen = tmp_path / "Haus.xknx"
    chosen.write_bytes(b"project")
    with _chromium() as browser:
        page, frame = _framed_page(hub, browser)
        dialog = WebOpenFile(hub, "Open", "", ["All", "*"])
        hub.open_dialog(dialog)
        # Playwright's own calls count as a user action, after which the page opens the picker itself.
        frame.evaluate(
            "Object.defineProperty(navigator, 'userActivation', { value: { isActive: false } })"
        )
        hub.request_pick(dialog)
        frame.locator("#chooser .choose").wait_for(state="visible")
        with page.expect_file_chooser() as chooser:
            frame.locator("#chooser .choose").click()
        frame.evaluate("window.before = true")
        held: list[Any] = []
        page.route("**/upload?*", lambda route: held.append(route))
        chooser.value.set_files(chosen)
        page.wait_for_timeout(200)
        assert held
        frame.evaluate(_LOSE_CONTEXT)
        frame.locator("#lost").wait_for(state="visible")
        frame.evaluate(_RESTORE_CONTEXT)
        page.wait_for_timeout(300)
        assert frame.evaluate("window.before")
        hub.take_input()
        held[0].continue_()
        done: list[dict[str, Any]] = []

        def uploaded() -> bool:
            done.extend(e for e in hub.take_input() if e["t"] == "upload")
            return bool(done)

        wait_until(uploaded)
        assert done[-1]["state"] == "done"
        frame.wait_for_function("() => !window.before && window.xknxWebStats?.events")


def _page_behind(network: _Network, hub: WebHub, browser: Any) -> tuple[Any, Any]:
    page, frame = _framed_page(hub, browser, network.url, network.path)
    wait_until(lambda: _clicked(page, hub))
    hub.take_input()
    return page, frame


def _clicked(page: Any, hub: WebHub) -> bool:
    """Whether a click reaches the app."""
    page.mouse.click(5, 5)
    page.wait_for_timeout(50)
    return any(event["t"] == "button" for event in hub.take_input())


@pytest.mark.playwright
def test_a_silent_network_is_told_and_its_clicks_are_dropped(
    context: imgui.IO, hub: WebHub
) -> None:
    network = _Network(_serve(hub))
    with _chromium() as browser:
        page, frame = _page_behind(network, hub, browser)
        _publish_picture(hub)
        wait_until(lambda: frame.evaluate(_MIDDLE_PIXEL)[:3] == [255, 255, 255])
        page.mouse.move(100, 100)
        page.mouse.down()
        page.keyboard.down("a")
        taken: list[dict[str, Any]] = []

        def got(kind: str) -> bool:
            taken.extend(hub.take_input())
            return any(event["t"] == kind for event in taken)

        wait_until(lambda: got("button") and got("key"))
        taken.clear()

        network.silent()
        since = time.monotonic()
        status = frame.locator("#status")
        page.wait_for_timeout(200)
        # Right at the start, and once the page tells it.
        page.mouse.up()
        page.keyboard.up("a")
        page.mouse.click(300, 300)
        status.wait_for(state="visible")
        assert status.inner_text() == S.WEB_RECONNECTING
        assert time.monotonic() - since < 5.5
        page.mouse.click(310, 310)
        page.keyboard.press("Enter")
        page.wait_for_timeout(1500)
        # The app does not wait for the network to release what was held down.
        wait_until(lambda: got("focus"))
        assert taken == [{"t": "focus", "f": False}]

        network.back()
        status.wait_for(state="hidden")
        wait_until(lambda: frame.evaluate(_MIDDLE_PIXEL)[:3] == [255, 255, 255])
        page.wait_for_timeout(300)
        taken.extend(hub.take_input())
        assert not {"button", "key", "text", "move"} & {e["t"] for e in taken}
        wait_until(lambda: _clicked(page, hub))


@pytest.mark.playwright
@pytest.mark.parametrize("old_browser", [False, True])
def test_a_lost_connection_is_replaced(hub: WebHub, old_browser: bool) -> None:
    network = _Network(_serve(hub))
    with _chromium() as browser:
        context = browser.new_context()
        if old_browser:  # Chrome and Android's WebView before version 103
            context.add_init_script("delete AbortSignal.timeout")
        page, frame = _page_behind(network, hub, context)
        assert frame.evaluate("() => !AbortSignal.timeout") == old_browser
        opened: list[Any] = []
        page.on("websocket", lambda socket: opened.append(socket))
        network.silent()
        frame.locator("#status").wait_for(state="visible")
        # A question gets no answer meanwhile either: it has to be given up.
        page.wait_for_timeout(2000)
        network.back(lost=True)
        frame.locator("#status").wait_for(state="hidden", timeout=15_000)
        assert len(opened) == 1
        wait_until(lambda: _clicked(page, hub))


@pytest.mark.playwright
def test_a_long_step_of_the_editor_is_no_silence(hub: WebHub) -> None:
    # One step in C, such as a garbage collection, stops the server's thread too.
    with _chromium() as browser:
        page, frame = _framed_page(hub, browser)
        wait_until(lambda: _clicked(page, hub))
        page.wait_for_timeout(1200)
        hub.take_input()
        opened: list[Any] = []
        page.on("websocket", lambda socket: opened.append(socket))
        assert hub._loop is not None
        hub._loop.call_soon_threadsafe(time.sleep, 7)
        page.wait_for_timeout(300)
        page.mouse.click(100, 100)
        frame.locator("#status").wait_for(state="visible")
        page.mouse.click(200, 200)
        frame.locator("#status").wait_for(state="hidden")
        page.wait_for_timeout(2500)
        assert opened == []
        # The click made before the page told it is carried out, the one after it is not.
        taken = hub.take_input()
        assert [e["d"] for e in taken if e["t"] == "button"] == [True, False]
        assert {"t": "focus", "f": False} in taken
        assert _clicked(page, hub)


@pytest.mark.playwright
def test_a_page_that_stood_still_takes_nothing_for_silence(hub: WebHub) -> None:
    network = _Network(_serve(hub))
    with _chromium() as browser:
        page, frame = _page_behind(network, hub, browser)
        opened: list[Any] = []
        page.on("websocket", lambda socket: opened.append(socket))
        # As a tab in the background: no timer runs, and the last answer is old afterwards.
        network.silent()
        frame.evaluate(
            """() => { setTimeout(() => {
              const until = Date.now() + 5500;
              while (Date.now() < until);
              setTimeout(() => { window.awake = true; }, 300);
            }, 100); }"""
        )
        time.sleep(1)
        frame.wait_for_function("() => window.awake")
        network.back()
        wait_until(lambda: _clicked(page, hub))
        assert not frame.locator("#status").is_visible()
        assert opened == []


@pytest.mark.playwright
def test_an_app_that_draws_nothing_is_not_taken_for_lost(hub: WebHub) -> None:
    # Nothing takes the input or publishes a frame here, as while the app is busy.
    with _chromium() as browser:
        page, frame = _framed_page(hub, browser)
        opened: list[Any] = []
        page.on("websocket", lambda socket: opened.append(socket))
        page.wait_for_timeout(6000)
        assert not frame.locator("#status").is_visible()
        assert opened == []


@pytest.mark.playwright
@pytest.mark.parametrize("reason", ["first load", "upload"])
def test_a_slow_connection_gets_more_time(
    hub: WebHub, tmp_path: Path, reason: str
) -> None:
    network = _Network(_serve(hub))
    opened: list[Any] = []
    with _chromium() as browser:
        if reason == "first load":
            # The first answer comes after all textures, which can take long.
            receive = hub._receive
            hub._receive = lambda client, text: (
                None if "ping" in text else receive(client, text)
            )
            page, frame = _framed_page(hub, browser, network.url, network.path)
            page.on("websocket", lambda socket: opened.append(socket))
        else:
            page, frame = _page_behind(network, hub, browser)
            page.on("websocket", lambda socket: opened.append(socket))
            page.route("**/upload?*", lambda route: None)
            hub.open_dialog(WebOpenFile(hub, "Open", "", ["All", "*"]))
            page.wait_for_timeout(200)
            frame.evaluate(_DROP_FILE)
            network.silent()
        page.wait_for_timeout(6000)
        assert not frame.locator("#status").is_visible()
        assert opened == []


def test_the_browser_opens_once_the_server_listens(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opened: list[str] = []
    monkeypatch.setattr(web.webbrowser, "open", opened.append)
    with socket.socket() as listening:
        listening.bind(("127.0.0.1", 0))
        listening.listen()
        port = listening.getsockname()[1]
        web._open_when_listening(port, f"http://localhost:{port}/")
    assert opened == [f"http://localhost:{port}/"]
    # Nothing listens: no browser, after the time given.
    web._open_when_listening(port, "http://localhost:1/", timeout=0.3)
    assert len(opened) == 1


def test_only_this_computer_checks_the_name() -> None:
    # On this computer without a password: only requests to its own name (DNS rebinding).
    assert web.WebOptions().local_only(None)
    assert not web.WebOptions().local_only("secret")
    assert not web.WebOptions(trust_proxy=True).local_only(None)
    # A network address given explicitly: any name, also without a password.
    assert not web.WebOptions(host="0.0.0.0").local_only(None)


def test_a_trusted_proxy_that_is_not_named_is_told(
    capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture
) -> None:
    web.tell_open_proxy(web.WebOptions(host="0.0.0.0", trust_proxy=True), None)
    assert "--web-proxy-ip" in capsys.readouterr().err
    assert "--web-proxy-ip" in caplog.text
    # Nobody gets past the proxy, or there is a sign-in.
    named = web.WebOptions(host="0.0.0.0", trust_proxy=True, proxy_ips=("192.0.2.1",))
    web.tell_open_proxy(named, None)
    web.tell_open_proxy(web.WebOptions(trust_proxy=True), None)
    web.tell_open_proxy(web.WebOptions(host="0.0.0.0", trust_proxy=True), _PASSWORD)
    web.tell_open_proxy(web.WebOptions(host="0.0.0.0"), None)
    assert capsys.readouterr().err == ""


def test_apply_input(context: imgui.IO) -> None:
    io = context
    for event in (
        {"t": "move", "x": 12, "y": 34},
        {"t": "button", "b": 0, "d": True},
        {"t": "mods", "c": True, "s": False, "a": False, "m": False},
        {"t": "key", "code": "KeyC", "d": True},
        {"t": "text", "s": "ä"},
    ):
        web._apply(io, event)
    # ImGui spreads a click and the following keys over consecutive frames.
    for _ in range(3):
        io.delta_time = 1 / 60
        imgui.new_frame()
        imgui.end_frame()
    io.delta_time = 1 / 60
    imgui.new_frame()
    assert (io.mouse_pos.x, io.mouse_pos.y) == (12, 34)
    assert io.mouse_down[0]
    # With the macOS key behaviours ImGui maps Ctrl to Super, so the control modifier surfaces as
    # key_super there and as key_ctrl elsewhere; the app reads both, so accept either.
    assert io.key_ctrl or io.key_super
    assert imgui.is_key_down(imgui.Key.c)
    imgui.end_frame()


# --- files and dialogs ------------------------------------------------------------------------


def test_safe_and_unique_names(tmp_path: Path) -> None:
    assert safe_name("../../etc/passwd") == "passwd"
    assert safe_name(r"C:\Users\x\project.xknx") == "project.xknx"
    assert safe_name('a<b>:"c|?*.knxproj') == "a_b___c___.knxproj"
    assert safe_name("  ..  ") == "file"
    folder = FileFolder(tmp_path)
    assert folder.unique_name("p.xknx") == "p.xknx"
    (tmp_path / "p.xknx").write_bytes(b"1")
    (tmp_path / "p (2).xknx").write_bytes(b"2")
    assert folder.unique_name("p.xknx") == "p (3).xknx"
    assert {e.name for e in folder.files()} == {"p.xknx", "p (2).xknx"}


def test_zip_folder(tmp_path: Path) -> None:
    folder = tmp_path / "Store"
    (folder / "sub").mkdir(parents=True)
    (folder / "a.txt").write_text("a")
    (folder / "sub" / "b.txt").write_text("b")
    with zipfile.ZipFile(zip_folder(folder, tmp_path)) as archive:
        assert sorted(archive.namelist()) == ["Store/a.txt", "Store/sub/b.txt"]


def test_filter_pairs() -> None:
    assert filter_pairs(["Projects", "*.xknx *.knxproj", "All Files", "*"]) == [
        ("Projects", ["*.xknx", "*.knxproj"]),
        ("All Files", ["*"]),
    ]
    assert filter_pairs(None) == []


def test_open_dialog(hub: WebHub) -> None:
    (hub.files.root / "a.knxproj").write_bytes(b"x")
    dialog = WebOpenFile(hub, "Open", "", ["Projects", "*.knxproj"])
    request = dialog.event()
    assert request == {
        "t": "dialog",
        "id": dialog.id,
        "upload": True,
        "multi": False,
        "accept": ".knxproj",
    }
    assert hub.host.items == [dialog]
    assert not dialog.ready()
    dialog.answer({"ok": True, "names": ["a.knxproj", "../missing.xknx"]})
    assert dialog.ready()
    assert dialog.result() == [str(hub.files.root / "a.knxproj")]
    assert dialog.closing


def test_upload_progress_answers_the_dialog(hub: WebHub) -> None:
    (hub.files.root / "up.knxproj").write_bytes(b"x")
    dialog = WebOpenFile(hub, "Open")
    dialog.upload_event({"state": "start", "name": "up.knxproj"})
    assert not dialog.ready()
    dialog.upload_event({"state": "error", "error": "too large"})
    assert not dialog.ready()
    dialog.upload_event({"state": "done", "names": ["up.knxproj"]})
    assert dialog.ready()
    assert dialog.result() == [str(hub.files.root / "up.knxproj")]


def test_save_dialog_adds_the_extension_and_downloads(
    hub: WebHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    chosen: dict[Path, bool] = {}
    monkeypatch.setattr(
        hub, "chosen", lambda path, *, download: chosen.update({path: download})
    )
    dialog = WebSaveFile(
        hub, "Export", "C:/x/Project.knxproj", ["ETS", "*.knxproj", "All", "*"]
    )
    assert dialog.default_name == "Project.knxproj"
    dialog.answer({"ok": True, "name": "Haus", "filter": 0, "download": True})
    target = hub.files.root / "Haus.knxproj"
    assert dialog.result() == str(target)
    assert chosen == {target: True}


def test_relative_file_folder_survives_a_different_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    hub = WebHub(Path("files"))
    root = Path.cwd() / "files"
    assert hub.files.root == root
    monkeypatch.chdir(root)
    save = WebSaveFile(hub, "Save", "", ["Text", "*.txt"])
    save.answer({"ok": True, "name": "document", "download": True})
    path = Path(save.result())
    assert path == root / "document.txt"
    path.write_text("done")
    opened = WebOpenFile(hub, "Open", "")
    opened.answer({"ok": True, "names": ["document.txt"]})
    assert opened.result() == [str(path)]
    assert path in hub._ticked


def test_save_dialog_keeps_every_extension_of_its_file_type(hub: WebHub) -> None:
    filters = ["Gira Projects (.gpa, .zip)", "*.gpa *.zip"]
    for name, saved in (("edited.zip", "edited.zip"), ("edited", "edited.gpa")):
        dialog = WebSaveFile(hub, "Save", "", filters)
        dialog.answer({"ok": True, "name": name, "filter": 0, "download": False})
        assert dialog.result() == str(hub.files.root / saved)


def test_download_box_starts_unticked_when_saving_a_project(
    hub: WebHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    import editor_gui.web.dialogs as dialogs

    stored: dict[str, dict[str, Any]] = {}
    monkeypatch.setattr(
        dialogs, "load_settings", lambda name: dict(stored.get(name, {}))
    )
    monkeypatch.setattr(
        dialogs, "save_settings", lambda name, data: stored.update({name: data})
    )
    project = ["XKNX Project (*.xknx)", "*.xknx"]
    export = ["Project (*.knxproj)", "*.knxproj"]
    assert not WebSaveFile(hub, "Save XKNX Project", "", project)._download
    assert WebSaveFile(hub, "Export", "", export)._download
    # A choice that differs from the default is kept per dialog, one back to it is dropped.
    dialogs._remember_download("Save XKNX Project", True, False)
    assert WebSaveFile(hub, "Save XKNX Project", "", project)._download
    dialogs._remember_download("Save XKNX Project", False, False)
    assert stored["web"]["download_choices"] == {}
    # Choices stored before (also the untouched defaults) no longer count.
    stored["web"] = {"download": {"Save XKNX Project": True}}
    assert not WebSaveFile(hub, "Save XKNX Project", "", project)._download


def test_cancelled_dialogs(hub: WebHub) -> None:
    save = WebSaveFile(hub, "Save")
    save.answer({"ok": False})
    assert save.ready() and save.result() == ""
    opened = WebOpenFile(hub, "Open")
    opened.answer({"ok": False})
    assert opened.ready() and opened.result() == []


def test_select_folder(hub: WebHub) -> None:
    dialog = WebSelectFolder(hub, "Store")
    dialog.answer({"ok": True, "name": "ProjectStore", "download": False})
    assert Path(dialog.result()).is_dir()


def test_file_dialogs_use_the_page_in_web_mode(
    hub: WebHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(web, "active_hub", hub)
    assert isinstance(file_dialogs.open_file("Open"), WebOpenFile)
    multi = file_dialogs.open_file("Open", options=pfd.opt.multiselect)
    assert isinstance(multi, WebOpenFile) and multi.multiselect
    assert isinstance(file_dialogs.save_file("Save"), WebSaveFile)
    assert isinstance(file_dialogs.select_folder("Folder"), WebSelectFolder)


# --- server -----------------------------------------------------------------------------------


def _controls(socket: Any, expected: bool) -> None:
    """Wait until the browser is told it does (or does not) control the app."""
    _receive_until(
        socket,
        lambda m: (
            m[0] == frames.KIND_EVENT
            and _event(m).get("t") == "control"
            and _event(m)["control"] is expected
        ),
    )


def test_this_computer_needs_no_sign_in(hub: WebHub) -> None:
    with TestClient(
        hub.app(), base_url="http://localhost", follow_redirects=False
    ) as client:
        page = client.get("/")
        assert page.status_code == 200
        assert "client.js" in page.text
        # A new browser gets its own session.
        cookie = page.headers["set-cookie"].lower()
        assert "xknx_web_session=" in cookie and "httponly" in cookie
        assert "samesite=strict" in cookie
        assert "set-cookie" not in client.get("/").headers  # already has one
        assert client.get("/client.js").status_code == 200
    # Another name for this computer (a web page's own domain): refused.
    with TestClient(hub.app(), base_url="http://attacker.example") as client:
        assert client.get("/").status_code == 403
        with (
            pytest.raises(WebSocketDisconnect) as closed,
            _ws(client, {"host": "attacker.example:8080"}),
        ):
            pass
        assert closed.value.code == 4403


def test_password_sign_in(tmp_path: Path) -> None:
    hub = WebHub(tmp_path / "files", password=_PASSWORD, local_only=False)
    with TestClient(
        hub.app(), base_url="http://editor.lan", follow_redirects=False
    ) as client:
        form = client.get("/")
        assert 'name="password"' in form.text
        with (
            pytest.raises(WebSocketDisconnect) as closed,
            _ws(client) as socket,
        ):
            socket.receive_bytes()  # accepted, but nothing comes before the end
        assert closed.value.code == 4403
        wrong = client.post("/login", data={"password": "nope"})
        assert wrong.status_code == 401
        assert 'class="error"' in wrong.text
        right = client.post("/login", data={"password": _PASSWORD})
        assert right.status_code == 303
        assert "client.js" in client.get("/").text
        session = client.cookies["xknx_web_session"]
        with _browser(client, session) as socket:
            assert _event(socket.receive_bytes())["t"] == "texts"


def test_another_site_is_refused_and_does_not_count(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "_LOGIN_DELAY", 0.0)
    monkeypatch.setattr(server, "_LOGIN_ATTEMPTS", 3)
    hub = WebHub(tmp_path / "files", password=_PASSWORD, local_only=False)
    with TestClient(
        hub.app(), base_url="http://editor.lan", follow_redirects=False
    ) as client:
        for _ in range(4):
            other = client.post(
                "/login",
                data={"password": _PASSWORD},
                headers={"origin": "https://other.example"},
            )
            assert other.status_code == 403
        # Refused before its form is read (this one is not the sign-in page's).
        other = client.post(
            "/login",
            data={"password": "nope", "more": "x"},
            headers={"origin": "https://other.example"},
        )
        assert other.status_code == 403
        own = {"origin": "http://editor.lan"}
        right = client.post("/login", data={"password": _PASSWORD}, headers=own)
        assert right.status_code == 303


def test_without_a_password_nobody_signs_in(hub: WebHub) -> None:
    with TestClient(hub.app(), base_url="http://localhost") as client:
        assert client.post("/login", data={"password": ""}).status_code == 403


def _sign_in(
    hub: WebHub,
    password: str,
    address: str,
    headers: dict[str, str] | None = None,
) -> Coroutine[Any, Any, int]:
    """The status of a sign-in from ``address``, for several at once in one event loop."""

    async def post() -> int:
        transport = httpx.ASGITransport(hub.app(), client=(address, 40000))
        async with httpx.AsyncClient(
            transport=transport, base_url="http://editor.lan"
        ) as client:
            reply = await client.post(
                "/login", data={"password": password}, headers=headers
            )
            return reply.status_code

    return post()


def test_a_wrong_password_does_not_hold_up_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "_LOGIN_DELAY", 60.0)
    hub = WebHub(tmp_path / "files", password=_PASSWORD, local_only=False)

    async def run() -> None:
        wrong = asyncio.create_task(_sign_in(hub, "nope", "192.0.2.1"))
        async with asyncio.timeout(60):
            while not hub._failed_logins:
                await asyncio.sleep(0)
        right = _sign_in(hub, _PASSWORD, "192.0.2.2")
        assert await asyncio.wait_for(right, 5) == 303
        assert not wrong.done()
        wrong.cancel()

    asyncio.run(run())


def test_attempts_of_one_address_wait_for_each_other(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "_LOGIN_DELAY", 0.01)
    monkeypatch.setattr(server, "_LOGIN_ATTEMPTS", 3)
    hub = WebHub(tmp_path / "files", password=_PASSWORD, local_only=False)

    async def run() -> list[int]:
        attempts = [_sign_in(hub, "nope", "192.0.2.1") for _ in range(6)]
        results = await asyncio.gather(*attempts)
        # A locked address is told so at once.
        monkeypatch.setattr(server, "_LOGIN_DELAY", 60.0)
        again = _sign_in(hub, _PASSWORD, "192.0.2.1")
        assert await asyncio.wait_for(again, 5) == 429
        assert await _sign_in(hub, _PASSWORD, "192.0.2.2") == 303
        return results

    assert sorted(asyncio.run(run())) == [401, 401, 401, 429, 429, 429]
    assert not hub._login_queues


def test_one_address_has_one_attempt_checked_at_a_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "_LOGIN_DELAY", 60.0)
    hub = WebHub(tmp_path / "files", password=_PASSWORD, local_only=False)

    async def run() -> None:
        attempts = [
            asyncio.create_task(_sign_in(hub, "nope", "192.0.2.1")) for _ in range(4)
        ]
        await asyncio.sleep(0.3)
        assert [len(failed) for failed in hub._failed_logins.values()] == [1]
        assert not any(attempt.done() for attempt in attempts)
        for attempt in attempts:
            attempt.cancel()

    asyncio.run(run())


def test_whose_attempts_wait_for_each_other() -> None:
    network = server._login_network
    assert network("192.0.2.1") != network("192.0.2.2")
    assert network("::ffff:192.0.2.1") != network("::ffff:192.0.2.2")
    # One computer can use any address of its IPv6 network.
    assert network("2001:db8::1") == network("2001:db8::2")
    assert network("2001:db8::1") != network("2001:db8:0:1::1")
    assert network("testclient") == "testclient"


def test_behind_a_proxy_wrong_passwords_count_per_browser(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "_LOGIN_DELAY", 0.0)
    monkeypatch.setattr(server, "_LOGIN_ATTEMPTS", 2)
    proxy = "192.0.2.1"

    def results(hub: WebHub, *attempts: tuple[str, str | None]) -> list[int]:
        async def run() -> list[int]:
            return [
                await _sign_in(
                    hub,
                    password,
                    proxy,
                    None if forwarded is None else {"x-forwarded-for": forwarded},
                )
                for password, forwarded in attempts
            ]

        return asyncio.run(run())

    # The proxy adds the browser's address last, and what stands before it is the browser's own claim.
    known = WebHub(
        tmp_path / "known",
        password=_PASSWORD,
        local_only=False,
        proxy_ips=frozenset({proxy}),
    )
    assert results(
        known,
        ("nope", "198.51.100.1"),
        ("nope", "203.0.113.9, 198.51.100.1"),
        (_PASSWORD, "203.0.113.8, 198.51.100.1"),
        (_PASSWORD, "198.51.100.2"),
    ) == [401, 401, 429, 303]
    # Without an address the proxy itself counts.
    assert results(known, ("nope", None), ("nope", "unknown"), (_PASSWORD, None)) == [
        401,
        401,
        429,
    ]
    # A peer that was not named as the proxy: its header says nothing.
    unknown = WebHub(tmp_path / "unknown", password=_PASSWORD, local_only=False)
    assert results(
        unknown,
        ("nope", "198.51.100.1"),
        ("nope", "198.51.100.2"),
        (_PASSWORD, "198.51.100.3"),
    ) == [401, 401, 429]


def test_an_ipv6_network_is_locked_out_as_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "_LOGIN_DELAY", 0.0)
    monkeypatch.setattr(server, "_LOGIN_ATTEMPTS", 2)
    hub = WebHub(tmp_path / "files", password=_PASSWORD, local_only=False)

    async def run() -> None:
        assert await _sign_in(hub, "nope", "2001:db8::1") == 401
        assert await _sign_in(hub, "nope", "2001:db8::2") == 401
        assert await _sign_in(hub, _PASSWORD, "2001:db8::3") == 429
        assert await _sign_in(hub, _PASSWORD, "2001:db8:0:1::1") == 303

    asyncio.run(run())


def test_many_ipv6_networks_of_one_line_also_count_together(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "_LOGIN_DELAY", 0.0)
    monkeypatch.setattr(server, "_GROUP_ATTEMPTS", 3)
    hub = WebHub(tmp_path / "files", password=_PASSWORD, local_only=False)

    async def run() -> None:
        for n in range(3):
            assert await _sign_in(hub, "nope", f"2001:db8:0:{n}::1") == 401
        assert await _sign_in(hub, _PASSWORD, "2001:db8:0:9::1") == 429
        assert await _sign_in(hub, _PASSWORD, "2001:db8:1::1") == 303
        # IPv4 addresses have nothing in common.
        for n in range(3):
            assert await _sign_in(hub, "nope", f"192.0.2.{n}") == 401
        assert await _sign_in(hub, _PASSWORD, "192.0.2.9") == 303

    asyncio.run(run())


def _behind_proxy(
    tmp_path: Path,
) -> tuple[WebHub, Callable[[str, int], Coroutine[Any, Any, int]]]:
    """An app behind a proxy, and a sign-in there with a password from the browser with that
    number."""
    proxy = "192.0.2.1"
    hub = WebHub(
        tmp_path / "files",
        password=_PASSWORD,
        local_only=False,
        proxy_ips=frozenset({proxy}),
    )

    def sign_in(password: str, browser: int) -> Coroutine[Any, Any, int]:
        forwarded = {"x-forwarded-for": f"198.51.100.{browser}"}
        return _sign_in(hub, password, proxy, forwarded)

    return hub, sign_in


def test_wrong_passwords_through_one_proxy_also_count_together(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "_LOGIN_DELAY", 0.0)
    monkeypatch.setattr(server, "_GROUP_ATTEMPTS", 3)
    hub, sign_in = _behind_proxy(tmp_path)

    async def run() -> None:
        assert await sign_in("nope", 1) == 401
        assert await sign_in("nope", 2) == 401
        # Someone who signs in does not start the count anew.
        assert await sign_in(_PASSWORD, 3) == 303
        assert await sign_in("nope", 4) == 401
        assert await sign_in("nope", 5) == 429
        assert await sign_in(_PASSWORD, 6) == 429
        # Forgotten after the lockout time.
        monkeypatch.setattr(server, "_LOGIN_LOCKOUT", 0.0)
        assert await sign_in(_PASSWORD, 6) == 303

    asyncio.run(run())
    assert not hub._failed_logins and not hub._failed_by_group
    assert not hub._group_places


def test_only_some_attempts_through_one_proxy_run_at_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "_LOGIN_DELAY", 60.0)
    monkeypatch.setattr(server, "_GROUP_PARALLEL", 2)
    hub, sign_in = _behind_proxy(tmp_path)

    async def run() -> None:
        attempts = [asyncio.create_task(sign_in("nope", n)) for n in range(1, 6)]
        await asyncio.sleep(0.3)
        assert len(hub._failed_logins) == 2
        assert not any(attempt.done() for attempt in attempts)
        for attempt in attempts:
            attempt.cancel()

    asyncio.run(run())


def test_one_browser_behind_a_proxy_leaves_room_for_others(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "_LOGIN_DELAY", 60.0)
    monkeypatch.setattr(server, "_GROUP_PARALLEL", 2)
    hub, sign_in = _behind_proxy(tmp_path)

    async def run() -> None:
        attempts = [asyncio.create_task(sign_in("nope", 1)) for _ in range(4)]
        async with asyncio.timeout(60):
            while not hub._failed_logins:
                await asyncio.sleep(0)
        assert await asyncio.wait_for(sign_in(_PASSWORD, 2), 5) == 303
        for attempt in attempts:
            attempt.cancel()

    asyncio.run(run())


def test_wrong_passwords_lock_out_for_a_while(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "_LOGIN_DELAY", 0.0)
    monkeypatch.setattr(server, "_LOGIN_ATTEMPTS", 3)
    monkeypatch.setattr(server, "_LOGIN_LOCKOUT", 60.0)
    hub = WebHub(tmp_path / "files", password=_PASSWORD, local_only=False)
    with TestClient(
        hub.app(), base_url="http://editor.lan", follow_redirects=False
    ) as client:
        for _ in range(3):
            assert client.post("/login", data={"password": "nope"}).status_code == 401
        # Locked: even the right password is refused for now.
        locked = client.post("/login", data={"password": _PASSWORD})
        assert locked.status_code == 429
        assert S.WEB_LOGIN_LOCKED in html.unescape(locked.text)
        monkeypatch.setattr(server, "_LOGIN_LOCKOUT", 0.0)
        assert client.post("/login", data={"password": _PASSWORD}).status_code == 303


def _in_parts(content: bytes) -> Iterator[bytes]:
    """The same content sent in chunks, without its length in the request."""
    for start in range(0, len(content), 1000):
        yield content[start : start + 1000]


@pytest.mark.parametrize("send", [bytes, _in_parts])
def test_sign_in_refuses_a_form_larger_than_a_password(
    tmp_path: Path, send: Callable[[bytes], Any]
) -> None:
    hub = WebHub(tmp_path / "files", password=_PASSWORD, local_only=False)
    headers = {"content-type": "application/x-www-form-urlencoded"}
    with TestClient(
        hub.app(), base_url="http://editor.lan", follow_redirects=False
    ) as client:
        form = urlencode({"password": _PASSWORD}).encode()
        large = form + b"&more=" + b"x" * server._MAX_LOGIN_FORM
        refused = client.post("/login", content=send(large), headers=headers)
        assert refused.status_code == 413
        assert "set-cookie" not in refused.headers
        signed_in = client.post("/login", content=send(form), headers=headers)
        assert signed_in.status_code == 303


def test_sign_in_stops_reading_a_form_that_does_not_end(tmp_path: Path) -> None:
    hub = WebHub(tmp_path / "files", password=_PASSWORD, local_only=False)
    received = 0

    async def endless() -> dict[str, Any]:
        nonlocal received
        received += 1000
        assert received <= server._MAX_LOGIN_FORM + 1000
        return {"type": "http.request", "body": b"x" * 1000, "more_body": True}

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/login",
        "headers": [(b"content-type", b"application/x-www-form-urlencoded")],
        "client": ("192.0.2.1", 50000),
    }
    assert asyncio.run(hub._login(Request(scope, endless))).status_code == 413


def test_sign_in_that_breaks_off_is_no_wrong_password(tmp_path: Path) -> None:
    hub = WebHub(tmp_path / "files", password=_PASSWORD, local_only=False)

    async def gone() -> dict[str, Any]:
        return {"type": "http.disconnect"}

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/login",
        "headers": [(b"content-type", b"application/x-www-form-urlencoded")],
        "client": ("192.0.2.1", 50000),
    }
    assert asyncio.run(hub._login(Request(scope, gone))).status_code == 400
    assert not hub._failed_logins


def test_sign_in_from_another_site_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "_LOGIN_DELAY", 0.0)
    hub = WebHub(tmp_path / "files", password=_PASSWORD, local_only=False)
    with TestClient(
        hub.app(), base_url="http://editor.lan", follow_redirects=False
    ) as client:
        form = {"password": _PASSWORD}
        other = {"origin": "https://evil.example"}
        assert client.post("/login", data=form, headers=other).status_code == 403
        own = {"origin": "http://editor.lan"}
        assert client.post("/login", data=form, headers=own).status_code == 303


def test_pages_are_not_framed_by_other_sites(tmp_path: Path) -> None:
    hub = WebHub(tmp_path / "files", password=_PASSWORD, local_only=False)
    with TestClient(hub.app(), base_url="http://editor.lan") as client:
        pages = [client.get("/")]
        client.post("/login", data={"password": _PASSWORD})
        pages.append(client.get("/"))
    assert "client.js" in pages[1].text
    for page in pages:
        assert page.headers["x-frame-options"] == "SAMEORIGIN"
        assert page.headers["content-security-policy"] == "frame-ancestors 'self'"


def test_pages_show_the_app_icon(tmp_path: Path) -> None:
    hub = WebHub(tmp_path / "files", password=_PASSWORD, local_only=False)
    with TestClient(hub.app(), base_url="http://editor.lan") as client:
        # The sign-in page links it, and it is there before signing in.
        assert 'rel="icon"' in client.get("/").text
        for path in ("/favicon.png", "/favicon.ico"):
            icon = client.get(path)
            assert icon.status_code == 200
            assert icon.headers["content-type"] == "image/png"
            assert icon.content.startswith(b"\x89PNG")
        client.post("/login", data={"password": _PASSWORD})
        assert 'rel="icon"' in client.get("/").text


def test_socket_refuses_other_sites(hub: WebHub) -> None:
    with (
        TestClient(hub.app(), base_url="http://localhost") as client,
        pytest.raises(WebSocketDisconnect) as closed,
        _ws(client, {"origin": "https://evil.example"}),
    ):
        pass
    assert closed.value.code == 4403


def test_proxy_ip_restriction_answers_only_the_proxy(tmp_path: Path) -> None:
    # Behind a reverse proxy (e.g. Home Assistant Ingress at 172.30.32.2): no sign-in, but only the
    # proxy's own address is answered, so nothing else on the network reaches the passwordless app.
    hub = WebHub(
        tmp_path / "files", local_only=False, proxy_ips=frozenset({"172.30.32.2"})
    )
    with TestClient(
        hub.app(), base_url="http://ingress", client=("172.30.32.2", 40000)
    ) as client:
        assert client.get("/").status_code == 200
    # Any other peer (another add-on on the host) is refused, over HTTP and WebSocket alike.
    with TestClient(
        hub.app(), base_url="http://ingress", client=("172.30.32.9", 40000)
    ) as client:
        assert client.get("/").status_code == 403
        with (
            pytest.raises(WebSocketDisconnect) as closed,
            _ws(client, {"host": "ingress"}),
        ):
            pass
        assert closed.value.code == 4403


def _get(port: int, headers: dict[str, str]) -> int:
    """The status of ``GET /`` on the server at ``port``, once it listens."""
    request = urllib.request.Request(f"http://127.0.0.1:{port}/", headers=headers)
    deadline = time.monotonic() + 60
    while True:
        try:
            with urllib.request.urlopen(request) as reply:
                return reply.status
        except urllib.error.HTTPError as error:
            return error.code
        except OSError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.1)


@pytest.mark.parametrize(("proxy", "status"), [("127.0.0.1", 200), ("192.0.2.1", 403)])
def test_the_proxy_check_sees_the_peer_not_a_forwarded_address(
    tmp_path: Path, proxy: str, status: int
) -> None:
    # A reverse proxy in front of Home Assistant adds X-Forwarded-For with the browser's address,
    # and Home Assistant's proxy passes it on: the peer is still the proxy.
    hub = WebHub(tmp_path / "files", local_only=False, proxy_ips=frozenset({proxy}))
    sock = web.server_socket(web.WebOptions(port=0, port_given=True))
    assert sock is not None
    port = sock.getsockname()[1]
    hub.start(sock)
    assert _get(port, {"X-Forwarded-For": "192.0.2.1"}) == status


def test_socket_sends_texts_textures_and_takes_input(hub: WebHub) -> None:
    _, texture = hub.textures.add_encoded(_PNG, 3, 2)
    with (
        TestClient(hub.app(), base_url="http://localhost") as client,
        _ws(client) as socket,
    ):
        texts = _event(socket.receive_bytes())
        assert texts["t"] == "texts" and texts["texts"]["WEB_TAKE_CONTROL"]
        assert socket.receive_bytes() == texture
        control = _event(socket.receive_bytes())
        assert control == {
            "t": "control",
            "control": True,
            "browsers": 1,
            "text_input": False,
            "pinch_areas": [],
        }
        socket.send_text(json.dumps([{"t": "size", "w": 800, "h": 600, "r": 2}]))
        events: list[dict[str, object]] = []

        def came() -> bool:
            events.extend(e for e in hub.take_input() if e.get("t") != "focus")
            return bool(events)

        wait_until(came, "the size of the browser")
    assert events == [{"t": "size", "w": 800, "h": 600, "r": 2}]
    assert hub.size == (800.0, 600.0)
    assert hub.scale == 2.0
    assert hub.wake.is_set()


def _taken(hub: WebHub, message: str) -> list[dict[str, Any]]:
    """What the app gets of a page's message (without the release of a new connection)."""
    with (
        TestClient(hub.app(), base_url="http://localhost") as client,
        _ws(client) as socket,
    ):
        _controls(socket, True)
        hub.take_input()
        socket.send_text(message)
        # Answered once the message before it is through.
        socket.send_text('[{"t": "ping"}]')
        _receive_until(socket, _is_event("alive"))
        return hub.take_input()


@pytest.mark.parametrize(
    "event",
    [
        '{"t": "size", "w": -5, "h": 100}',
        '{"t": "size", "w": 800}',
        '{"t": "size", "w": 800, "h": NaN}',
        '{"t": "size", "w": 800, "h": 1e300}',
        '{"t": "size", "w": 800, "h": 600, "r": -1}',
        '{"t": "size", "w": 800, "h": 600, "r": 26}',
        '{"t": "size", "w": 800, "h": 600, "z": 0.4}',
        '{"t": "size", "w": 800, "h": 600, "z": 2.5}',
        '{"t": "size", "w": 800, "h": 600, "z": "x"}',
        '{"t": "move", "x": 1}',
        '{"t": "move", "x": null, "y": 1}',
        '{"t": "wheel", "x": "abc", "y": 1}',
        '{"t": "wheel", "x": 0, "y": Infinity}',
        '{"t": "button", "b": -1, "d": true}',
        '{"t": "button", "b": 99, "d": true}',
        '{"t": "button", "b": [], "d": true}',
        '{"t": "button", "b": 0}',
        '{"t": "key", "code": "KeyA"}',
        '{"t": "touch", "p": "down", "x": null, "y": 1}',
        '{"t": "touch", "p": "move", "x": 1, "y": 1, "ms": "x"}',
        '{"t": "pinch-wheel", "x": 1, "y": 1, "steps": null}',
        '{"t": "pinch-wheel", "steps": 1}',
        '{"t": ["move"]}',
        "{}",
    ],
)
def test_an_incomplete_event_is_left_out(hub: WebHub, event: str) -> None:
    move = {"t": "move", "x": 12.5, "y": -3}
    assert _taken(hub, f"[{event}, {json.dumps(move)}]") == [move]
    assert hub.size is None and hub.scale == 1.0 and hub.zoom == 1.0


def test_the_events_of_the_page_are_taken(hub: WebHub) -> None:
    events: list[dict[str, Any]] = [
        {"t": "size", "w": 320.5, "h": 700, "r": 0.03, "z": 0.5},
        {"t": "size", "w": 320, "h": 568, "r": 25, "z": 2},
        {"t": "size", "w": 800, "h": 600},
        {"t": "mods", "c": True, "s": False, "a": False, "m": False},
        {"t": "wheel", "x": 0, "y": -1.2},
        {"t": "button", "b": 4, "d": True},
        {"t": "leave"},
        {"t": "key", "code": "KeyA", "d": False},
        {"t": "press", "code": "KeyV", "r": False},
        {"t": "text", "s": "ä😀"},
        {"t": "clip", "text": "copied"},
        {"t": "focus", "f": True},
        {"t": "touch", "p": "down", "x": 1, "y": 2, "ms": 9e8},
        {"t": "touch", "p": "hold"},
        {"t": "pinch-wheel", "x": 1, "y": 2, "steps": -1},
        {"t": "pinch-wheel", "end": True},
        {"t": "upload", "id": 1, "state": "start", "name": "a.knxprod"},
        {"t": "blocked", "url": "https://example.org", "name": "", "show": False},
    ]
    assert _taken(hub, json.dumps(events)) == events
    assert hub.size == (800.0, 600.0) and hub.clipboard == "copied"


def test_half_a_character_is_replaced(hub: WebHub, context: imgui.IO) -> None:
    (event,) = _taken(hub, '[{"t": "text", "s": "a\\ud83d"}]')
    assert event == {"t": "text", "s": "a?"}
    web._apply(context, event)


@pytest.mark.parametrize("message", ["no JSON", "{}", "[1]", "[" * 100_000])
def test_a_message_without_events_is_ignored(hub: WebHub, message: str) -> None:
    assert _taken(hub, message) == []


def test_zoom_and_touch_keyboard_go_to_the_controlling_browser(hub: WebHub) -> None:
    with (
        TestClient(hub.app(), base_url="http://localhost") as client,
        _ws(client) as socket,
    ):
        _receive_until(socket, _is_event("control"))
        socket.send_text(
            json.dumps([{"t": "size", "w": 400, "h": 700, "r": 3, "z": 1.25}])
        )
        wait_until(lambda: hub.size is not None, "the size of the browser")
        assert hub.zoom == 1.25
        hub.set_zoom(1.5)
        zoom = _receive_until(socket, _is_event("zoom"))[-1]
        assert _event(zoom) == {"t": "zoom", "z": 1.5}
        hub.set_text_input(True, (10, 20, 18))
        typing = _receive_until(socket, _is_event("text-input"))[-1]
        assert _event(typing) == {
            "t": "text-input",
            "on": True,
            "caret": [10, 20, 18],
            "numeric": False,
        }


def test_input_held_up_on_the_way_is_dropped(hub: WebHub) -> None:
    client = TestClient(hub.app(), base_url="http://localhost")
    with (
        _browser(client, "first") as first,
        _browser(client, "second") as second,
    ):
        _controls(first, True)
        _controls(second, False)
        hub.take_input()

        def answer() -> float:
            first.send_text('[{"t":"ping"}]')
            return _event(_receive_until(first, _is_event("alive"))[-1])["at"]

        at = answer()
        click = {"t": "button", "b": 0, "d": True}
        size = {"t": "size", "w": 300, "h": 200}
        first.send_text(json.dumps([{"t": "seen", "at": at}, click]))
        answer()
        assert hub.take_input() == [click]

        first.send_text(json.dumps([{"t": "seen", "at": at - 5}, click, size]))
        answer()
        # The lift of a button may be among what is dropped.
        assert hub.take_input() == [{"t": "focus", "f": False}, size]

        # A time that is none is ignored, as other malformed input.
        for broken in ({}, {"at": None}, {"at": "x"}, {"at": [1]}, {"at": 10**400}):
            first.send_text(json.dumps([{"t": "seen", **broken}, click]))
            answer()
            assert hub.take_input() == [click]

        # Nor does another browser take over long after the click.
        take = {"t": "take"}
        second.send_text(json.dumps([{"t": "seen", "at": at - 5}, take]))
        second.send_text('[{"t":"ping"}]')
        _receive_until(second, _is_event("alive"))
        answer()
        assert hub.take_input() == []
        second.send_text(json.dumps([{"t": "seen", "at": at}, take]))
        _controls(second, True)


def test_the_clock_stands_while_the_server_cannot_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seconds = 100.0
    monkeypatch.setattr(server.time, "monotonic", lambda: seconds)
    clock = server._Clock()
    seconds += 0.5
    assert clock.now() == 0.5
    seconds += 30  # one long step in C
    assert clock.now() == 1.5
    seconds += 0.5
    assert clock.now() == 2.0


def test_a_question_of_the_page_is_no_input(hub: WebHub) -> None:
    client = TestClient(hub.app(), base_url="http://localhost")
    with _browser(client, "mine") as page:
        _controls(page, True)
        hub.wake.clear()
        before = hub.last_input, hub._controller_active
        page.send_text('[{"t":"ping"}]')
        _receive_until(page, _is_event("alive"))
        assert (hub.last_input, hub._controller_active) == before
        assert not hub.wake.is_set()


def test_a_silent_browser_holds_nothing_down(
    hub: WebHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "_SILENT_SECONDS", 0.2)
    client = TestClient(hub.app(), base_url="http://localhost")
    with _browser(client, "mine") as page:
        _controls(page, True)
        hub.take_input()
        page.send_text('[{"t":"key","code":"Backspace","d":true}]')
        taken: list[dict[str, Any]] = []

        def released() -> bool:
            taken.extend(hub.take_input())
            return {"t": "focus", "f": False} in taken

        wait_until(released)
        assert [event["t"] for event in taken] == ["key", "focus"]


def test_input_put_back_comes_first(hub: WebHub) -> None:
    hub.put_back([{"t": "c"}])
    hub.put_back([{"t": "a"}, {"t": "b"}])
    assert [e["t"] for e in hub.take_input()] == ["a", "b", "c"]


def test_frames_send_only_new_draw_lists(hub: WebHub) -> None:
    header = struct.pack("<BBHffffI", 1, 2, 0, 0, 0, 100, 100, 2)
    a, b, c = (frames._LIST_HEADER.pack(0, 0, 0) for _ in range(3))
    first = frames.Frame(
        header, (frames.DrawList(b"A" * 8, a), frames.DrawList(b"B" * 8, b))
    )
    second = frames.Frame(
        header, (frames.DrawList(b"A" * 8, a), frames.DrawList(b"C" * 8, c))
    )
    with (
        TestClient(hub.app(), base_url="http://localhost") as client,
        _ws(client) as socket,
    ):
        _receive_until(socket, _is_event("control"))
        hub.publish([], first)
        one = _receive_until(socket, lambda m: m[0] == frames.KIND_FRAME)[-1]
        hub.publish([], second)
        two = _receive_until(socket, lambda m: m[0] == frames.KIND_FRAME)[-1]
    kinds_one = [(i["kept"], i["hash"]) for i in _parse_frame(_body(one)[1])["lists"]]
    kinds_two = [(i["kept"], i["hash"]) for i in _parse_frame(_body(two)[1])["lists"]]
    assert kinds_one == [(False, b"A" * 8), (False, b"B" * 8)]
    assert kinds_two == [(True, b"A" * 8), (False, b"C" * 8)]


def _browser(client: TestClient, session: str) -> Any:
    """A WebSocket of the browser with this session cookie."""
    return _ws(client, {"cookie": f"xknx_web_session={session}"})


def test_copied_log_reaches_only_the_controlling_browser(hub: WebHub) -> None:
    text = "14:26:09 WARNING [xknx] CEMI Frame failed to parse\nGeräte: äöü\n" * 1000
    with (
        TestClient(hub.app(), base_url="http://localhost") as client,
        _browser(client, "controller") as controller,
        _browser(client, "viewer") as viewer,
    ):
        _controls(controller, True)
        _controls(viewer, False)
        hub.publish_clipboard(text)
        copied = _receive_until(controller, lambda m: m[0] == frames.KIND_CLIPBOARD)[-1]
        assert _body(copied) == (frames.KIND_CLIPBOARD, text.encode("utf-8"))
        assert hub.clipboard == text
        # A later control event marks the end of the viewer's earlier messages.
        viewer.send_text(json.dumps([{"t": "take"}]))
        messages = _receive_until(viewer, _is_event("control"))
        assert not any(m[0] == frames.KIND_CLIPBOARD for m in messages)
        assert _event(messages[-1])["control"] is True


def test_empty_clipboard_is_delivered(hub: WebHub) -> None:
    with (
        TestClient(hub.app(), base_url="http://localhost") as client,
        _ws(client) as socket,
    ):
        _controls(socket, True)
        hub.clipboard = "previous text"
        hub.publish_clipboard("")
        copied = _receive_until(socket, lambda m: m[0] == frames.KIND_CLIPBOARD)[-1]
        assert _body(copied) == (frames.KIND_CLIPBOARD, b"")
        assert hub.clipboard == ""


def test_one_browser_controls(hub: WebHub) -> None:
    with (
        TestClient(hub.app(), base_url="http://localhost") as client,
        _browser(client, "first") as first,
    ):
        _controls(first, True)
        first.send_text(json.dumps([{"t": "move", "x": 1, "y": 1}]))  # active
        with _browser(client, "second") as second:
            _controls(second, False)
            # A watching browser's input is ignored ...
            second.send_text(json.dumps([{"t": "text", "s": "x"}]))
            time.sleep(0.2)
            assert all(e.get("t") != "text" for e in hub.take_input())
            # ... until it takes over; the other one then watches.
            second.send_text(json.dumps([{"t": "take"}]))
            _controls(second, True)
            _controls(first, False)


def test_a_reload_keeps_control(hub: WebHub) -> None:
    with TestClient(hub.app(), base_url="http://localhost") as client:
        with _browser(client, "mine") as first:
            _controls(first, True)
        with _browser(client, "other") as other:
            # Right after the controlling browser left: it may come back (a reload).
            _controls(other, False)
            with _browser(client, "mine") as again:
                _controls(again, True)


def test_an_inactive_browser_loses_control(tmp_path: Path) -> None:
    hub = WebHub(tmp_path / "files", idle_seconds=0.2)
    with (
        TestClient(hub.app(), base_url="http://localhost") as client,
        _browser(client, "idle") as idle,
    ):
        _controls(idle, True)
        time.sleep(0.4)
        with _browser(client, "new") as new:
            _controls(new, True)
            _controls(idle, False)


def test_control_passes_on_when_the_browser_does_not_return(
    hub: WebHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "_RETURN_SECONDS", 0.2)
    with (
        TestClient(hub.app(), base_url="http://localhost") as client,
        contextlib.ExitStack() as stack,
    ):
        controlling = stack.enter_context(_browser(client, "controlling"))
        _controls(controlling, True)
        controlling.send_text(json.dumps([{"t": "move", "x": 1, "y": 1}]))
        watching = stack.enter_context(_browser(client, "watching"))
        _controls(watching, False)
        controlling.close()
        _controls(watching, True)  # not back within the moment a reload takes


def test_upload_needs_an_open_dialog(hub: WebHub) -> None:
    with TestClient(hub.app(), base_url="http://localhost") as client:
        client.get("/")
        refused = client.post("/upload?dialog=999&name=a.knxproj", content=b"data")
        assert refused.status_code == 409
        dialog = WebOpenFile(hub, "Open")
        stored = client.post(
            f"/upload?dialog={dialog.id}&name=../a.knxproj", content=b"data"
        )
        assert stored.status_code == 200
        assert stored.json() == {"name": "a.knxproj", "size": 4}
        assert (hub.files.root / "a.knxproj").read_bytes() == b"data"
        again = client.post(f"/upload?dialog={dialog.id}&name=a.knxproj", content=b"2")
        assert again.json()["name"] == "a (2).knxproj"
        foreign = client.post(
            f"/upload?dialog={dialog.id}&name=b.knxproj",
            content=b"x",
            headers={"origin": "https://evil.example"},
        )
        assert foreign.status_code == 403


def test_downloads_only_offered_files(hub: WebHub, tmp_path: Path) -> None:
    report = tmp_path / "labels.html"
    report.write_text("<p>labels</p>")
    with (
        TestClient(hub.app(), base_url="http://localhost") as client,
        _ws(client) as socket,
    ):
        _receive_until(socket, _is_event("control"))
        hub.offer_file(report, show=True)
        shown_event = _event(_receive_until(socket, _is_event("open"))[-1])
        assert shown_event["show"] and shown_event["name"] == "labels.html"
        assert shown_event["url"].endswith("?show=1")
        client.get("/")
        shown = client.get(f"/{shown_event['url']}")
        assert shown.status_code == 200 and shown.text == "<p>labels</p>"
        assert "inline" in shown.headers["content-disposition"]
        assert client.get("/files/1-unknown/x.html").status_code == 404
        hub.offer_file(report, download=True)
        fetch = _event(_receive_until(socket, _is_event("download"))[-1])
        assert fetch["name"] == "labels.html"
        assert (
            "attachment"
            in client.get(f"/{fetch['url']}").headers["content-disposition"]
        )
        hub.open_url("https://example.com/manual.pdf")
        assert _event(_receive_until(socket, _is_event("open"))[-1])["url"] == (
            "https://example.com/manual.pdf"
        )
    hub.show_folder(tmp_path)
    (notice,) = hub.host.items
    assert isinstance(notice, FolderNotice)
    # The hub's own file folder is in there too, as a folder.
    assert [e.name for e in notice.entries] == ["files", "labels.html"]


def test_folder_notice_goes_into_subfolders(hub: WebHub, tmp_path: Path) -> None:
    root = tmp_path / "cache"
    (root / "product-data").mkdir(parents=True)
    (root / "product-data" / "a.pkl").write_bytes(b"x")
    (root / "docs").mkdir()
    (root / "index.json").write_text("{}")
    notice = FolderNotice(hub, root)
    # Folders first, by name, then the files; nothing above the folder shown first.
    assert [(e.name, e.folder) for e in notice.entries] == [
        ("docs", True),
        ("product-data", True),
        ("index.json", False),
    ]
    notice.open(notice.entries[1])
    assert notice.folder == root / "product-data"
    assert [(e.name, e.folder) for e in notice.entries] == [
        ("..", True),
        ("a.pkl", False),
    ]
    notice.open(notice.entries[0])
    assert notice.folder == root
    assert notice.entries[0].name == "docs"


def test_dialog_goes_to_the_controlling_browser(hub: WebHub) -> None:
    with (
        TestClient(hub.app(), base_url="http://localhost") as client,
        _ws(client) as socket,
    ):
        _receive_until(socket, _is_event("control"))
        dialog = WebSaveFile(hub, "Save", "p.xknx", ["XKNX", "*.xknx"])
        request = _event(_receive_until(socket, _is_event("dialog"))[-1])
        assert request["id"] == dialog.id and request["upload"] is False
        dialog.answer({"ok": False})
        closed = _event(_receive_until(socket, _is_event("dialog-close"))[-1])
        assert closed["id"] == dialog.id
        assert dialog.ready()


def test_page_actions_are_sent_when_they_change(hub: WebHub) -> None:
    with (
        TestClient(hub.app(), base_url="http://localhost") as client,
        _ws(client) as socket,
    ):
        _receive_until(socket, _is_event("control"))
        action = {"kind": "download", "url": "files/1/a", "name": "a"}
        hub.page_action("folder-1:a", (10, 20, 30, 40), action)
        hub.page_action("folder-1:a", (10, 20, 30, 40), action)  # unchanged: not sent
        hub.page_action("folder-1:a", (10, 25, 30, 40), action)
        first = _event(_receive_until(socket, _is_event("area"))[-1])
        moved = _event(_receive_until(socket, _is_event("area"))[-1])
        assert (first["y"], moved["y"]) == (20, 25)
        assert first["action"] == action
        hub.clear_actions("folder-1:")
        cleared = _event(_receive_until(socket, _is_event("area-clear"))[-1])
        assert cleared == {"t": "area-clear", "prefix": "folder-1:"}


def test_safari_gets_a_download_notice(hub: WebHub, tmp_path: Path) -> None:
    exported = tmp_path / "p.knxproj"
    exported.write_bytes(b"x")
    notes: list[str] = []
    hub.notify = notes.append
    hub.offer_file(exported, download=True)
    hub.show_later()
    assert hub.host.items == []  # the browser downloads by itself
    hub.auto_download = False
    hub.offer_file(exported, download=True)
    hub.show_later()
    (notice,) = hub.host.items
    assert isinstance(notice, DownloadNotice) and notice.name == "p.knxproj"
    assert len(notes) == 2 and "p.knxproj" in notes[0]


def _frame(draw: Callable[[], None]) -> None:
    io = imgui.get_io()
    io.delta_time = 1 / 60
    imgui.new_frame()
    draw()
    imgui.render()
    for texture in imgui.get_platform_io().textures:
        if texture.status != imgui.ImTextureStatus.ok:
            texture.set_tex_id(1)
            texture.set_status(imgui.ImTextureStatus.ok)


def test_web_dialog_opens_inside_an_open_app_dialog(
    context: imgui.IO, hub: WebHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app_dialog, "nested_content", hub.host.draw)
    dialog = WebOpenFile(hub, "Open")
    seen: list[bool] = []

    def app_window() -> None:
        imgui.open_popup("App Dialog")
        if app_dialog.begin_dialog("App Dialog", width=400.0):
            imgui.text("asks for a file")
            seen.append(imgui.is_popup_open(dialog.popup_id))
            app_dialog.end_dialog()  # the web dialog is drawn in here
        hub.host.draw()  # after the app's windows: already drawn this frame

    for _ in range(3):
        _frame(app_window)
    # From the second frame on the web dialog is open one level above the app's dialog.
    assert seen[1:] == [True, True]
    dialog.answer({"ok": False})
    for _ in range(2):
        _frame(app_window)
    assert hub.host.items == []
    assert seen[-1] is False


def test_web_dialog_goes_on_when_the_app_dialog_around_it_closes(
    context: imgui.IO, hub: WebHub, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(app_dialog, "nested_content", hub.host.draw)
    dialog = WebOpenFile(hub, "Open")
    closing = False

    def app_window() -> None:
        if not closing:
            imgui.open_popup("App Dialog")
        if app_dialog.begin_dialog("App Dialog", width=400.0):
            if closing:
                imgui.close_current_popup()
            app_dialog.end_dialog()
        hub.host.draw()

    for _ in range(3):
        _frame(app_window)
    closing = True
    for _ in range(3):
        _frame(app_window)
    # The only popup, and one with a window: nothing invisible keeps others from opening.
    (popup,) = imgui.get_current_context().open_popup_stack
    assert popup.window is not None
    assert hub.host.items == [dialog]


def test_web_dialog_opens_on_its_own(context: imgui.IO, hub: WebHub) -> None:
    dialog = WebSaveFile(hub, "Save", "p.xknx", ["XKNX", "*.xknx"])
    shown: list[bool] = []

    def windows() -> None:
        hub.host.draw()
        shown.append(imgui.is_popup_open(dialog.popup_id))

    for _ in range(3):
        _frame(windows)
    assert shown[-1]
    dialog.answer({"ok": True, "name": "q", "filter": 0, "download": False})
    _frame(windows)
    assert hub.host.items == []
    assert dialog.result() == str(hub.files.root / "q.xknx")


def test_glyphs_snap_to_whole_pixels_at_fractional_scales() -> None:
    def vertex(x: float, y: float, u: float, v: float) -> bytes:
        return struct.pack("<ffffI", x, y, u, v, 0xFFFFFFFF)

    white = (0.01, 0.01)
    glyph = [
        (10.2, 3, 0.2, 0.2),
        (17.2, 3, 0.3, 0.2),
        (17.2, 15, 0.3, 0.4),
        (10.2, 15, 0.2, 0.4),
    ]
    shape = [(0, 3, *white), (5, 3, *white), (5, 9, *white)]
    data = b"".join(vertex(*v) for v in shape + glyph)
    snapped = frames.snap_to_pixels(data, 1.25)
    values = [struct.unpack_from("<ffffI", snapped, i * 20) for i in range(7)]
    # The shape stays; the glyph's top 3 * 1.25 = 3.75 px moves to 4 px, its height kept.
    assert [v[1] for v in values[:3]] == [3, 3, 9]
    tops = [v[1] * 1.25 for v in values[3:]]
    assert tops[:2] == pytest.approx([4.0, 4.0])
    assert values[5][1] - values[3][1] == pytest.approx(12.0)
    # Its left 10.2 * 1.25 = 12.75 px moves to 13 px, its width kept.
    assert values[3][0] * 1.25 == pytest.approx(13.0)
    assert values[4][0] - values[3][0] == pytest.approx(7.0)
    # Nothing textured: unchanged.
    assert frames.snap_to_pixels(b"".join(vertex(*v) for v in shape), 1.25) == (
        b"".join(vertex(*v) for v in shape)
    )


def test_the_browser_runs_without_a_window_and_with_its_own_touch_gestures() -> None:
    """The touch input arrives already turned into mouse input: Hello ImGui's own gestures,
    which would act on it a second time, are off."""
    params = hello_imgui.RunnerParams()
    assert params.touch_config.scroll_mode == imgui_touch.ScrollMode_.auto
    web.windowless(params)
    assert params.platform_backend_type == hello_imgui.PlatformBackendType.null
    assert params.renderer_backend_type == hello_imgui.RendererBackendType.null
    touch = params.touch_config
    assert touch.scroll_mode == imgui_touch.ScrollMode_.disabled
    assert not touch.long_press_is_right_click
    assert not touch.thin_scrollbars
    assert not touch.pinch_scales_font


def test_lines_and_corners_from_the_texture_stay_in_place() -> None:
    """Anti-aliased lines and rounded corners are drawn from the texture too, but take no height
    of it (or no width): they stay, and a glyph after a strip of any length still snaps."""

    def vertex(x: float, y: float, u: float, v: float) -> bytes:
        return struct.pack("<ffffI", x, y, u, v, 0xFFFFFFFF)

    # A horizontal line (top and bottom edge, along it), and a rounded rectangle's top row.
    line = [(10.2, 2.2, 0.48, 0.26), (10.2, 4.2, 0.5, 0.26)]
    line += [(50.2, 2.2, 0.48, 0.26), (50.2, 4.2, 0.5, 0.26)]
    corners = [(10.2, 5.2, 0.58, 0.01), (15.2, 5.2, 0.59, 0.01)]
    corners += [(45.2, 5.2, 0.59, 0.01), (50.2, 5.2, 0.58, 0.01)]
    # A strip of three vertices: the glyph after it starts off the grid of four.
    strip = [(1.1, 1.1, 0.48, 0.26), (2.1, 1.1, 0.5, 0.26), (3.1, 2.1, 0.48, 0.26)]
    glyph = [
        (10.2, 3, 0.2, 0.2),
        (17.2, 3, 0.3, 0.2),
        (17.2, 15, 0.3, 0.4),
        (10.2, 15, 0.2, 0.4),
    ]
    kept = line + corners + strip
    data = b"".join(vertex(*v) for v in kept + glyph)
    snapped = frames.snap_to_pixels(data, 1.25)
    assert snapped[: len(kept) * 20] == data[: len(kept) * 20]
    left, top = struct.unpack_from("<ff", snapped, len(kept) * 20)
    assert (left * 1.25, top * 1.25) == pytest.approx((13.0, 4.0))


def test_frames_nobody_sees_come_now_and_then() -> None:
    period = web.frame_period
    # The user acts: the full rate; a browser looks on: the idle rate.
    assert period(active=True, connected=True, fps=6.0, idle_fps=6.0) == 1 / 60
    assert period(active=False, connected=True, fps=6.0, idle_fps=6.0) == 1 / 6
    # No browser: a frame now and then only, unless a task shows its progress.
    assert period(active=False, connected=False, fps=6.0, idle_fps=6.0) == 2.0
    assert period(active=False, connected=False, fps=30.0, idle_fps=6.0) == 1 / 30
    # A progress dialog in the browser view: twice a second, as its animations move.
    assert period(active=False, connected=True, fps=2.0, idle_fps=6.0) == 0.5
    assert period(active=False, connected=False, fps=2.0, idle_fps=6.0) == 2.0
    # Idle frames that stopped changing: one a second; not while a task shows progress.
    assert (
        period(active=False, connected=True, fps=6.0, idle_fps=6.0, unchanged=1.0)
        == 1 / 6
    )
    assert (
        period(active=False, connected=True, fps=6.0, idle_fps=6.0, unchanged=3.0)
        == 1.0
    )
    assert (
        period(active=False, connected=True, fps=30.0, idle_fps=6.0, unchanged=3.0)
        == 1 / 30
    )
    assert (
        period(active=True, connected=True, fps=6.0, idle_fps=6.0, unchanged=3.0)
        == 1 / 60
    )


def test_work_for_the_main_thread_starts_a_frame(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import threading

    from xknxeditor.app.concurrency import MainThreadExecutor

    wake = threading.Event()
    monkeypatch.setattr(web, "active_hub", SimpleNamespace(wake=wake))
    executor = MainThreadExecutor(wake=web.wake_frame)
    future = executor.request(lambda: 42)
    # The frame loop waiting for the next frame wakes at once, and runs the work.
    assert wake.is_set()
    executor.drain()
    assert future.result(timeout=60) == 42
    # Outside the browser view there is nothing to wake.
    monkeypatch.setattr(web, "active_hub", None)
    web.wake_frame()
