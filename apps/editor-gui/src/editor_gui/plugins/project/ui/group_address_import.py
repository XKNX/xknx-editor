"""Importing a group address file: asking for it, and the dialog that tells what it gave. A table that
is not Unicode does not say which encoding it has, so another one can be chosen there."""

from __future__ import annotations

import functools
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING

from imgui_bundle import imgui

from editor_gui import file_dialogs
from editor_gui.plugins.project.strings import S
from editor_gui.widgets.combo import combo
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    closed_by_error,
    dialog_buttons,
    end_dialog,
)
from editor_gui.widgets.project_session import GetSession, one_session
from xknxeditor.app.plugins.health.type_sizes import size_mismatch_text
from xknxeditor.app.plugins.project.code_page import (
    ANSI_CODE_PAGES,
    ansi_code_page_text,
)
from xknxeditor.app.plugins.project.group_address_files import (
    GroupAddressFileError,
    GroupAddressImport,
    Renamed,
    code_page_of,
)

if TYPE_CHECKING:
    from xknxeditor.proj.core.addressing import GroupAddressStyle
    from xknxeditor.proj.core.ga_export import NewGaProject

# How many addresses, columns or data types a line of the import's result lists.
_IMPORT_LIST_LIMIT = 10
# How many renamed groups or group addresses it lists, each in a line of its own.
_RENAMED_LIMIT = 5


