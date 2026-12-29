import time

from imgui_bundle import imgui

from editor_gui.app._declared import Declared
from editor_gui.strings import S
from editor_gui.theme import status_color
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    dialog_buttons,
    end_dialog,
)
from editor_gui.widgets.dpi import px_vec2
from editor_gui.widgets.text_util import human_size
from editor_gui.widgets.tree import collapsing_header
from xknxeditor.app.cache import cache_has_files, clear_cache
from xknxeditor.proj import CompactCancelled, CompactChanged, ProjectWriteError
from xknxeditor.proj.core.product_prune import (
    STEP_DEVICES,
    STEP_MANUFACTURER,
    STEP_STORE,
    STEP_VACUUM,
    ProductPruneReport,
)


class CompactMixin(Declared):
    def _cache_holds_files(self) -> bool:
        """Whether the cache folder holds files, looked up at most once a second."""
        now = time.monotonic()
        if now - self._cache_checked >= 1.0:
            self._cache_has_files = cache_has_files()
            self._cache_checked = now
        return self._cache_has_files

    def _render_clear_cache_modal(self) -> None:
        if self._clear_cache_requested:
            imgui.open_popup(S.CLEAR_CACHE_TITLE)
            self._clear_cache_requested = False
        if not begin_dialog(S.CLEAR_CACHE_TITLE, width=QUESTION_WIDTH):
            return
        imgui.text_wrapped(
            S.CLEAR_CACHE_TEXT.format(size=human_size(self._clear_cache_size))
        )
        clicked = dialog_buttons(
            S.CLEAR_CACHE_CONFIRM,
            S.BTN_CANCEL,
            enabled=[self._clear_cache_size > 0, True],
        )
        if clicked == 0:
            freed = clear_cache()
            # Looked up again on the next frame.
            self._cache_checked = float("-inf")
            self._log.info("cache cleared", freed=freed)
            self._flash_toast(S.CLEAR_CACHE_DONE.format(size=human_size(freed)))
            imgui.close_current_popup()
        elif clicked == 1:
            imgui.close_current_popup()
        end_dialog()

    # --- compact project ---------------------------------------------------

    def _can_compact(self) -> bool:
        """Compact needs an open project and no other background task (it rewrites the file)."""
        return (
            self._project_service.is_open
            and self._bg_thread is None
            and self._import_thread is None
            and not (self._myknx_thread is not None and self._myknx_thread.is_alive())
        )

    def _compact_progress(
        self, step: str, done: int, total: int, *, applying: bool
    ) -> None:
        """Map a compaction step to the progress modal: the product data analysis fills the bar (up
        to 80 percent when applying), storing follows, compacting the file runs indeterminate."""
        if step == STEP_DEVICES:
            self.set_progress(0.0, S.COMPACT_STEP_DEVICES)
        elif step.startswith(f"{STEP_MANUFACTURER}:"):
            mid = step.split(":", 1)[1]
            text = S.COMPACT_STEP_REMOVE if applying else S.COMPACT_STEP_ANALYSE
            share = 0.8 if applying else 1.0
            self.set_progress(
                share * done / total if total else None,
                text.format(manufacturer=mid),
            )
        elif step == STEP_STORE:
            self._progress_cancel = None
            self.set_progress(0.85, S.COMPACT_STEP_STORE)
        elif step == STEP_VACUUM:
            self.set_progress(1.0 if done else None, S.COMPACT_STEP_VACUUM)

    def _start_compact_analysis(self) -> None:
        """Analyse in the background what Compact Project would remove, then ask to confirm."""
        if not self._can_compact():
            return
        read_only = self._project_service.read_only_notice
        if read_only is not None:
            self._warn_toast(read_only)
            return
        self._compact_session = self._project_service.download_generation

        def worker() -> None:
            result = self._project_service.analyse_compaction(
                lambda step, done, total: self._compact_progress(
                    step, done, total, applying=False
                )
            )
            if result is not None:
                self._compact_analysis = result
                self._compact_confirm_requested = True

        self._run_bg(S.PROGRESS_COMPACT_ANALYSE, worker, ask_on_exit=False)

    def _start_compact(self, expected: ProductPruneReport) -> None:
        """Compact the project that was analysed in the background; cancellable until it starts
        writing. When an edit made since would remove more than ``expected``, which the user agreed
        to, it asks again instead."""
        if not self._can_compact():
            return
        self._compact_cancel = False
        session = self._compact_session

        def worker() -> None:
            # From here, so that the step that ends it cannot come first.
            self._progress_cancel = self._request_compact_cancel
            try:
                with self._catalog_service.io_lock:
                    if self._project_service.download_generation != session:
                        self._log.warning("not compacted: another project is open")
                        return
                    result = self._project_service.compact(
                        lambda step, done, total: self._compact_progress(
                            step, done, total, applying=True
                        ),
                        cancelled=lambda: self._compact_cancel,
                        expected=expected,
                    )
            except CompactCancelled:
                self._log.info("compact project cancelled")
                self._flash_toast(S.COMPACT_CANCELLED)
                return
            except CompactChanged as changed:
                self._log.info(
                    "not compacted: the project was changed meanwhile",
                    told=S.COMPACT_CHANGED,
                )
                self._warn_toast(S.COMPACT_CHANGED)
                self._compact_analysis = changed.analysis
                self._compact_confirm_requested = True
                return
            except ProjectWriteError as error:
                self._show_not_saved(error)
                return
            if result is not None:
                self._compact_result = result
                self._compact_result_requested = True

        self._run_bg(S.PROGRESS_COMPACT, worker)

    def _request_compact_cancel(self) -> None:
        self._compact_cancel = True

    def _render_compact_modal(self) -> None:
        """Confirm Compact Project: what will be removed, the file sizes and the warning."""
        if self._compact_session != self._project_service.download_generation:
            # Another project is open than the one analysed.
            self._compact_analysis = None
            self._compact_confirm_requested = False
        if self._compact_confirm_requested:
            imgui.open_popup(S.COMPACT_TITLE)
            self._compact_confirm_requested = False
        if not begin_dialog(S.COMPACT_TITLE, width=600.0):
            return
        analysis = self._compact_analysis
        if analysis is None:
            imgui.close_current_popup()
            end_dialog()
            return
        report = analysis.report
        if report.nothing_removed:
            imgui.text_wrapped(S.COMPACT_NOTHING_UNUSED)
        else:
            imgui.text_wrapped(S.COMPACT_INTRO)
            imgui.spacing()
            counts = [
                (S.COMPACT_APPLICATIONS, report.application_programs),
                (S.COMPACT_PRODUCTS, report.products),
                (S.COMPACT_MANUFACTURERS, report.manufacturers),
            ]
            if imgui.begin_table(
                "##compact_counts", 2, imgui.TableFlags_.sizing_fixed_fit
            ):
                for label, items in counts:
                    imgui.table_next_row()
                    imgui.table_next_column()
                    imgui.text_disabled(label)
                    imgui.table_next_column()
                    imgui.text(str(len(items)))
                imgui.end_table()
            if collapsing_header(S.COMPACT_DETAILS):
                details = [
                    *counts,
                    (S.COMPACT_HARDWARE, report.hardware),
                    (S.COMPACT_CATALOG_ITEMS, report.catalog_items),
                    (S.COMPACT_BAGGAGES, report.baggages),
                ]
                master = self._connection_service.master
                names = {
                    **(dict(master.manufacturers) if master is not None else {}),
                    **report.names,
                }
                imgui.begin_child("##compact_details", px_vec2(0.0, 220.0))
                for label, items in details:
                    if not items:
                        continue
                    imgui.text_disabled(f"{label} ({len(items)})")
                    for item in items:
                        name = names.get(item)
                        if name:
                            imgui.bullet_text(name)
                            imgui.same_line()
                            imgui.text_disabled(item)
                        else:
                            imgui.bullet_text(item)
                imgui.end_child()
        imgui.spacing()
        if imgui.begin_table("##compact_sizes", 2, imgui.TableFlags_.sizing_fixed_fit):
            for label, size in (
                (S.COMPACT_SIZE_NOW, analysis.file_size_before),
                (S.COMPACT_SIZE_ESTIMATE, analysis.file_size_after),
            ):
                imgui.table_next_row()
                imgui.table_next_column()
                imgui.text_disabled(label)
                imgui.table_next_column()
                imgui.text(human_size(size))
            imgui.end_table()
        if not report.nothing_removed:
            imgui.spacing()
            imgui.push_style_color(imgui.Col_.text, status_color("warning"))
            imgui.text_wrapped(S.COMPACT_WARNING)
            imgui.pop_style_color()
        clicked = dialog_buttons(S.COMPACT_CONFIRM, S.BTN_CANCEL)
        if clicked == 0:
            self._compact_analysis = None
            imgui.close_current_popup()
            self._start_compact(report)
        elif clicked == 1:
            self._compact_analysis = None
            imgui.close_current_popup()
        end_dialog()

    def _render_compact_result_modal(self) -> None:
        """Show the file size before and after Compact Project."""
        # Opened once the worker (and its progress modal, which may only open now) is gone.
        if self._compact_result_requested and self._bg_thread is None:
            imgui.open_popup(S.COMPACT_RESULT_TITLE)
            self._compact_result_requested = False
        if not begin_dialog(S.COMPACT_RESULT_TITLE, min_width=420.0):
            return
        result = self._compact_result
        if result is None:
            imgui.close_current_popup()
            end_dialog()
            return
        imgui.text_wrapped(S.COMPACT_RESULT_TEXT)
        imgui.spacing()
        report = result.report
        rows = [
            (S.COMPACT_SIZE_BEFORE, human_size(result.file_size_before)),
            (S.COMPACT_SIZE_AFTER, human_size(result.file_size_after)),
            (S.COMPACT_APPLICATIONS, str(len(report.application_programs))),
            (S.COMPACT_PRODUCTS, str(len(report.products))),
            (S.COMPACT_MANUFACTURERS, str(len(report.manufacturers))),
        ]
        if imgui.begin_table("##compact_result", 2, imgui.TableFlags_.sizing_fixed_fit):
            for label, value in rows:
                imgui.table_next_row()
                imgui.table_next_column()
                imgui.text_disabled(label)
                imgui.table_next_column()
                imgui.text(value)
            imgui.end_table()
        if dialog_buttons(S.COMPACT_CLOSE) == 0:
            self._compact_result = None
            imgui.close_current_popup()
        end_dialog()
