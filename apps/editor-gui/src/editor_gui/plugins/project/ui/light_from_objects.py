""" "Function from Group Objects…" of a room, for a light, a socket or a blind. The user chooses the
group objects of an actuator and its push buttons and sees the building function they would make,
with its group addresses, new or there already, the links, and what stands in the way. "Create" makes exactly what the dialog shows, as one
undo step. Where it is not clear what a group object is for, or which group address to take, the user
chooses."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from imgui_bundle import imgui

from editor_gui.plugins.project.strings import S
from editor_gui.plugins.project.ui.group_addresses import address_groups, group_text
from editor_gui.theme import status_color
from editor_gui.widgets.checkbox import checkbox
from editor_gui.widgets.combo import begin_combo, end_combo
from editor_gui.widgets.dialog import (
    begin_dialog,
    closed_by_error,
    dialog_buttons,
    dialog_room,
    end_dialog,
)
from editor_gui.widgets.dpi import px
from editor_gui.widgets.filter_box import filter_box
from editor_gui.widgets.flow import same_line_if_fits
from editor_gui.widgets.limited_text import limited_input
from editor_gui.widgets.tables import (
    begin_data_table,
    data_table_headers,
    row_selectable,
)
from editor_gui.widgets.text_util import fit_text, text_clipped_tooltip
from editor_gui.widgets.x_button import x_button
from xknxeditor.app.device import address_order, com_object_display_name, device_label
from xknxeditor.app.dpt import dpt_from_token
from xknxeditor.app.plugins.project.messages import S as M
from xknxeditor.app.plugins.project.service_mixins.functions import (
    FunctionPreviewOutdated,
)
from xknxeditor.app.plugins.project.space_text import (
    DEFAULT_FUNCTION_TYPE,
    default_function_name,
    function_type_label,
    space_label,
)
from xknxeditor.app.word_search import has_words, search_text, search_words
from xknxeditor.proj.core.function_preview import (
    PREVIEWED_TYPES,
    ChosenObject,
    FunctionRequest,
    fits_function,
    fits_role,
    preview_points,
)
from xknxeditor.proj.core.text_limits import MAX_NAME

if TYPE_CHECKING:
    from xknxeditor.app.plugins.project.service import ProjectService
    from xknxeditor.proj.core.function_preview import (
        FunctionPreview,
        PlannedAddress,
        PlannedLink,
        PlannedObject,
        PreviewPoint,
    )
    from xknxeditor.proj.core.service import SpaceInfo

_STATE = "InfoOnOff"

# At 100 % scaling: the dialog's width, the heights of the list of group objects and of what is
# made of the chosen ones (at least the lower ones on a small screen), and the width of the fields
# above them.
_DIALOG_WIDTH = 960.0
_LIST_HEIGHT = 240.0
_MIN_LIST_HEIGHT = 120.0
_RESULT_HEIGHT = 300.0
# With more group addresses and objects than those of a light that is only switched.
_RESULT_HEIGHT_OF_MANY = 460.0
_MIN_RESULT_HEIGHT = 160.0
_FIELD_WIDTH = 220.0
# Less than the tables need: a phone.
_NARROW = 560.0


@dataclass(frozen=True)
class _Object:
    """A group object the user can choose."""

    com_object_id: int
    device: str
    address: str
    name: str
    datapoint_type: str
    group_addresses: str
    # The function types it fits, and the roles in them.
    function_types: frozenset[str]
    roles: frozenset[str]
    # What the filter looks through.
    text: str

    @property
    def label(self) -> str:
        return f"{self.device} · {self.name}"

    @property
    def short_label(self) -> str:
        """With the address of the device only, so that its name leaves room for the object's."""
        return f"{self.address or self.device} · {self.name}"


def fit_object(text: str, room: float) -> str:
    """``text``, which ends with the name of a group object, shortened to fit ``room`` pixels: the
    objects of a channel differ in what they do, which comes last, so the name before it is cut."""
    name, separator, does = text.rpartition("  ·  ")
    if not separator or imgui.calc_text_size(text).x <= room:
        return fit_text(text, room)
    does = f"{separator}{does}"
    number = f"{name.partition('  ')[0]}…"
    left = room - imgui.calc_text_size(does).x
    if left < imgui.calc_text_size(number).x:
        return number + fit_text(does, room - imgui.calc_text_size(number).x)
    return fit_text(name, left) + does