class GroupAddressImportDialog:
    """``on_import`` imports a file into the open project, with the encoding given or an assumed
    one, and ``on_import_again`` the one just imported with another encoding, in place of that
    import. Without them only what a new project gave is shown. In another ``get_session`` no file
    chosen for the project before is imported, and the result of its import closes."""

    def __init__(
        self,
        on_import: Callable[[Path, str | None], GroupAddressImport] | None = None,
        on_import_again: Callable[[Path, str], GroupAddressImport] | None = None,
        get_session: GetSession = one_session,
    ) -> None:
        self._get_session = get_session
        # The project the file dialog was opened for, and the one the result shown is an import
        # into (None for that of a new project).
        self._asked_in = get_session()
        self._result_of: int | None = None
        self._on_import = on_import
        self._on_import_again = on_import_again
        self._file_dialog: file_dialogs.OpenFileDialog | None = None
        self._open_result = False
        self._message = ""
        # The code page the file was read with, when it is not Unicode, and what reads it again
        # with another one.
        self._code_page: str | None = None
        self._sample: str | None = None
        self._read_again: Callable[[str], None] | None = None
        self._on_accepted: Callable[[], None] | None = None

    @property
    def message(self) -> str:
        """The text of the result."""
        return self._message

    @property
    def code_page(self) -> str | None:
        """The code page chosen in the result; ``None`` when it offers none."""
        return self._code_page

    @property
    def sample(self) -> str | None:
        """The name shown to judge the code page by."""
        return self._sample

    def start(self) -> None:
        """Ask for a group address file and import it into the open project."""
        if self._file_dialog is None:
            self._asked_in = self._get_session()
            self._file_dialog = file_dialogs.open_file(
                S.GA_IMPORT_TITLE,
                "",
                [S.GA_IMPORT_FILTER, "*.xml *.csv", S.GA_IMPORT_ALL_FILES, "*"],
            )

    def render(self) -> None:
        self._poll()
        # Another dialog, such as the progress window of a new project's import, stays, and one
        # opened in place of the result only delays it: it is shown until it is closed with OK.
        if closed_by_error(S.GA_IMPORT_TITLE):
            self.accept()
        if self._outdated():
            self._open_result = False
        if self._open_result and not imgui.is_popup_open(
            "", imgui.PopupFlags_.any_popup
        ):
            imgui.open_popup(S.GA_IMPORT_TITLE)
        self._render_result()

    def _outdated(self) -> bool:
        """Whether the result is that of an import into a project no longer open."""
        return self._result_of is not None and self._result_of != self._get_session()

    def _poll(self) -> None:
        dialog = self._file_dialog
        if dialog is None or not dialog.ready():
            return
        self._file_dialog = None
        if not (paths := dialog.result()):
            return
        if self._asked_in == self._get_session():
            self.import_file(Path(paths[0]))
        else:
            self._show(S.PROJECT_CHANGED_MEANWHILE, None)

    def import_file(self, path: Path) -> None:
        """Import ``path`` into the open project and show what it gave."""
        assert self._on_import is not None
        text, code_page, sample, imported = _attempt(
            functools.partial(self._on_import, path, None)
        )
        self._show(
            text,
            code_page,
            functools.partial(self._import_again, path, imported),
            sample=sample,
            result_of=self._get_session(),
        )

    def _import_again(self, path: Path, imported: bool, encoding: str) -> None:
        """Import ``path`` with ``encoding``, in place of the import made before (``imported``),
        which stays when this one fails."""
        assert self._on_import is not None and self._on_import_again is not None
        text, code_page, sample, succeeded = _attempt(
            functools.partial(
                self._on_import_again if imported else self._on_import, path, encoding
            )
        )
        if imported and not succeeded:
            self._show_kept(text)
            return
        self._show(
            text,
            code_page,
            functools.partial(self._import_again, path, imported or succeeded),
            sample=sample,
            result_of=self._get_session(),
        )

    def _show_kept(self, reason: str) -> None:
        """Keep the result shown, as reading the file again failed, and tell the ``reason`` below
        it, in place of one told before."""
        self._show(
            f"{self._message.split('\n\n')[0]}\n\n{reason}",
            self._code_page,
            self._read_again,
            self._on_accepted,
            sample=self._sample,
            result_of=self._result_of,
        )

    def show_new_project(
        self,
        made: NewGaProject,
        read_again: Callable[[str], None] | None = None,
        on_accepted: Callable[[], None] | None = None,
    ) -> None:
        """Tell what a file opened as a new project gave. ``read_again`` makes the project again
        with another encoding; ``on_accepted`` is called when none is chosen."""
        added = S.GA_IMPORT_ADDED(made.added).format(count=made.added)
        self._show(
            f"{added}."
            + _left_out_text(
                made.invalid,
                made.swallowed,
                made.repeated,
                made.left_out,
                made.unknown_types,
            ),
            code_page_of(made.encoding),
            read_again,
            on_accepted,
            sample=made.sample,
        )

    def show_new_project_failed(
        self, error: GroupAddressFileError, read_again: Callable[[str], None]
    ) -> None:
        """Tell why no new project was made from a file, and offer to read it again."""
        self._show(S.GA_IMPORT_FAILED.format(error=error), error.code_page, read_again)

    def show_new_project_kept(self, error: GroupAddressFileError) -> None:
        """Tell why the new project shown was not made again: it stays as it is."""
        self._show_kept(S.GA_IMPORT_FAILED.format(error=error))

    def _show(
        self,
        message: str,
        code_page: str | None,
        read_again: Callable[[str], None] | None = None,
        on_accepted: Callable[[], None] | None = None,
        *,
        sample: str | None = None,
        result_of: int | None = None,
    ) -> None:
        self._message = message
        self._result_of = result_of
        self._sample = sample
        self._read_again = read_again
        self._code_page = code_page if read_again is not None else None
        self._on_accepted = on_accepted
        self._open_result = True

    def accept(self) -> None:
        """Close the result: the file stays as it was read."""
        self._open_result = False
        if self._on_accepted is not None:
            self._on_accepted()

    def choose_code_page(self, code_page: str) -> None:
        """Read the file again with ``code_page``."""
        if self._read_again is not None and not self._outdated():
            self._read_again(code_page)

    def _render_result(self) -> None:
        if not begin_dialog(S.GA_IMPORT_TITLE, width=QUESTION_WIDTH):
            return
        if self._outdated():
            imgui.close_current_popup()
            end_dialog()
            return
        imgui.text_wrapped(self._message)
        chosen: str | None = None
        if self._code_page is not None:
            imgui.spacing()
            imgui.text_wrapped(S.GA_IMPORT_ENCODING)
            imgui.set_next_item_width(-1)
            changed, index = combo(
                "##encoding",
                ANSI_CODE_PAGES.index(self._code_page),
                [ansi_code_page_text(code_page) for code_page in ANSI_CODE_PAGES],
            )
            if changed:
                chosen = ANSI_CODE_PAGES[index]
            if self._sample is not None:
                imgui.text_wrapped(S.GA_IMPORT_SAMPLE.format(name=self._sample))
        if dialog_buttons(S.BTN_OK) == 0:
            imgui.close_current_popup()
            self.accept()
        end_dialog()
        if chosen is not None:
            self.choose_code_page(chosen)


