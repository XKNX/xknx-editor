"""Health panel: the findings of the project checks, grouped by check, navigating on click.

Each finding has the icon of its kind (error, warning, hint) in the kind's colour; the kinds can be
shown or hidden with a checkbox each, which also counts them. The findings of one check form a
group that opens and closes with its header, a large group starts closed. A check can be hidden
for the project (the header's context menu or "Shown Checks"); "Export…" saves what the list
shows as a CSV file.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable

from imgui_bundle import imgui

from editor_gui import file_dialogs
from editor_gui.plugins.health.strings import S
from editor_gui.strings import get_locale
from editor_gui.theme import status_color
from editor_gui.widgets.checkbox import checkbox
from editor_gui.widgets.description import wrapped_tooltip
from editor_gui.widgets.dialog import close_dialogs_here
from editor_gui.widgets.dpi import px
from editor_gui.widgets.flow import same_line_if_fits
from editor_gui.widgets.icon_button import ICON_ERROR, ICON_INFO, ICON_WARNING
from editor_gui.widgets.project_session import GetSession, SessionWatch, one_session
from editor_gui.widgets.tree import collapsing_header
from xknxeditor.app.csv_file import write_csv
from xknxeditor.app.plugins.health.service import (
    CHECK_NO_VALUE_SOURCE,
    CHECK_UNLINKED_OBJECTS,
    CHECKS,
    SEVERITY_ORDER,
    Finding,
    FindingGroup,
    HealthService,
    Severity,
    check_description,
    check_name,
    group_findings,
)

# The status color (see ``status_color``) of each severity.
SEVERITY_KIND: dict[Severity, str] = {
    Severity.ERROR: "error",
    Severity.WARNING: "warning",
    Severity.INFO: "info",
}
SEVERITY_ICON: dict[Severity, str] = {
    Severity.ERROR: ICON_ERROR,
    Severity.WARNING: ICON_WARNING,
    Severity.INFO: ICON_INFO,
}
# Errors first, then warnings, then hints.
_ORDER = SEVERITY_ORDER
# The gap between a finding's icon and its text.
_ICON_GAP = 4.0
# A group with more findings than this starts closed.
COLLAPSE_ABOVE = 10


def severity_label(severity: Severity) -> str:
    """The name of a kind of findings, as its filter shows it."""
    return {
        Severity.ERROR: S.HEALTH_KIND_ERRORS,
        Severity.WARNING: S.HEALTH_KIND_WARNINGS,
        Severity.INFO: S.HEALTH_KIND_HINTS,
    }[severity]


def severity_icon(severity: Severity) -> None:
    """The icon of ``severity`` in its colour, centred in a slot as wide as the widest of the
    icons, so the texts after them start at the same place."""
    icon = SEVERITY_ICON[severity]
    slot = max(imgui.calc_text_size(i).x for i in SEVERITY_ICON.values())
    x = imgui.get_cursor_pos_x()
    imgui.set_cursor_pos_x(x + (slot - imgui.calc_text_size(icon).x) / 2)
    imgui.text_colored(status_color(SEVERITY_KIND[severity]), icon)
    imgui.same_line(0.0, 0.0)
    imgui.set_cursor_pos_x(x + slot + px(_ICON_GAP))


def row_keys(findings: list[Finding]) -> list[str]:
    """The id of each finding's row and context menu: from the element it is about, not from its
    place in the list. A click or an open menu then never passes to the finding that moves up when
    one above it goes. Several findings of a check about the same element are numbered."""
    seen: Counter[str] = Counter()
    keys: list[str] = []
    for f in findings:
        element = f"{f.check}_{f.device_node_id}_{f.ga_id}_{f.segment_id}"
        keys.append(f"{element}_{seen[element]}")
        seen[element] += 1
    return keys


def _button_width(text: str) -> float:
    return imgui.calc_text_size(text).x + imgui.get_style().frame_padding.x * 2


class HealthPanel:
    def __init__(
        self,
        service: HealthService,
        on_navigate: Callable[[int], None],
        on_navigate_ga: Callable[[int], None],
        is_open: Callable[[], bool],
        on_mark_written: Callable[[list[int]], None] = lambda _ids: None,
        get_session: GetSession = one_session,
        on_navigate_without_link: Callable[[int], None] | None = None,
        on_navigate_segment: Callable[[int], None] = lambda _id: None,
    ) -> None:
        """``on_navigate_without_link`` shows the group objects of a device that have no link, for
        the finding that counts them (None: ``on_navigate``), ``on_navigate_segment`` a line or
        segment by its segment's id. ``on_mark_written`` marks the group
        addresses (ids) as written by another program, in one undo step. In another
        ``get_session`` no menu stays open: it is about a finding of the project before."""
        self._session = SessionWatch(get_session)
        self._service = service
        self._on_navigate = on_navigate
        self._on_navigate_ga = on_navigate_ga
        self._on_navigate_without_link = on_navigate_without_link or on_navigate
        self._on_navigate_segment = on_navigate_segment
        self._on_mark_written = on_mark_written
        self._is_open = is_open
        # The kinds of findings shown (all, until a checkbox hides one).
        self.shown: set[Severity] = set(_ORDER)
        # A group the user opened or closed, by its check; the others follow their size.
        self.open_groups: dict[str, bool] = {}
        self._save: file_dialogs.SaveFileDialog | None = None
        # Kept from frame to frame with what they were made from: how many findings there are of
        # each kind, and the groups the list shows.
        self._counts: (
            tuple[list[Finding], frozenset[str], dict[Severity, int]] | None
        ) = None
        self._groups: (
            tuple[list[Finding], tuple[object, ...], list[FindingGroup]] | None
        ) = None
        # The ids of the rows of those groups, by check.
        self._keys: dict[str, list[str]] = {}
        # The CSV text of the findings "Export…" was clicked for and how many they are, written
        # once a file is chosen.
        self._export: tuple[str, int] = ("", 0)
        # The outcome of the last export, and whether it failed.
        self.status = ""
        self.status_error = False

    def visible(self, findings: list[Finding]) -> list[Finding]:
        """The findings the list shows: of the shown kinds, without the hidden checks."""
        hidden = self._service.hidden_checks()
        return [
            f for f in findings if f.severity in self.shown and f.check not in hidden
        ]

    def _count_kinds(
        self, findings: list[Finding], hidden: frozenset[str]
    ) -> dict[Severity, int]:
        """How many findings of each kind there are, without the ``hidden`` checks."""
        kept = self._counts
        if kept is None or kept[0] is not findings or kept[1] != hidden:
            counts = dict.fromkeys(_ORDER, 0)
            for f in findings:
                if f.check not in hidden:
                    counts[f.severity] += 1
            kept = self._counts = (findings, hidden, counts)
        return kept[2]

    def _shown_groups(self, findings: list[Finding]) -> list[FindingGroup]:
        """The findings the list shows, grouped by their check. The service returns the same
        list until the findings change; the names of the groups follow the language."""
        key = (frozenset(self.shown), self._service.hidden_checks(), get_locale())
        kept = self._groups
        if kept is None or kept[0] is not findings or kept[1] != key:
            groups = group_findings(self.visible(findings))
            kept = self._groups = (findings, key, groups)
            self._keys = {g.check: row_keys(g.findings) for g in groups}
        return kept[2]

    def render(self) -> None:
        if self._session.switched():
            close_dialogs_here()
        self._poll_save()
        if not self._is_open():
            imgui.text_disabled(S.HEALTH_EMPTY)
            return
        findings = self._service.findings(late=True)
        hidden = self._service.hidden_checks()
        self._render_filters(self._count_kinds(findings, hidden))
        self._render_tools(findings, hidden)
        imgui.separator()
        if not findings:
            imgui.text_disabled(S.HEALTH_ALL_GOOD)
            return
        groups = self._shown_groups(findings)
        if not groups:
            imgui.text_disabled(S.HEALTH_NONE_SHOWN)
            return
        # Only the list scrolls; the checkboxes and buttons stay above it.
        if imgui.begin_child("##health_list"):
            for group in groups:
                self._render_group(group)
        imgui.end_child()

    def _render_filters(self, counts: dict[Severity, int]) -> None:
        """A checkbox per kind of findings, with its icon and how many there are; a click on the
        icon or the text toggles it too."""
        spacing = imgui.get_style().item_inner_spacing.x
        for index, severity in enumerate(_ORDER):
            text = f"{severity_label(severity)} ({counts[severity]})"
            if index:
                same_line_if_fits(
                    imgui.get_frame_height()
                    + spacing
                    + imgui.calc_text_size(SEVERITY_ICON[severity]).x
                    + px(_ICON_GAP)
                    + imgui.calc_text_size(text).x,
                    px(16.0),
                )
            imgui.begin_group()
            changed, on = checkbox(f"##health_{severity.value}", severity in self.shown)
            imgui.same_line(0.0, spacing)
            severity_icon(severity)
            imgui.text(text)
            imgui.end_group()
            if not changed and imgui.is_item_clicked():
                changed, on = True, severity not in self.shown
            if changed:
                if on:
                    self.shown.add(severity)
                else:
                    self.shown.discard(severity)

    def _render_tools(self, findings: list[Finding], hidden: frozenset[str]) -> None:
        """ "Export…", "Shown Checks" and, when checks are hidden, how many with "Show All"; the
        outcome of the last export below them."""
        if imgui.button(f"{S.HEALTH_EXPORT}##health_export"):
            # The list can be a few frames behind an edit, the file is not.
            self.export(self.visible(self._service.findings()))
        same_line_if_fits(_button_width(S.HEALTH_SHOWN_CHECKS))
        if imgui.button(f"{S.HEALTH_SHOWN_CHECKS}##health_checks"):
            imgui.open_popup("##health_checks_menu")
        self._render_checks_menu(findings, hidden)
        if hidden:
            text = S.HEALTH_CHECKS_HIDDEN(len(hidden)).format(count=len(hidden))
            spacing = imgui.get_style().item_spacing.x
            same_line_if_fits(
                imgui.calc_text_size(text).x
                + spacing
                + _button_width(S.HEALTH_SHOW_ALL)
            )
            imgui.align_text_to_frame_padding()
            imgui.text_disabled(text)
            imgui.same_line()
            if imgui.button(f"{S.HEALTH_SHOW_ALL}##health_show_all"):
                self._service.show_all_checks()
        if self.status:
            imgui.push_text_wrap_pos(0.0)
            if self.status_error:
                imgui.text_colored(status_color("error"), self.status)
            else:
                imgui.text_disabled(self.status)
            imgui.pop_text_wrap_pos()

    def _render_checks_menu(
        self, findings: list[Finding], hidden: frozenset[str]
    ) -> None:
        """A checkbox per check (by name), ticked while it is shown, with how many findings it
        has."""
        if not imgui.begin_popup("##health_checks_menu"):
            return
        for check in sorted(CHECKS, key=lambda c: check_name(c).casefold()):
            count = sum(1 for f in findings if f.check == check)
            changed, on = checkbox(
                f"{check_name(check)} ({count})##health_check_{check}",
                check not in hidden,
            )
            if changed:
                self._service.set_checks_hidden([check], not on)
        imgui.end_popup()

    def _render_group(self, group: FindingGroup) -> None:
        """The header of a check's findings (its name and how many), opening and closing them;
        its context menu hides the check."""
        count = len(group.findings)
        was_open = self.open_groups.get(group.check, count <= COLLAPSE_ABOVE)
        imgui.set_next_item_open(was_open, imgui.Cond_.always)
        is_open = collapsing_header(
            f"{group.name} ({count})###health_group_{group.check}"
        )
        if is_open != was_open:
            self.open_groups[group.check] = is_open
        description = check_description(group.check)
        if description and imgui.is_item_hovered():
            wrapped_tooltip(description)
        if imgui.begin_popup_context_item(f"##health_group_menu_{group.check}"):
            if group.check == CHECK_NO_VALUE_SOURCE and imgui.menu_item_simple(
                S.HEALTH_MARK_ALL_WRITTEN
            ):
                self._on_mark_written(
                    [f.ga_id for f in group.findings if f.ga_id is not None]
                )
            if imgui.menu_item_simple(S.HEALTH_HIDE_CHECK):
                self._service.set_checks_hidden([group.check], True)
            imgui.end_popup()
        if not is_open:
            return
        keys = self._keys[group.check]
        clipper = imgui.ListClipper()
        clipper.begin(count)
        while clipper.step():
            for i in range(clipper.display_start, clipper.display_end):
                self._render_row(keys[i], group.findings[i])

    def _render_row(self, key: str, f: Finding) -> None:
        severity_icon(f.severity)
        # Clickable when it can navigate to a device, a group address or a line; else a plain
        # line.
        if f.device_node_id is not None:
            if imgui.selectable(f"{f.message}###health{key}", False)[0]:
                self._go_to_device(f.check, f.device_node_id)
        elif f.ga_id is not None:
            if imgui.selectable(f"{f.message}###health{key}", False)[0]:
                self._on_navigate_ga(f.ga_id)
        elif f.segment_id is not None:
            if imgui.selectable(f"{f.message}###health{key}", False)[0]:
                self._on_navigate_segment(f.segment_id)
        else:
            imgui.text_wrapped(f.message)
        if imgui.begin_popup_context_item(f"##health_row_menu{key}"):
            self._render_row_menu(f)
            imgui.end_popup()

    def _go_to_device(self, check: str, node_id: int) -> None:
        if check == CHECK_UNLINKED_OBJECTS:
            self._on_navigate_without_link(node_id)
        else:
            self._on_navigate(node_id)

    def _render_row_menu(self, f: Finding) -> None:
        """A finding's context menu (a long press on a touch screen): go to its device, group
        address or line, mark a group address without a value source as written by another program,
        hide its check."""
        if f.device_node_id is not None and imgui.menu_item_simple(
            S.HEALTH_GO_TO_DEVICE
        ):
            self._go_to_device(f.check, f.device_node_id)
        if f.ga_id is not None:
            if imgui.menu_item_simple(S.HEALTH_GO_TO_GROUP_ADDRESS):
                self._on_navigate_ga(f.ga_id)
            if f.check == CHECK_NO_VALUE_SOURCE and imgui.menu_item_simple(
                S.HEALTH_MARK_WRITTEN
            ):
                self._on_mark_written([f.ga_id])
        if f.segment_id is not None and imgui.menu_item_simple(S.HEALTH_GO_TO_LINE):
            self._on_navigate_segment(f.segment_id)
        if f.check and imgui.menu_item_simple(S.HEALTH_HIDE_CHECK):
            self._service.set_checks_hidden([f.check], True)

    # --- export ---

    def export(self, findings: list[Finding]) -> None:
        """Ask where to save ``findings`` as a CSV file; written once a file is chosen. The text is
        made now: another project may be open by then, where their ids are other elements."""
        self._export = (self._service.export_csv(findings), len(findings))
        self._save = file_dialogs.save_file(
            S.HEALTH_EXPORT_TITLE, "health.csv", ["CSV", "*.csv"]
        )

    def _poll_save(self) -> None:
        if self._save is None or not self._save.ready():
            return
        path = self._save.result()
        self._save = None
        if not path:
            return
        path = file_dialogs.with_extension(path, ".csv")
        text, count = self._export
        try:
            write_csv(path, text)
        except OSError as exc:
            self.status, self.status_error = str(exc), True
            return
        file_dialogs.saved(path)
        self.status = S.HEALTH_EXPORTED(count).format(count=count, path=path)
        self.status_error = False
