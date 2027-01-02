"""The "Add …" dialog of the trees: several elements of one kind at once. Each row adds ``Count``
elements with a name (empty: the kind's default name) and, for some kinds, a choice (a line's or
a segment's medium, a room's use), group addresses of a function a second one (what they are for);
rows are added with "Add Row" and removed with "-". Kinds with
numbers (areas, lines, groups, group addresses) also choose where their numbers start
("Generate Addresses"). It starts with one empty row every time. The name of that row, and of
each row added, takes the keyboard.

A kind with room for only so many more (16 areas, 16 lines in an area, …) is given that
``limit``: the counts of all rows together stay within it ("The limit to add was reached."), and
with no room left its "Add …" item is grayed out, telling why. OK closes the dialog, unless a count, a
capacity or the start is out of range or there is too little room from the start on: the reason is
shown then, what was typed stays and nothing is added. The rows are added top to bottom, one undo
step each, and a row that cannot be added does not keep the later ones from being added."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import astuple, dataclass, field
from typing import Protocol

from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.theme import status_color
from editor_gui.widgets.checkbox import radio_beside_field, radio_button
from editor_gui.widgets.combo import combo
from editor_gui.widgets.dialog import begin_dialog, dialog_buttons, end_dialog
from editor_gui.widgets.dpi import px
from editor_gui.widgets.limited_text import limited_input
from editor_gui.widgets.whole_number import whole_number, whole_number_field
from xknxeditor.app.plugins.project.group_adding import Numbering
from xknxeditor.app.plugins.project.history import step_label
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.proj.core.paste import AddressPool, Allocation
from xknxeditor.proj.core.text_limits import MAX_NAME

# The most rows, and the most elements one row adds.
MAX_ROWS = 20
MAX_COUNT = 100
# The width (at 100 % scaling) from which a row has its second choice beside the name.
_SECOND_BESIDE = 480.0
# The most addresses a free-style group range spans.
MAX_CAPACITY = 65535


class UndoStep(Protocol):
    """Makes the edits made inside one undo step, ``label`` naming it in the history."""

    def __call__(self, label: str | None = None, /) -> AbstractContextManager[None]: ...


def no_undo_step(_label: str | None = None, /) -> AbstractContextManager[None]:
    """An :class:`UndoStep` that leaves the edits as they are."""
    return nullcontext()


@dataclass
class AddRow:
    """One row: how many, their name ("" for the default one), the chosen option's value (and
    that of the second choice) and, for free-style group ranges, how many addresses each spans."""

    count: int = 1
    name: str = ""
    choice: str = ""
    second: str = ""
    capacity: int = 0
    # What is typed for the two numbers, None while the number itself is shown. When it is out of
    # range OK is refused, and the number is still the last one in range.
    count_text: str | None = None
    capacity_text: str | None = None


@dataclass(frozen=True)
class AddChoice:
    """The choice a kind's rows offer: its label and the options as (value, text)."""

    label: str
    options: list[tuple[str, str]]
    default: str = ""


@dataclass
class AddRequest:
    """What the dialog asks to add: its rows, in order, and where the numbers start."""

    rows: list[AddRow] = field(default_factory=list[AddRow])
    allocation: Allocation = Allocation.FILL_UP
    start_with: int = 1

    @property
    def numbering(self) -> Numbering:
        """Where the numbers start, as the services take it."""
        return Numbering(self.allocation, self.start_with)


def one_row(
    choice: AddChoice | None = None, start_with: int = 1, capacity: int = 0
) -> AddRequest:
    """What the dialog asks for when nothing in it is changed: one element with the defaults
    (a Shift+click on an "Add" item adds that without the dialog)."""
    return AddRequest(
        rows=[
            AddRow(
                choice=choice.default if choice is not None else "", capacity=capacity
            )
        ],
        start_with=start_with,
    )


def start_add(
    open_dialog: Callable[[], bool],
    on_add: Callable[[AddRequest], None],
    notify: Callable[[str], None],
    choice: AddChoice | None = None,
    *,
    start_with: int = 1,
    capacity: int = 0,
) -> None:
    """What an "Add" item does: open the dialog (``open_dialog``, False when there is no
    room left, which is told), or on a Shift+click add one with the defaults right away."""
    if imgui.get_io().key_shift:
        on_add(one_row(choice, start_with, capacity))
    elif not open_dialog():
        notify(M.ADD_LIMIT_REACHED)


def no_room(room: int) -> str:
    """Why nothing more can be added with ``room`` for so many more ("" while there is)."""
    return M.ADD_LIMIT_REACHED if room <= 0 else ""


