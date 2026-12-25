"""Shortcuts in the browser view, from the page's keyboard events to ImGui: ``client.js`` runs in
Node on a stand-in page, and what it sends goes into a real ImGui context, frame by frame. On a Mac
the browser reports no keyup of a key released while Cmd is held."""

from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui import web

_CLIENT = Path(web.__file__).parent / "static" / "client.js"
_NODE = shutil.which("node")
needs_node = pytest.mark.skipif(_NODE is None, reason="Node.js is not installed")

# Runs client.js with the text field's listeners kept, and prints what it sends after each event.
_PAGE = r"""
const fs = require("fs"), zlib = require("zlib");
// client.js only logs an error in a message from the app: end with it instead of waiting on.
console.error = (error) => { throw error; };
const [client, platform, textInput, events] = JSON.parse(fs.readFileSync(0, "utf8"));
const anything = new Proxy(function () {}, {
  get: (_, name) => name === Symbol.toPrimitive ? () => 1 : name === Symbol.iterator ? undefined : anything,
  apply: () => anything, construct: () => anything, set: () => true,
});
const listeners = {};
const keys = { value: "", style: {}, setSelectionRange() {}, setAttribute() {}, focus() {}, blur() {},
  addEventListener: (type, listener) => (listeners[type] ??= []).push(listener) };
const list = { querySelectorAll: () => [] };
const element = (id) => id === "keys" ? keys : new Proxy(list, {
  get: (target, name) => target[name] ?? (name === "hidden" ? true : anything), set: () => true });
const document = { getElementById: element, createElement: () => anything, hasFocus: () => true,
  addEventListener() {}, body: anything, documentElement: anything, activeElement: keys };
const window = { addEventListener() {}, devicePixelRatio: 1 };
const location = { href: "http://localhost/", protocol: "http:", search: "" };
let socket, sent = [];
class WebSocket {
  static OPEN = 1;
  readyState = 1;
  constructor() { socket = this; }
  send(text) { sent.push(...JSON.parse(text)); }
}
class ResizeObserver { observe() {} }
class ResizeObserverEntry {}
new Function("document", "window", "navigator", "location", "WebSocket", "ResizeObserver",
  "ResizeObserverEntry", "localStorage", "requestAnimationFrame", fs.readFileSync(client, "utf8"))(
  document, window, { platform, userAgent: "" }, location, WebSocket, ResizeObserver,
  ResizeObserverEntry, { getItem: () => null, setItem() {} }, () => 0);
const pause = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
(async () => {
  const control = zlib.deflateSync(JSON.stringify(
    { t: "control", control: true, text_input: textInput }));
  socket.onmessage({ data: new Uint8Array([4, ...control]).buffer });
  while (!sent.some((event) => event.t === "focus")) await pause(1);
  const result = [];
  for (const { type, ...init } of events) {
    sent = [];
    const event = { isComposing: false, repeat: false, metaKey: false, ctrlKey: false, shiftKey: false,
      altKey: false, prevented: false, preventDefault() { this.prevented = true; }, ...init };
    for (const listener of listeners[type]) listener(event);
    await pause(2);
    result.push({ sent, prevented: event.prevented });
  }
  // The page's timers would keep Node running.
  process.stdout.write(JSON.stringify(result), () => process.exit());
})();
"""

_MODIFIERS = {
    "MetaLeft": ("Meta", "metaKey"),
    "ControlLeft": ("Control", "ctrlKey"),
    "ShiftLeft": ("Shift", "shiftKey"),
    "AltLeft": ("Alt", "altKey"),
}

# What the keys of a layout are labelled, where that differs from the US layout (by position).
_QWERTZ = {"KeyY": "z", "KeyZ": "y"}
_AZERTY = {
    "KeyQ": "a",
    "KeyA": "q",
    "KeyW": "z",
    "KeyZ": "w",
    "KeyM": ",",
    "Semicolon": "m",
}
_DVORAK = {"KeyI": "c", "KeyB": "x", "Period": "v", "Slash": "z", "KeyC": "j"}
_RUSSIAN = {"KeyZ": "я", "KeyY": "н", "KeyC": "с", "KeyX": "ч", "KeyV": "м"}  # noqa: RUF001
_GREEK = {"KeyZ": "ζ", "KeyY": "υ", "KeyC": "ψ", "KeyX": "χ", "KeyV": "ω"}  # noqa: RUF001

