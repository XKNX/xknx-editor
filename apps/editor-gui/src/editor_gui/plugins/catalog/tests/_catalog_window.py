"""The catalog window as a user drives it: a real project and catalog behind it, the mouse and
keyboard in front.

Nothing of the panel is called or set directly. A click goes to the middle of the item with that
label, so a disabled button or a row that is not shown cannot be clicked, and what is shown is
read as it is drawn. The online catalog and the file dialog are replaced; downloads wait until the
test lets them end (:meth:`CatalogWindow.work`)."""

from __future__ import annotations

import io
import json
import zipfile
from collections.abc import Callable
from functools import cache
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from imgui_bundle import imgui

from editor_gui import file_dialogs, master_data
from editor_gui.plugins.base import Logger
from editor_gui.plugins.base.api import API_VERSION, PluginAPI
from editor_gui.plugins.catalog import online_catalog
from editor_gui.plugins.catalog.plugin import CatalogPlugin
from editor_gui.plugins.catalog.service import CatalogService
from editor_gui.plugins.catalog.ui import panel as panel_module
from editor_gui.plugins.connection.service import ConnectionService
from editor_gui.plugins.logger.service import LogService
from editor_gui.plugins.project.service import ProjectService

from .test_delete_product import _fixture

_HARDWARE = "M-0008_H-8.20.2F.2F.205192.2000-0-O000A"
_APPLICATION = "M-0008_A-7072-21-5CC3-O000A"
OLD = f"{_HARDWARE}_HP-7072-21-5CC3-O000A"
NEW = f"{_HARDWARE}_HP-7072-22-5CC3-O000A"
WHITE = f"{_HARDWARE}_P-5192.2000"
BLACK = f"{_HARDWARE}_P-5192.2001"

# The rows of the products: two colours that share a program, and the white one's next version.
WHITE_ROW = "White  (5192 00)  V2.1"
WHITE_NEW_ROW = "White  (5192 00)  V2.2"
BLACK_ROW = "Black  (5192 01)  V2.1"

WHITE_ITEM = f"{OLD}_CI-5192.2000-1"
BLACK_ITEM = f"{OLD}_CI-5192.2001-1"

Version = tuple[str, str]  # the product and its hardware program


@cache
def knxprod(*versions: Version) -> bytes:
    """A product file with these versions."""
    buffer = io.BytesIO()
    with (
        zipfile.ZipFile(_fixture()) as src,
        zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as out,
    ):
        for name in src.namelist():
            data = src.read(name)
            if name.endswith("/Hardware.xml"):
                data = _hardware(data, versions)
            elif name.endswith("/Catalog.xml"):
                data = _catalog(data, versions)
            elif name.endswith(f"/{_APPLICATION}.xml"):
                new = _APPLICATION.replace("-21-", "-22-")
                newer = data.replace(_APPLICATION.encode(), new.encode())
                assert b'ApplicationVersion="33"' in newer
                newer = newer.replace(
                    b'ApplicationVersion="33"', b'ApplicationVersion="34"', 1
                )
                out.writestr(name.replace(_APPLICATION, new), newer)
            elif "/Baggages/" in name:
                continue
            out.writestr(name, data)
    return buffer.getvalue()


def _hardware(data: bytes, versions: tuple[Version, ...]) -> bytes:
    def without(data: bytes, tag: str, ids: set[str], ref: str) -> bytes:
        """``data`` without the element of this id, when no version has it."""
        if ref in ids:
            return data
        start = data.index(f'<{tag} Id="{ref}"'.encode())
        end = data.index(f"</{tag}>".encode(), start) + len(tag) + 3
        return data[:start] + data[end:]

    products, programs = ({version[i] for version in versions} for i in (0, 1))
    black = (
        f'<Product Id="{BLACK}" Text="Black" OrderNumber="5192 01"'
        ' IsRailMounted="false" DefaultLanguage="en-US" /></Products>'
    )
    program = (
        f'<Hardware2Program Id="{NEW}" MediumTypes="MT-0"><ApplicationProgramRef'
        f' RefId="{_APPLICATION.replace("-21-", "-22-")}" />'
        "</Hardware2Program></Hardware2Programs>"
    )
    if BLACK in products:
        data = data.replace(b"</Products>", black.encode())
    if NEW in programs:
        data = data.replace(b"</Hardware2Programs>", program.encode())
    data = without(data, "Product", products, WHITE)
    data = without(data, "Hardware2Program", programs, OLD)
    # Without its texts, which name a product that may not be there.
    return _without_texts(data)


