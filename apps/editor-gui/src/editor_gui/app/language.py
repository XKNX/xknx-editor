import threading
import unicodedata
from collections.abc import Callable

from imgui_bundle import imgui

from editor_gui.app._declared import Declared
from editor_gui.languages import (
    PRODUCT_LANGUAGES,
    chosen_product_language,
    culture,
    plugin_language,
    product_language,
    product_text_languages,
    set_product_language,
)
from editor_gui.settings import load_settings, save_settings
from editor_gui.strings import S, get_locale, set_locale
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    closed_by_error,
    dialog_buttons,
    end_dialog,
)


def _alphabetical(text: str) -> str:
    """``text`` for sorting as it reads: without case and accents."""
    letters = unicodedata.normalize("NFKD", text.casefold())
    return "".join(c for c in letters if not unicodedata.combining(c))


def _product_language_items() -> list[tuple[str, str]]:
    """The preferred product languages' ``(culture, label)`` choices, alphabetical as they
    read, like the languages above them."""
    items: list[tuple[str, str]] = []
    for language in PRODUCT_LANGUAGES:
        label = language.name()
        if label != language.native:
            label = S.LANGUAGE_ITEM.format(name=label, native=language.native)
        items.append((language.culture, label))
    return sorted(items, key=lambda item: _alphabetical(item[1]))


class LanguageMixin(Declared):
    def _choose_language(self, code: str, *, ask: bool = True) -> None:
        """A new interface language chosen (in the settings, the command palette): ask whether
        the product texts are shown in its language too, where that would change them; else, and
        without ``ask``, switch at once and keep the product language."""
        if code == get_locale():
            return
        known = {language.culture for language in PRODUCT_LANGUAGES}
        new = culture(code)
        if new == product_language() or new not in known or not ask:
            self._switch_language(code, product_language())
        else:
            self._language_question = code

    def _render_language_question(self) -> None:
        title = f"{S.SETTING_PRODUCT_LANGUAGE}###language_question"
        if closed_by_error(title):
            self._language_question = None
        code = self._language_question
        if code is not None and not imgui.is_popup_open(title):
            imgui.open_popup(title)
        if not begin_dialog(title, width=QUESTION_WIDTH):
            return
        name = next(
            (
                label
                for c, label in _product_language_items()
                if c == culture(code or "")
            ),
            "",
        )
        imgui.text_wrapped(S.LANGUAGE_PRODUCT_TOO.format(language=name))
        clicked = dialog_buttons(S.BTN_YES, S.BTN_NO, S.BTN_CANCEL)
        if clicked is not None:
            imgui.close_current_popup()
            self._language_question = None
            if code is not None and clicked == 0:
                # The product texts follow the interface language.
                self._switch_language(code, None)
            elif code is not None and clicked == 1:
                self._switch_language(code, product_language())
        end_dialog()

    def _switch_language(self, code: str, product: str | None) -> None:
        """Show the UI in ``code`` from now on and remember it, with the product texts in
        ``product`` (None: in the UI's language). The devices are built again only when that
        changes their texts; cancelling that returns to the languages before."""
        previous, previous_product = get_locale(), chosen_product_language()
        texts = (product_text_languages(), plugin_language())
        self._apply_language(code, product)
        if (product_text_languages(), plugin_language()) == texts:
            return

        def undo() -> None:
            set_locale(previous)
            set_product_language(previous_product)
            self._ui_executor.submit(
                lambda: self._apply_language(previous, previous_product)
            )

        self._rebuild_in_language(undo)

    def _switch_product_language(self, code: str) -> None:
        """Prefer product texts in ``code`` from now on and remember it; the UI language stays.
        Cancelling the device rebuild returns to the product language before."""
        previous = chosen_product_language()
        self._apply_product_language(code)

        def undo() -> None:
            set_product_language(previous)
            self._ui_executor.submit(lambda: self._apply_product_language(previous))

        self._rebuild_in_language(undo)

    def _rebuild_in_language(self, undo: Callable[[], None]) -> None:
        """Rebuild the devices in the languages just set, behind the progress bar; ``undo`` brings
        back the languages before when the rebuild is cancelled."""
        cancel = threading.Event()

        # Device labels are parsed per language; re-resolve + rebuild the device views in
        # the new language on a worker thread behind the progress bar, so the (slow)
        # re-parse of every application doesn't freeze the UI on the next frame.
        def _reresolve() -> None:
            def report(done: int, total: int, sub: str = "") -> None:
                if cancel.is_set():
                    return
                text = S.PROGRESS_DEVICES.format(done=done, total=total)
                self.set_progress(
                    done / total if total else None,
                    f"{text} — {sub}" if sub else text,
                )

            self._project_service.build_progress = report
            try:
                done = self._project_service.refresh_catalog_resolution(
                    rebuild=True, cancelled=cancel.is_set
                )
            finally:
                self._project_service.build_progress = None
            if not done:
                # Back to the languages before; their devices are all reused, not built again.
                undo()
                _ = self._project_service.devices

        def _cancel() -> None:
            cancel.set()
            self.set_progress(None, S.PROGRESS_CANCELLING)

        self._run_bg(S.PROGRESS_LANGUAGE, _reresolve, ask_on_exit=False)
        if self._progress_running:
            self._progress_cancel = _cancel

    def _apply_language(self, code: str, product: str | None) -> None:
        set_locale(code)
        set_product_language(product)
        data = load_settings("app")
        data["locale"] = code
        data["product_language"] = product
        save_settings("app", data)
        # Re-translate the docked panel/tab titles in place (kept identity via ###name).
        self._refresh_dock_titles()

    def _apply_product_language(self, code: str | None) -> None:
        set_product_language(code)
        data = load_settings("app")
        data["product_language"] = code
        save_settings("app", data)