def _attempt(
    run: Callable[[], GroupAddressImport],
) -> tuple[str, str | None, str | None, bool]:
    """Import, and give the text of the result, the code page the file was read with when it is
    not Unicode, a name to judge that by, and whether it was imported."""
    from xknxeditor.proj.core.ga_export import GroupAddressStyleMismatch

    try:
        result = run()
    except GroupAddressStyleMismatch as exc:
        text = S.GA_IMPORT_STYLE_MISMATCH.format(
            file=_style_text(exc.file_style), project=_style_text(exc.project_style)
        )
        return text, None, None, False
    except ValueError as exc:
        code_page = exc.code_page if isinstance(exc, GroupAddressFileError) else None
        return S.GA_IMPORT_FAILED.format(error=exc), code_page, None, False
    added, updated, skipped = result.added, result.updated, result.skipped
    text = (
        f"{S.GA_IMPORT_ADDED(added).format(count=added)}, "
        f"{S.GA_IMPORT_UPDATED(updated).format(count=updated)}."
    )
    if groups := result.groups_renamed:
        text += "\n" + S.GA_IMPORT_GROUPS_RENAMED(len(groups)).format(count=len(groups))
        text += _renamed_text(groups)
    if addresses := result.addresses_renamed:
        text += "\n" + S.GA_IMPORT_ADDRESSES_RENAMED(len(addresses)).format(
            count=len(addresses)
        )
        text += _renamed_text(addresses)
    if described := result.groups_described:
        text += "\n" + S.GA_IMPORT_GROUPS_DESCRIBED(described).format(count=described)
    if skipped:
        text += "\n" + S.GA_IMPORT_SKIPPED(skipped).format(count=skipped)
    text += _left_out_text(
        result.invalid,
        result.swallowed,
        result.repeated,
        result.left_out_columns,
        result.unknown_types,
    )
    if result.size_mismatches:
        text += "\n" + size_mismatch_text(result.size_mismatches)
    return text, code_page_of(result.encoding), result.sample, True


def _renamed_text(renamed: Sequence[Renamed]) -> str:
    """A line with the old and the new name for each of the first ones, and how many more there
    are."""
    lines = [
        f'{entry.address}: "{entry.old_name}" -> "{entry.new_name}"'
        for entry in renamed[:_RENAMED_LIMIT]
    ]
    if (more := len(renamed) - _RENAMED_LIMIT) > 0:
        lines.append(S.GA_IMPORT_MORE.format(count=more))
    return "".join(f"\n{line}" for line in lines)


def _style_text(style: GroupAddressStyle) -> str:
    from xknxeditor.proj.core.addressing import GroupAddressStyle

    return {
        GroupAddressStyle.THREE_LEVEL: S.GA_STYLE_THREE_LEVEL,
        GroupAddressStyle.TWO_LEVEL: S.GA_STYLE_TWO_LEVEL,
        GroupAddressStyle.FREE: S.GA_STYLE_FREE,
    }[style]


def _left_out_text(
    invalid: Sequence[str],
    swallowed: Sequence[str],
    repeated: Sequence[str],
    columns: Sequence[str],
    unknown_types: Sequence[str],
) -> str:
    """The lines of an import's result on the addresses that are not valid, lost to a stray
    quotation mark or repeated, and on the columns and data types that were not taken over."""
    text = ""
    if invalid:
        text += "\n" + S.GA_IMPORT_INVALID(len(invalid)).format(
            count=len(invalid), addresses=_first_of(invalid)
        )
    if swallowed:
        text += "\n" + S.GA_IMPORT_SWALLOWED(len(swallowed)).format(
            count=len(swallowed), addresses=_first_of(swallowed)
        )
    if repeated:
        text += "\n" + S.GA_IMPORT_REPEATED.format(addresses=_first_of(repeated))
    if columns:
        text += "\n" + S.GA_IMPORT_LEFT_OUT_COLUMNS.format(columns=_first_of(columns))
    if unknown_types:
        text += "\n" + S.GA_IMPORT_UNKNOWN_TYPES.format(
            data_types=_first_of(unknown_types)
        )
    return text


def _first_of(entries: Sequence[str]) -> str:
    """The first of ``entries`` and how many more there are."""
    text = ", ".join(entries[:_IMPORT_LIST_LIMIT])
    more = len(entries) - _IMPORT_LIST_LIMIT
    return f"{text} {S.GA_IMPORT_MORE.format(count=more)}" if more > 0 else text
