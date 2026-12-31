import re
import threading
from collections.abc import Generator
from contextlib import contextmanager

from imgui_bundle import imgui

from editor_gui import file_dialogs, web
from editor_gui.app._declared import Declared
from editor_gui.app.export_ways import (
    ExportWay,
    chosen_way,
    outcome_color,
    way_outcome,
)
from editor_gui.os_open import open_url
from editor_gui.strings import S
from editor_gui.theme import status_color
from editor_gui.widgets.checkbox import (
    checkbox,
    checkbox_text_indent,
    wrapped_radio_button,
)
from editor_gui.widgets.combo import begin_combo, combo_entry, end_combo
from editor_gui.widgets.dialog import (
    begin_dialog,
    closed_by_error,
    dialog_buttons,
    end_dialog,
    keep_dialog_open,
)
from editor_gui.widgets.dpi import px_vec2
from editor_gui.widgets.fonts import fitted_heading
from editor_gui.widgets.icon_button import ICON_COPY, copy_button, icon_button_width
from editor_gui.widgets.tree import collapsing_header
from xknxeditor.app.cache import helper_build_dir
from xknxeditor.app.export_outcome import ExportOutcome, ExportTarget, export_target
from xknxeditor.app.myknx_oauth import (
    load_cached_credentials as load_myknx_oauth_credentials,
)
from xknxeditor.app.myknx_oauth import resolve_credentials as resolve_oauth_credentials
from xknxeditor.app.myknx_oauth import save_credentials as save_myknx_oauth_credentials
from xknxeditor.app.settings import load_settings, save_settings
from xknxeditor.proj import (
    MYKNX_DLL_NAME,
    MyKnxError,
    MyKnxSession,
    default_myknx_dll_path,
    detect_local_ets,
    extract_oauth_credentials,
    fetch_myknx_products,
    myknx_certificate_signer,
    session_certificate_signer,
    session_products,
    signing_key_is_placeholder,
)
from xknxeditor.proj.core import project_store

__all__ = [
    "ExportSigningMixin",
    "resolve_oauth_credentials",
    "save_myknx_oauth_credentials",
]


def _myknx_product_name(product: dict[str, object], pid: str) -> str:
    """Best-effort human-readable name for a MyKnx product/license, else the id.

    The exact field name depends on the account's products, so try the known keys first and then
    any string-valued field whose key looks like a name/description (case-insensitive) and differs
    from the id. Returns ``pid`` when nothing usable is found (the caller renders the id alone)."""
    for key in ("name", "productName", "productType", "product_type", "description"):
        value = product.get(key)
        if isinstance(value, str) and value.strip() and value != pid:
            return value
    for key, value in product.items():
        if (
            ("name" in key.lower() or "description" in key.lower())
            and isinstance(value, str)
            and value.strip()
            and value != pid
        ):
            return value
    return pid


def _title_in_front(label: str, value_x: float, *, dim: bool = True) -> None:
    """``label`` as the title of the field that follows, which starts at ``value_x``. ``dim`` greys
    the label (the default for secondary fields); pass ``dim=False`` to keep it at full contrast."""
    imgui.align_text_to_frame_padding()
    if dim:
        imgui.text_disabled(label)
    else:
        imgui.text(label)
    imgui.same_line(value_x)


@contextmanager
def disabled(when: bool) -> Generator[None]:
    imgui.begin_disabled(when)
    try:
        yield
    finally:
        imgui.end_disabled()


@contextmanager
def _framed(str_id: str) -> Generator[None]:
    """A framed page with what the chosen way asks for, as high as its content."""
    imgui.spacing()
    imgui.push_style_color(imgui.Col_.child_bg, imgui.ImVec4(0.0, 0.0, 0.0, 0.0))
    imgui.begin_child(
        str_id,
        imgui.ImVec2(0.0, 0.0),
        imgui.ChildFlags_.borders | imgui.ChildFlags_.auto_resize_y,
    )
    imgui.pop_style_color()
    try:
        yield
    finally:
        imgui.end_child()


def _dim_text(text: str) -> None:
    imgui.push_style_color(
        imgui.Col_.text, imgui.get_style_color_vec4(imgui.Col_.text_disabled)
    )
    imgui.text_wrapped(text)
    imgui.pop_style_color()


def _render_outcome(outcome: ExportOutcome) -> None:
    """Whether ETS will open the file, with the reasons, as the summary after the export says it."""
    imgui.push_style_color(imgui.Col_.text, outcome_color(outcome))
    imgui.text_wrapped(outcome.text)
    imgui.pop_style_color()