def add_menu_item(label: str, why_not: str = "") -> bool:
    """An "Add …" menu item, clicked; with ``why_not`` (e.g. :func:`no_room`) it is grayed
    out and tells that when hovered."""
    clicked = imgui.menu_item(label, "", False, not why_not)[0]
    if why_not and imgui.is_item_hovered(imgui.HoveredFlags_.allow_when_disabled):
        imgui.set_tooltip(why_not)
    return clicked and not why_not


def add_button(label: str, why_not: str = "") -> bool:
    """An "Add …" toolbar button, clicked; grayed out like :func:`add_menu_item`."""
    imgui.begin_disabled(bool(why_not))
    clicked = imgui.button(label)
    imgui.end_disabled()
    if why_not and imgui.is_item_hovered(imgui.HoveredFlags_.allow_when_disabled):
        imgui.set_tooltip(why_not)
    return clicked and not why_not


def numbers_fit(request: AddRequest, pool: AddressPool) -> bool:
    """Whether ``pool`` has a number from "Start with" on for everything asked for."""
    return pool.room_from_start() >= sum(row.count for row in request.rows)


def add_rows(
    request: AddRequest,
    several: Callable[[int], str],
    target: str,
    add: Callable[[AddRow], str | None],
    undo_step: UndoStep,
    notify: Callable[[str], None],
) -> None:
    """Add the rows of ``request`` top to bottom (``add`` adds one element of a row and gives
    the reason it cannot), one undo step each, ``several`` (the text for a count, with ``{count}``
    and ``{target}``) naming one of several elements. A row stops at its first element that cannot
    be added, telling why, and the next row goes on."""
    for row in request.rows:
        with undo_step(step_label(several, row.count, target)):
            for _ in range(row.count):
                reason = add(row)
                if reason:
                    notify(reason)
                    break


def _shown(typed: str | None, number: int) -> str:
    """The text of a number field: what was typed in it, else its number."""
    return str(number) if typed is None else typed


def _in_range(text: str, highest: int) -> int | None:
    """The number typed, None unless it is one from 1 to ``highest``."""
    return whole_number(text, highest) or None


def _choice_field(label: str, choice: AddChoice, value: str, width: float) -> str:
    """The drop-down of a row's choice beside its name; returns the value chosen."""
    imgui.same_line()
    imgui.set_next_item_width(width)
    values = [option for option, _text in choice.options]
    current = values.index(value) if value in values else 0
    # A single option is no choice.
    imgui.begin_disabled(len(values) <= 1)
    _, chosen = combo(label, current, [text for _value, text in choice.options])
    imgui.end_disabled()
    return values[chosen] if values else ""


