"""The "Extended Copy" tab of the Tools window: what is copied (devices, building parts, trades,
areas, lines, segments, groups or group addresses), the number of copies, the target and the
options of :mod:`xknxeditor.app.plugins.project.extended_copy`, page by page as the kind of source
has them, with a preview of what is created and a Yes/No question before a copy that cannot
create everything. The copy itself runs on a worker, which tells its result when it is over.

The options are loaded per kind of source for the open project's group address style when it
first shows and remembered (through ``save_options``) whenever a copy is made; the names of the
copies are for one copy only."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.theme import status_color
from editor_gui.widgets.checkbox import checkbox, radio_beside_field
from editor_gui.widgets.combo import combo
from editor_gui.widgets.dialog import (
    QUESTION_WIDTH,
    begin_dialog,
    dialog_buttons,
    end_dialog,
)
from editor_gui.widgets.dpi import px
from editor_gui.widgets.tables import begin_data_table, headers_row
from editor_gui.widgets.tree import collapsing_header
from xknxeditor.app.plugins.project.extended_copy import (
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
    SourceKind,
    copy_options_error_text,
    offered,
    pages,
)
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.proj.core.addressing import GroupAddressStyle

if TYPE_CHECKING:
    from xknxeditor.app.device import Device

LinkResult = tuple[int, list[str]]
# Told how many copies were made and what else to say, None for a copy that failed (which the
# app has told already).
OnCopied = Callable[[LinkResult | None], None]
OnCopy = Callable[[list[int], ExtendedCopyOptions, bool, OnCopied], None]
Preview = dict[str, Any]
Choices = list[tuple[int, str]]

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
_TOPOLOGY_RANGE = 15
_MAIN_RANGE = 31
_MIDDLE_RANGE = 7
_FREE_RANGE = 0xFFFF
# The kinds of source in the order the drop-down offers them.
_KINDS = (
    SourceKind.DEVICES,
    SourceKind.BUILDING_PARTS,
    SourceKind.TRADES,
    SourceKind.AREAS,
    SourceKind.LINES,
    SourceKind.SEGMENTS,
    SourceKind.GROUP_RANGES,
    SourceKind.GROUP_ADDRESSES,
)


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


def kind_label(kind: SourceKind, style: GroupAddressStyle) -> str:
    """How the drop-down names ``kind`` (group ranges by the style's groups)."""
    if kind is SourceKind.GROUP_RANGES:
        return {
            GroupAddressStyle.THREE_LEVEL: S.COPY_KIND_MAIN_MIDDLE_GROUPS,
            GroupAddressStyle.TWO_LEVEL: S.COPY_KIND_MAIN_GROUPS,
        }.get(style, S.COPY_KIND_GROUP_RANGES)
    return {
        SourceKind.DEVICES: S.COPY_KIND_DEVICES,
        SourceKind.BUILDING_PARTS: S.COPY_KIND_BUILDING_PARTS,
        SourceKind.TRADES: S.COPY_KIND_TRADES,
        SourceKind.AREAS: S.COPY_KIND_AREAS,
        SourceKind.LINES: S.COPY_KIND_LINES,
        SourceKind.SEGMENTS: S.COPY_KIND_SEGMENTS,
        SourceKind.GROUP_ADDRESSES: S.COPY_KIND_GROUP_ADDRESSES,
    }[kind]


def _title(page: str) -> str:
    return {
        "areas": S.COPY_AREAS,
        "lines": S.COPY_LINES,
        "segments": S.COPY_SEGMENTS,
        "devices": S.COPY_DEVICES,
        "associations": S.COPY_ASSOCIATIONS,
        "main_groups": S.COPY_MAIN_GROUPS,
        "middle_groups": S.COPY_MIDDLE_GROUPS,
        "group_addresses": S.COPY_GROUP_ADDRESSES,
        "group_ranges": S.COPY_GROUP_RANGES,
        "building_parts": S.COPY_BUILDING_PARTS,
        "functions": S.COPY_FUNCTIONS,
        "function_group_addresses": S.COPY_FUNCTION_GROUP_ADDRESSES,
        "trades": S.COPY_TRADES,
    }[page]


class ExtendedCopyTab:
    """The tab's state and rendering (see the module). ``on_copy(ids, options, accept_losses,
    on_copied)`` starts a copy and calls ``on_copied`` on the UI thread once it is over (never
    when another project is open by then), ``show_status`` shows a text about a copy ("" for
    none) below the tab. ``on_preview(ids, options)`` returns what would be created (see
    :func:`~xknxeditor.app.plugins.project.extended_copy.plan_summary`) or None with the reason; its
    ``is_current()``, when there, tells whether the project is still as it was then.
    ``get_sources(kind)`` lists what can be copied as a kind other than devices,
    ``get_targets(kind, ids)`` where it can go, ``get_level(kind, ids)`` the level of group
    ranges, ``keeps_group_addresses(ids, options)`` whether the copies share group addresses with
    the source because Associations is "Keep" (asked in every frame)."""

    def __init__(
        self,
        *,
        get_style: Callable[[], GroupAddressStyle],
        get_segments: Callable[[], Choices],
        on_copy: OnCopy,
        show_status: Callable[[str], None],
        on_preview: Callable[
            [list[int], ExtendedCopyOptions], tuple[Preview | None, list[str]]
        ],
        load_options: Callable[[SourceKind], ExtendedCopyOptions],
        save_options: Callable[[ExtendedCopyOptions], None],
        get_sources: Callable[[SourceKind], Choices] = lambda _k: [],
        get_targets: Callable[[SourceKind, list[int]], Choices] = lambda _k, _i: [],
        get_level: Callable[[SourceKind, list[int]], str | None] = lambda _k, _i: None,
        keeps_group_addresses: Callable[
            [list[int], ExtendedCopyOptions], bool
        ] = lambda _i, _o: False,
    ) -> None:
        self._get_style = get_style
        self._get_segments = get_segments
        self._on_copy = on_copy
        self._show_status = show_status
        self._on_preview = on_preview
        self._load_options = load_options
        self._save_options = save_options
        self.get_sources = get_sources
        self._get_targets = get_targets
        self._get_level = get_level
        self._keeps_group_addresses = keeps_group_addresses
        # Another number, another field: one that is being typed in would write its text back.
        self._names_field = 0
        self.reset()

    def reset(self) -> None:
        """Forget the chosen sources, the target, the preview and the copy being made (another
        project)."""
        self._copying = False
        self.selected: set[int] = set()
        self.options = ExtendedCopyOptions()
        # The names of the copies as typed, and the number of copies chosen before there were
        # any (None: there are none).
        self._names_text = ""
        self._names_field += 1
        self._own_count: int | None = None
        self._loaded: tuple[GroupAddressStyle, SourceKind] | None = None
        self.preview: Preview | None = None
        self._preview_key: tuple[Any, ...] | None = None
        self.error = ""
        # Why the last preview could not be made, and what it was asked for.
        self._refused: tuple[tuple[Any, ...], str] | None = None
        self._confirm = False
        self._open_confirm = False
        self._confirm_text = ""

    @property
    def kind(self) -> SourceKind:
        return self.options.source

    # -- state ----------------------------------------------------------------------------

    def _follow(self, style: GroupAddressStyle) -> None:
        """The options remembered for the kind of source in ``style``, once they are the
        project's and the tab's."""
        key = (style, self.kind)
        if self._loaded == key:
            return
        self._loaded = key
        loaded = self._load_options(self.kind)
        self.options = replace(
            loaded,
            source=self.kind,
            count=self.options.count,
            target_id=self.options.target_id,
            copy_names_find=self.options.copy_names_find,
            copy_names=self.options.copy_names,
        )

    def set_kind(self, kind: SourceKind) -> None:
        """Copy ``kind`` from now on: nothing chosen, no target, its remembered options."""
        if kind is self.kind:
            return
        self.selected.clear()
        self.preview = None
        self._preview_key = None
        self.options = replace(self.options, source=kind, target_id=None)

    def _key(self, ids: list[int]) -> tuple[Any, ...]:
        return (tuple(ids), self.options)

    def source_ids(self, devices: list[Device]) -> list[int]:
        """The chosen sources in list order (``devices`` the project's)."""
        if self.kind is SourceKind.DEVICES:
            return [d.node_id for d in devices if d.node_id in self.selected]
        return [i for i, _text in self.get_sources(self.kind) if i in self.selected]

    # -- rendering ------------------------------------------------------------------------

    def render_kind(self) -> None:
        """The drop-down of what is copied."""
        style = self._get_style()
        imgui.text_disabled(S.COPY_SOURCE_KIND)
        imgui.set_next_item_width(px(260.0))
        _, index = combo(
            "##copy_kind",
            _KINDS.index(self.kind),
            [kind_label(kind, style) for kind in _KINDS],
        )
        self.set_kind(_KINDS[index])

    def render(self, devices: list[Device]) -> None:
        """The options, the preview and the buttons below the list of sources (``devices``
        the project's)."""
        style = self._get_style()
        self._follow(style)
        ids = self.source_ids(devices)
        if self._preview_key is not None and (
            self._preview_key != self._key(ids) or not self._is_current()
        ):
            # Changed since: the preview no longer shows what a copy makes.
            self.preview = None
            self._preview_key = None
        if self._refused is not None and self._refused[0] != self._key(ids):
            self._refused = None
        level = self._get_level(self.kind, ids)
        self._render_count_and_target(ids, level)
        self._render_names()
        effective = self.options.effective()
        for page in pages(
            self.kind,
            style,
            level=level,
            has_target=self.options.target_id is not None,
            associations=effective.associations,
            functions=effective.functions.general,
        ):
            imgui.push_id(page)
            self._render_page(page, style)
            imgui.pop_id()
        invalid = self._options_error()
        self.error = invalid or (self._refused[1] if self._refused is not None else "")
        if self.error:
            imgui.push_text_wrap_pos(0.0)
            imgui.text_colored(status_color("error"), self.error)
            imgui.pop_text_wrap_pos()
        elif self._keeps_group_addresses(ids, self.options):
            imgui.push_text_wrap_pos(0.0)
            imgui.text_colored(
                status_color("warning"),
                S.COPY_SHARES_HINT.format(
                    create=S.COPY_CREATE, associations=S.COPY_ASSOCIATIONS
                ),
            )
            imgui.pop_text_wrap_pos()
        imgui.spacing()
        imgui.begin_disabled(not ids or bool(invalid))
        width = (
            imgui.get_content_region_avail().x - imgui.get_style().item_spacing.x
        ) / 2
        if imgui.button(S.COPY_PREVIEW, imgui.ImVec2(width, 0)):
            self.make_preview(ids)
        imgui.same_line()
        imgui.begin_disabled(self._copying)
        if imgui.button(S.TOOLS_COPY_RUN, imgui.ImVec2(-1, 0)):
            self.copy(ids)
        imgui.end_disabled()
        imgui.end_disabled()
        self._render_confirm(ids)
        if self.preview is not None:
            self._render_preview(self.preview)

    def _is_current(self) -> bool:
        """Whether the project is still as it was when the preview was made."""
        is_current = (self.preview or {}).get("is_current")
        return is_current is None or is_current()

    def _options_error(self) -> str:
        try:
            self.options.validated()
        except CopyOptionsError as exc:
            return copy_options_error_text(exc)
        return ""

    def _targets(self, ids: list[int], level: str | None) -> tuple[str, str, Choices]:
        """The target's label, the text of no target and the targets offered (none: the copies
        have one place only)."""
        kind = self.kind
        if kind is SourceKind.DEVICES:
            return S.COPY_TARGET, S.COPY_TARGET_OWN, self._get_segments()
        targets = self._get_targets(kind, ids)
        if kind is SourceKind.BUILDING_PARTS:
            return S.COPY_TARGET_BUILDING_PART, M.SPACES_ROOT_BUILDINGS, targets
        if kind is SourceKind.TRADES:
            return S.COPY_TARGET_TRADE, M.SPACES_ROOT_TRADES, targets
        if kind is SourceKind.LINES:
            return S.COPY_TARGET_AREA, S.COPY_TARGET_OWN_AREA, targets
        if kind is SourceKind.SEGMENTS:
            return S.COPY_TARGET, S.COPY_TARGET_OWN_LINE, targets
        if kind is SourceKind.GROUP_ADDRESSES:
            return S.COPY_TARGET_GROUP, S.COPY_TARGET_OWN_GROUP, targets
        if kind is SourceKind.GROUP_RANGES and level == "middle":
            return S.COPY_TARGET_MAIN_GROUP, S.COPY_TARGET_OWN_MAIN_GROUP, targets
        if kind is SourceKind.GROUP_RANGES and level == "free":
            return S.COPY_TARGET_GROUP_RANGE, S.COPY_TARGET_TOP, targets
        return "", "", []

    def _render_names(self) -> None:
        """The text to replace and the names of the copies, a line for each. As long as there
        are names, there are as many copies."""
        imgui.text_disabled(S.COPY_NAMES)
        imgui.push_text_wrap_pos(0.0)
        imgui.text_disabled(S.COPY_NAMES_HINT)
        imgui.pop_text_wrap_pos()
        imgui.push_id(self._names_field)
        imgui.set_next_item_width(-1)
        _, find = imgui.input_text_with_hint(
            "##copy_names_find", S.COPY_FIND, self.options.copy_names_find
        )
        height = (
            imgui.get_text_line_height() * 4 + imgui.get_style().frame_padding.y * 2
        )
        _, self._names_text = imgui.input_text_multiline(
            "##copy_names", self._names_text, imgui.ImVec2(-1, height)
        )
        imgui.pop_id()
        self._use_names(find)

    def _use_names(self, find: str) -> None:
        lines = (line.strip() for line in self._names_text.splitlines())
        names = tuple(line for line in lines if line)
        count = self.options.count
        if names:
            if self._own_count is None:
                self._own_count = count
            count = min(len(names), MAX_COPIES)
        elif self._own_count is not None:
            count = self._own_count
            self._own_count = None
        self.options = replace(
            self.options, count=count, copy_names_find=find, copy_names=names
        )

    def _render_count_and_target(self, ids: list[int], level: str | None) -> None:
        imgui.text_disabled(S.TOOLS_COPY_COUNT)
        imgui.set_next_item_width(px(160.0))
        imgui.begin_disabled(bool(self.options.copy_names))
        _, count = imgui.input_int("##copy_count", self.options.count)
        imgui.end_disabled()
        count = max(1, min(count, MAX_COPIES))
        label, none_text, targets = self._targets(ids, level)
        target = self.options.target_id
        if label:
            choices: list[int | None] = [None, *(t for t, _text in targets)]
            if target not in choices:
                target = None
            imgui.text_disabled(label)
            imgui.set_next_item_width(-1)
            _, index = combo(
                "##copy_target",
                choices.index(target),
                [none_text, *(text for _t, text in targets)],
            )
            target = choices[index]
        else:
            target = None
        self.options = replace(self.options, count=count, target_id=target)

    def _general(self, page: str, current: General, hint: str = "") -> General:
        """The drop-down of what ``page`` does, shown when it offers more than one (with
        ``hint`` above it); what it does."""
        choices = offered(self.kind, page)
        if current not in choices:
            current = choices[0]
        if len(choices) < 2:
            return current
        forced = page in ("lines", "segments") and (
            self.options.areas.general is General.CREATE
            or (page == "segments" and self.options.lines.general is General.CREATE)
        )
        if hint:
            imgui.push_text_wrap_pos(0.0)
            imgui.text_disabled(hint)
            imgui.pop_text_wrap_pos()
        imgui.begin_disabled(forced)
        imgui.set_next_item_width(px(200.0))
        _, index = combo(
            "##general",
            choices.index(General.CREATE if forced else current),
            [_general_label(c) for c in choices],
        )
        imgui.end_disabled()
        return current if forced else choices[index]

    def _render_page(self, page: str, style: GroupAddressStyle) -> None:
        if page == "associations":
            self._render_associations()
            return
        if not collapsing_header(_title(page)):
            return
        options = self.options
        if page == "trades":
            general = self._general(page, options.trades, S.COPY_TRADES_HINT)
            self.options = replace(options, trades=general)
            return
        current: PageOptions = getattr(options, page)
        updated = self._page_body(page, current, style)
        self.options = replace(self.options, **{page: updated})

    def _page_body(
        self, page: str, current: PageOptions, style: GroupAddressStyle
    ) -> PageOptions:
        hint = {
            "areas": S.COPY_PLACE_HINT,
            "lines": S.COPY_PLACE_HINT,
            "segments": S.COPY_PLACE_HINT,
            "building_parts": S.COPY_BUILDING_PARTS_HINT,
            "function_group_addresses": S.COPY_FUNCTION_GROUP_ADDRESSES_HINT,
        }.get(page, "")
        current = replace(current, general=self._general(page, current.general, hint))
        creating = current.general is General.CREATE
        if page == "devices":
            current = self._render_address(
                current, _ADDRESS_OPTIONS, _DEVICE_RANGE, None
            )
            return self._renamed(current, S.COPY_RENAMING_DEVICES, S.COPY_RESTART_LINE)
        if page in ("main_groups", "middle_groups"):
            main = page == "main_groups"
            imgui.begin_disabled(not creating)
            current = self._render_address(
                current,
                _GROUP_OPTIONS,
                _MAIN_RANGE if main else _MIDDLE_RANGE,
                S.COPY_REUSE_MAIN if main else S.COPY_REUSE_MIDDLE,
            )
            current = self._renamed(
                current, S.COPY_RENAMING, None if main else S.COPY_RESTART_MAIN
            )
            imgui.end_disabled()
            return current
        if page == "group_addresses":
            return self._group_address_page(current, style, S.COPY_RENAMING)
        if not creating:
            return current
        if page in ("areas", "lines"):
            current = self._render_address(
                current, _GROUP_OPTIONS, _TOPOLOGY_RANGE, None
            )
            restart = S.COPY_RESTART_AREA if page == "lines" else None
            return self._renamed(current, S.COPY_RENAMING, restart)
        if page == "group_ranges":
            current = self._render_address(current, _ADDRESS_OPTIONS, _FREE_RANGE, None)
            return self._renamed(current, S.COPY_RENAMING, S.COPY_RESTART_RANGE)
        if page == "function_group_addresses":
            current = self._group_address_page(current, style, None)
            self._keep_central("function_keep_central")
            return self._renamed(current, S.COPY_RENAMING, S.COPY_RESTART_FUNCTION)
        restart = {
            "segments": S.COPY_RESTART_LINE,
            "building_parts": S.COPY_RESTART_BUILDING_PART,
            "functions": S.COPY_RESTART_BUILDING_PART,
        }[page]
        return self._renamed(current, S.COPY_RENAMING, restart)

    def _group_address_page(
        self, page: PageOptions, style: GroupAddressStyle, renaming: str | None
    ) -> PageOptions:
        """The address of new group addresses (and their renaming, under ``renaming``)."""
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
        if renaming is None:
            return page
        return self._renamed(page, renaming, restart)

    def _renamed(
        self, page: PageOptions, title: str, restart: str | None
    ) -> PageOptions:
        return replace(page, rename=self._render_renaming(page.rename, title, restart))

    def _keep_central(self, field_name: str) -> None:
        """The "Keep central" checkbox of the option ``field_name``, with its explanation."""
        _, keep = checkbox(S.COPY_KEEP_CENTRAL, getattr(self.options, field_name))
        imgui.same_line()
        imgui.text_disabled("(?)")
        if imgui.is_item_hovered() or imgui.is_item_clicked():
            imgui.set_tooltip(S.COPY_KEEP_CENTRAL_HINT)
        self.options = replace(self.options, **{field_name: keep})

    def _render_associations(self) -> None:
        if not collapsing_header(S.COPY_ASSOCIATIONS):
            return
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
        self.options = replace(self.options, associations=choices[index])
        imgui.begin_disabled(choices[index] is not General.CREATE)
        self._keep_central("keep_central")
        imgui.end_disabled()

    def _render_address(
        self,
        page: PageOptions,
        offered_options: tuple[AddressOption, ...],
        limit: int | None,
        reuse_text: str | None,
    ) -> PageOptions:
        """The address option of ``page`` among ``offered_options``, its value (from 0 up to
        ``limit``, an offset also down to ``-limit``; None: no value) and the reuse
        checkbox."""
        imgui.text_disabled(S.COPY_ADDRESS)
        imgui.set_next_item_width(px(220.0))
        current = (
            offered_options.index(page.address)
            if page.address in offered_options
            else 0
        )
        _, index = combo(
            "##address", current, [_option_label(o) for o in offered_options]
        )
        option = offered_options[index]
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

    def make_preview(self, ids: list[int]) -> None:
        """Show what copying ``ids`` with the options creates."""
        preview, errors = self._on_preview(ids, self.options)
        self.preview = preview
        self._preview_key = self._key(ids) if preview is not None else None
        self.error = "; ".join(errors)
        self._refused = (self._key(ids), self.error) if errors else None

    def copy(self, ids: list[int]) -> None:
        """Copy, or first ask when not everything can be created. Nothing while a copy is being
        made."""
        if self._copying:
            return
        preview, errors = self._on_preview(ids, self.options)
        if preview is None:
            self._show_status("; ".join(errors))
            return
        lost = [
            text
            for text, items in (
                (M.COPY_LOST_ASSOCIATIONS, preview["group_addresses"]),
                (
                    M.COPY_LOST_DEVICES,
                    [
                        d
                        for d in preview["devices"]
                        if d.get("lost") == "group_addresses"
                    ],
                ),
                (
                    M.COPY_LOST_PRODUCT_DATA,
                    [d for d in preview["devices"] if d.get("lost") == "product_data"],
                ),
                (
                    M.PASTE_NO_RANGE_ROOM,
                    [r for r in preview["group_ranges"] if not r["reused"]],
                ),
                (M.COPY_LOST_SEGMENTS, preview.get("segments", [])),
                (M.COPY_LOST_LINES, preview.get("lines", [])),
                (M.COPY_LOST_AREAS, preview.get("areas", [])),
            )
            if any(not item["created"] for item in items)
        ]
        if lost:
            self.preview = preview
            self._preview_key = self._key(ids)
            self._confirm_text = "\n".join([*lost, S.COPY_CONTINUE])
            self._open_confirm = True
            return
        self._run(ids, accept_losses=False)

    def _run(self, ids: list[int], *, accept_losses: bool) -> None:
        """Start the copy of ``ids`` with the options of now."""
        options = self.options

        def copied(result: LinkResult | None) -> None:
            self._copying = False
            if result is None:
                return
            count, errors = result
            if count:
                self._save_options(options)
                if options.copy_names == self.options.copy_names:
                    self._names_text = ""
                    self._names_field += 1
                    self._use_names("")
                self.preview = None
                self._preview_key = None
            done = M.TOOLS_COPY_DONE(count).format(count=count)
            self._show_status("  ".join([done, *errors]))

        self._copying = True
        # The result of the copy before is not that of this one.
        self._show_status("")
        self._on_copy(ids, options, accept_losses, copied)

    def _render_confirm(self, ids: list[int]) -> None:
        title = f"{S.TOOLS_TAB_COPY}{_CONFIRM_TITLE}"
        if self._open_confirm:
            imgui.open_popup(title)
            self._open_confirm = False
        if not begin_dialog(title, width=QUESTION_WIDTH):
            return
        imgui.push_text_wrap_pos(0.0)
        imgui.text_wrapped(self._confirm_text)
        imgui.pop_text_wrap_pos()
        clicked = dialog_buttons(S.BTN_YES, S.BTN_NO)
        if clicked == 0:
            imgui.close_current_popup()
            # Changed while the question was open: other losses than those accepted may follow.
            if self.preview is None:
                self.copy(ids)
            else:
                self._run(ids, accept_losses=True)
        elif clicked == 1:
            imgui.close_current_popup()
        end_dialog()

    # -- preview --------------------------------------------------------------------------

    def _render_preview(self, preview: Preview) -> None:
        imgui.separator_text(S.COPY_PREVIEW)
        kept = preview["kept_group_addresses"]
        if kept:
            imgui.push_text_wrap_pos(0.0)
            imgui.text_disabled(M.COPY_SHARED(kept))
            imgui.pop_text_wrap_pos()
        without = preview.get("building_parts_without_text")
        if without:
            imgui.push_text_wrap_pos(0.0)
            imgui.text_colored(
                status_color("warning"),
                S.COPY_WITHOUT_TEXT.format(names=", ".join(without)),
            )
            imgui.pop_text_wrap_pos()
        numbered = [S.COPY_COL_COPY, S.COPY_ADDRESS, S.COPY_COL_NAME, S.COPY_COL_STATUS]
        named = [S.COPY_COL_COPY, S.COPY_COL_SOURCE, S.COPY_COL_NAME]
        for ident, title, key in (
            ("copy_prev_areas", S.COPY_AREAS, "areas"),
            ("copy_prev_lines", S.COPY_LINES, "lines"),
        ):
            self._table(
                ident,
                title,
                numbered,
                [
                    ([str(r["copy"]), r["address"] or "—", r["name"]], self._state(r))
                    for r in preview.get(key, [])
                ],
            )
        self._table(
            "copy_prev_segments",
            S.COPY_SEGMENTS,
            [S.COPY_COL_COPY, S.COPY_COL_SOURCE, S.COPY_COL_NAME, S.COPY_COL_STATUS],
            [
                ([str(r["copy"]), r["source"], r["name"]], self._state(r))
                for r in preview.get("segments", [])
            ],
        )
        for ident, title, key in (
            ("copy_prev_spaces", S.COPY_BUILDING_PARTS, "building_parts"),
            ("copy_prev_trades", S.COPY_TRADES, "trades"),
            ("copy_prev_functions", S.COPY_FUNCTIONS, "functions"),
        ):
            self._table(
                ident,
                title,
                named,
                [
                    ([str(r["copy"]), r["source"], r["name"]], ("", ""))
                    for r in preview.get(key, [])
                ],
                status=False,
            )
        self._table(
            "copy_prev_devices",
            S.COPY_DEVICES,
            numbered,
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
            numbered,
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
        if item.get("no_address"):
            return S.COPY_STATE_NO_ADDRESS, "warning"
        if item.get("fallback"):
            return S.COPY_STATE_FALLBACK, "warning"
        return "", ""

    @staticmethod
    def _table(
        ident: str,
        title: str,
        columns: list[str],
        rows: list[tuple[list[str], tuple[str, str]]],
        *,
        status: bool = True,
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
                for cell in [*cells, state] if status else cells:
                    imgui.table_next_column()
                    if kind:
                        imgui.text_colored(status_color(kind), cell)
                    else:
                        imgui.text(cell)
        imgui.end_table()
