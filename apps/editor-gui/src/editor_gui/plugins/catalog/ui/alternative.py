"""Alternative catalog tab shared by the native and browser editors."""

from __future__ import annotations

import contextlib
import json
import threading
from collections.abc import Callable
from concurrent.futures import Future
from typing import TYPE_CHECKING, Any

from imgui_bundle import imgui

from editor_gui.left_out import left_out_text
from editor_gui.os_open import open_url
from editor_gui.plugins.catalog.strings import S
from editor_gui.plugins.catalog.ui.panel import fetched_date, updated_time
from editor_gui.strings import S as AppS
from editor_gui.widgets.dialog import begin_dialog, dialog_buttons, end_dialog
from editor_gui.widgets.dpi import px
from editor_gui.widgets.filter_box import filter_box
from editor_gui.widgets.flow import button_width, fits_beside, same_line_if_fits
from editor_gui.widgets.icon_button import ICON_COPY, copy_button, icon_button_width
from editor_gui.widgets.spinner import loading
from editor_gui.widgets.tables import (
    begin_data_table,
    data_table_headers,
    row_selectable,
)
from editor_gui.widgets.text_util import human_size
from editor_gui.widgets.tree import collapsing_header, tree_node
from xknxeditor.app import running_tasks
from xknxeditor.app.local_time import WIDEST, date_time_text
from xknxeditor.app.plugins.catalog.alternative import (
    AlternativeCatalogClient,
    AlternativeCatalogError,
    AlternativeEntry,
    program_version_text,
)
from xknxeditor.prod.errors import PasswordRequired

if TYPE_CHECKING:
    from xknxeditor.prod.vd import LeftOut


def error_text(exc: Exception) -> str:
    """What the user reads for a failure: a text of ours, in the UI's language, for the ones we
    know (the server words its errors in its own language), else the error itself."""
    texts = {
        "INVALID_CREDENTIALS": S.ALTERNATIVE_ERROR_LOGIN,
        "NO_ACCOUNT": S.ALTERNATIVE_ERROR_NO_ACCOUNT,
        "DOWNLOAD_DAILY_LIMIT": S.ALTERNATIVE_ERROR_DAILY_LIMIT,
        "RATE_LIMIT": S.ALTERNATIVE_ERROR_BUSY,
        "USERNAME": S.ALTERNATIVE_ERROR_USERNAME,
        "PASSWORD": S.ALTERNATIVE_ERROR_PASSWORD,
        "VERIFICATION_CODE": S.ALTERNATIVE_ERROR_CODE,
    }
    code = getattr(exc, "code", "")
    if isinstance(code, str) and code in texts:
        return texts[code]
    if isinstance(exc, AlternativeCatalogError) and exc.status in (429, 503):
        return S.ALTERNATIVE_ERROR_BUSY
    return str(exc)


# The product table at 100 % scaling: as wide (narrower windows scroll it sideways), and its order
# number and file name columns.
_TABLE_WIDTH = 1130.0
_ORDER_WIDTH = 130.0
_FILE_WIDTH = 250.0


def _fitting(header: str, widest: str = "") -> float:
    """The width of a column as wide as its header or its widest value."""
    text = max(imgui.calc_text_size(header).x, imgui.calc_text_size(widest).x)
    return text + px(8)


def _widest_time() -> str:
    """The widest time of an update, in the regional formats."""
    return date_time_text(WIDEST)