def _catalog(data: bytes, versions: tuple[Version, ...]) -> bytes:
    start = data.index(b"<CatalogItem ")
    end = data.index(b"/>", start) + 2
    items = "".join(
        f'<CatalogItem Id="{program}_CI-{product.rpartition("_P-")[2]}-1"'
        f' Name="{"Black" if product == BLACK else "White"}" Number="1"'
        f' ProductRefId="{product}" Hardware2ProgramRefId="{program}"'
        ' DefaultLanguage="en-US" />'
        for product, program in versions
    )
    return _without_texts(data[:start] + items.encode() + data[end:])


def _without_texts(data: bytes) -> bytes:
    start, end = data.index(b"<Languages>"), data.index(b"</Languages>") + 12
    return data[:start] + data[end:]


class _SaveDialog:
    """The file dialog, open until the test answers it."""

    def __init__(self) -> None:
        self.answer: str | None = None

    def ready(self, _timeout: int = 0) -> bool:
        return self.answer is not None

    def kill(self) -> bool:
        return True

    def result(self) -> str:
        return self.answer or ""


class Online:
    """The online catalog's server."""

    def __init__(self) -> None:
        self.error: Exception | None = None
        self.asked: list[str] = []
        self.products: dict[str, bytes] = {
            WHITE_ITEM: knxprod((WHITE, OLD)),
            BLACK_ITEM: knxprod((BLACK, OLD)),
        }

    def get(self, url: str) -> bytes:
        if self.error is not None:
            raise self.error
        if url.endswith("/Manufacturers"):
            return b"<ids><unsignedShort>8</unsignedShort><unsignedShort>9</unsignedShort></ids>"
        if url.endswith("/Index/8"):
            return json.dumps(
                {
                    "ManufacturerId": 8,
                    "ManufacturerName": "Gira",
                    "Entries": [
                        _entry(WHITE_ITEM, "White", "5192 00"),
                        _entry(BLACK_ITEM, "Black", "5192 01"),
                    ],
                    "Sections": [
                        _section("S-1", "Light", [WHITE_ITEM]),
                        _section("S-2", "Dark", [BLACK_ITEM]),
                    ],
                }
            ).encode()
        assert url.endswith("/Index/9"), url
        return json.dumps(
            {
                "ManufacturerId": 9,
                "ManufacturerName": "Acme",
                "Entries": [_entry("M-0009_H-1_HP-1_CI-1-1", "Relay", "R1")],
            }
        ).encode()

    def post(self, _url: str, body: bytes, **_kwargs: Any) -> bytes:
        ids = json.loads(body)["CatalogIds"]
        self.asked += ids
        if self.error is not None:
            raise self.error
        return self.products[ids[0]]


def _entry(item: str, name: str, order: str) -> dict[str, object]:
    return {"Id": item, "CatalogItemName": name, "OrderNumber": order}


def _section(section: str, name: str, entries: list[str]) -> dict[str, object]:
    return {"Id": section, "Name": name, "IndexFileEntrieIds": entries}