class AddDialog:
    """The dialog (see the module) of one tree panel; ``dialog_id`` keeps it apart from the
    others. ``on_add`` adds what was asked for."""

    def __init__(self, dialog_id: str) -> None:
        self._title = f"###add_{dialog_id}"
        self._heading = ""
        self._target = ""
        # The name a row's elements get when it has none, shown in its empty name field.
        self._default_name: Callable[[AddRow], str] = lambda _row: ""
        self._choice: AddChoice | None = None
        self._second: AddChoice | None = None
        self._numbered = False
        # The first and the last number "Start with" takes for the rows.
        self._start_range: Callable[[list[AddRow]], tuple[int, int]] = lambda _r: (1, 1)
        # What is typed in "Start with"; None (nothing yet) shows the first number it takes.
        self.start_text: str | None = None
        self._has_room: Callable[[AddRequest], bool] = lambda _r: True
        # What OK refused last, and why; the reason goes once anything is changed.
        self._refused: tuple[object, str] | None = None
        self._limit: int | None = None
        # The span a new free-style group range starts with; None: no Capacity column.
        self._capacity: int | None = None
        self._on_add: Callable[[AddRequest], None] = lambda _r: None
        self._request = AddRequest()
        self._error = ""
        self._open = False
        # The row whose name takes the keyboard when it is drawn next.
        self._focus_row: int | None = None

    def open(
        self,
        heading: str,
        target: str,
        on_add: Callable[[AddRequest], None],
        *,
        default_name: str | Callable[[AddRow], str] = "",
        choice: AddChoice | None = None,
        second: AddChoice | None = None,
        numbered: bool = False,
        start_range: tuple[int, int] | Callable[[list[AddRow]], tuple[int, int]] = (
            1,
            0xFFFF,
        ),
        has_room: Callable[[AddRequest], bool] = lambda _request: True,
        limit: int | None = None,
        capacity: int | None = None,
    ) -> bool:
        """Ask what to add (``heading``, e.g. "Add Lines") to ``target`` (its name); the dialog
        opens in the next frame it is rendered in. ``default_name``: the name the elements of a
        row without one get (or show with), shown dimmed in its empty name field; a function of
        the row when it follows the row's choice. ``second`` is a choice beside ``choice``, which
        a new row does not take over from the one above. ``numbered`` shows "Generate Addresses",
        whose "Start with" takes the numbers of ``start_range`` (first and last; a function of the
        rows when it follows their choice), and ``has_room`` tells whether everything asked for
        fits from there on. ``limit``: how many more there is room for. ``capacity`` shows a
        "Capacity" column (1 to 65535), starting at that. False (and no dialog) when there is room
        for none."""
        if limit is not None and limit <= 0:
            return False
        self._capacity = capacity
        self._heading = heading
        self._target = target
        self._on_add = on_add
        self._default_name = (
            default_name
            if callable(default_name)
            else (lambda _row, text=default_name: text)
        )
        self._choice = choice
        self._second = second
        self._numbered = numbered
        self._start_range = (
            start_range
            if callable(start_range)
            else (lambda _rows, fixed=start_range: fixed)
        )
        self.start_text = None
        self._has_room = has_room
        self._refused = None
        self._limit = limit
        self._request = one_row(choice, capacity=capacity or 0)
        self._request.rows[0].second = second.default if second is not None else ""
        self._request.start_with = self._start_range(self._request.rows)[0]
        self._error = ""
        self._open = True
        self._focus_row = 0
        return True

    def cancel(self) -> None:
        """Do not open any more: what it adds to is gone."""
        self._open = False

    @property
    def request(self) -> AddRequest:
        """What the dialog asks to add as filled in so far."""
        return self._request

    def render(self) -> None:
        title = f"{self._heading}{self._title}"
        if self._open:
            imgui.open_popup(title)
            self._open = False
        if not begin_dialog(title, width=520.0 if self._second is None else 660.0):
            return
        imgui.text_disabled(S.SPACES_ADD_TO.format(name=self._target))
        self._render_rows()
        if self._numbered:
            self._render_generate()
        if self._error:
            imgui.text_colored(status_color("error"), self._error)
        if self._refused is not None:
            imgui.push_text_wrap_pos(0.0)
            imgui.text_colored(status_color("error"), self._refused[1])
            imgui.pop_text_wrap_pos()
        clicked = dialog_buttons(S.BTN_OK, S.BTN_CANCEL)
        if clicked == 0 and (reason := self._refusal()):
            self._refused = (self._filled_in(), reason)
        elif clicked == 0:
            imgui.close_current_popup()
            self._on_add(self._request)
        elif clicked == 1:
            imgui.close_current_popup()
        if (
            self._refused is not None
            and self._refused[0] != self._filled_in()
            # A number field takes what was typed when the button is pressed: without the reason
            # OK would move away from under the mouse before the click is done.
            and not imgui.is_mouse_down(imgui.MouseButton_.left)
        ):
            self._refused = None
        end_dialog()

    def _filled_in(self) -> object:
        """Everything in the fields, to tell whether any of it was changed."""
        request = self._request
        rows = [astuple(row) for row in request.rows]
        return rows, request.allocation, self.start_text

    def _refusal(self) -> str:
        """Why OK adds nothing: what is out of range, with the range allowed, or that there is
        too little room from the start on ("" when it can add)."""
        rows = self._request.rows

        def allowed(name: str, low: int, high: int) -> str:
            return M.RANGE_ALLOWED.format(field=name, low=low, high=high)

        reasons: list[str] = []
        if any(
            _in_range(_shown(row.count_text, row.count), MAX_COUNT) is None
            for row in rows
        ):
            reasons.append(allowed(S.SPACES_COUNT, 1, MAX_COUNT))
        if self._capacity is not None and any(
            _in_range(_shown(row.capacity_text, row.capacity), MAX_CAPACITY) is None
            for row in rows
        ):
            reasons.append(allowed(S.ADD_CAPACITY, 1, MAX_CAPACITY))
        starts = self._numbered and self._request.allocation is Allocation.START_WITH
        if starts:
            start = self._start()
            if start is None:
                reasons.append(allowed(S.PASTE_START_WITH, *self._start_range(rows)))
            else:
                self._request.start_with = start
        if not reasons and starts and not self._has_room(self._request):
            reasons.append(S.NO_ROOM_FROM.format(start=self._request.start_with))
        return "\n".join(reasons)

    def _start(self) -> int | None:
        """The number in "Start with", None while that is none it takes."""
        low, high = self._start_range(self._request.rows)
        if self.start_text is None:
            return low
        start = whole_number(self.start_text, high)
        return start if start is not None and start >= low else None

    def _clip(self, index: int) -> None:
        """Keep the counts of all rows within the limit, taking from the row ``index``."""
        rows = self._request.rows
        if self._limit is None:
            return
        others = sum(row.count for i, row in enumerate(rows) if i != index)
        if others + rows[index].count > self._limit:
            rows[index].count = max(1, self._limit - others)
            rows[index].count_text = None
            self._error = M.ADD_LIMIT_REACHED

    def _render_rows(self) -> None:
        rows = self._request.rows
        style = imgui.get_style()
        remove_width = imgui.get_frame_height()
        count_width = px(90.0)
        # Too narrow for both choices beside the name: the second one goes below it.
        below = imgui.get_content_region_avail().x < px(_SECOND_BESIDE)
        beside = None if below else self._second
        choices = [c for c in (self._choice, beside) if c is not None]
        choice_width = min(
            px(130.0), imgui.get_content_region_avail().x / (len(choices) + 2)
        )
        choice_step = choice_width + style.item_spacing.x
        # The column headings above the fields.
        left = imgui.get_cursor_pos_x()
        avail = imgui.get_content_region_avail().x
        imgui.text_disabled(S.SPACES_COUNT)
        name_left = left + count_width + style.item_spacing.x
        if self._capacity is not None:
            imgui.same_line(name_left)
            imgui.text_disabled(S.ADD_CAPACITY)
            name_left += count_width + style.item_spacing.x
        imgui.same_line(name_left)
        imgui.text_disabled(S.SPACES_SPACE_NAME)
        for place, choice in enumerate(choices):
            imgui.same_line(
                left + avail - remove_width - (len(choices) - place) * choice_step
            )
            imgui.text_disabled(choice.label)
        removed: int | None = None
        for index, row in enumerate(rows):
            imgui.push_id(index)
            imgui.set_next_item_width(count_width)
            shown = _shown(row.count_text, row.count)
            typed = whole_number_field("##count", shown, 1, MAX_COUNT)
            if typed != shown:
                row.count_text = typed
                row.count = _in_range(typed, MAX_COUNT) or row.count
                self._clip(index)
            if self._capacity is not None:
                imgui.same_line()
                imgui.set_next_item_width(count_width)
                shown = _shown(row.capacity_text, row.capacity)
                typed = whole_number_field("##capacity", shown, 1, MAX_CAPACITY)
                if typed != shown:
                    row.capacity_text = typed
                    row.capacity = _in_range(typed, MAX_CAPACITY) or row.capacity
            imgui.same_line()
            imgui.set_next_item_width(
                imgui.get_content_region_avail().x
                - len(choices) * choice_step
                - remove_width
                - style.item_spacing.x
            )
            if index == self._focus_row:
                self._focus_row = None
                imgui.set_keyboard_focus_here()
            _, row.name = limited_input(
                "##name", row.name, MAX_NAME, self._default_name(row)
            )
            if self._choice is not None:
                row.choice = _choice_field(
                    f"##choice{index}", self._choice, row.choice, choice_width
                )
            if beside is not None:
                row.second = _choice_field(
                    f"##second{index}", beside, row.second, choice_width
                )
            imgui.same_line()
            imgui.begin_disabled(len(rows) == 1)
            if imgui.button("-##remove", imgui.ImVec2(remove_width, 0.0)):
                removed = index
            imgui.end_disabled()
            # A disabled button tells nothing.
            if imgui.is_item_hovered():
                imgui.set_tooltip(S.ADD_REMOVE_ROW)
            if self._second is not None and beside is None:
                imgui.align_text_to_frame_padding()
                imgui.text_disabled(self._second.label)
                row.second = _choice_field(
                    f"##second{index}", self._second, row.second, -1.0
                )
            imgui.pop_id()
        if removed is not None:
            del rows[removed]
        full = self._limit is not None and sum(r.count for r in rows) >= self._limit
        imgui.begin_disabled(len(rows) >= MAX_ROWS or full)
        if imgui.button(S.ADD_ROW):
            rows.append(
                AddRow(
                    choice=rows[-1].choice,
                    second=self._second.default if self._second is not None else "",
                    capacity=self._capacity or 0,
                )
            )
            self._focus_row = len(rows) - 1
        imgui.end_disabled()

    def _render_generate(self) -> None:
        imgui.separator_text(S.ADD_GENERATE)
        request = self._request
        for allocation, label in (
            (Allocation.FILL_UP, S.PASTE_FILL_UP),
            (Allocation.APPEND, S.PASTE_APPEND),
        ):
            if radio_button(label, request.allocation is allocation):
                request.allocation = allocation
        chosen = request.allocation is Allocation.START_WITH
        if radio_beside_field(f"{S.PASTE_START_WITH}##add", chosen):
            request.allocation = Allocation.START_WITH
        imgui.begin_disabled(not chosen)
        imgui.set_next_item_width(px(120.0))
        low, high = self._start_range(request.rows)
        shown = str(low) if self.start_text is None else self.start_text
        typed = whole_number_field("##add_start", shown, low, high)
        if typed != shown:
            self.start_text = typed
        imgui.end_disabled()