# When (in ms), what happens to a key: "down", "up" or "repeat" (reported by the browser).
type _Step = tuple[int, str, str]


def _dom_events(
    steps: list[_Step], *, mac: bool, layout: dict[str, str] | None = None
) -> list[dict[str, Any]]:
    """What a browser reports: on a Mac no keyup while Cmd is held, but for the modifiers."""
    held: set[str] = set()
    events: list[dict[str, Any]] = []
    for at, what, code in steps:
        if code in _MODIFIERS:
            key, flag = _MODIFIERS[code]
            held.add(flag) if what == "down" else held.discard(flag)
        else:
            key = code.removeprefix("Key").lower() if code.startswith("Key") else code
            key = (layout or {}).get(code, key)
            if "shiftKey" in held and len(key) == 1:
                key = key.upper()
            if mac and what == "up" and "metaKey" in held:
                continue
        event: dict[str, Any] = {
            "at": at,
            "type": "keyup" if what == "up" else "keydown",
            "code": code,
            "key": key,
            "repeat": what == "repeat",
        }
        events.append(event | dict.fromkeys(held, True))
    return events


def _run_page(
    events: list[dict[str, Any]], *, mac: bool, text_input: bool = False
) -> list[dict[str, Any]]:
    """What the page sends after each event. ``text_input``: a text field of the app is in use."""
    assert _NODE is not None
    done = subprocess.run(
        [_NODE, "-e", _PAGE],
        input=json.dumps(
            [str(_CLIENT), "MacIntel" if mac else "Win32", text_input, events]
        ),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@pytest.fixture
def io() -> Iterator[imgui.IO]:
    context = imgui.create_context()
    io = imgui.get_io()
    io.set_ini_filename("")
    io.display_size = imgui.ImVec2(640, 480)
    io.backend_flags |= imgui.BackendFlags_.renderer_has_textures
    io.config_mac_osx_behaviors = False  # as in the browser view
    yield io
    imgui.destroy_context(context)


def _presses(
    io: imgui.IO,
    messages: list[tuple[int, dict[str, Any]]],
    *,
    until: int,
    frame_ms: int = 16,
) -> list[tuple[str, int]]:
    """Play the page's messages. Returns the Ctrl shortcuts the app sees (repeats included, as for
    Undo), each with the time of its frame. No key may stay down."""
    keys = {
        f"Key{letter.upper()}": getattr(imgui.Key, letter)
        for letter in "abcdefghijklmnopqrstuvwxyz"
    }
    keys["ArrowLeft"] = imgui.Key.left_arrow
    keys["Comma"] = imgui.Key.comma
    seen: list[tuple[str, int]] = []
    waiting = list(messages)
    for now in range(0, until, frame_ms):
        while waiting and waiting[0][0] <= now:
            web._apply(io, waiting.pop(0)[1])  # pyright: ignore[reportPrivateUsage]
        io.delta_time = frame_ms / 1000
        imgui.new_frame()
        if io.key_ctrl:
            seen += [(name, now) for name, k in keys.items() if imgui.is_key_pressed(k)]
        imgui.end_frame()
    assert not waiting
    assert not [name for name, k in keys.items() if imgui.is_key_down(k)]
    return seen


def _messages(
    events: list[dict[str, Any]], *, mac: bool = True
) -> list[tuple[int, dict[str, Any]]]:
    return [
        (event["at"], message)
        for event, answer in zip(events, _run_page(events, mac=mac), strict=True)
        for message in answer["sent"]
    ]


def _play(
    io: imgui.IO,
    steps: list[_Step],
    *,
    mac: bool,
    layout: dict[str, str] | None = None,
) -> list[str]:
    messages = _messages(_dom_events(steps, mac=mac, layout=layout), mac=mac)
    return [name for name, _ in _presses(io, messages, until=steps[-1][0] + 1000)]


@needs_node
@pytest.mark.parametrize("code", ["KeyZ", "KeyY", "KeyC", "KeyS", "ArrowLeft"])
@pytest.mark.parametrize("cmd_ms", [120, 2000])
def test_a_shortcut_with_cmd_counts_once_however_long_cmd_is_held(
    io: imgui.IO, code: str, cmd_ms: int
) -> None:
    steps = [(0, "down", "MetaLeft"), (50, "down", code), (100, "up", code)]
    assert _play(io, [*steps, (cmd_ms, "up", "MetaLeft")], mac=True) == [code]


@needs_node
def test_a_later_shortcut_with_cmd_does_not_repeat_the_first(io: imgui.IO) -> None:
    steps: list[_Step] = []
    for start, code in ((0, "KeyZ"), (1500, "KeyC"), (3000, "KeyZ")):
        steps += [
            (start, "down", "MetaLeft"),
            (start + 50, "down", code),
            (start + 100, "up", code),
            (start + 900, "up", "MetaLeft"),
        ]
    assert _play(io, steps, mac=True) == ["KeyZ", "KeyC", "KeyZ"]


@needs_node
def test_a_key_pressed_twice_while_cmd_stays_down_counts_twice(io: imgui.IO) -> None:
    steps = [(0, "down", "MetaLeft"), (50, "down", "KeyZ"), (90, "up", "KeyZ")]
    steps += [(150, "down", "KeyZ"), (190, "up", "KeyZ"), (900, "up", "MetaLeft")]
    assert _play(io, steps, mac=True) == ["KeyZ", "KeyZ"]


@needs_node
def test_holding_cmd_z_repeats_as_the_browser_reports(io: imgui.IO) -> None:
    steps = [(0, "down", "MetaLeft"), (50, "down", "KeyZ")]
    steps += [(at, "repeat", "KeyZ") for at in (450, 540, 630)]
    steps += [(650, "up", "KeyZ"), (2000, "up", "MetaLeft")]
    assert _play(io, steps, mac=True) == ["KeyZ"] * 4


@needs_node
def test_holding_cmd_s_saves_once(io: imgui.IO) -> None:
    steps = [(0, "down", "MetaLeft"), (50, "down", "KeyS")]
    steps += [(at, "repeat", "KeyS") for at in (450, 540, 630)]
    steps += [(650, "up", "KeyS"), (700, "up", "MetaLeft")]
    assert _play(io, steps, mac=True) == ["KeyS"]


@needs_node
def test_a_key_already_down_does_not_stay_down_with_cmd(io: imgui.IO) -> None:
    # Typed just before Cmd: its keyup comes while Cmd is held, so it is not reported.
    steps = [(0, "down", "KeyZ"), (40, "down", "MetaLeft"), (80, "up", "KeyZ")]
    assert _play(io, [*steps, (2000, "up", "MetaLeft")], mac=True) == []


@needs_node
def test_a_key_that_starts_a_composition_does_not_stay_down_with_cmd(
    io: imgui.IO,
) -> None:
    # A dead key or an input method: the browser reports Cmd as part of the composition.
    steps = [(0, "down", "KeyZ"), (40, "down", "MetaLeft"), (80, "up", "KeyZ")]
    steps += [(600, "down", "KeyC"), (650, "up", "KeyC"), (1500, "up", "MetaLeft")]
    events = _dom_events(steps, mac=True)
    events[1]["isComposing"] = True
    seen = _presses(io, _messages(events), until=2500)
    assert [name for name, _ in seen] == ["KeyC"]


@needs_node
@pytest.mark.parametrize(("text_input", "presses"), [(True, 4), (False, 1)])
def test_holding_cmd_backspace_repeats_only_in_a_text_field(
    text_input: bool, presses: int
) -> None:
    steps = [(0, "down", "MetaLeft"), (50, "down", "Backspace")]
    steps += [(at, "repeat", "Backspace") for at in (450, 540, 630)]
    answers = _run_page(_dom_events(steps, mac=True), mac=True, text_input=text_input)
    sent = [m for answer in answers for m in answer["sent"] if m["t"] == "press"]
    assert [m["code"] for m in sent] == ["Backspace"] * presses


@needs_node
@pytest.mark.parametrize("released_first", ["ShiftLeft", "MetaLeft"])
def test_shift_with_cmd_is_released_as_reported(
    io: imgui.IO, released_first: str
) -> None:
    second = "MetaLeft" if released_first == "ShiftLeft" else "ShiftLeft"
    steps = [(0, "down", "MetaLeft"), (20, "down", "ShiftLeft"), (50, "down", "KeyZ")]
    steps += [(100, "up", "KeyZ"), (800, "up", released_first), (900, "up", second)]
    messages = _messages(_dom_events(steps, mac=True))
    assert [m["code"] for _, m in messages if m["t"] == "press"] == ["KeyZ"]
    # On a Mac, Cmd is the app's Ctrl.
    names = {"MetaLeft": "ControlLeft", "ShiftLeft": "ShiftLeft"}
    assert [(m["code"], m["d"]) for _, m in messages if m["t"] == "key"] == [
        ("ControlLeft", True),
        ("ShiftLeft", True),
        (names[released_first], False),
        (names[second], False),
    ]
    seen = _presses(io, messages, until=2000)
    assert [name for name, _ in seen] == ["KeyZ"]
    assert not (io.key_shift or io.key_ctrl)


@needs_node
@pytest.mark.parametrize(
    ("mac", "modifier", "code"),
    [
        (False, "ControlLeft", "ControlLeft"),
        (True, "ControlLeft", "MetaLeft"),
        (True, "AltLeft", "AltLeft"),
    ],
)
def test_other_keys_go_out_as_reported(mac: bool, modifier: str, code: str) -> None:
    steps = [(0, "down", modifier), (50, "down", "KeyZ"), (450, "repeat", "KeyZ")]
    steps += [(500, "up", "KeyZ"), (550, "up", modifier)]
    answers = _run_page(_dom_events(steps, mac=mac), mac=mac)
    sent = [m for answer in answers for m in answer["sent"] if m["t"] != "mods"]
    assert sent == [
        {"t": "key", "code": code, "d": True},
        {"t": "key", "code": "KeyZ", "d": True},
        {"t": "key", "code": "KeyZ", "d": True},
        {"t": "key", "code": "KeyZ", "d": False},
        {"t": "key", "code": code, "d": False},
    ]


@needs_node
def test_held_ctrl_z_repeats_by_imgui_until_it_is_released(io: imgui.IO) -> None:
    steps = [(0, "down", "ControlLeft"), (50, "down", "KeyZ"), (100, "up", "KeyZ")]
    assert _play(io, [*steps, (2000, "up", "ControlLeft")], mac=False) == ["KeyZ"]
    steps = [(0, "down", "ControlLeft"), (50, "down", "KeyZ"), (1000, "up", "KeyZ")]
    assert len(_play(io, [*steps, (1100, "up", "ControlLeft")], mac=False)) > 5


@needs_node
def test_cmd_v_and_zoom_stay_with_the_page() -> None:
    steps = [(0, "down", "MetaLeft"), (50, "down", "KeyV")]
    events = _dom_events(steps, mac=True)
    events.append(events[-1] | {"code": "Minus", "key": "-"})
    paste, zoom = _run_page(events, mac=True)[1:]
    # The browser pastes itself (its paste event brings the text), and does not zoom the page.
    assert (paste["sent"], paste["prevented"]) == ([], False)
    assert not [m for m in zoom["sent"] if m["t"] in ("key", "press")]
    assert zoom["prevented"]


@needs_node
def test_a_key_of_an_input_method_is_not_passed_on() -> None:
    event = {"type": "keydown", "code": "KeyZ", "key": "Process", "isComposing": True}
    assert _run_page([event], mac=True) == [{"sent": [], "prevented": False}]


@needs_node
@pytest.mark.parametrize("frame_ms", [16, 100, 400])
def test_a_slow_app_does_not_go_on_after_the_key_is_released(
    io: imgui.IO, frame_ms: int
) -> None:
    steps = [(0, "down", "MetaLeft"), (50, "down", "KeyZ")]
    steps += [(at, "repeat", "KeyZ") for at in range(450, 2000, 33)]
    steps += [(2010, "up", "KeyZ"), (9000, "up", "MetaLeft")]
    messages = _messages(_dom_events(steps, mac=True))
    seen = _presses(io, messages, until=10000, frame_ms=frame_ms)
    assert len(seen) > 2
    # The last repeat reported is seen in its own frame, or it is left out.
    assert seen[-1][1] <= 2010 + frame_ms


def _key(kind: str, code: str, key: str, **modifiers: bool) -> dict[str, Any]:
    return {"type": kind, "code": code, "key": key} | modifiers


def _sent_keys(events: list[dict[str, Any]], *, mac: bool) -> list[tuple[str, bool]]:
    answers = _run_page(events, mac=mac)
    sent = [m for answer in answers for m in answer["sent"] if m["t"] != "mods"]
    return [(m["code"], m["d"]) for m in sent]


@needs_node
@pytest.mark.parametrize("shift", [False, True])
@pytest.mark.parametrize("mac", [False, True])
@pytest.mark.parametrize(
    ("layout", "position", "expected"),
    [
        pytest.param({}, "KeyZ", "KeyZ", id="qwerty-z"),
        pytest.param({}, "KeyY", "KeyY", id="qwerty-y"),
        pytest.param(_QWERTZ, "KeyY", "KeyZ", id="qwertz-z"),
        pytest.param(_QWERTZ, "KeyZ", "KeyY", id="qwertz-y"),
        pytest.param(_AZERTY, "KeyW", "KeyZ", id="azerty-z"),
        pytest.param(_AZERTY, "KeyY", "KeyY", id="azerty-y"),
        pytest.param(_AZERTY, "KeyQ", "KeyA", id="azerty-a"),
        pytest.param(_AZERTY, "Semicolon", "KeyM", id="azerty-m"),
        pytest.param(_RUSSIAN, "KeyZ", "KeyZ", id="russian-by-position"),
        pytest.param(_GREEK, "KeyY", "KeyY", id="greek-by-position"),
    ],
)
def test_a_shortcut_is_the_letter_on_the_key(
    io: imgui.IO,
    layout: dict[str, str],
    position: str,
    expected: str,
    mac: bool,
    shift: bool,
) -> None:
    modifier = "MetaLeft" if mac else "ControlLeft"
    steps = [(0, "down", modifier), (50, "down", position), (100, "up", position)]
    if shift:
        steps.insert(1, (20, "down", "ShiftLeft"))
        steps.append((150, "up", "ShiftLeft"))
    steps.append((900, "up", modifier))
    assert _play(io, steps, mac=mac, layout=layout) == [expected]


@needs_node
@pytest.mark.parametrize(
    ("layout", "position"),
    [
        pytest.param(_QWERTZ, "KeyY", id="qwertz"),
        pytest.param(_AZERTY, "KeyW", id="azerty"),
    ],
)
def test_holding_cmd_z_repeats_wherever_z_is(
    io: imgui.IO, layout: dict[str, str], position: str
) -> None:
    steps = [(0, "down", "MetaLeft"), (50, "down", position)]
    steps += [(at, "repeat", position) for at in (450, 540, 630)]
    steps += [(650, "up", position), (900, "up", "MetaLeft")]
    assert _play(io, steps, mac=True, layout=layout) == ["KeyZ"] * 4


@needs_node
@pytest.mark.parametrize(
    ("position", "label", "shift"),
    [
        pytest.param("Comma", ";", False, id="azerty-semicolon"),
        pytest.param("KeyZ", ";", False, id="dvorak-semicolon"),
        pytest.param("KeyE", ".", False, id="dvorak-period"),
        pytest.param("Slash", ",", True, id="russian-shifted-comma"),
    ],
)
def test_a_punctuation_key_is_no_shortcut_of_another_key(
    io: imgui.IO, position: str, label: str, shift: bool
) -> None:
    steps = [(0, "down", "ControlLeft"), (50, "down", position), (90, "up", position)]
    if shift:
        steps.insert(1, (20, "down", "ShiftLeft"))
        steps.append((120, "up", "ShiftLeft"))
    steps.append((200, "up", "ControlLeft"))
    assert _play(io, steps, mac=False, layout={position: label}) == []


@needs_node
@pytest.mark.parametrize("label", ["<", ";"])  # US, German
def test_a_shifted_key_goes_by_its_position(label: str) -> None:
    events = [
        _key(kind, "Comma", label, shiftKey=True, ctrlKey=True)
        for kind in ("keydown", "keyup")
    ]
    assert _sent_keys(events, mac=False) == [("Comma", True), ("Comma", False)]


@needs_node
@pytest.mark.parametrize("mac", [False, True])
def test_the_comma_opens_the_settings_where_the_layout_has_it(
    io: imgui.IO, mac: bool
) -> None:
    modifier = "MetaLeft" if mac else "ControlLeft"
    steps = [(0, "down", modifier), (50, "down", "KeyM"), (100, "up", "KeyM")]
    steps.append((200, "up", modifier))
    assert _play(io, steps, mac=mac, layout=_AZERTY) == ["Comma"]


@needs_node
def test_a_comma_of_the_number_pad_stays_its_own_key() -> None:
    events = [_key(kind, "NumpadDecimal", ",") for kind in ("keydown", "keyup")]
    assert _sent_keys(events, mac=False) == [
        ("NumpadDecimal", True),
        ("NumpadDecimal", False),
    ]


@needs_node
def test_a_key_is_released_as_the_one_it_was_pressed_as() -> None:
    # The character changes while the key is down: AltGr pressed or released, another layout.
    events = [
        _key("keydown", "KeyY", "z"),
        _key("keydown", "KeyY", "←", altKey=True, repeat=True),
        _key("keyup", "KeyY", "←", altKey=True),
        _key("keydown", "KeyQ", "@", ctrlKey=True, altKey=True),
        _key("keyup", "KeyQ", "q"),
        _key("keydown", "KeyY", "z"),
        _key("keyup", "KeyY", "н"),
    ]
    assert _sent_keys(events, mac=False) == [
        ("KeyZ", True),
        ("KeyZ", True),
        ("KeyZ", False),
        ("KeyQ", True),
        ("KeyQ", False),
        ("KeyZ", True),
        ("KeyZ", False),
    ]


@needs_node
def test_a_key_down_when_cmd_is_pressed_is_released_by_its_letter(io: imgui.IO) -> None:
    steps = [(0, "down", "KeyY"), (40, "down", "MetaLeft"), (80, "up", "KeyY")]
    steps.append((2000, "up", "MetaLeft"))
    assert _play(io, steps, mac=True, layout=_QWERTZ) == []


@needs_node
def test_alt_on_a_mac_types_a_character_and_keeps_the_position() -> None:
    events = [_key(kind, "KeyY", "Ω", altKey=True) for kind in ("keydown", "keyup")]
    assert _sent_keys(events, mac=True) == [("KeyY", True), ("KeyY", False)]


@needs_node
def test_a_key_without_a_position_is_not_taken_for_a_letter() -> None:
    # A touch screen's keyboard: two such keys could not be told apart at their release.
    events = [_key(kind, "", "z") for kind in ("keydown", "keyup")]
    assert _sent_keys(events, mac=False) == [("", True), ("", False)]


@needs_node
@pytest.mark.parametrize("layout", [{}, _DVORAK, _RUSSIAN])
def test_copy_cut_and_paste_stay_with_the_browser(layout: dict[str, str]) -> None:
    by_label = {label: code for code, label in layout.items()}
    for letter in "cxv":
        code = by_label.get(letter, f"Key{letter.upper()}")
        event = _key("keydown", code, layout.get(code, letter), ctrlKey=True)
        [answer] = _run_page([event], mac=False)
        assert not answer["prevented"]
        keys = [m["code"] for m in answer["sent"] if m["t"] == "key"]
        # The paste event brings the text and then Ctrl+V.
        assert keys == ([] if letter == "v" else [f"Key{letter.upper()}"])


@needs_node
def test_a_key_at_the_position_of_c_is_not_copy() -> None:
    event = _key("keydown", "KeyC", _DVORAK["KeyC"], ctrlKey=True)
    [answer] = _run_page([event], mac=False)
    assert answer["prevented"]
    assert [m["code"] for m in answer["sent"] if m["t"] == "key"] == ["KeyJ"]