def _render_name(text: str, whole: str) -> None:
    """The name of a group object in its cell, ``whole`` as the tooltip when it is cut."""
    shown = fit_object(text, imgui.get_content_region_avail().x)
    text_clipped_tooltip(shown)
    if whole != shown and imgui.is_item_hovered():
        imgui.set_tooltip(whole)


def _has_many_roles(function_type: str) -> bool:
    """Whether a function has more than a command and its state. The names and groups of its new
    addresses are in the table that shows them then: with fields for each there would be no room
    for the rest."""
    return len(preview_points(function_type)) > 2


def _what_fits(
    datapoint_type: str | None, size: str
) -> tuple[frozenset[str], frozenset[str]]:
    """The function types a group object fits, and the roles in them."""
    return (
        frozenset(t for t in PREVIEWED_TYPES if fits_function(t, datapoint_type, size)),
        frozenset(
            role
            for t in PREVIEWED_TYPES
            for role, _dpt in preview_points(t)
            if fits_role(role, datapoint_type, size)
        ),
    )


class LightFromObjects:
    """The dialog; call :meth:`render` once per frame in the window that opens it. ``show`` gets
    the id of the function it made."""

    def __init__(self, project: ProjectService, show: Callable[[int], object]) -> None:
        self._project = project
        self._show = show
        self._open = False
        self._name = ""
        # The names typed for the other group addresses, by role.
        self._names: dict[str, str] = {}
        self._space_id: int | None = None
        # Kept for the next light: its type, the group for new addresses, and those the user chose
        # for the address of another role.
        self._function_type = DEFAULT_FUNCTION_TYPE
        self._range_id: int | None = None
        self._range_ids: dict[str, int] = {}
        self._filter = ""
        # The chosen group objects in the order they were chosen, with the role the user gave them
        # (None: what the preview finds), and the group addresses chosen for a role.
        self._chosen: dict[int, str | None] = {}
        self._addresses: dict[str, int] = {}
        # What there is to choose from, and the project they were read from.
        self._spaces: list[tuple[SpaceInfo, int]] = []
        self._ranges: list[tuple[int, str]] = []
        self._objects: dict[int, _Object] = {}
        self._read_from: tuple[object, ...] = ()
        # What is shown, and the project it was made from.
        self._preview: FunctionPreview | None = None
        self._made_from: tuple[object, ...] = ()
        # The project changed what is shown, not the user.
        self._changed = False
        # Something the user chose is not in the project any more.
        self._gone = False
        self._error = ""

    def open(self, space_id: int) -> None:
        self._forget_choices()
        self._space_id = space_id
        self._open = True

    def forget_project(self) -> None:
        """Another project is open."""
        self._open = False
        self._function_type = DEFAULT_FUNCTION_TYPE
        self._range_id = None
        self._range_ids = {}
        self._forget_choices()

    def _forget_choices(self) -> None:
        self._name = self._filter = self._error = ""
        self._names = {}
        self._chosen = {}
        self._addresses = {}
        self._objects = {}
        self._read_from = self._made_from = ()
        self._preview = None
        self._changed = self._gone = False

    # -- the project ---------------------------------------------------------

    def _stamp(self) -> tuple[object, ...]:
        return self._project.download_generation, self._project.revision

    def _read_project(self, spaces: list[tuple[SpaceInfo, int]]) -> None:
        """What there is to choose from now. What is gone is not chosen any more."""
        self._spaces = spaces
        if self._space_id not in {space.id for space, _depth in spaces}:
            self._space_id = None
        read_from = (*self._stamp(), self._space_id)
        if read_from == self._read_from:
            return
        self._read_from = read_from
        groups = address_groups(
            self._project.get_group_range_tree(), self._project.group_address_style
        )
        self._ranges = [(node.id, group_text(node)) for node in groups]
        there = {range_id for range_id, _text in self._ranges}
        if self._range_id not in there:
            self._gone |= self._preview is not None
            self._range_id = self._ranges[0][0] if self._ranges else None
        left_ranges = {r: i for r, i in self._range_ids.items() if i in there}
        self._gone |= self._preview is not None and any(
            role in self._roles for role in self._range_ids.keys() - left_ranges.keys()
        )
        self._range_ids = left_ranges
        self._objects = {found.com_object_id: found for found in self._read_objects()}
        left = {i: r for i, r in self._chosen.items() if i in self._objects}
        self._gone |= len(left) < len(self._chosen)
        self._chosen = left

    def _read_objects(self) -> list[_Object]:
        """The group objects that fit one of the types, those of the devices in the room first."""
        addresses = {ga.id: ga.address for ga in self._project.group_addresses}
        links: dict[int, list[str]] = {}
        for link in self._project.device_links():
            links.setdefault(link.com_object_id, []).append(
                addresses.get(link.group_address_id, "?")
            )
        here = {
            device.id
            for space, _depth in self._spaces
            if space.id == self._space_id
            for device in space.devices
        }
        # Many have the same datapoint type and size.
        fitting: dict[
            tuple[str | None, str], tuple[frozenset[str], frozenset[str]]
        ] = {}
        found: list[_Object] = []
        for device in sorted(
            self._project.devices,
            key=lambda d: (d.node_id not in here, address_order(d.individual_address)),
        ):
            label = device_label(device)
            for co in sorted(device.get_visible_com_objects(), key=lambda c: c.number):
                if co.db_id is None or not co.object_size:
                    continue
                kind = (co.dpt.token, co.object_size)
                if kind not in fitting:
                    fitting[kind] = _what_fits(*kind)
                function_types, roles = fitting[kind]
                if not function_types:
                    continue
                name = f"{co.number}  {com_object_display_name(co)}"
                dpt = co.dpt.code if co.dpt.major else ""
                linked = ", ".join(links.get(co.db_id, ()))
                found.append(
                    _Object(
                        co.db_id,
                        label,
                        device.individual_address,
                        name,
                        dpt,
                        linked,
                        function_types,
                        roles,
                        search_text((label, name, dpt, linked)),
                    )
                )
        return found

    @property
    def _roles(self) -> list[str]:
        """The roles of the chosen type, in its order."""
        return [role for role, _dpt in preview_points(self._function_type)]

    def _light_name(self) -> str:
        return self._name.strip() or default_function_name(self._function_type)

    def _default_name(self, role: str) -> str:
        """The name of a new group address the user gave none."""
        name = self._light_name()
        if role == self._roles[0]:
            return name
        text = (
            S.LIGHT_FROM_OBJECTS_STATE_OF
            if role == _STATE
            else S.LIGHT_FROM_OBJECTS_NAMES[role]
        )
        return text.format(name=name)[:MAX_NAME]

    def _address_name(self, role: str) -> str:
        return self._names.get(role, "").strip() or self._default_name(role)

    def _request(self) -> FunctionRequest | None:
        """What the user asks for, None while something is missing."""
        if self._space_id is None or self._range_id is None or not self._chosen:
            return None
        # What was chosen for a role of another type is kept, in case the user goes back to it.
        roles = self._roles
        return FunctionRequest(
            self._function_type,
            self._light_name(),
            tuple(
                ChosenObject(i, role if role in roles else None)
                for i, role in self._chosen.items()
            ),
            self._space_id,
            self._range_id,
            self._address_name(_STATE),
            tuple((r, i) for r, i in self._addresses.items() if r in roles),
            tuple(
                (r, i)
                for r, i in self._range_ids.items()
                if r in roles and i != self._range_id
            ),
            tuple(
                (r, self._address_name(r)) for r in roles if r not in (roles[0], _STATE)
            ),
        )

    def _update_preview(self) -> None:
        """Preview again when the user or the project changed something."""
        request = self._request()
        made_from = (*self._stamp(), request)
        if made_from == self._made_from:
            return
        self._made_from = made_from
        before = self._preview
        if request is None:
            self._preview = None
        else:
            try:
                self._preview = self._project.preview_function(request)
            except (KeyError, ValueError) as exc:
                self._preview, self._error = None, str(exc)
                return
        if self._gone:
            self._gone, self._changed = False, True
        elif before is None or before.request != request:
            # The user's own change: what else was told is settled.
            self._changed, self._error = False, ""
        elif before != self._preview:
            self._changed = True

    # -- the dialog ----------------------------------------------------------

    def render(self, spaces: list[tuple[SpaceInfo, int]], is_real: bool) -> None:
        """``spaces``: the building parts with their depth, in tree order; not ``is_real``: a
        placeholder, as another thread holds the project."""
        if not self._open:
            return
        # The user knows what the last frame showed.
        shown = self._preview
        if is_real:
            self._read_project(spaces)
            self._update_preview()
        # The id stays when the language changes.
        popup = f"{S.LIGHT_FROM_OBJECTS_TITLE}###light_from_objects"
        if closed_by_error(popup):
            self._open = False
            self._forget_choices()
            return
        # Also again when the panel was not drawn for a while, which closes it in imgui.
        if not imgui.is_popup_open(popup):
            imgui.open_popup(popup)
        if not begin_dialog(popup, width=_DIALOG_WIDTH):
            return
        # Enter ends the typing in a field. It must not press Create in the same frame.
        entered = imgui.is_any_item_active() and (
            imgui.is_key_pressed(imgui.Key.enter)
            or imgui.is_key_pressed(imgui.Key.keypad_enter)
        )
        imgui.text_wrapped(S.LIGHT_FROM_OBJECTS_INTRO)
        imgui.spacing()
        self._render_fields()
        self._filter = filter_box(
            "##light_filter", S.LIGHT_FROM_OBJECTS_FILTER_HINT, self._filter
        )
        self._render_choice()
        clicked = dialog_buttons(
            S.SUGGEST_FUNCTIONS_CREATE,
            S.BTN_CANCEL,
            enabled=[is_real and shown is not None and shown.can_apply, True],
        )
        if clicked == 1 or (
            clicked == 0 and not entered and shown is not None and self._create(shown)
        ):
            self._open = False
            self._forget_choices()
            imgui.close_current_popup()
        end_dialog()

    def _render_choice(self) -> None:
        """The group objects to choose from, and what is made of the chosen ones."""
        if imgui.get_content_region_avail().x < px(_NARROW):
            # The whole dialog scrolls: its parts would have too little room of their own.
            self._render_list(px(_LIST_HEIGHT))
            self._render_result()
            return
        # Always as high, so that the rows keep their place while several are chosen.
        room = dialog_room() - 2 * imgui.get_style().item_spacing.y
        wanted = (
            _RESULT_HEIGHT_OF_MANY
            if _has_many_roles(self._function_type)
            else _RESULT_HEIGHT
        )
        below = max(px(_MIN_RESULT_HEIGHT), min(px(wanted), room - px(_LIST_HEIGHT)))
        self._render_list(
            max(px(_MIN_LIST_HEIGHT), min(px(_LIST_HEIGHT), room - below))
        )
        imgui.push_style_color(imgui.Col_.child_bg, imgui.ImVec4(0.0, 0.0, 0.0, 0.0))
        if imgui.begin_child("##light_result", imgui.ImVec2(0.0, below)):
            self._render_result()
        imgui.end_child()
        imgui.pop_style_color()

    def _render_result(self) -> None:
        # The points first, as they may be why "Create" is grayed out: the tables can scroll.
        self._render_points()
        self._render_chosen()
        self._render_addresses()

    @staticmethod
    def _table_size(rows: int) -> imgui.ImVec2:
        """The size of a table with ``rows`` as high as a field: imgui gives one that scrolls
        sideways, on a narrow screen, all the height there is."""
        if imgui.get_content_region_avail().x >= px(_NARROW):
            return imgui.ImVec2(0.0, 0.0)
        style = imgui.get_style()
        row = imgui.get_frame_height() + 2 * style.cell_padding.y
        # The header, and the bar to scroll with.
        return imgui.ImVec2(0.0, (rows + 1) * row + style.scrollbar_size)

    def _create(self, shown: FunctionPreview) -> bool:
        """Make what was shown; False when it was not, with the reason to show."""
        try:
            self._show(self._project.apply_function_preview(shown))
        except FunctionPreviewOutdated:
            self._changed = True
            return False
        except ValueError as exc:
            self._error = str(exc)
            return False
        return True

    # -- the fields ----------------------------------------------------------

    @staticmethod
    def _begin_field(label: str, width: float) -> None:
        imgui.begin_group()
        # The labels of all fields on a line at the same height.
        imgui.align_text_to_frame_padding()
        imgui.text_disabled(label)
        imgui.set_next_item_width(width)

    def _render_fields(self) -> None:
        width = min(px(_FIELD_WIDTH), imgui.get_content_region_avail().x)
        self._begin_field(S.SPACES_FN_TYPE, width)
        self._render_type()
        imgui.end_group()
        same_line_if_fits(width)
        name = default_function_name(self._function_type)
        self._begin_field(S.FILTER_TABLE_NAME, width)
        self._name = limited_input("##light_name", self._name, MAX_NAME, name)[1]
        imgui.end_group()
        same_line_if_fits(width)
        self._begin_field(M.SPACES_TYPE_ROOM, width)
        self._render_room()
        imgui.end_group()
        same_line_if_fits(width)
        self._begin_field(S.LIGHT_FROM_OBJECTS_GROUP, width)
        self._range_id = self._render_group("##light_group", self._range_id)
        imgui.end_group()
        if _has_many_roles(self._function_type):
            imgui.spacing()
            return
        # What is about the state is on a line of its own.
        self._begin_field(S.LIGHT_FROM_OBJECTS_STATE_NAME, width)
        self._render_address_name("##light_state_name", _STATE)
        imgui.end_group()
        same_line_if_fits(width)
        self._begin_field(S.LIGHT_FROM_OBJECTS_STATE_GROUP, width)
        self._render_role_group("##light_state_group", _STATE)
        imgui.end_group()
        imgui.spacing()

    def _render_address_name(self, label: str, role: str) -> None:
        self._names[role] = limited_input(
            label, self._names.get(role, ""), MAX_NAME, self._default_name(role)
        )[1]

    def _render_role_group(self, label: str, role: str) -> None:
        """The group for the new address of ``role``: that for new addresses until another is
        chosen."""
        shown = self._range_ids.get(role, self._range_id)
        chosen = self._render_group(label, shown)
        if chosen == shown:
            return
        if chosen is None or chosen == self._range_id:
            self._range_ids.pop(role, None)
        else:
            self._range_ids[role] = chosen

    def _render_type(self) -> None:
        if not begin_combo("##light_type", function_type_label(self._function_type)):
            return
        for code in PREVIEWED_TYPES:
            label = f"{function_type_label(code)}##light_type{code}"
            if imgui.selectable(label, code == self._function_type)[0]:
                self._function_type = code
        end_combo()

    def _render_room(self) -> None:
        names = {space.id: space_label(space) for space, _depth in self._spaces}
        preview = names.get(self._space_id or 0, S.SUGGEST_FUNCTIONS_CHOOSE_ROOM)
        if not begin_combo("##light_room", preview, imgui.ComboFlags_.height_large):
            return
        for space, depth in self._spaces:
            label = f"{'  ' * depth}{names[space.id]}##light_room{space.id}"
            if imgui.selectable(label, space.id == self._space_id)[0]:
                self._space_id = space.id
        end_combo()

    def _render_group(self, label: str, chosen: int | None) -> int | None:
        """A drop-down of the groups; the one chosen now."""
        preview = dict(self._ranges).get(chosen or 0, "")
        if not begin_combo(label, preview, imgui.ComboFlags_.height_large):
            return chosen
        for range_id, text in self._ranges:
            if imgui.selectable(f"{text}{label}{range_id}", range_id == chosen)[0]:
                chosen = range_id
        end_combo()
        return chosen

    # -- the group objects ---------------------------------------------------

    def _choose(self, com_object_id: int) -> None:
        """Choose the group object, or not any more."""
        if com_object_id in self._chosen:
            del self._chosen[com_object_id]
        else:
            self._chosen[com_object_id] = None

    def _render_list(self, height: float) -> None:
        words = search_words(self._filter)
        shown = [
            o
            for o in self._objects.values()
            if self._function_type in o.function_types and has_words(words, o.text)
        ]
        flags = (
            imgui.TableFlags_.row_bg
            | imgui.TableFlags_.borders_inner_h
            | imgui.TableFlags_.scroll_y
            | imgui.TableFlags_.resizable
        )
        if not begin_data_table("##light_objects", 5, flags, imgui.ImVec2(0.0, height)):
            return
        stretch = imgui.TableColumnFlags_.width_stretch
        imgui.table_setup_column("##chosen", imgui.TableColumnFlags_.width_fixed)
        imgui.table_setup_column(S.ML_COL_DEVICE, stretch, 0.32)
        imgui.table_setup_column(S.ML_COL_OBJECT, stretch, 0.38)
        imgui.table_setup_column(M.GA_DATA_TYPE, stretch, 0.1)
        imgui.table_setup_column(S.FILTER_TABLE_GROUP_ADDRESSES, stretch, 0.2)
        data_table_headers()
        clipper = imgui.ListClipper()
        clipper.begin(len(shown))
        while clipper.step():
            for found in shown[clipper.display_start : clipper.display_end]:
                self._render_object(found)
        imgui.end_table()

    def _render_object(self, found: _Object) -> None:
        number = found.com_object_id
        chosen = number in self._chosen
        imgui.table_next_row()
        imgui.table_next_column()
        # Before the row it is on, so that a click on it does not reach the row.
        if checkbox(f"##light_object{number}", chosen, centred=True)[0]:
            self._choose(number)
        imgui.table_next_column()
        if row_selectable(
            f"##light_row{number}",
            chosen,
            size=imgui.ImVec2(0.0, imgui.get_frame_height()),
        )[0]:
            self._choose(number)
        imgui.same_line(0.0, 0.0)
        for index, text in enumerate(
            (found.device, found.name, found.datapoint_type, found.group_addresses)
        ):
            if index:
                imgui.table_next_column()
            imgui.align_text_to_frame_padding()
            if text is found.name:
                _render_name(text, text)
            else:
                text_clipped_tooltip(text)

    # -- what it makes -------------------------------------------------------

    @staticmethod
    def _role_width(function_type: str) -> float:
        """The width of the longest role name in a drop-down, 0 for the few of a light that is only
        switched. Cut off, those of the brightness and its state, or of the height and the slats, would
        look the same."""
        if not _has_many_roles(function_type):
            return 0.0
        names = S.LIGHT_FROM_OBJECTS_ROLES
        widest = max(
            imgui.calc_text_size(names[role]).x
            for role, _dpt in preview_points(function_type)
        )
        # The arrow of the drop-down is as wide as it is high.
        padding = 2 * imgui.get_style().frame_padding.x
        return widest + padding + imgui.get_frame_height()

    @staticmethod
    def _setup_role_column(width: float) -> None:
        flags = imgui.TableColumnFlags_
        if width:
            imgui.table_setup_column(
                S.LIGHT_FROM_OBJECTS_USED_FOR, flags.width_fixed, width
            )
        else:
            imgui.table_setup_column(
                S.LIGHT_FROM_OBJECTS_USED_FOR, flags.width_stretch, 0.16
            )

    def _render_chosen(self) -> None:
        imgui.separator_text(f"{S.LIGHT_FROM_OBJECTS_CHOSEN} ({len(self._chosen)})")
        if not self._chosen:
            imgui.text_disabled(S.LIGHT_FROM_OBJECTS_NONE)
            return
        planned = (
            {o.com_object_id: o for o in self._preview.objects} if self._preview else {}
        )
        flags = imgui.TableFlags_.row_bg | imgui.TableFlags_.borders_inner_h
        role_width = self._role_width(self._function_type)
        # The width of a column is kept with the table.
        if not begin_data_table(
            f"##light_chosen{int(bool(role_width))}",
            5,
            flags,
            self._table_size(len(self._chosen)),
            scroll_when_narrow=True,
            min_width=_NARROW,
            needed_width=role_width and px(_NARROW) + role_width,
        ):
            return
        stretch = imgui.TableColumnFlags_.width_stretch
        fixed = imgui.TableColumnFlags_.width_fixed
        imgui.table_setup_column(S.ML_COL_OBJECT, stretch, 0.36)
        self._setup_role_column(role_width)
        imgui.table_setup_column(S.LIGHT_FROM_OBJECTS_REASON, stretch, 0.24)
        imgui.table_setup_column(S.FILTER_TABLE_GROUP_ADDRESSES, stretch, 0.24)
        imgui.table_setup_column("##remove", fixed)
        data_table_headers()
        removed: int | None = None
        for number in list(self._chosen):
            imgui.push_id(number)
            imgui.table_next_row()
            imgui.table_next_column()
            imgui.align_text_to_frame_padding()
            found = self._objects.get(number)
            if found is not None:
                _render_name(found.short_label, found.label)
            self._render_planned(number, planned.get(number))
            imgui.table_next_column()
            size = imgui.get_frame_height()
            if x_button("##light_remove", imgui.ImVec2(size, size)):
                removed = number
            imgui.pop_id()
        imgui.end_table()
        if removed is not None:
            del self._chosen[removed]

    def _render_planned(self, number: int, planned: PlannedObject | None) -> None:
        """What the object is used for, which can be chosen, why, and its links."""
        names = S.LIGHT_FROM_OBJECTS_ROLES
        found = self._objects.get(number)
        roles = {
            role: names[role]
            for role in self._roles
            if found is not None and role in found.roles
        }
        role = planned.role if planned is not None else None
        imgui.table_next_column()
        imgui.set_next_item_width(-1.0)
        preview = names[role] if role else S.LIGHT_FROM_OBJECTS_CHOOSE
        if begin_combo("##light_role", preview):
            for value, text in ((None, S.GA_SECURITY_AUTO), *roles.items()):
                wanted = self._chosen[number]
                if imgui.selectable(f"{text}##light_role{value}", value == wanted)[0]:
                    self._chosen[number] = value
            end_combo()
        imgui.table_next_column()
        imgui.align_text_to_frame_padding()
        if planned is None:
            imgui.table_next_column()
            return
        reason = S.LIGHT_FROM_OBJECTS_REASONS.get(planned.why)
        if reason is None:
            imgui.push_style_color(imgui.Col_.text, status_color("warning"))
            text_clipped_tooltip(self._point_name(planned.why))
            imgui.pop_style_color()
        else:
            text_clipped_tooltip(reason)
        imgui.table_next_column()
        imgui.align_text_to_frame_padding()
        assert self._preview is not None
        by_role = {a.role: a for a in self._preview.addresses}
        text_clipped_tooltip(
            ", ".join(
                self._link_text(link, by_role[link.role])
                for link in self._preview.links
                if link.com_object_id == number
            )
        )

    @staticmethod
    def _link_text(link: PlannedLink, address: PlannedAddress) -> str:
        if link.replaces_sending_group_address_id is not None:
            text = S.LIGHT_FROM_OBJECTS_LINK_SENDS
        elif link.action == "keep":
            text = S.LIGHT_FROM_OBJECTS_LINK_KEPT
        else:
            text = S.LIGHT_FROM_OBJECTS_LINK_NEW
        return text.format(address=address.text)

    def _render_addresses(self) -> None:
        if self._preview is None or not self._preview.addresses:
            return
        imgui.separator_text(S.FILTER_TABLE_GROUP_ADDRESSES)
        flags = imgui.TableFlags_.row_bg | imgui.TableFlags_.borders_inner_h
        function_type = self._preview.request.function_type
        editable = _has_many_roles(function_type)
        role_width = self._role_width(function_type)
        if not begin_data_table(
            f"##light_addresses{int(editable)}",
            5 if editable else 4,
            flags,
            self._table_size(len(self._preview.addresses)),
            scroll_when_narrow=True,
            min_width=_NARROW,
            needed_width=role_width and px(_NARROW) + role_width,
        ):
            return
        stretch = imgui.TableColumnFlags_.width_stretch
        self._setup_role_column(role_width)
        imgui.table_setup_column(
            M.PANEL_GROUP_ADDRESS, stretch, 0.4 if editable else 0.5
        )
        if editable:
            imgui.table_setup_column(S.SPACES_FN_GA_GROUP, stretch, 0.24)
        imgui.table_setup_column(M.GA_DATA_TYPE, stretch, 0.14)
        imgui.table_setup_column(S.STATUS, stretch, 0.2)
        data_table_headers()
        for address in self._preview.addresses:
            imgui.table_next_row()
            imgui.table_next_column()
            imgui.align_text_to_frame_padding()
            imgui.text(S.LIGHT_FROM_OBJECTS_ROLES[address.role])
            imgui.table_next_column()
            named_here = (
                editable
                and address.origin == "new"
                # That has the name of the function and the group chosen above.
                and address.role != preview_points(function_type)[0][0]
            )
            if address.candidates:
                self._render_candidates(address)
            elif named_here:
                imgui.align_text_to_frame_padding()
                imgui.text(address.text)
                imgui.same_line()
                imgui.set_next_item_width(-1.0)
                self._render_address_name(f"##light_name{address.role}", address.role)
            else:
                imgui.align_text_to_frame_padding()
                text_clipped_tooltip(f"{address.text}  {address.name}".strip())
            imgui.table_next_column()
            if editable:
                if named_here:
                    imgui.set_next_item_width(-1.0)
                    self._render_role_group(
                        f"##light_group{address.role}", address.role
                    )
                imgui.table_next_column()
            imgui.align_text_to_frame_padding()
            imgui.text(dpt_from_token(address.datapoint_type).code)
            imgui.table_next_column()
            imgui.align_text_to_frame_padding()
            if address.origin != "open":
                imgui.text(
                    S.LIGHT_FROM_OBJECTS_NEW
                    if address.origin == "new"
                    else S.LIGHT_FROM_OBJECTS_REUSED
                )
        imgui.end_table()

    def _address_text(self, ga_id: int) -> str:
        ga = self._project.get_group_address(ga_id)
        return f"{ga.address}  {ga.name}".strip() if ga is not None else "?"

    def _render_candidates(self, address: PlannedAddress) -> None:
        """The group addresses that fit, to choose one."""
        chosen = address.group_address_id
        imgui.set_next_item_width(-1.0)
        preview = (
            S.LIGHT_FROM_OBJECTS_CHOOSE
            if chosen is None
            else self._address_text(chosen)
        )
        if not begin_combo(f"##light_address{address.role}", preview):
            return
        for ga_id in address.candidates:
            label = f"{self._address_text(ga_id)}##light_candidate{ga_id}"
            if imgui.selectable(label, ga_id == chosen)[0]:
                self._addresses[address.role] = ga_id
        end_combo()

    def _render_points(self) -> None:
        """What stands in the way first, then what is only to know."""
        points = self._preview.points if self._preview is not None else ()
        lines = [
            (self._point_text(p), "error" if p.blocking else "info")
            for p in sorted(points, key=lambda p: not p.blocking)
        ]
        if self._changed:
            lines.insert(0, (S.LIGHT_FROM_OBJECTS_CHANGED, "warning"))
        if self._error:
            lines.insert(0, (self._error, "error"))
        for text, kind in lines:
            imgui.push_style_color(imgui.Col_.text, status_color(kind))
            imgui.text_wrapped(text)
            imgui.pop_style_color()

    def _point_name(self, code: str) -> str:
        """The text of a point of the preview, whose type may not be the chosen one any more."""
        texts = S.LIGHT_FROM_OBJECTS_POINTS
        if self._preview and _has_many_roles(self._preview.request.function_type):
            texts = {**texts, **S.LIGHT_FROM_OBJECTS_POINTS_OF_MANY}
        return texts[code]

    def _point_text(self, point: PreviewPoint) -> str:
        """The point with what it is about."""
        about = [
            *(S.LIGHT_FROM_OBJECTS_ROLES[role] for role in point.roles),
            *(
                self._objects[i].short_label
                for i in point.com_object_ids
                if i in self._objects
            ),
            *(self._address_text(i) for i in point.group_address_ids),
            *(text for i, text in self._ranges if i in point.group_range_ids),
        ]
        text = self._point_name(point.code)
        return f"{text} ({', '.join(about)})" if about else text
