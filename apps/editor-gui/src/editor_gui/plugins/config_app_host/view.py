"""Draw the windowless app in the controlling browser's shared editor."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from imgui_bundle import imgui
from imgui_bundle import portable_file_dialogs as pfd

from editor_gui import file_dialogs, os_open
from editor_gui.imgui_context import current_context
from editor_gui.strings import S as Shared
from editor_gui.web.dialogs import WebDialog
from editor_gui.widgets.flow import button_width, same_line_if_fits
from editor_gui.widgets.spinner import loading

from .strings import S

if TYPE_CHECKING:
    from editor_gui.web.server import WebHub
    from xknxeditor.config_app_host.service import Session

_CURSOR = imgui.MouseCursor_
_CURSORS = {
    0: _CURSOR.none,
    32513: _CURSOR.text_input,
    32514: _CURSOR.wait,
    32642: _CURSOR.resize_nwse,
    32643: _CURSOR.resize_nesw,
    32644: _CURSOR.resize_ew,
    32645: _CURSOR.resize_ns,
    32646: _CURSOR.resize_all,
    32648: _CURSOR.not_allowed,
    32649: _CURSOR.hand,
    32650: _CURSOR.progress,
}

_KEY = imgui.Key
_KEYS = {
    _KEY.backspace: 8,
    _KEY.tab: 9,
    _KEY.enter: 13,
    _KEY.escape: 27,
    _KEY.space: 32,
    _KEY.page_up: 33,
    _KEY.page_down: 34,
    _KEY.end: 35,
    _KEY.home: 36,
    _KEY.left_arrow: 37,
    _KEY.up_arrow: 38,
    _KEY.right_arrow: 39,
    _KEY.down_arrow: 40,
    _KEY.insert: 45,
    _KEY.delete: 46,
    _KEY.menu: 93,
    _KEY.semicolon: 186,
    _KEY.equal: 187,
    _KEY.comma: 188,
    _KEY.minus: 189,
    _KEY.period: 190,
    _KEY.slash: 191,
    _KEY.grave_accent: 192,
    _KEY.left_bracket: 219,
    _KEY.backslash: 220,
    _KEY.right_bracket: 221,
    _KEY.apostrophe: 222,
    **{_KEY(_KEY.a + i): 65 + i for i in range(26)},
    **{_KEY(_KEY._0 + i): 48 + i for i in range(10)},
    **{_KEY(_KEY.f1 + i): 112 + i for i in range(24)},
    **{_KEY(_KEY.keypad0 + i): 96 + i for i in range(10)},
    _KEY.keypad_multiply: 106,
    _KEY.keypad_add: 107,
    _KEY.keypad_subtract: 109,
    _KEY.keypad_decimal: 110,
    _KEY.keypad_divide: 111,
}


class StageView:
    def __init__(self, session: Session, hub: WebHub) -> None:
        self.session = session
        self.hub = hub
        self.send = session.control.send
        self.question: str | None = None
        self.cursor = _CURSOR.arrow
        self.caret: tuple[int, int] | None = None
        self._picker: (
            file_dialogs.OpenFileDialog | file_dialogs.SaveFileDialog | None
        ) = None
        self._manual = False
        self._download: Path | None = None
        self._generation = hub.input_generation
        self._texture = 0
        self._size = (0, 0)
        self._requested: tuple[int, int] | None = None
        self._focus = False
        self._buttons: set[int] = set()
        self._keys: set[int] = set()
        self._at: tuple[int, int] | None = None
        self._frame = -1

    def close(self) -> None:
        self._blur()
        if self._picker:
            self._picker.kill()
        if self._texture:
            self.hub.publish([self.hub.textures.destroy(self._texture)], None)

    def poll(self) -> None:
        if (
            self._frame < imgui.get_frame_count() - 1
            or self.session.status not in ("starting", "open")
            or self.session.cancel.is_set()
            or self._generation != self.hub.input_generation
        ):
            self._blur()
        stage = self.session.control.stage
        assert stage
        while not stage.events.empty():
            event = stage.events.get()
            if "rect" in event:
                self._paint(event["rect"], event["pixels"])
            elif "question" in event:
                self.question = event["question"]
                if self.question is None:
                    self._blur()
            elif "cursor" in event:
                self.cursor = _CURSORS.get(event["cursor"], _CURSOR.arrow)
            elif "caret" in event:
                self.caret = event["caret"]
            elif "pick" in event:
                self._pick(event)
            elif "renamed" in event:
                file_dialogs.renamed(event["renamed"], event["path"])
                if self._download == Path(event["renamed"]):
                    self._download = Path(event["path"])
            elif "saved" in event:
                file_dialogs.saved(event["saved"])
            elif "url" in event:
                os_open.open_url(event["url"])
            elif "file" in event:
                os_open.open_path(event["file"])
            elif "copy" in event:
                imgui.set_clipboard_text(event["copy"])
        if self._picker and self._picker.ready(0):
            index = (
                self._picker.filter_index if isinstance(self._picker, WebDialog) else 0
            )
            chosen = self._picker.result()
            if self._manual and isinstance(chosen, str) and chosen:
                self._download = Path(chosen)
            self._picker = None
            self.send(
                "files",
                filter=index + 1,
                paths=([chosen] if chosen else [])
                if isinstance(chosen, str)
                else chosen,
            )

    def _pick(self, event: dict[str, Any]) -> None:
        self._blur()
        title = event["title"] or S.TAB
        name = Path(event["name"] or "").name
        filters = event["filters"]
        index = max(0, event.get("filter", 1) - 1)
        self._manual = event["pick"] == "save" and not event.get("completion")
        if event["pick"] == "folder":
            self._picker = file_dialogs.select_folder(title)
        elif event["pick"] == "save":
            if not filters and event["extension"] and not Path(name).suffix:
                name += "." + event["extension"].lstrip(".")
            self._picker = file_dialogs.save_file(
                title,
                name,
                filters,
                filter_index=index,
                offer_download=not self._manual,
            )
        else:
            options = pfd.opt.multiselect if event["many"] else pfd.opt.none
            self._picker = file_dialogs.open_file(
                title, name, filters, options, filter_index=index
            )

    def _paint(self, rect: list[int], pixels: bytes) -> None:
        width, height, x, y, w, h = rect
        textures = self.hub.textures
        if self._size != (width, height):
            if (x, y, w, h) != (0, 0, width, height):
                raise ValueError("Incomplete first frame")
            if self._texture:
                self.hub.publish([textures.destroy(self._texture)], None)
            self._texture, msg = textures.create(width, height, pixels)
            self._size = (width, height)
        else:
            msg = textures.update(self._texture, (x, y, w, h), pixels)
        if self._requested == self._size:
            self._requested = None
        self.hub.publish([msg], None, accepted=lambda: self.send("painted"))

    def draw(self) -> None:
        labels = self.session.labels
        if self.question != "":
            imgui.text_wrapped(self.question or labels["agent"])
        buttons = ["take"] if self.question != "" else []
        if self.question == "" and self.session.status == "open":
            buttons.append("apply")
        if self.question:
            buttons.append("done")
        buttons.append("cancel")
        for i, name in enumerate(buttons):
            label = labels[name]
            if i:
                same_line_if_fits(button_width(label))
            if imgui.button(label):
                if name == "cancel":
                    self.session.cancel.set()
                else:
                    self.send(name)
                return
        if self._download and self._download.is_relative_to(self.hub.files.root):
            path = self.hub.files.file(self.hub.files.relative(self._download))
            same_line_if_fits(button_width(Shared.WEB_DOWNLOAD))
            imgui.begin_disabled(path is None)
            download = imgui.button(Shared.WEB_DOWNLOAD)
            imgui.end_disabled()
            if download and path:
                self.hub.offer_file(path, download=True)
        room = imgui.get_content_region_avail()
        width, height = min(4096, max(1, int(room.x))), min(4096, max(120, int(room.y)))
        if self._requested is None and self._size != (width, height):
            if self._buttons:
                self._blur()
            self._requested = width, height
            self.send("size", x=width, y=height)
        if not self._texture:
            loading("##config_app_loading", S.STATUS["starting"])
            return
        origin = imgui.get_cursor_screen_pos()
        size = imgui.ImVec2(width, height)
        imgui.invisible_button("##manufacturer", size)
        imgui.get_window_draw_list().add_image(
            imgui.ImTextureRef(self._texture), origin, origin + size
        )
        if (
            self._generation != self.hub.input_generation
            or imgui.get_io().app_focus_lost
        ):
            self._generation = self.hub.input_generation
            self._blur()
            return
        if self.question is None or self._picker or self.session.cancel.is_set():
            self._blur()
            return
        self._frame = imgui.get_frame_count()
        self._input(origin, width, height)

    def _blur(self) -> None:
        if self._focus or self._keys or self._buttons:
            self.send("blur")
        self.hub.stage_keyboard = False
        if self._at is not None:
            self.send("leave")
        self._focus = False
        self._at = None
        self._buttons.clear()
        self._keys.clear()

    def _input(self, origin: imgui.ImVec2, width: int, height: int) -> None:
        io = imgui.get_io()
        hovered = imgui.is_item_hovered()
        if not hovered and (
            any(imgui.is_mouse_clicked(i) for i in range(3))
            or not imgui.is_window_focused()
        ):
            self._blur()
            return
        current = (
            self._requested is None
            and self._size == (width, height)
            and self.hub.texture_displayed(self._texture)
        )
        if current and (hovered or self._buttons):
            imgui.set_mouse_cursor(self.cursor)
            delta = io.mouse_pos - origin
            if imgui.is_mouse_pos_valid():
                x, y = int(delta.x), int(delta.y)
            else:
                x, y = self._at or (0, 0)
            if self._at != (x, y):
                self._at = x, y
                self.send("move", x=x, y=y)
            if (
                io.mouse_wheel
                or io.mouse_wheel_h
                or any(imgui.is_mouse_clicked(i) for i in range(5))
            ):
                self._modifiers(io)
            for button in range(5):
                if hovered and imgui.is_mouse_clicked(button):
                    self._focus = self.hub.stage_keyboard = True
                    self._buttons.add(button)
                    self.send("button", code=button, down=True, x=x, y=y)
                if button in self._buttons and not imgui.is_mouse_down(button):
                    self._buttons.remove(button)
                    self.send("button", code=button, x=x, y=y)
            for horizontal, steps in (
                (False, io.mouse_wheel),
                (True, io.mouse_wheel_h),
            ):
                if steps:
                    self.send(
                        "wheel", code=round(steps * 120), down=horizontal, x=x, y=y
                    )
        elif self._at is not None:
            self.send("leave")
            self._at = None
        if not self._focus:
            for code in tuple(self._keys):
                self._key(code, False)
            return
        if self.caret and current:
            context = current_context()
            context.want_text_input_next_frame = 1
            ime = context.platform_ime_data
            ime.want_visible = ime.want_text_input = True
            ime.input_pos = origin + imgui.ImVec2(*self.caret)
            ime.input_line_height = imgui.get_text_line_height()
            ime.viewport_id = imgui.get_window_viewport().id_
        self._modifiers(io)
        for key, code in _KEYS.items():
            down = imgui.is_key_down(key)
            if key == _KEY.enter:
                down |= imgui.is_key_down(_KEY.keypad_enter)
            if (
                down
                and code not in self._keys
                and ((code == 86 and io.key_ctrl) or (code == 45 and io.key_shift))
            ):
                self.send("clipboard", text=imgui.get_clipboard_text() or "")
            self._key(code, down, imgui.is_key_pressed(key))
            imgui.internal.set_key_owner(
                key,
                imgui.get_item_id(),
                imgui.internal.InputFlagsPrivate_.lock_this_frame,
            )
        chars = io.input_queue_characters
        text = "".join(chr(c) for c in chars if c >= 32 and c != 127)
        if text and (not io.key_ctrl or io.key_alt):
            self.send("text", text=text)
        chars.clear()

    def _modifiers(self, io: imgui.IO) -> None:
        for code, down in (
            (16, io.key_shift),
            (17, io.key_ctrl),
            (18, io.key_alt),
            (91, io.key_super),
        ):
            self._key(code, down)

    def _key(self, code: int, down: bool, repeat: bool = False) -> None:
        if repeat or down != (code in self._keys):
            self.send("key", code=code, down=down)
            if down:
                self._keys.add(code)
            else:
                self._keys.discard(code)