def _wrap_text(text: str, width: float) -> str:
    """Hard-wrap each line to ``width`` pixels of the current font, preserving blank lines and
    indentation. The continuation lines of a numbered step ("1. …") start under its text.

    imgui's read-only multiline input keeps the text selectable/copyable but does NOT word-wrap,
    so long lines get clipped on the right. Pre-wrapping here gives readable, non-clipped text while
    staying copyable. Long tokens (Windows paths, ``P-XXXX_M-dummy``) are never split.
    """
    space = imgui.calc_text_size(" ").x or 1.0
    out: list[str] = []
    for line in text.split("\n"):
        if not line.strip():
            out.append("")
            continue
        indent = line[: len(line) - len(line.lstrip())]
        hanging = indent
        marker = re.match(r"\s*\d+\.\s+", line)
        if marker is not None:
            # Spaces as wide as the indentation and the number in front of the text.
            hanging = " " * round(imgui.calc_text_size(marker.group(0)).x / space)
        current = indent
        for word in line.split():
            candidate = f"{current} {word}" if current.strip() else current + word
            if current.strip() and imgui.calc_text_size(candidate).x > width:
                out.append(current)
                current = hanging + word
            else:
                current = candidate
        out.append(current)
    return "\n".join(out)


class ExportSigningMixin(Declared):
    def _begin_export_sign_prompt(self, dest: str, session: int) -> None:
        """Ask about MyKnx certificate signing before running the export of the project of
        ``session`` to ``dest``."""
        self._export_pending = (dest, session)
        self._myknx_prompt_requested = True
        # Replacing loses what was changed in ETS, so it is asked for again on every export.
        self._ets_replace_in_store = False
        # Re-probe for a local ETS each time the dialog opens, so installing ETS (or the .NET SDK)
        # between opens is picked up without restarting the app.
        self._ets_install_checked = False

    def _start_myknx_login(self) -> None:
        """Log into MyKnx and fetch the account's licenses on a worker thread."""
        if self._myknx_login_thread and self._myknx_login_thread.is_alive():
            return
        self._myknx_login_error = ""
        self._myknx_products = None
        self._myknx_oauth_session = None
        self._myknx_2fa_prompt = False
        self._myknx_login_thread = threading.Thread(
            target=self._run_myknx_login, daemon=True
        )
        self._myknx_login_thread.start()

    def _start_myknx_oauth_login(self) -> None:
        """Run the OAuth device-code (2FA) sign-in on a worker thread (opens the browser)."""
        if self._myknx_login_thread and self._myknx_login_thread.is_alive():
            return
        self._myknx_login_error = ""
        self._myknx_products = None
        self._myknx_oauth_session = None
        self._myknx_oauth_user_code = ""
        self._myknx_oauth_url = ""
        self._myknx_login_thread = threading.Thread(
            target=self._run_myknx_oauth_fallback, daemon=True
        )
        self._myknx_login_thread.start()

    def _run_myknx_login(self) -> None:
        # Worker thread: network only, never imgui. Result is read on the UI thread next frame.
        try:
            products = fetch_myknx_products(self._myknx_username, self._myknx_password)
        except MyKnxError as e:
            # HTTP 401 is ambiguous: the server returns the same generic message for a wrong
            # password and for a 2FA account (which cannot use the username/password login). Ask the
            # user which it is instead of guessing.
            if e.status == 401:
                self._myknx_2fa_prompt = True
                self._myknx_products = []
                return
            self._myknx_login_error = str(e)
            self._myknx_products = []
        except Exception as e:  # network/other errors
            self._myknx_login_error = str(e)
            self._myknx_products = []
        else:
            self._set_myknx_products(products)

    def _run_myknx_oauth_fallback(self) -> None:
        # Worker thread: run the device-code flow (opens the browser via on_verification), then fetch
        # the licenses from the session.
        self._myknx_oauth_user_code = ""
        try:
            client_id, client_secret = resolve_oauth_credentials()
        except Exception as e:
            # No credentials configured and none extractable: point the user at the config modal.
            self._myknx_login_error = str(e)
            self._myknx_products = []
            return
        try:
            session = MyKnxSession(access_token="")
            session.oauth_login(client_id, client_secret, self._on_oauth_verification)
            products = session_products(session)
        except Exception as e:
            self._myknx_login_error = str(e)
            self._myknx_products = []
            return
        self._myknx_oauth_session = session
        self._set_myknx_products(products)

    def _on_oauth_verification(self, url: str, user_code: str) -> None:
        # Called from the login worker: open the sign-in page and surface the code for the modal.
        self._myknx_oauth_user_code = user_code
        self._myknx_oauth_url = url
        try:
            opened = open_url(url)
        except Exception as e:
            opened = False
            self._log.warning("myknx 2fa browser open failed", url=url, error=str(e))
        self._log.info(
            "myknx 2fa verification url", url=url, user_code=user_code, opened=opened
        )

    def _set_myknx_products(self, products: list[dict[str, object]]) -> None:
        # Login succeeded: remember the username (not the password) for next time.
        if self._myknx_username:
            data = load_settings("app")
            if data.get("myknx_username") != self._myknx_username:
                data["myknx_username"] = self._myknx_username
                save_settings("app", data)
        items: list[tuple[str, str, bool]] = []
        if products:
            # The label falls back to the raw id when no name field is recognized; log the actual
            # keys once so an unrecognized schema can be mapped without a live capture.
            self._log.info(
                "myknx products", count=len(products), keys=sorted(products[0])
            )
        for p in products:
            pid = str(p.get("id") or p.get("productId") or "")
            if not pid:
                continue
            name = _myknx_product_name(p, pid)
            lic = str(p.get("licenseNumber") or "")
            # A product has no unique name (several share a product-type name), so pair the name
            # with the license number; fall back to the raw id when neither is available.
            label = (
                "  -  ".join(x for x in (name if name != pid else "", lic) if x) or pid
            )
            # Only cloud-capable, non-expired licenses can produce an online certificate (the cloud
            # filter). The others stay visible but disabled, with the reason appended to the label.
            expired = bool(p.get("isExpired"))
            cloud = bool(p.get("cloud_capable"))
            enabled = cloud and not expired
            if not enabled:
                reason = S.MYKNX_SIGN_EXPIRED if expired else S.MYKNX_SIGN_NO_CLOUD
                label = f"{label}  ({reason})"
            items.append((pid, label, enabled))
        self._myknx_products = items
        enabled_pids = {pid for pid, _, enabled in items if enabled}
        if self._myknx_selected_pid not in enabled_pids:
            # Prefer the first signable license; leave empty (Sign disabled) when none qualifies.
            self._myknx_selected_pid = (
                next(iter(enabled_pids), "") if enabled_pids else ""
            )

    def _render_myknx_sign_modal(self) -> None:
        """After the save dialog, ask what the file is for, and show only what that needs: the ways
        to export it, and below them whether ETS will open the file."""
        if closed_by_error(S.MYKNX_SIGN_TITLE):
            self._export_pending = None
        pending = self._export_pending
        if (
            pending is not None
            and self._project_service.download_generation != pending[1]
        ):
            # Another project is open than the one to export.
            self._refuse_export(pending[0])
            self._export_pending = pending = None
        if pending is not None and not keep_dialog_open(S.MYKNX_SIGN_TITLE):
            return
        if self._myknx_prompt_requested:
            self._myknx_prompt_requested = False
            self._myknx_products = None  # fresh login each export
            self._myknx_login_error = ""
        # Fixed width so the wrapped text actually wraps and labels aren't pushed off-screen
        # (auto-resize + full-width inputs made this window span the whole screen before).
        if not begin_dialog(S.MYKNX_SIGN_TITLE, width=700.0):
            return
        if pending is None:
            imgui.close_current_popup()
            end_dialog()
            return
        dest, session = pending
        if not self._ets_install_checked:
            self._ets_install_checked = True
            self._probe_ets()
        # Lock the credential fields, and the choices that would hide them, while a login is in
        # flight so an in-flight response for old credentials can't populate licenses after the
        # fields changed (which would sign with new credentials against the old account's product id).
        logging_in = bool(
            self._myknx_login_thread and self._myknx_login_thread.is_alive()
        )
        with disabled(logging_in):
            target = self._render_export_target()
        imgui.spacing()
        has_key = not signing_key_is_placeholder()
        way = ExportWay.NONE
        selected_pid = ""
        if target is ExportTarget.EDITOR:
            imgui.text_wrapped(S.EXPORT_NEEDS_EDITOR)
        else:
            imgui.text_wrapped(
                S.EXPORT_NEEDS_ETS5
                if target is ExportTarget.ETS5
                else S.EXPORT_NEEDS_ETS6
            )
            imgui.spacing()
            with disabled(logging_in):
                way = self._render_export_ways(target, has_key)
            if way is ExportWay.MYKNX:
                with _framed("##myknx_page"):
                    selected_pid = self._render_myknx_login_tab(logging_in)
            elif way is ExportWay.DONGLE:
                with _framed("##dongle_page"):
                    self._render_dongle_tab()
            elif way is ExportWay.ETS:
                with _framed("##ets_page"):
                    self._render_ets_local_tab(target)
            if way.needs_key and not has_key:
                imgui.spacing()
                imgui.text_wrapped(S.SIGNING_KEY_EXPLAINED)
                if imgui.button(S.SIGNING_KEY_SET):
                    imgui.open_popup(S.SIGNING_KEY_TITLE)
            # Child modal: closing it returns to the export dialog.
            self._render_signing_key_modal()
            # OAuth-credentials config modal: opened automatically from "Start 2FA sign-in" when no
            # credentials are available yet (no manual button).
            if self._myknx_open_oauth_config:
                imgui.open_popup(S.MYKNX_OAUTH_TITLE)
                self._myknx_open_oauth_config = False
            self._render_myknx_oauth_modal()
        imgui.spacing()
        self._render_remove_unused()
        # Version 6 can take the project into its project store instead of a file.
        add_to_store = (
            way is ExportWay.ETS
            and target is ExportTarget.ETS6
            and self._ets_add_to_store
        )
        imgui.spacing()
        if not add_to_store:
            _render_outcome(way_outcome(target, way, signing_key=has_key))
        if target is not ExportTarget.EDITOR and way.needs_key:
            _dim_text(S.EXPORT_BEFORE_NOTE)

        dongle = way is ExportWay.DONGLE
        ready = way is not ExportWay.MYKNX or (bool(selected_pid) and not logging_in)
        clicked = dialog_buttons(
            S.MYKNX_DONGLE_EXPORT_STORE if dongle or add_to_store else S.BTN_EXPORT,
            S.BTN_CANCEL,
            enabled=[ready, True],
        )
        if clicked is not None:
            self._export_pending = None
            imgui.close_current_popup()
        if clicked == 0:
            if way is ExportWay.ETS:
                # The installed tool imports and re-exports the project, so it writes the
                # certificate.
                self._ets_is5 = target is ExportTarget.ETS5
                self._do_export_via_ets(
                    dest,
                    session,
                    accept_untested=self._ets_accept_untested,
                    add_to_store=add_to_store,
                    replace=add_to_store and self._ets_replace_in_store,
                )
            elif dongle:
                # The dongle way writes the project into the ETS 6 ProjectStore instead of a file.
                # ETS 5 ProjectStore export is disabled for now: a fresh ETS 5 store still needs
                # the split manufacturer cache (H/C/A + binary COC/PC/CPC) this writer does not
                # produce yet, without which ETS 5 can crash opening an area with devices, so the
                # way is not offered for ETS 5. Re-enable when the cache is produced:
                # self._begin_projectstore_export(project_store.StoreFormat.ETS5, session)
                self._begin_projectstore_export(project_store.StoreFormat.ETS6, session)
            elif way is ExportWay.MYKNX:
                # An OAuth (2FA) session is already authenticated; otherwise sign with
                # username/password.
                if self._myknx_oauth_session is not None:
                    signer = session_certificate_signer(
                        self._myknx_oauth_session, selected_pid
                    )
                else:
                    signer = myknx_certificate_signer(
                        self._myknx_username, self._myknx_password, selected_pid
                    )
                self._do_export_knxproj(dest, session, signer)
            else:
                self._do_export_knxproj(dest, session)
        end_dialog()

    def _render_export_target(self) -> ExportTarget:
        """The first question: what the file is for."""
        fitted_heading(S.EXPORT_FOR_QUESTION)
        chosen = export_target(self._export_schema, self._export_for_editor)
        for target, label in (
            (ExportTarget.ETS6, ExportTarget.ETS6.ets_name),
            (ExportTarget.ETS5, ExportTarget.ETS5.ets_name),
            (ExportTarget.EDITOR, S.EXPORT_FOR_EDITOR),
        ):
            if wrapped_radio_button(f"{label}##for_{target}", target is chosen):
                self._set_export_target(target)
                chosen = target
        return chosen

    def _render_export_ways(self, target: ExportTarget, has_key: bool) -> ExportWay:
        """The ways to export for ``target``, each with what it needs. One that cannot be used on
        this computer is gray, with the reason."""
        no_ets = self._ets_unavailable(target)
        chosen = chosen_way(
            target,
            self._export_method_ets5
            if target is ExportTarget.ETS5
            else self._export_method,
            has_ets=not no_ets,
            has_key=has_key,
        )

        def offer(way: ExportWay, label: str, text: str, reason: str = "") -> None:
            nonlocal chosen
            with disabled(bool(reason)):
                if wrapped_radio_button(f"{label}##way_{way}", way is chosen):
                    self._set_export_method(way, target)
                    chosen = way
            indent = checkbox_text_indent()
            imgui.indent(indent)
            _dim_text(text)
            if reason:
                _dim_text(reason)
            imgui.unindent(indent)

        if target is ExportTarget.ETS5:
            offer(ExportWay.NONE, S.EXPORT_WAY_KEY, S.EXPORT_WAY_KEY_HELP)
            offer(ExportWay.ETS, S.MYKNX_ETS_TAB, S.EXPORT_WAY_ETS5_HELP, no_ets)
            if chosen is ExportWay.MYKNX:
                imgui.set_next_item_open(True, imgui.Cond_.appearing)
            if collapsing_header(S.EXPORT_OTHER_WAYS):
                offer(ExportWay.MYKNX, S.MYKNX_SIGN_TAB, S.EXPORT_WAY_MYKNX_HELP)
        else:
            offer(ExportWay.ETS, S.MYKNX_ETS_TAB, S.EXPORT_WAY_ETS6_HELP, no_ets)
            offer(ExportWay.DONGLE, S.MYKNX_DONGLE_TAB, S.EXPORT_WAY_DONGLE_HELP)
            offer(ExportWay.MYKNX, S.MYKNX_SIGN_TAB, S.EXPORT_WAY_MYKNX_HELP)
            offer(ExportWay.NONE, S.EXPORT_WAY_NONE, S.EXPORT_WAY_NONE_HELP)
        return chosen

    def _render_remove_unused(self) -> None:
        changed, self._export_remove_unused = checkbox(
            S.EXPORT_REMOVE_UNUSED, self._export_remove_unused
        )
        if changed:
            data = load_settings("app")
            data["export_remove_unused_products"] = self._export_remove_unused
            save_settings("app", data)
        # The note next to the checkbox; it wraps below its start where the line is too short.
        imgui.same_line()
        _dim_text(S.EXPORT_REMOVE_UNUSED_HELP)

    def _render_myknx_login_tab(self, logging_in: bool) -> str:
        """Credentials, login and license choice. Returns the selected product id ("" if none)."""
        # The fields' titles in front of them, every field from the same column.
        self._sign_title_w = (
            max(
                imgui.calc_text_size(label).x
                for label in (
                    S.MYKNX_SIGN_USERNAME,
                    S.MYKNX_SIGN_PASSWORD,
                    S.MYKNX_SIGN_LICENSE,
                )
            )
            + imgui.get_style().item_spacing.x
        )
        # An ETS running with the same account claims the license for its own session.
        imgui.push_style_color(imgui.Col_.text, status_color("error"))
        imgui.text_wrapped(S.MYKNX_SIGN_ETS_RUNNING)
        imgui.pop_style_color()
        imgui.spacing()
        # Titles in front of the fields. Editing credentials invalidates a previous login.
        if logging_in:
            imgui.begin_disabled()
        _title_in_front(S.MYKNX_SIGN_USERNAME, self._sign_value_x())
        imgui.set_next_item_width(-1)
        user_changed, self._myknx_username = imgui.input_text(
            "##myknx_user", self._myknx_username
        )
        _title_in_front(S.MYKNX_SIGN_PASSWORD, self._sign_value_x())
        imgui.set_next_item_width(-1)
        pw_changed, self._myknx_password = imgui.input_text(
            "##myknx_pw", self._myknx_password, imgui.InputTextFlags_.password
        )
        if logging_in:
            imgui.end_disabled()
        if (user_changed or pw_changed) and self._myknx_products is not None:
            self._myknx_products = None  # credentials changed -> require re-login
            self._myknx_login_error = ""
            self._myknx_oauth_session = None
            self._myknx_2fa_prompt = False
        return self._render_myknx_license_section(logging_in)

    def _sign_value_x(self) -> float:
        """Where the login fields start in the current window (page)."""
        return imgui.get_cursor_start_pos().x + self._sign_title_w

    def _render_myknx_license_section(self, logging_in: bool) -> str:
        """Login button / license dropdown. Returns the selected product id ("" if none)."""
        if logging_in:
            imgui.text_disabled(S.MYKNX_SIGN_LOGGING_IN)
            if self._myknx_oauth_user_code:
                # Device-code flow: the browser is open; show the code the user must confirm.
                imgui.text_wrapped(
                    S.MYKNX_SIGN_2FA_WAITING.format(code=self._myknx_oauth_user_code)
                )
                if self._myknx_oauth_url:
                    # Show the URL too (selectable), in case the browser did not open.
                    imgui.set_next_item_width(-1)
                    imgui.input_text(
                        "##oauth_url",
                        self._myknx_oauth_url,
                        imgui.InputTextFlags_.read_only,
                    )
            return ""
        if self._myknx_2fa_prompt:
            # 401 is ambiguous (wrong password vs. 2FA account); let the user decide.
            imgui.text_colored(status_color("warning"), S.MYKNX_2FA_PROMPT)
            if imgui.button(S.MYKNX_2FA_REENTER, px_vec2(240, 0)):
                self._myknx_2fa_prompt = False
                self._myknx_products = None  # back to the credential fields
            imgui.same_line()
            if imgui.button(S.MYKNX_2FA_START, px_vec2(200, 0)):
                self._myknx_2fa_prompt = False
                # Need the OAuth client credentials first; if none are cached and ETS is not in a
                # standard path, open the config modal so the user can enter/extract them.
                if (
                    load_myknx_oauth_credentials() is None
                    and not default_myknx_dll_path()
                ):
                    self._myknx_open_oauth_config = True
                else:
                    self._start_myknx_oauth_login()
            return ""
        if self._myknx_products is None:
            can_login = bool(self._myknx_username and self._myknx_password)
            if not can_login:
                imgui.begin_disabled()
            imgui.set_cursor_pos_x(self._sign_value_x())
            if imgui.button(S.MYKNX_SIGN_LOGIN, px_vec2(150, 0)):
                self._start_myknx_login()
            if not can_login:
                imgui.end_disabled()
            return ""
        if self._myknx_login_error:
            imgui.text_colored(
                status_color("error"),
                S.MYKNX_SIGN_LOGIN_FAILED.format(error=self._myknx_login_error),
            )
            return ""
        if not self._myknx_products:
            imgui.text_disabled(S.MYKNX_SIGN_NO_LICENSES)
            return ""
        _title_in_front(S.MYKNX_SIGN_LICENSE, self._sign_value_x())
        current = next(
            (
                lbl
                for pid, lbl, _enabled in self._myknx_products
                if pid == self._myknx_selected_pid
            ),
            self._myknx_products[0][1],
        )
        imgui.set_next_item_width(-1)
        if begin_combo("##myknx_license", current):
            for pid, lbl, enabled in self._myknx_products:
                # Non-cloud/expired licenses stay visible but greyed out and unselectable, so the
                # user sees the whole account and why a license cannot sign online.
                if not enabled:
                    imgui.begin_disabled()
                    combo_entry(lbl, False)
                    imgui.end_disabled()
                elif combo_entry(lbl, pid == self._myknx_selected_pid):
                    self._myknx_selected_pid = pid
            end_combo()
        if not any(enabled for _pid, _lbl, enabled in self._myknx_products):
            imgui.push_style_color(imgui.Col_.text, status_color("warning"))
            imgui.text_wrapped(S.MYKNX_SIGN_NO_CLOUD_HINT)
            imgui.pop_style_color()
        return self._myknx_selected_pid

    def _render_signing_warning_modal(self) -> None:
        """One-time warning before an export whose folder signature would use a placeholder key:
        ETS rejects such a file on import. Shown once per session; confirming re-runs the export,
        and so does closing the Signing Key dialog opened from here once a key is set."""
        if closed_by_error(S.SIGNING_WARNING_TITLE):
            self._signing_warning_pending = None
        pending = self._signing_warning_pending
        if (
            pending is not None
            and self._project_service.download_generation != pending[1]
        ):
            # Another project is open than the one to export.
            self._refuse_export(pending[0])
            self._signing_warning_pending = pending = None
        if pending is not None and not keep_dialog_open(S.SIGNING_WARNING_TITLE):
            return
        if not begin_dialog(S.SIGNING_WARNING_TITLE, width=520.0):
            return
        if pending is None:
            imgui.close_current_popup()
            end_dialog()
            return
        imgui.push_style_color(imgui.Col_.text, imgui.ImVec4(0.85, 0.7, 0.3, 1.0))
        imgui.text_wrapped(S.SIGNING_WARNING_TEXT.format(place=S.SIGNING_KEY_PLACE))
        imgui.pop_style_color()
        clicked = dialog_buttons(
            S.SIGNING_KEY_BUTTON, S.SIGNING_WARNING_EXPORT_ANYWAY, S.BTN_CANCEL
        )
        if clicked == 0:
            imgui.open_popup(S.SIGNING_KEY_TITLE)
        # Child modal: closing it returns to this warning.
        setting_key = imgui.is_popup_open(S.SIGNING_KEY_TITLE)
        self._render_signing_key_modal()
        key_set = (
            setting_key
            and not imgui.is_popup_open(S.SIGNING_KEY_TITLE)
            and not signing_key_is_placeholder()
        )
        if clicked == 1 or key_set:
            if not key_set:
                self._signing_warning_acknowledged = True
            self._signing_warning_pending = None
            imgui.close_current_popup()
            end_dialog()
            self._do_export_knxproj(*pending)
            return
        if clicked == 2:
            self._signing_warning_pending = None
            imgui.close_current_popup()
        end_dialog()

    def _render_dongle_tab(self) -> None:
        """Step-by-step 'license with a dongle' in its tab of the export dialog; the dialog's first
        button writes the project into the ETS 6 ProjectStore."""
        # Read-only multiline input so the text stays selectable/copyable inline (mouse-drag +
        # Ctrl/Cmd+C). It does NOT word-wrap, so hard-wrap to the box width first (long paths and
        # P-XXXX_M-dummy stay intact) — otherwise long lines are clipped on the right.
        style = imgui.get_style()
        # The box's text width: inside its padding and the border (sized to its full content below,
        # so there is no scrollbar to leave room for), with the copy button right of the box.
        button_slot = icon_button_width(ICON_COPY) + style.item_spacing.x
        width = (
            imgui.get_content_region_avail().x
            - 2 * style.frame_padding.x
            - 2 * style.frame_border_size
            - button_slot
        )
        key = (S.MYKNX_DONGLE_STEPS, width)
        if self._dongle_steps_wrapped[0] != key:
            self._dongle_steps_wrapped = (key, _wrap_text(key[0], width))
        wrapped = self._dongle_steps_wrapped[1]
        # Size the box to its wrapped line count so every step shows without an inner scrollbar. The
        # read-only multiline advances one font line (no item spacing) per line, so use the plain line
        # height; the surrounding tab page was sized to fit exactly this box.
        lines = wrapped.count("\n") + 1
        height = lines * imgui.get_text_line_height() + 2 * style.frame_padding.y
        imgui.input_text_multiline(
            "##dongle_steps",
            wrapped,
            imgui.ImVec2(-button_slot, height),
            imgui.InputTextFlags_.read_only,
        )
        imgui.same_line()
        if copy_button("dongle_steps", S.MYKNX_DONGLE_STEPS):
            self._flash_toast(S.COPIED)

    def _probe_ets(self) -> None:
        """Detect a local ETS install (backend-independent) and record the outcome + a log line.

        Skipped in the browser UI (the server has no local ETS). The probe details go to the log so
        the reason for an unavailable export (not Windows / no ETS / missing .NET SDK) is visible.
        """
        if web.active_hub is not None:
            self._ets_detection = None
            return
        det = detect_local_ets()
        self._ets_detection = det
        self._log.info(
            "local ETS detection",
            windows=det.is_windows,
            ets6=det.ets6.directory if det.ets6 else None,
            ets5=det.ets5.directory if det.ets5 else None,
            ets6_backend=det.ets6_backend,
            ets5_backend=det.ets5_backend,
            detail=" | ".join(det.probed),
        )

    def _ets_unavailable(self, target: ExportTarget) -> str:
        """Why the installed ETS of ``target`` cannot write the file; "" when it can. Tells "no ETS"
        apart from "ETS found but no .NET SDK" and "not Windows"."""
        if web.active_hub is not None:
            return S.MYKNX_ETS_NOT_IN_BROWSER
        det = self._ets_detection
        if det is None or not det.is_windows:
            return S.MYKNX_ETS_NOT_WINDOWS
        is5 = target is ExportTarget.ETS5
        if (det.ets5 if is5 else det.ets6) is None:
            return S.MYKNX_ETS_NONE_FOUND.format(ets=target.ets_name)
        if not (det.ets5_backend if is5 else det.ets6_backend):
            return S.MYKNX_ETS_NO_BACKEND
        return ""

    def _render_ets_local_tab(self, target: ExportTarget) -> None:
        """The page of the way through the installed ETS: the installation found, and what to know."""
        det = self._ets_detection
        is5 = target is ExportTarget.ETS5
        install = None if det is None else det.ets5 if is5 else det.ets6
        if install is None:
            return
        version = install.version or S.MYKNX_ETS_VERSION_UNKNOWN
        imgui.text_colored(
            status_color("success"), S.MYKNX_ETS_FOUND.format(version=version)
        )
        imgui.text_wrapped(S.MYKNX_ETS5_SLOW_HINT if is5 else S.MYKNX_ETS_HINT)
        if not install.tested:
            _, self._ets_accept_untested = checkbox(
                S.MYKNX_ETS_ACCEPT_UNTESTED, self._ets_accept_untested
            )
        if not is5:
            _, self._ets_add_to_store = checkbox(
                S.MYKNX_ETS_ADD_TO_STORE, self._ets_add_to_store
            )
            if self._ets_add_to_store:
                imgui.indent()
                _, self._ets_replace_in_store = checkbox(
                    S.MYKNX_ETS_REPLACE_IN_STORE, self._ets_replace_in_store
                )
                if self._ets_replace_in_store:
                    _dim_text(S.MYKNX_ETS_REPLACE_HINT)
                imgui.unindent()

    def _render_signing_key_modal(self) -> None:
        """Signing-key manager (view/edit/save/extract) as a dialog, opened from Settings,
        the command palette, the export dialog or the warning about a missing key.

        From the last two it is rendered inside that modal's scope so it stacks on top;
        closing it returns to that dialog without cancelling the export."""
        if not begin_dialog(S.SIGNING_KEY_TITLE, width=40.0 * 16.0):
            return
        self._signing_plugin.render_contents()
        if dialog_buttons(S.SIGNING_KEY_CLOSE) == 0:
            imgui.close_current_popup()
        end_dialog()

    def _render_myknx_oauth_modal(self) -> None:
        """Configure the OAuth client credentials for the 2FA sign-in.

        Child modal of the export dialog: enter the client id/secret by hand, or extract them from
        the user's own ``Knx.Ets.MyKnx.dll``. Cached per-user so this is a one-time setup."""
        if not begin_dialog(S.MYKNX_OAUTH_TITLE, width=40.0 * 16.0):
            return
        imgui.text_wrapped(S.MYKNX_OAUTH_HELP)
        imgui.spacing()
        extracting = bool(
            self._myknx_oauth_extract_thread
            and self._myknx_oauth_extract_thread.is_alive()
        )
        if extracting:
            imgui.begin_disabled()
        imgui.text_disabled(S.MYKNX_OAUTH_CLIENT_ID)
        imgui.set_next_item_width(-1)
        _, self._myknx_client_id = imgui.input_text(
            "##oauth_cid", self._myknx_client_id
        )
        imgui.text_disabled(S.MYKNX_OAUTH_CLIENT_SECRET)
        imgui.set_next_item_width(-1)
        _, self._myknx_client_secret = imgui.input_text(
            "##oauth_secret", self._myknx_client_secret, imgui.InputTextFlags_.password
        )
        if extracting:
            imgui.end_disabled()
            imgui.text_disabled(S.MYKNX_OAUTH_EXTRACTING)
        elif imgui.button(S.MYKNX_OAUTH_EXTRACT, imgui.ImVec2(-1, 0)):
            self._myknx_oauth_dll_dialog = file_dialogs.open_file(
                S.MYKNX_OAUTH_EXTRACT,
                default_myknx_dll_path(),
                [MYKNX_DLL_NAME, "*.dll", S.MYKNX_OAUTH_ALL_FILES, "*"],
            )
        self._poll_myknx_oauth_dialog()
        if self._myknx_oauth_extract_error:
            imgui.text_colored(status_color("error"), self._myknx_oauth_extract_error)
        clicked = dialog_buttons(S.MYKNX_OAUTH_SAVE, S.SIGNING_KEY_CLOSE)
        if clicked == 0:
            client_id = self._myknx_client_id.strip()
            client_secret = self._myknx_client_secret.strip()
            save_myknx_oauth_credentials(client_id, client_secret)
            imgui.close_current_popup()
            # Continue straight into the browser sign-in once credentials are set.
            if client_id and client_secret:
                self._start_myknx_oauth_login()
        elif clicked == 1:
            imgui.close_current_popup()
        end_dialog()

    def _poll_myknx_oauth_dialog(self) -> None:
        if (
            self._myknx_oauth_dll_dialog is not None
            and self._myknx_oauth_dll_dialog.ready()
        ):
            result = self._myknx_oauth_dll_dialog.result()
            self._myknx_oauth_dll_dialog = None
            if result:
                self._start_myknx_oauth_extract(result[0])

    def _start_myknx_oauth_extract(self, dll_path: str) -> None:
        self._myknx_oauth_extract_error = ""

        def _work() -> None:
            try:
                client_id, client_secret = extract_oauth_credentials(
                    dll_path, build_dir=helper_build_dir()
                )
                self._myknx_client_id = client_id
                self._myknx_client_secret = client_secret
                save_myknx_oauth_credentials(client_id, client_secret)
            except Exception as e:
                self._myknx_oauth_extract_error = f"{type(e).__name__}: {e}"

        self._myknx_oauth_extract_thread = threading.Thread(target=_work, daemon=True)
        self._myknx_oauth_extract_thread.start()