class CatalogWindow:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, folder: Path) -> None:
        self.folder = folder
        self.online = Online()
        self.told: list[str] = []  # refusals
        self.notices: list[str] = []
        self.save_dialog: _SaveDialog | None = None
        self.suggested = ""  # the file name the save dialog came up with
        self._workers: list[Callable[[], None]] = []
        monkeypatch.setattr(online_catalog, "_http_get", self.online.get)
        monkeypatch.setattr(online_catalog, "_http_post", self.online.post)
        monkeypatch.setattr(
            master_data,
            "master_xml_bytes",
            lambda: (
                b'<KNX><Manufacturer KnxManufacturerId="8" Name="Gira"/>'
                b'<Manufacturer KnxManufacturerId="9" Name="Acme"/></KNX>'
            ),
        )
        monkeypatch.setattr(file_dialogs, "save_file", self._save_file)

        log = LogService()
        self.catalog = CatalogService(folder / "c.xknxcatalog")
        self.project = ProjectService(self.catalog)
        self.project.set_logger(Logger(log, "project"))
        self.project.new(folder / "A.xknx")
        self.plugin = CatalogPlugin(
            PluginAPI(
                API_VERSION,
                self.project,
                self.catalog,
                ConnectionService(),
                log,
                warn=self.told.append,
                notify=self.notices.append,
            )
        )
        monkeypatch.setattr(
            panel_module, "threading", SimpleNamespace(Thread=self._thread)
        )
        monkeypatch.setattr(
            panel_module, "running_tasks", SimpleNamespace(start=self._task)
        )
        self.texts: list[str] = []
        self.rows: list[str] = []
        self._places: dict[str, tuple[float, float]] = {}
        self._fields: dict[str, str] = {}
        self.numbers: dict[str, int] = {}  # what the number fields hold
        self.width = 1000.0
        self._record(monkeypatch)

    def _thread(
        self,
        target: Callable[..., None],
        args: tuple[Any, ...] = (),
        daemon: bool = True,
    ) -> Any:
        return SimpleNamespace(
            start=lambda: self._workers.append(lambda: target(*args))
        )

    def _task(self, _label: str, work: Callable[[], None], **_kwargs: Any) -> Any:
        self._workers.append(work)
        return SimpleNamespace(is_alive=lambda: work in self._workers)

    def _save_file(self, _title: str, name: str, _filters: list[str]) -> _SaveDialog:
        self.suggested = name
        self.save_dialog = _SaveDialog()
        return self.save_dialog

    def _record(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def place(label: str, *_args: Any) -> None:
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            # A row is as wide as the window: clicked near its label.
            x = min((low.x + high.x) / 2, low.x + 60)
            self._places[label] = x, (low.y + high.y) / 2

        def patch(module: Any, name: str, after: Callable[..., None]) -> None:
            real = getattr(module, name)

            def call(*args: Any, **kwargs: Any) -> Any:
                result = real(*args, **kwargs)
                after(*args)
                return result

            monkeypatch.setattr(module, name, call)

        for name in ("button", "begin_tab_item", "selectable", "menu_item"):
            patch(imgui, name, place)

        def field(label: str, _hint: str, text: str, *_flags: int) -> None:
            place(label)
            self._fields[label] = text

        patch(imgui, "input_text_with_hint", field)

        def number(label: str, value: int) -> None:
            # Left of its - and + buttons.
            low, high = imgui.get_item_rect_min(), imgui.get_item_rect_max()
            self._places[label] = low.x + 10, (low.y + high.y) / 2
            self.numbers[label] = value

        patch(imgui, "input_int", number)
        for name in ("text", "text_unformatted", "text_disabled", "text_wrapped"):
            patch(imgui, name, self._show)
        patch(imgui, "text_colored", lambda _color, text: self._show(text))

        # Placed before it is drawn: an open one makes its popup the current window.
        real_menu = imgui.begin_menu

        def begin_menu(label: str, *args: Any) -> bool:
            at = imgui.get_cursor_screen_pos()
            self._places[label] = at.x + 10, at.y + imgui.get_text_line_height() / 2
            return real_menu(label, *args)

        monkeypatch.setattr(imgui, "begin_menu", begin_menu)
        real_combo = panel_module.combo

        def combo(label: str, current: int, items: list[str], *args: Any) -> Any:
            at = imgui.get_cursor_screen_pos()
            self._places[label] = at.x + 10, at.y + imgui.get_frame_height() / 2
            self._show(items[current])
            return real_combo(label, current, items, *args)

        monkeypatch.setattr(panel_module, "combo", combo)

        def row(label: str, *_args: Any) -> None:
            place(label)
            self.rows.append(label.partition("##")[0])

        patch(panel_module, "tree_node", row)
        patch(panel_module, "note_row", row)

    def _show(self, text: str) -> None:
        self.texts.append(text)

    def frame(self, count: int = 1) -> None:
        for _ in range(count):
            self.texts, self.rows, self._places = [], [], {}
            self.plugin.poll()
            imgui.new_frame()
            imgui.set_next_window_pos(imgui.ImVec2(0, 0))
            imgui.set_next_window_size(imgui.ImVec2(self.width, 800))
            imgui.begin("Catalog")
            self.plugin.panels[0].render()
            imgui.end()
            imgui.end_frame()

    # -- what the user does --------------------------------------------------

    def click(self, label: str, *, button: int = 0, times: int = 1) -> None:
        """Click the item with this label (its text before ``##`` is enough)."""
        self.frame(2)
        found = [
            at
            for name, at in self._places.items()
            if label in (name, name.partition("##")[0])
        ]
        assert len(found) == 1, f"{label!r}: {len(found)} of {sorted(self._places)}"
        events = imgui.get_io()
        # Not a double click with the last one.
        events.delta_time = 1.0
        self.frame()
        events.delta_time = 1 / 60
        events.add_mouse_pos_event(*found[0])
        self.frame()
        for _ in range(times):
            for down in (True, False):
                events.add_mouse_button_event(button, down)
                self.frame()
        self.frame(2)

    def double_click(self, label: str) -> None:
        self.click(label, times=2)

    def menu(self, row: str, *entries: str) -> None:
        """Choose from the context menu of a row, through its submenus."""
        self.click(row, button=1)
        for entry in entries:
            self.click(entry)

    def pick(self, combo: str, entry: str) -> None:
        self.click(combo)
        self.click(entry)

    def search(self, field: str, text: str) -> None:
        """Replace the text of a search field."""
        clear = f"##{field}_clear"
        self.frame(2)
        if self._fields[field]:
            self.click(clear)
        self.click(field)
        imgui.get_io().add_input_characters_utf8(text)
        self.frame(3)

    def enter_number(self, field: str, number: int) -> None:
        """Type a number over the one in a number field."""
        self.double_click(field)
        imgui.get_io().add_input_characters_utf8(str(number))
        self.frame(3)

    def key(self, key: imgui.Key) -> None:
        for down in (True, False):
            imgui.get_io().add_key_event(key, down)
            self.frame(2)

    def work(self) -> None:
        """The workers started run to their end, and what they lead to is shown."""
        while self._workers:
            self._workers.pop(0)()
        self.frame(3)

    def save_as(self, path: Path | None) -> None:
        """Answer the save dialog; None: Cancel."""
        assert self.save_dialog is not None
        self.save_dialog.answer = "" if path is None else str(path)
        self.frame(2)

    # -- what there is -------------------------------------------------------

    def shows(self, text: str) -> bool:
        self.frame(2)
        return text in self.texts

    def listed(self) -> list[str]:
        self.frame(2)
        return self.rows

    def provide(self, *versions: Version) -> None:
        """Import these versions into the local catalog."""
        self.catalog.import_knxprod_data(knxprod(*versions))

    def versions(self) -> set[Version]:
        """The versions in the local catalog."""
        return {
            (p.product_ref_id, p.hardware2program_ref_id)
            for p in self.catalog.get_products()
        }

    def devices(self) -> list[tuple[str, str, str, str | None]]:
        """The product, hardware program, line and room of every device of the project."""
        rooms = {
            device.id: room.name
            for building in self.project.get_space_tree()
            for room in building.children
            for device in room.devices
        }
        lines = {
            segment: text.split()[0] for segment, text in self.project.segment_choices()
        }
        segments = self.project.device_segments()
        infos = self.project.get_device_infos()
        return [
            (
                infos[node].product_ref_id or "",
                infos[node].hardware2program_ref_id or "",
                lines[segments[node]],
                rooms.get(node),
            )
            for node in sorted(segments)
        ]