class AlternativeCatalogPanel:
    def __init__(
        self,
        client: AlternativeCatalogClient,
        import_product: Callable[[bytes], int],
        *,
        request_password: Callable[[Callable[[], None]], None] | None = None,
    ) -> None:
        self._client = client
        self._import_product = import_product
        # Asks for a product database's password; the callable given runs once it is stored.
        self._request_password = request_password
        self._downloaded: bytes | None = None
        # What of the product database converted last could not be converted.
        self._left_out: list[LeftOut] = []
        self._base_url = client.settings.base_url
        self._user = client.settings.user
        self._password = ""
        self._email = ""
        self._repeat = ""
        self._code = ""
        self._query = ""
        self._search_key: tuple[str, int] | None = None
        self._entries: list[AlternativeEntry] = []
        self._selected: AlternativeEntry | None = None
        self._message = ""
        self._registration = ""
        self._settings_key = (client.settings.base_url, client.settings.user)
        self._future: Future[Any] | None = None
        self._action = ""
        self._stop = threading.Event()
        self._refresh_thread: threading.Thread | None = None
        self._registration_requested = False
        # (catalog generation, its number of manufacturers).
        self._manufacturers: tuple[int, int] = (-1, 0)

    def start(self) -> None:
        """Refresh now and hourly, keeping the cached catalog usable on failure. Started when the
        tab is first shown: loading and checking the index takes seconds and tens of MB, which
        a session that never looks at it does not need."""
        if self._refresh_thread is not None:
            return

        def refresh() -> None:
            while not self._stop.is_set():
                with contextlib.suppress(Exception):
                    self._client.refresh()
                if self._stop.wait(3600):
                    break

        self._refresh_thread = threading.Thread(
            target=refresh, name="alternative-index", daemon=True
        )
        self._refresh_thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._future is not None:
            self._future.cancel()
            self._future = None
        self._client.close()

    def _download(self, entry: AlternativeEntry) -> bytes:
        """The file of ``entry`` as ``.knxprod`` bytes (on the worker thread): a ``.vd1``-``.vd5``
        product database is converted here, which can take minutes."""
        return self._convert(self._client.download(entry.id))

    def _convert(self, data: bytes) -> bytes:
        from xknxeditor.app.plugins.catalog.service import CatalogService

        # Kept for converting it again once a password it needs is given.
        self._downloaded = data
        left_out: list[LeftOut] = []
        converted = CatalogService.knxprod_bytes(
            data, cancel=self._stop, left_out=left_out.append
        )
        self._left_out = left_out
        return converted

    def _ask_password(self) -> bool:
        """After a download that needs a password: ask for it, then convert the file again."""
        data = self._downloaded
        if self._request_password is None or data is None:
            return False
        self._request_password(
            lambda: self._submit("download", lambda: self._convert(data))
        )
        return True

    def _submit(self, action: str, fn: Callable[[], Any]) -> None:
        if self._future is None and not self._stop.is_set():
            self._action = action
            self._message = ""
            future: Future[Any] = Future()
            self._future = future

            def work() -> None:
                if not future.set_running_or_notify_cancel():
                    return
                try:
                    future.set_result(fn())
                except Exception as exc:
                    future.set_exception(exc)

            running_tasks.start(
                AppS.URL_DOWNLOADING,
                work,
                name="alternative-catalog",
                asks=action == "download",
                # Ends the conversion of a product database; the panel is not used again.
                cancel=self._stop.set,
            )

    def poll(self) -> None:
        if self._future is None or not self._future.done():
            return
        try:
            result = self._future.result()
            if self._action == "download":
                # The count is of the versions new in the catalog.
                count = self._import_product(result)
                self._message = (
                    S.ALTERNATIVE_IMPORTED(count).format(count=count)
                    if count
                    else AppS.URL_IMPORT_EMPTY
                )
                if self._left_out:
                    named = left_out_text([("", part) for part in self._left_out])
                    self._message = f"{self._message}\n\n{named}"
            elif self._action == "registration":
                self._registration = result["status"]
                # The server's message is in its own language; a known state has a text of
                # ours below (in the UI's language), which says the same.
                known = result["status"] in ("unverified", "pending")
                self._message = "" if known else result["message"]
                self._user = self._client.settings.user
                self._password = self._repeat = self._code = ""
            else:
                self._message = ""
        except PasswordRequired as exc:
            if not self._ask_password():
                self._message = error_text(exc)
        except Exception as exc:
            self._message = error_text(exc)
        finally:
            self._future = None
            if self._action == "download":
                self._downloaded = None

    def render(self) -> None:
        self.start()
        settings_key = self._client.settings.base_url, self._client.settings.user
        if settings_key != self._settings_key:
            self._base_url, self._user = settings_key
            self._password = ""
            self._settings_key = settings_key
        status = self._client.status()
        imgui.begin_disabled(self._future is not None)
        if collapsing_header(AppS.SETTINGS_TITLE):
            self._render_settings()
            # Where the section ends.
            imgui.separator()
        if imgui.button(S.BTN_ONLINE_CATALOG):
            self._submit("refresh", self._client.refresh)
        same_line_if_fits(button_width(S.ALTERNATIVE_WEBSITE))
        if imgui.button(S.ALTERNATIVE_WEBSITE):
            open_url(self._client.settings.base_url)
        imgui.end_disabled()
        self._render_status(status)
        if self._message or status["error"]:
            imgui.text_wrapped(self._message or status["error"])
        self._render_registration_dialog()
        imgui.separator()
        self._query = filter_box(
            "##alternative_search", S.ONLINE_SEARCH_HINT, self._query
        )
        key = self._query, self._client.generation
        reset_scroll = key != self._search_key
        if key != self._search_key:
            self._entries, _ = self._client.search(self._query)
            if self._search_key is not None and self._search_key[1] != key[1]:
                self._selected = None
            self._search_key = key
        if self._selected is not None:
            self._render_details(self._selected)
        # As in the Online tab: while searching, how many products match, above them.
        if self._query.strip():
            imgui.text_disabled(
                S.ONLINE_MATCH_COUNT(len(self._entries)).format(
                    count=len(self._entries)
                )
            )
        flags = (
            imgui.TableFlags_.scroll_y
            | imgui.TableFlags_.row_bg
            | imgui.TableFlags_.resizable
            | imgui.TableFlags_.sizing_fixed_fit
        )
        if begin_data_table(
            "##alternative_products_v7", 9, flags, min_width=_TABLE_WIDTH
        ):
            if reset_scroll:
                imgui.set_scroll_y(0)
                imgui.set_scroll_x(0)
            # The name takes the width the other columns leave, so no empty space follows them.
            imgui.table_setup_column(
                S.CATALOG_DETAIL_MANUFACTURER,
                imgui.TableColumnFlags_.width_fixed,
                _fitting(S.CATALOG_DETAIL_MANUFACTURER),
            )
            imgui.table_setup_column(
                S.CATALOG_DETAIL_NAME, imgui.TableColumnFlags_.width_stretch, 1.0
            )
            # The short values as wide as their header or their widest value.
            for name, width in (
                (S.CATALOG_DETAIL_ORDER, px(_ORDER_WIDTH)),
                (S.ALTERNATIVE_VERSION, _fitting(S.ALTERNATIVE_VERSION)),
                (S.ALTERNATIVE_FILE, px(_FILE_WIDTH)),
                (S.CATALOG_DETAIL_APPLICATION, _fitting(S.CATALOG_DETAIL_APPLICATION)),
                (S.ALTERNATIVE_MASK, _fitting(S.ALTERNATIVE_MASK)),
                (
                    S.ALTERNATIVE_SIZE,
                    _fitting(S.ALTERNATIVE_SIZE, human_size(1023 << 20)),
                ),
                (
                    S.ALTERNATIVE_UPDATED,
                    _fitting(S.ALTERNATIVE_UPDATED, _widest_time()),
                ),
            ):
                imgui.table_setup_column(
                    name, imgui.TableColumnFlags_.width_fixed, width
                )
            data_table_headers()
            clipper = imgui.ListClipper()
            clipper.begin(len(self._entries))
            while clipper.step():
                for i in range(clipper.display_start, clipper.display_end):
                    entry = self._entries[i]
                    imgui.table_next_row()
                    imgui.table_next_column()
                    imgui.text_unformatted(" ".join(entry.manufacturer.splitlines()))
                    imgui.table_next_column()
                    imgui.push_id(entry.id)
                    if row_selectable(
                        " ".join(entry.name.splitlines()),
                        self._selected == entry,
                        imgui.SelectableFlags_.span_all_columns,
                    )[0]:
                        self._selected = entry
                    imgui.pop_id()
                    for value in (
                        ", ".join(entry.order_numbers),
                        ", ".join(
                            program_version_text(p["version"]) for p in entry.programs
                        ),
                        entry.file_name,
                        ", ".join(p["applicationNumber"] for p in entry.programs),
                        ", ".join(p["maskVersion"] for p in entry.programs),
                        human_size(entry.size),
                        updated_time(entry.updated),
                    ):
                        imgui.table_next_column()
                        imgui.text_unformatted(" ".join(value.splitlines()))
            imgui.end_table()

    def _render_status(self, status: dict[str, Any]) -> None:
        """While fetching (also the refresh started when the tab is first shown): the loading
        note; else the catalog's date and size, greyed, beside the buttons when it fits (as the
        Online tab shows its product index)."""
        imgui.same_line()
        if self._future is not None or status.get("loading"):
            loading("##alternative-loading", S.ONLINE_LOADING_PRODUCTS)
            return
        if status["count"]:
            manufacturers = self._manufacturer_count()
            products = status["count"]
            text = S.ONLINE_INDEX_STATUS.format(
                date=fetched_date(status["generated_at"]),
                manufacturers=S.ONLINE_INDEX_MANUFACTURERS(manufacturers).format(
                    count=manufacturers
                ),
                products=S.ONLINE_INDEX_PRODUCTS(products).format(count=products),
            )
        else:
            text = S.ONLINE_INDEX_NONE
        if not fits_beside(imgui.calc_text_size(text).x):
            imgui.new_line()
        imgui.push_style_color(
            imgui.Col_.text, imgui.get_style_color_vec4(imgui.Col_.text_disabled)
        )
        imgui.text_wrapped(text)
        imgui.pop_style_color()

    def _manufacturer_count(self) -> int:
        """How many manufacturers the catalog has products of (counted once per catalog)."""
        generation = self._client.generation
        if self._manufacturers[0] != generation:
            entries, _ = self._client.search()
            self._manufacturers = (
                generation,
                len({entry.manufacturer_id or entry.manufacturer for entry in entries}),
            )
        return self._manufacturers[1]

    def _render_registration_dialog(self) -> None:
        """Registering at the catalog server, in a dialog of its own (Register…)."""
        title = f"{S.ALTERNATIVE_REGISTER}###alternative_registration"
        if self._registration_requested:
            imgui.open_popup(title)
            self._registration_requested = False
        if not begin_dialog(title, width=460.0):
            return
        imgui.begin_disabled(self._future is not None)
        self._render_registration()
        imgui.end_disabled()
        if self._future is not None:
            loading("##registration-loading", S.ONLINE_LOADING)
        elif self._message:
            imgui.text_wrapped(self._message)
        if self._registration == "unverified":
            imgui.text_wrapped(S.ALTERNATIVE_VERIFY_HINT)
        elif self._registration == "pending":
            imgui.text_wrapped(S.ALTERNATIVE_PENDING)
        if dialog_buttons(AppS.BTN_CLOSE) is not None:
            imgui.close_current_popup()
        end_dialog()

    def render_settings_form(self) -> None:
        """The server URL and login form, for the Settings window (same client, same state)."""
        self._render_settings()

    def _render_settings(self) -> None:
        for label, attr, flags in (
            (S.ALTERNATIVE_URL, "_base_url", 0),
            (S.ALTERNATIVE_USER, "_user", 0),
            (AppS.PASSWORD_LABEL, "_password", imgui.InputTextFlags_.password),
        ):
            imgui.text_unformatted(label)
            imgui.set_next_item_width(-1)
            _, value = imgui.input_text(
                "##alternative" + attr, getattr(self, attr), flags
            )
            setattr(self, attr, value)
        imgui.text_wrapped(S.ALTERNATIVE_PASSWORD_HINT)
        if imgui.button(S.ALTERNATIVE_SAVE):
            try:
                self._client.configure(
                    self._base_url, self._user, self._password or None
                )
                self._password = ""
                self._message = ""
                self._selected = None
                self._submit("refresh", self._client.refresh)
            except Exception as exc:
                self._message = error_text(exc)
        # No account yet: registering at the server, in a dialog.
        same_line_if_fits(button_width(S.ALTERNATIVE_REGISTER_OPEN))
        if imgui.button(S.ALTERNATIVE_REGISTER_OPEN):
            self._registration_requested = True

    def _render_registration(self) -> None:
        imgui.text_wrapped(f"{S.ALTERNATIVE_URL}: {self._client.settings.base_url}")
        imgui.text_wrapped(S.ALTERNATIVE_REGISTRATION_HINT)
        for label, attr, flags in (
            (S.ALTERNATIVE_USER, "_user", 0),
            (S.ALTERNATIVE_EMAIL, "_email", 0),
            (AppS.PASSWORD_LABEL, "_password", imgui.InputTextFlags_.password),
            (AppS.PASSWORD_REPEAT_LABEL, "_repeat", imgui.InputTextFlags_.password),
        ):
            imgui.text_unformatted(label)
            imgui.set_next_item_width(-1)
            _, value = imgui.input_text(
                "##registration" + attr, getattr(self, attr), flags
            )
            setattr(self, attr, value)
        if imgui.button(S.ALTERNATIVE_REGISTER):
            if self._password != self._repeat:
                self._message = AppS.PASSWORD_MISMATCH
            else:
                user, email, password = self._user, self._email, self._password
                self._submit(
                    "registration", lambda: self._client.register(user, email, password)
                )
        same_line_if_fits(button_width(S.ALTERNATIVE_RESUME))
        if imgui.button(S.ALTERNATIVE_RESUME):
            try:
                self._client.configure(
                    self._base_url, self._user, self._password or None
                )
                self._password = self._repeat = ""
                self._submit("registration", self._client.resume_registration)
            except Exception as exc:
                self._message = error_text(exc)
        imgui.text_unformatted(S.ALTERNATIVE_CODE)
        imgui.set_next_item_width(-1)
        _, self._code = imgui.input_text("##registration_code", self._code)
        if imgui.button(S.ALTERNATIVE_VERIFY):
            code = self._code
            self._submit("registration", lambda: self._client.verify_registration(code))
        same_line_if_fits(button_width(S.ALTERNATIVE_RESEND))
        if imgui.button(S.ALTERNATIVE_RESEND):
            self._submit("registration", self._client.resend_registration_code)

    def _render_details(self, entry: AlternativeEntry) -> None:
        if tree_node(S.CATALOG_DETAIL_TITLE):
            # The details with the copy button (all of them, as JSON) right of them.
            slot = icon_button_width(ICON_COPY) + imgui.get_style().item_spacing.x
            imgui.begin_child("##alternative_details", imgui.ImVec2(-slot, 180))
            for label, value in (
                (S.CATALOG_DETAIL_NAME, entry.name),
                (
                    S.CATALOG_DETAIL_MANUFACTURER,
                    f"{entry.manufacturer_id} ({entry.manufacturer})",
                ),
                (S.CATALOG_DETAIL_ORDER, ", ".join(entry.order_numbers)),
                (S.ALTERNATIVE_FILE, entry.file_name),
                (S.ALTERNATIVE_SIZE, human_size(entry.size)),
                (S.ALTERNATIVE_UPDATED, updated_time(entry.updated)),
                ("ID", entry.id),
                ("SHA-256", entry.sha256),
                ("URL", self._client.settings.base_url + entry.download_url),
            ):
                imgui.text_wrapped(f"{label}: {value}")
            for program in entry.programs:
                imgui.separator()
                imgui.text_wrapped(
                    f"{program['name']}\n{program['key']}\n{program['displayKey']}"
                )
                imgui.text_wrapped(
                    f"{program['manufacturerId']} ({program['manufacturer']})"
                )
                imgui.text_wrapped(
                    f"{S.CATALOG_DETAIL_APPLICATION}: {program['applicationNumber']}\n{S.CATALOG_DETAIL_VERSION}: {program_version_text(program['version'])} (0x{program['version']})\n{S.ALTERNATIVE_MASK}: {program['maskVersion']}"
                )
                imgui.text_wrapped(
                    f"{S.CATALOG_DETAIL_ORDER}: {', '.join(program['orderNumbers'])}"
                )
                for name in program["productNames"]:
                    imgui.text_wrapped(name)
            imgui.end_child()
            imgui.same_line()
            copy_button(
                "alternative_metadata",
                json.dumps(entry.as_dict(), ensure_ascii=False, indent=2),
            )
            imgui.tree_pop()
        imgui.begin_disabled(self._future is not None)
        if imgui.button(S.ONLINE_DOWNLOAD):
            self._submit("download", lambda: self._download(entry))
        imgui.end_disabled()
