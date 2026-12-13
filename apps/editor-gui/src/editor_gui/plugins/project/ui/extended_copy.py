"""The "Extended Copy" tab of the Tools window: the source devices, the number of copies, the
target line and the options of :mod:`editor_gui.plugins.project.extended_copy`, page by page,
with a preview of what is created and a Yes/No question before a copy that cannot create
everything.

The options are loaded for the open project's group address style when the tab first shows
and remembered (through ``save_options``) whenever a copy is made."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from imgui_bundle import imgui

from editor_gui.plugins.project.extended_copy import (
    MAX_COPIES,
    AddressOption,
    CopyOptionsError,
    ExtendedCopyOptions,
    Extension,
    General,
    Numbering,
    PageOptions,
    RenameOptions,
    Renamer,
    Renaming,
    copy_options_error_text,
)
from editor_gui.plugins.project.strings import S
from editor_gui.theme import status_color
from editor_gui.widgets.checkbox import checkbox, radio_beside_field
from editor_gui.widgets.combo import combo
from editor_gui.widgets.dialog import begin_dialog, dialog_buttons, end_dialog
from editor_gui.widgets.dpi import px
from editor_gui.widgets.tables import begin_data_table, headers_row
from editor_gui.widgets.tree import collapsing_header
from xknxeditor.proj.core.addressing import GroupAddressStyle

if TYPE_CHECKING:
    from editor_gui.device import Device

LinkResult = tuple[int, list[str]]
Preview = dict[str, Any]

_CONFIRM_TITLE = "###extended_copy_confirm"
# The address options each kind of page offers.
_GROUP_OPTIONS = (
    AddressOption.FILL_UP,
    AddressOption.APPEND,
    AddressOption.START_WITH,
    AddressOption.FIXED,
    AddressOption.OFFSET,
)
_ADDRESS_OPTIONS = (
    AddressOption.FILL_UP,
    AddressOption.APPEND,
    AddressOption.START_WITH,
    AddressOption.OFFSET,
)
# The range of the value of Start With / Fixed (from 0) and Offset (also below 0) per page.
_DEVICE_RANGE = 255
_MAIN_RANGE = 31
_MIDDLE_RANGE = 7


def _option_label(option: AddressOption) -> str:
    return {
        AddressOption.FILL_UP: S.PASTE_FILL_UP,
        AddressOption.APPEND: S.PASTE_APPEND,
        AddressOption.START_WITH: S.PASTE_START_WITH,
        AddressOption.FIXED: S.COPY_FIXED,
        AddressOption.OFFSET: S.PASTE_OFFSET,
    }[option]


def _general_label(general: General) -> str:
    return {
        General.KEEP: S.COPY_KEEP,
        General.CREATE: S.COPY_CREATE,
        General.LOSE: S.COPY_LOSE,
    }[general]


class ExtendedCopyTab:
    """The tab's state and rendering (see the module). ``on_copy(node_ids, options,
    accept_losses)`` copies, ``on_preview(node_ids, options)`` returns what would be created
    (see :func:`~editor_gui.plugins.project.extended_copy.plan_summary`) or None with the
    reason."""

    def __init__(
        self,
        *,
        get_style: Callable[[], GroupAddressStyle],
        get_segments: Callable[[], list[tuple[int, str]]],
        on_copy: Callable[[list[int], ExtendedCopyOptions, bool], LinkResult],
        on_preview: Callable[
            [list[int], ExtendedCopyOptions], tuple[Preview | None, list[str]]
        ],
        load_options: Callable[[], ExtendedCopyOptions],
        save_options: Callable[[ExtendedCopyOptions], None],
    ) -> None:
        self._get_style = get_style
        self._get_segments = get_segments
        self._on_copy = on_copy
        self._on_preview = on_preview
        self._load_options = load_options
        self._save_options = save_options
        self.reset()

    def reset(self) -> None:
        """Forget the chosen devices, the target and the preview (another project)."""
        self.selected: set[int] = set()
        self.options = ExtendedCopyOptions()
        self._loaded_style: GroupAddressStyle | None = None
        self.preview: Preview | None = None
        self._preview_key: tuple[Any, ...] | None = None
        self.error = ""
        self._confirm = False
        self._open_confirm = False
        self._confirm_text = ""

    # -- state ----------------------------------------------------------------------------

    def _follow_style(self, style: GroupAddressStyle) -> None:
        """The options remembered for ``style``, once it is the open project's."""
        if self._loaded_style is style:
            return
        self._loaded_style = style
        loaded = self._load_options()
        self.options = replace(
            loaded,
            count=self.options.count,
            target_segment_id=self.options.target_segment_id,
        )

    def _key(self, node_ids: list[int]) -> tuple[Any, ...]:
        return (tuple(node_ids), self.options)

    def _sources(self, devices: list[Device]) -> list[int]:
        return [d.node_id for d in devices if d.node_id in self.selected]

    # -- rendering ------------------------------------------------------------------------

    def render(self, devices: list[Device]) -> str | None:
        """The options, the preview and the buttons below the device list (``devices`` the
        project's); a status text when a copy was made or refused."""
        style = self._get_style()
        self._follow_style(style)
        status: str | None = None
        node_ids = self._sources(devices)
        if self._preview_key is not None and self._preview_key != self._key(node_ids):
            # Changed since: the preview no longer shows what a copy makes.
            self.preview = None
            self._preview_key = None
        self._render_count_and_target()
        self._render_devices_page()
        self._render_associations_page(style)
        self.error = self._options_error()
        if self.error:
            imgui.text_colored(status_color("error"), self.error)
        imgui.spacing()
        imgui.begin_disabled(not node_ids or bool(self.error))
        width = (
            imgui.get_content_region_avail().x - imgui.get_style().item_spacing.x
        ) / 2
        if imgui.button(S.COPY_PREVIEW, imgui.ImVec2(width, 0)):
            self.make_preview(node_ids)
        imgui.same_line()
        if imgui.button(S.TOOLS_COPY_RUN, imgui.ImVec2(-1, 0)):
            status = self.copy(node_ids)
        imgui.end_disabled()
        confirmed = self._render_confirm(node_ids)
        if confirmed is not None:
            status = confirmed
        if self.preview is not None:
            self._render_preview(self.preview)
        return status

    def _options_error(self) -> str:
        try:
            self.options.validated()
        except CopyOptionsError as exc:
            return copy_options_error_text(exc)
        return ""

    def _render_count_and_target(self) -> None:
        imgui.text_disabled(S.TOOLS_COPY_COUNT)
        imgui.set_next_item_width(px(160.0))
        _, count = imgui.input_int("##copy_count", self.options.count)
        count = max(1, min(count, MAX_COPIES))
        segments = self._get_segments()
        ids: list[int | None] = [None, *(s for s, _text in segments)]
        target = self.options.target_segment_id
        if target not in ids:
            target = None
        imgui.text_disabled(S.COPY_TARGET)
        imgui.set_next_item_width(-1)
        _, index = combo(
            "##copy_target",
            ids.index(target),
            [S.COPY_TARGET_OWN, *(text for _s, text in segments)],
        )
        self.options = replace(self.options, count=count, target_segment_id=ids[index])

    def _render_devices_page(self) -> None:
        imgui.push_id("devices")
        if collapsing_header(S.COPY_DEVICES):
            page = self.options.devices
            page = self._render_address(page, _ADDRESS_OPTIONS, _DEVICE_RANGE, None)
            page = replace(
                page,
                rename=self._render_renaming(
                    page.rename, S.COPY_RENAMING_DEVICES, S.COPY_RESTART_LINE
                ),
            )
            self.options = replace(self.options, devices=page)
        imgui.pop_id()

    def _render_associations_page(self, style: GroupAddressStyle) -> None:
        imgui.push_id("associations")
        if collapsing_header(S.COPY_ASSOCIATIONS):
            imgui.push_text_wrap_pos(0.0)
            imgui.text_disabled(S.COPY_ASSOCIATIONS_HINT)
            imgui.pop_text_wrap_pos()
            choices = [General.KEEP, General.CREATE, General.LOSE]
            imgui.set_next_item_width(px(200.0))
            _, index = combo(
                "##associations",
                choices.index(self.options.associations),
                [_general_label(c) for c in choices],
            )
            creating = choices[index] is General.CREATE
            imgui.begin_disabled(not creating)
            _, keep_central = checkbox(S.COPY_KEEP_CENTRAL, self.options.keep_central)
            imgui.end_disabled()
            imgui.same_line()
            imgui.text_disabled("(?)")
            if imgui.is_item_hovered() or imgui.is_item_clicked():
                imgui.set_tooltip(S.COPY_KEEP_CENTRAL_HINT)
            self.options = replace(
                self.options, associations=choices[index], keep_central=keep_central
            )
        imgui.pop_id()
        if self.options.associations is not General.CREATE:
            return
        if style is not GroupAddressStyle.FREE:
            self.options = replace(
                self.options,
                main_groups=self._render_group_page(
                    "main",
                    S.COPY_MAIN_GROUPS,
                    self.options.main_groups,
                    S.COPY_REUSE_MAIN,
                    _MAIN_RANGE,
                    None,
                ),
            )
        if style is GroupAddressStyle.THREE_LEVEL:
            self.options = replace(
                self.options,
                middle_groups=self._render_group_page(
                    "middle",
                    S.COPY_MIDDLE_GROUPS,
                    self.options.middle_groups,
                    S.COPY_REUSE_MIDDLE,
                    _MIDDLE_RANGE,
                    S.COPY_RESTART_MAIN,
                ),
            )
        imgui.push_id("group_addresses")
        if collapsing_header(S.COPY_GROUP_ADDRESSES):
            page = self.options.group_addresses
            if style is GroupAddressStyle.FREE:
                # Free style ranges are filled from their start: no value.
                page = self._render_address(page, _ADDRESS_OPTIONS, None, None)
                restart = S.COPY_RESTART_RANGE
            else:
                three = style is GroupAddressStyle.THREE_LEVEL
                page = self._render_address(
                    page, _ADDRESS_OPTIONS, 255 if three else 2047, None
                )
                restart = S.COPY_RESTART_MIDDLE if three else S.COPY_RESTART_MAIN
            page = replace(
                page,
                rename=self._render_renaming(page.rename, S.COPY_RENAMING, restart),
            )
            self.options = replace(self.options, group_addresses=page)
        imgui.pop_id()

    def _render_group_page(
        self,
        ident: str,
        title: str,
        page: PageOptions,
        reuse_text: str,
        limit: int,
        restart: str | None,
    ) -> PageOptions:
        imgui.push_id(ident)
        if collapsing_header(title):
            choices = [General.KEEP, General.CREATE]
            imgui.set_next_item_width(px(200.0))
            current = choices.index(page.general) if page.general in choices else 0
            _, index = combo("##general", current, [_general_label(c) for c in choices])
            page = replace(page, general=choices[index])
            imgui.begin_disabled(page.general is not General.CREATE)
            page = self._render_address(page, _GROUP_OPTIONS, limit, reuse_text)
            page = replace(
                page,
                rename=self._render_renaming(page.rename, S.COPY_RENAMING, restart),
            )
            imgui.end_disabled()
        imgui.pop_id()
        return page

    def _render_address(
        self,
        page: PageOptions,
        offered: tuple[AddressOption, ...],
        limit: int | None,
        reuse_text: str | None,
    ) -> PageOptions:
        """The address option of ``page`` among ``offered``, its value (from 0 up to ``limit``,
        an offset also down to ``-limit``; None: no value) and the reuse checkbox."""
        imgui.text_disabled(S.COPY_ADDRESS)
        imgui.set_next_item_width(px(220.0))
        current = offered.index(page.address) if page.address in offered else 0
        _, index = combo("##address", current, [_option_label(o) for o in offered])
        option = offered[index]
        value = page.value
        if option is not page.address and option in (
            AddressOption.START_WITH,
            AddressOption.FIXED,
        ):
            value = max(0, value)
        if (
            limit is not None
            and option is not AddressOption.FILL_UP
            and (option is not AddressOption.APPEND)
        ):
            imgui.same_line()
            imgui.set_next_item_width(px(120.0))
            _, value = imgui.input_int(f"{S.COPY_VALUE}##value", value)
            low = -limit if option is AddressOption.OFFSET else 0
            value = max(low, min(value, limit))
        reuse = page.reuse
        if reuse_text is not None:
            _, reuse = checkbox(reuse_text, page.reuse)
        return replace(page, address=option, value=value, reuse=reuse)

    def _render_renaming(
        self, rename: RenameOptions, title: str, restart_text: str | None
    ) -> RenameOptions:
        imgui.text_disabled(title)
        modes = [Renaming.NONE, Renaming.REPLACE, Renaming.REGEX]
        imgui.set_next_item_width(px(220.0))
        _, index = combo(
            "##renaming",
            modes.index(rename.renaming),
            [S.COPY_NONE, S.COPY_REPLACE_TEXT, S.COPY_REGEX],
        )
        rename = replace(rename, renaming=modes[index])
        if rename.renaming is not Renaming.NONE:
            imgui.set_next_item_width(-1)
            _, find = imgui.input_text_with_hint("##from", S.COPY_FIND, rename.find)
            imgui.set_next_item_width(-1)
            _, to = imgui.input_text_with_hint(
                "##to", S.COPY_REPLACE_WITH, rename.replace
            )
            rename = replace(rename, find=find, replace=to)
            if rename.renaming is Renaming.REGEX:
                try:
                    Renamer(rename)
                except CopyOptionsError as exc:
                    imgui.text_colored(
                        status_color("error"), copy_options_error_text(exc)
                    )
        extensions = [Extension.NONE, Extension.PREFIX, Extension.SUFFIX]
        imgui.text_disabled(S.COPY_EXTENSION)
        imgui.set_next_item_width(px(220.0))
        _, index = combo(
            "##extension",
            extensions.index(rename.extension),
            [S.COPY_NONE, S.COPY_PREFIX, S.COPY_SUFFIX],
        )
        rename = replace(rename, extension=extensions[index])
        if rename.extension is Extension.NONE:
            return rename
        automatic = rename.automatic
        if radio_beside_field(f"{S.COPY_TEXT}##text_choice", not automatic):
            automatic = False
        imgui.begin_disabled(automatic)
        imgui.set_next_item_width(-1)
        _, text = imgui.input_text("##text", rename.text)
        imgui.end_disabled()
        if radio_beside_field(f"{S.COPY_AUTOMATIC}##auto_choice", automatic):
            automatic = True
        numberings = [Numbering.ALPHABETICAL, Numbering.NUMERIC, Numbering.NUMERIC_DOT]
        imgui.begin_disabled(not automatic)
        imgui.set_next_item_width(px(160.0))
        _, index = combo(
            "##numbering",
            numberings.index(rename.numbering),
            [
                S.COPY_NUMBERING_ALPHABETICAL,
                S.COPY_NUMBERING_NUMERIC,
                S.COPY_NUMBERING_NUMERIC_DOT,
            ],
        )
        imgui.text_disabled(S.COPY_START_VALUE)
        imgui.set_next_item_width(px(120.0))
        _, start = imgui.input_text("##start", rename.start_value)
        restart = rename.restart
        if restart_text is not None:
            _, restart = checkbox(restart_text, rename.restart)
        imgui.end_disabled()
        return replace(
            rename,
            automatic=automatic,
            text=text,
            numbering=numberings[index],
            start_value=start,
            restart=restart,
        )

    # -- actions --------------------------------------------------------------------------

    def make_preview(self, node_ids: list[int]) -> None:
        """Show what copying ``node_ids`` with the options creates."""
        preview, errors = self._on_preview(node_ids, self.options)
        self.preview = preview
        self._preview_key = self._key(node_ids) if preview is not None else None
        self.error = "; ".join(errors)

    def copy(self, node_ids: list[int]) -> str | None:
        """Copy, or first ask when not everything can be created; the status text."""
        preview, errors = self._on_preview(node_ids, self.options)
        if preview is None:
            return "; ".join(errors)
        lost = [
            text
            for text, items in (
                (S.COPY_LOST_ASSOCIATIONS, preview["group_addresses"]),
                (S.COPY_LOST_DEVICES, preview["devices"]),
            )
            if any(not item["created"] for item in items)
        ]
        if lost:
            self.preview = preview
            self._preview_key = self._key(node_ids)
            self._confirm_text = "\n".join([*lost, S.COPY_CONTINUE])
            self._open_confirm = True
            return None
        return self._run(node_ids, accept_losses=False)

    def _run(self, node_ids: list[int], *, accept_losses: bool) -> str:
        count, errors = self._on_copy(node_ids, self.options, accept_losses)
        if count:
            self._save_options(self.options)
            self.preview = None
            self._preview_key = None
        done = S.TOOLS_COPY_DONE(count).format(count=count)
        return "  ".join([done, *errors])

    def _render_confirm(self, node_ids: list[int]) -> str | None:
        title = f"{S.TOOLS_TAB_COPY}{_CONFIRM_TITLE}"
        if self._open_confirm:
            imgui.open_popup(title)
            self._open_confirm = False
        if not begin_dialog(title, width=420.0):
            return None
        imgui.push_text_wrap_pos(0.0)
        imgui.text_wrapped(self._confirm_text)
        imgui.pop_text_wrap_pos()
        clicked = dialog_buttons(S.BTN_YES, S.BTN_NO)
        status: str | None = None
        if clicked == 0:
            imgui.close_current_popup()
            status = self._run(node_ids, accept_losses=True)
        elif clicked == 1:
            imgui.close_current_popup()
        end_dialog()
        return status

    # -- preview --------------------------------------------------------------------------

    def _render_preview(self, preview: Preview) -> None:
        imgui.separator_text(S.COPY_PREVIEW)
        kept = preview["kept_group_addresses"]
        if kept:
            imgui.push_text_wrap_pos(0.0)
            imgui.text_disabled(S.COPY_KEPT.format(addresses=", ".join(kept)))
            imgui.pop_text_wrap_pos()
        self._table(
            "copy_prev_devices",
            S.COPY_DEVICES,
            [S.COPY_COL_COPY, S.COPY_ADDRESS, S.COPY_COL_NAME, S.COPY_COL_STATUS],
            [
                (
                    [str(d["copy"]), d["individual_address"] or "—", d["name"]],
                    self._state(d),
                )
                for d in preview["devices"]
            ],
        )
        self._table(
            "copy_prev_groups",
            S.COPY_GROUPS,
            [S.COPY_COL_COPY, S.COPY_ADDRESS, S.COPY_COL_NAME, S.COPY_COL_STATUS],
            [
                ([str(r["copy"]), r["address"] or "—", r["name"]], self._state(r))
                for r in preview["group_ranges"]
            ],
        )
        self._table(
            "copy_prev_gas",
            S.COPY_GROUP_ADDRESSES,
            [
                S.COPY_COL_COPY,
                S.COPY_COL_SOURCE,
                S.COPY_ADDRESS,
                S.COPY_COL_NAME,
                S.COPY_COL_STATUS,
            ],
            [
                (
                    [
                        str(g["copy"]),
                        g["source_group_address"],
                        g["address"] or "—",
                        g["name"],
                    ],
                    self._state(g),
                )
                for g in preview["group_addresses"]
            ],
        )

    @staticmethod
    def _state(item: dict[str, Any]) -> tuple[str, str]:
        """The status text of a preview row and its color kind ("" for none)."""
        if not item["created"] and not item.get("reused"):
            return S.COPY_STATE_LOST, "error"
        if item.get("reused"):
            return S.COPY_STATE_REUSED, "info"
        if item["fallback"]:
            return S.COPY_STATE_FALLBACK, "warning"
        return "", ""

    @staticmethod
    def _table(
        ident: str,
        title: str,
        columns: list[str],
        rows: list[tuple[list[str], tuple[str, str]]],
    ) -> None:
        if not rows:
            return
        imgui.text_disabled(title)
        flags = (
            imgui.TableFlags_.borders_inner_h
            | imgui.TableFlags_.resizable
            | imgui.TableFlags_.scroll_y
        )
        height = min(len(rows) + 1, 10) * imgui.get_frame_height_with_spacing()
        if not begin_data_table(
            ident,
            len(columns),
            flags,
            imgui.ImVec2(0.0, height),
            scroll_when_narrow=True,
        ):
            return
        imgui.table_setup_scroll_freeze(0, 1)
        for column in columns:
            imgui.table_setup_column(column)
        headers_row()
        # Only the rows in view: hundreds of copies make many rows.
        clipper = imgui.ListClipper()
        clipper.begin(len(rows))
        while clipper.step():
            for index in range(clipper.display_start, clipper.display_end):
                cells, (state, kind) = rows[index]
                imgui.table_next_row()
                for cell in [*cells, state]:
                    imgui.table_next_column()
                    if kind:
                        imgui.text_colored(status_color(kind), cell)
                    else:
                        imgui.text(cell)
        imgui.end_table()
