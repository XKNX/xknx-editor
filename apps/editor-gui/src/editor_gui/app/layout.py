import time
from collections.abc import Callable
from typing import Any, cast

from imgui_bundle import hello_imgui, imgui

from editor_gui.app._declared import Declared
from editor_gui.dock_proportions import SectionProportions
from editor_gui.plugins.project.strings import S as PROJECT_S
from editor_gui.stored_layout import drop_damaged_layout
from editor_gui.widgets.tables import reset_all_tables
from xknxeditor.app.plugins.project.messages import S as PROJECT_M
from xknxeditor.app.plugins.project.space_text import space_type_name
from xknxeditor.app.settings import config_dir, load_settings, save_settings

# Bumped whenever the default docking layout changes, so a stored layout is replaced once.
_LAYOUT_VERSION = 19


_SECTIONS = ("RightSpace", "DeviceSpace", "LeftSpace", "BottomSpace")


# The usual sections in the order their tabs are listed where they share one section.
_SECTION_ORDER = (
    "LeftSpace",
    "MainDockSpace",
    "DeviceSpace",
    "RightSpace",
    "BottomSpace",
)


_DEFAULT_RATIOS = {
    # Wide enough for the Device panel's action buttons in one row.
    "right": 0.2,
    "device": 0.5,
    # Wide enough that the stacked navigation tabs (Buildings, Devices, Group Addresses, Catalog)
    # all fit without the tab-bar overflow (">>") arrow.
    "left": 0.39,
    "bottom": 0.345,
}


def _split(
    initial: str, new: str, direction: imgui.Dir, ratio: float
) -> hello_imgui.DockingSplit:
    split = hello_imgui.DockingSplit()
    split.initial_dock = initial
    split.new_dock = new
    split.direction = direction
    split.ratio = ratio
    return split


def create_docking_splits(
    bottom_expanded: bool = False, ratios: dict[str, float] | None = None
) -> list[hello_imgui.DockingSplit]:
    """The sections of the layout. The bottom section sits under the left column, or with
    ``bottom_expanded`` across the full width."""
    r = {**_DEFAULT_RATIOS, **(ratios or {})}
    right = _split("MainDockSpace", "RightSpace", imgui.Dir.right, r["right"])
    device = _split("RightSpace", "DeviceSpace", imgui.Dir.up, r["device"])
    left = _split("MainDockSpace", "LeftSpace", imgui.Dir.left, r["left"])
    if bottom_expanded:
        bottom = _split("MainDockSpace", "BottomSpace", imgui.Dir.down, r["bottom"])
        return [bottom, right, device, left]
    bottom = _split("LeftSpace", "BottomSpace", imgui.Dir.down, r["bottom"])
    return [right, device, left, bottom]


# The browser UI's layouts by the size the app is shown in (app units, the browser's size divided
# by its zoom): the usual one from this width on, and smaller ones below it. Switching back and
# forth needs a little more or less than the limit, so a size right at it does not flip.
_WIDE_MIN = 1000.0


_WIDE_MARGIN = 40.0


# How long a new size has to stay before the layout changes (resizing, turning the device).
_LAYOUT_SETTLE = 0.4


def form_factor(width: float, height: float, current: str | None = None) -> str:
    """The layout for an app of this size: ``"wide"`` (the usual one), ``"rows"`` (navigation
    above the rest: a portrait screen), ``"rows3"`` (also the bottom section: a large portrait
    screen) or ``"columns"`` (navigation beside the rest: a small landscape screen)."""
    limit = _WIDE_MIN
    if current == "wide":
        limit -= _WIDE_MARGIN
    elif current is not None:
        limit += _WIDE_MARGIN
    if width >= limit:
        return "wide"
    if height < width:
        return "columns"
    return "rows3" if width >= 600.0 and height >= 800.0 else "rows"


def compact_section(section: str, form: str) -> str:
    """The section of a smaller layout that takes the panels of a section of the usual one: the
    navigation keeps its own, the bottom one too with ``rows3``, all others share the main one."""
    if section == "LeftSpace" or (form == "rows3" and section == "BottomSpace"):
        return section
    return "MainDockSpace"


def compact_docking_splits(form: str) -> list[hello_imgui.DockingSplit]:
    """The sections of a smaller layout (see form_factor)."""
    if form == "columns":
        return [_split("MainDockSpace", "LeftSpace", imgui.Dir.left, 0.42)]
    if form == "rows3":
        return [
            _split("MainDockSpace", "BottomSpace", imgui.Dir.down, 0.28),
            _split("MainDockSpace", "LeftSpace", imgui.Dir.up, 0.45),
        ]
    return [_split("MainDockSpace", "LeftSpace", imgui.Dir.up, 0.42)]


def _items(value: object) -> dict[str, Any]:
    """``value`` if it is a dict, else an empty one."""
    return cast("dict[str, Any]", value) if isinstance(value, dict) else {}


def _restore_wide_layout(
    params: hello_imgui.DockingParams, layout: dict[str, Any]
) -> None:
    """Rebuild the usual layout as remembered when a smaller one replaced it. What cannot be used
    of it (it comes from the settings file) is left out, as the app would end otherwise."""
    docks = {
        name: section
        for name, section in _items(layout.get("docks")).items()
        if section in _SECTION_ORDER
    }
    selected = layout.get("selected")
    selected = cast("list[object]", selected) if isinstance(selected, list) else []
    ratios = {
        name: float(ratio)
        for name, ratio in _items(layout.get("ratios")).items()
        if name in _DEFAULT_RATIOS and isinstance(ratio, int | float) and 0 < ratio < 1
    }
    for w in params.dockable_windows:
        name = _dock_window_name(w)
        w.dock_space_name = docks.get(name, w.dock_space_name)
        if name in selected and w.is_visible:
            w.focus_window_at_next_frame = True
    _forget_tab_order(params)
    params.docking_splits = create_docking_splits(
        bool(layout.get("expanded", False)), ratios
    )
    params.layout_reset = True


def _section_tab_names(label: str) -> list[str]:
    """The stable names of the tabs in the section of the window ``label``, in their order."""
    window = imgui.internal.find_window_by_name(label)
    # The bindings type these as non-optional, but they can be None.
    node = window.dock_node if window is not None else None  # pyright: ignore[reportUnnecessaryComparison]
    bar = node.tab_bar if node is not None else None  # pyright: ignore[reportUnnecessaryComparison]
    if bar is None:  # pyright: ignore[reportUnnecessaryComparison]
        return []
    return [
        tab.window.name.split("###")[-1]
        for tab in bar.tabs
        if tab.window is not None  # pyright: ignore[reportUnnecessaryComparison]
    ]


def _selected_tab_window(names: list[str]) -> str | None:
    """The window name of the selected tab in the section of the tabs ``names`` (stable names)."""
    for w in hello_imgui.get_runner_params().docking_params.dockable_windows:
        if _dock_window_name(w) not in names:
            continue
        window = imgui.internal.find_window_by_name(w.label)
        # The bindings type these as non-optional, but they can be None.
        node = window.dock_node if window is not None else None  # pyright: ignore[reportUnnecessaryComparison]
        bar = node.tab_bar if node is not None else None  # pyright: ignore[reportUnnecessaryComparison]
        if bar is None:  # pyright: ignore[reportUnnecessaryComparison]
            continue
        for tab in bar.tabs:
            if tab.id_ == bar.selected_tab_id and tab.window is not None:  # pyright: ignore[reportUnnecessaryComparison]
                return tab.window.name
    return None


def _forget_tab_order(params: hello_imgui.DockingParams) -> None:
    """Let the tabs of a rebuilt layout come in the order of the dockable windows: imgui keeps
    the place a window's tab had in a section whose id the rebuilt layout uses again. Before
    imgui runs (the start) there are no windows yet."""
    if cast("object | None", imgui.get_current_context()) is None:
        return
    for w in params.dockable_windows:
        window = imgui.internal.find_window_by_name(w.label)
        if window is not None:  # pyright: ignore[reportUnnecessaryComparison]
            window.dock_order = -1


def _current_ratios(
    params: hello_imgui.DockingParams, bottom_expanded: bool
) -> dict[str, float]:
    """Split ratios that give the layout for ``bottom_expanded`` the current section sizes, or
    none if a section is missing or not laid out yet (the first frame with a stored layout)."""
    nodes: dict[str, imgui.internal.DockNode] = {}
    for name in _SECTIONS:
        node_id = params.dock_space_id_from_name(name)
        node = imgui.internal.dock_builder_get_node(node_id) if node_id else None
        if node is None:
            return {}
        # One without panels has no size either, but stays that way.
        if not node.is_empty() and not (node.size.x and node.size.y):
            return {}
        nodes[name] = node
    root = nodes["RightSpace"]
    # The bindings type the dock nodes and windows as non-optional, but they can be None.
    while root.parent_node is not None:  # pyright: ignore[reportUnnecessaryComparison]
        root = root.parent_node
    # A split shares its parent's size minus the separator between the two parts.
    gap = imgui.get_style().docking_separator_size
    width, height = root.size.x - gap, root.size.y - gap
    right = nodes["RightSpace"].size.x
    bottom = nodes["BottomSpace"].size.y
    # The right column is above the expanded bottom section.
    column = height - bottom - gap if bottom_expanded else height
    if width - right - gap <= 0 or column <= 0 or height <= 0:
        return {}
    ratios = {
        "right": right / width,
        "device": nodes["DeviceSpace"].size.y / column,
        "left": nodes["LeftSpace"].size.x / (width - right - gap),
        "bottom": bottom / height,
    }
    return {key: min(max(value, 0.05), 0.95) for key, value in ratios.items()}


def _keep_window_sections(params: hello_imgui.DockingParams) -> None:
    """Make a layout rebuild keep each window in the section it is in now, and the selected tabs."""
    sections = {params.dock_space_id_from_name(name): name for name in _SECTIONS}
    # The main section's id is that of the whole dock space.
    root_id = params.dock_space_id_from_name("MainDockSpace")
    root = imgui.internal.dock_builder_get_node(root_id) if root_id else None
    if root is not None:
        sections[root.central_node.id_] = "MainDockSpace"
    for window in params.dockable_windows:
        imgui_window = imgui.internal.find_window_by_name(window.label)
        if imgui_window is None:  # pyright: ignore[reportUnnecessaryComparison]
            continue
        name = sections.get(imgui_window.dock_id)
        if name is not None:
            window.dock_space_name = name
        node = imgui_window.dock_node
        if (
            window.is_visible
            and node is not None  # pyright: ignore[reportUnnecessaryComparison]
            and node.selected_tab_id == imgui_window.tab_id
        ):
            window.focus_window_at_next_frame = True


# Stable dock id (the panel's ``name``) -> a getter for its translated title. Dockable windows are
# labelled ``"Title###name"`` so the imgui window identity (the part after ``###``) stays fixed while
# the visible title follows the UI language. This lets _refresh_dock_titles() re-translate tab titles
# live on a language change without recreating windows (see _render_language_menu).
def _dock_label_getters() -> "dict[str, Callable[[], str]]":
    from editor_gui.plugins.bus_diagram.messages import S as _bus_diagram
    from editor_gui.plugins.cockpit.messages import S as _cockpit
    from editor_gui.plugins.logger.messages import S as _logger
    from editor_gui.plugins.monitor.strings import S as _monitor
    from editor_gui.plugins.project.strings import S as _proj
    from editor_gui.plugins.timeline.messages import S as _timeline
    from xknxeditor.app.plugins.catalog.messages import S as _cat
    from xknxeditor.app.plugins.health.messages import S as _health
    from xknxeditor.app.plugins.recover.messages import S as _recover

    return {
        "topology": lambda: PROJECT_M.PANEL_TOPOLOGY,
        "buildings": lambda: PROJECT_M.PANEL_BUILDINGS,
        "group_addresses": lambda: PROJECT_M.PANEL_GROUP_ADDRESSES,
        "editor": lambda: _proj.PANEL_EDITOR,
        "device": lambda: PROJECT_M.PANEL_DEVICE,
        "manufacturer": lambda: _proj.PANEL_MANUFACTURER,
        "comment": lambda: _proj.PANEL_COMMENT,
        "mass_linker": lambda: _proj.PANEL_MASS_LINKER,
        "tools": lambda: _proj.PANEL_TOOLS,
        "history": lambda: _proj.PANEL_HISTORY,
        "project_info": lambda: _proj.PANEL_PROJECT_INFO,
        "project_log": lambda: _proj.PANEL_PROJECT_LOG,
        "operations": lambda: _proj.PANEL_OPERATIONS,
        "catalog": lambda: _cat.PANEL_CATALOG,
        "bus_diagram": lambda: _bus_diagram.PANEL_BUS_DIAGRAM,
        "monitor": lambda: _monitor.PANEL_MONITOR,
        "logger": lambda: _logger.PANEL_LOGGER,
        "health": lambda: _health.PANEL_HEALTH,
        "cockpit": lambda: _cockpit.PANEL_COCKPIT,
        "timeline": lambda: _timeline.PANEL_TIMELINE,
        "recover": lambda: _recover.WINDOW_TITLE,
    }


_DOCK_LABELS: "dict[str, Callable[[], str]]" = _dock_label_getters()


# The Device tab's title while it shows an area, line, group range or group address.
_ELEMENT_TITLES: "dict[str, Callable[[], str]]" = {
    "area": lambda: PROJECT_S.PANEL_AREA,
    "line": lambda: PROJECT_S.PANEL_LINE,
    "segment": lambda: PROJECT_S.PANEL_SEGMENT,
    "backbone": lambda: PROJECT_S.PANEL_BACKBONE,
    "main_group": lambda: PROJECT_S.PANEL_MAIN_GROUP,
    "middle_group": lambda: PROJECT_S.PANEL_MIDDLE_GROUP,
    "group_range": lambda: PROJECT_S.PANEL_GROUP_RANGE,
    "group_address": lambda: PROJECT_M.PANEL_GROUP_ADDRESS,
    "function": lambda: PROJECT_M.PANEL_FUNCTION,
    "trade": lambda: PROJECT_S.PANEL_TRADE,
}


# Initial tab order per dock space, by stable panel name (order only matters within each space).
_DOCK_TAB_ORDER = [
    "buildings",
    "topology",
    "group_addresses",
    "catalog",
    "editor",
    "cockpit",
    "device",
    "manufacturer",
    "comment",
    "operations",
    "history",
    "health",
    "mass_linker",
    "tools",
    "bus_diagram",
    "recover",
    # Bottom bus/log group, then the project info and log.
    "monitor",
    "timeline",
    "logger",
    "project_info",
    "project_log",
]


def _dock_window_name(window: hello_imgui.DockableWindow) -> str:
    """The stable id embedded after ``###`` in a dockable window's label."""
    return window.label.split("###")[-1]


class LayoutMixin(Declared):
    # The stored layout was damaged: the default one is built after the first frame.
    _stored_layout_damaged = False
    _hidden_tabs_restored = False

    def _save_layout_state(self) -> None:
        """Save which layout hello_imgui has just stored. It does so only at the end of the app:
        saved any earlier, this would not fit the stored layout after a crash."""
        data = load_settings("app")
        data["layout_version"] = _LAYOUT_VERSION
        data["bottom_expanded"] = self.bottom_expanded
        if self._form == "wide":
            data.pop("wide_layout", None)
        else:
            data["wide_layout"] = self._wide_layout
        if self._hidden_tabs_restored:  # else the app ended before its first frame
            docking = hello_imgui.get_runner_params().docking_params
            data["hidden_tabs"] = [
                name
                for window in docking.dockable_windows
                if not window.is_visible
                and (name := _dock_window_name(window)) != "project_log"
                and not (name == "manufacturer" and self._manufacturer_hidden)
            ]
        save_settings("app", data)

    def _restore_hidden_tabs(self) -> None:
        """In the first frame: hide the tabs that were hidden at the end of the last run.
        hello_imgui stores them by their titles, which change (the Device tab's with what it
        shows), and shows the first tab of a section, as it gets the focus at the start. The
        Project Log is left alone (see _sync_project_log)."""
        if self._hidden_tabs_restored:
            return
        self._hidden_tabs_restored = True
        hidden = load_settings("app").get("hidden_tabs")
        if not isinstance(hidden, list):
            return
        for window in hello_imgui.get_runner_params().docking_params.dockable_windows:
            name = _dock_window_name(window)
            if name != "project_log":
                window.is_visible = name not in hidden
                window.focus_window_at_next_frame &= window.is_visible

    def _sync_device_section(self) -> None:
        """While a space is selected in the Buildings tree, an area or a line in the Topology tree,
        or a group range or group address, the Device tab shows it, titled with its type
        (Building, Floor, …, Area, Line, Main Group, …), and the Manufacturer tab is hidden and
        left out of the menus; selecting a device again restores both."""
        space = self._project_plugin.selected_space()
        element = self._project_plugin.selected_element() if space is None else None
        if space is not None:
            title = space_type_name(space.space_type) or _DOCK_LABELS["device"]()
        elif element is not None:
            title = _ELEMENT_TITLES[element.title_kind]()
        else:
            title = _DOCK_LABELS["device"]()
        other = space is not None or element is not None
        for window in hello_imgui.get_runner_params().docking_params.dockable_windows:
            name = _dock_window_name(window)
            if name == "device":
                label = f"{title}###device"
                if window.label != label:
                    window.label = label
            elif name == "manufacturer":
                window.include_in_view_menu = not other
                if other and window.is_visible:
                    # Shown again, a tab comes last: the section's order is put back then.
                    self._manufacturer_tabs = _section_tab_names(window.label)
                    window.is_visible = False
                    self._manufacturer_hidden = True
                elif not other and self._manufacturer_hidden:
                    selected = _selected_tab_window(self._manufacturer_tabs)
                    if selected is not None:
                        self._kept_tab = (selected, imgui.get_frame_count() + 10)
                    # Not focused when it appears: imgui selects the focused window's tab.
                    window.imgui_window_flags |= (
                        imgui.WindowFlags_.no_focus_on_appearing
                    )
                    window.is_visible = True
                    self._manufacturer_hidden = False
                    if self._manufacturer_tabs:
                        self._tab_order = self._manufacturer_tabs
                        self._tab_order_from = imgui.get_frame_count() + 2
                        self._tab_order_until = imgui.get_frame_count() + 300

    def _sync_project_log(self) -> None:
        """The Project Log tab only while the open project has entries in its log: they come only
        from an imported project, the editor writes none. Otherwise it is hidden and left out of
        the menus, and it comes back once a project with a log is open (unless the user had
        closed it). Its section keeps showing the tab it showed: also at a start, where the tab
        is hidden until the project is open."""
        has_log = self._project_service.has_project_log()
        if has_log is None:
            return
        windows = hello_imgui.get_runner_params().docking_params.dockable_windows
        for window in windows:
            if _dock_window_name(window) != "project_log":
                continue
            window.include_in_view_menu = has_log
            if not has_log and window.is_visible:
                window.is_visible = False
                self._set_project_log_hidden(True)
            elif has_log and self._project_log_hidden:
                # A tab that comes back is selected: keep the one its section shows.
                selected = _selected_tab_window(
                    [
                        _dock_window_name(w)
                        for w in windows
                        if w is not window
                        and w.dock_space_name == window.dock_space_name
                    ]
                )
                if selected is not None:
                    self._kept_tab = (selected, imgui.get_frame_count() + 10)
                # Not focused when it appears: imgui selects the focused window's tab.
                window.imgui_window_flags |= imgui.WindowFlags_.no_focus_on_appearing
                window.is_visible = True
                self._set_project_log_hidden(False)

    def _set_project_log_hidden(self, hidden: bool) -> None:
        self._project_log_hidden = hidden
        data = load_settings("app")
        data["project_log_hidden"] = hidden
        save_settings("app", data)

    def _keep_selected_tab(self) -> None:
        """Keep the tab that was selected in the Manufacturer tab's section selected while that
        tab comes back."""
        if self._kept_tab is None:
            return
        label, until = self._kept_tab
        if imgui.get_frame_count() > until:
            self._kept_tab = None
            return
        window = imgui.internal.find_window_by_name(label)
        # The bindings type these as non-optional, but they can be None.
        node = window.dock_node if window is not None else None  # pyright: ignore[reportUnnecessaryComparison]
        bar = node.tab_bar if node is not None else None  # pyright: ignore[reportUnnecessaryComparison]
        if bar is None:  # pyright: ignore[reportUnnecessaryComparison]
            return
        for tab in bar.tabs:
            if tab.window is not None and tab.window.name == label:  # pyright: ignore[reportUnnecessaryComparison]
                if bar.selected_tab_id != tab.id_:
                    imgui.internal.tab_bar_queue_focus(bar, tab)
                return

    def _toggle_bottom_expanded(self) -> None:
        if self._form != "wide":
            # The smaller layouts have no section across the full width: only the columns
            # change, and the usual layout has it when it is shown again.
            expanded = not self.bottom_expanded
            self._monitor_plugin.set_monitor_extended(expanded)
            self.bottom_expanded = expanded
            self._wide_layout["expanded"] = expanded
            data = load_settings("app")
            data["bottom_expanded"] = expanded
            data["wide_layout"] = self._wide_layout
            save_settings("app", data)
            return
        params = hello_imgui.get_runner_params().docking_params
        _keep_window_sections(params)
        expanded = not self.bottom_expanded
        self._rebuild_layout(expanded, _current_ratios(params, expanded))

    def _rebuild_layout(self, expanded: bool, ratios: dict[str, float]) -> None:
        """Rebuild the layout; the expanded bottom section shows every Group Monitor column."""
        params = hello_imgui.get_runner_params().docking_params
        params.docking_splits = create_docking_splits(expanded, ratios)
        params.layout_reset = True
        self._monitor_plugin.set_monitor_extended(expanded)
        if expanded != self.bottom_expanded:
            self.bottom_expanded = expanded
            data = load_settings("app")
            data["bottom_expanded"] = expanded
            save_settings("app", data)

    def _update_web_layout(self) -> None:
        """In the browser UI: switch to the layout for the size the app is shown in, once that
        size has settled; not while typing (a touch screen's keyboard makes the app shorter for
        a while) or with a button held."""
        io = imgui.get_io()
        wanted = form_factor(io.display_size.x, io.display_size.y, self._form)
        if wanted == self._form:
            self._form_since = None
            now = time.monotonic()
            if wanted == "wide" and now - self._wide_measured >= 1.0:
                params = hello_imgui.get_runner_params().docking_params
                self._wide_ratios = _current_ratios(params, self.bottom_expanded)
                if self._wide_ratios:
                    self._wide_measured = now
            return
        if io.want_text_input or any(imgui.is_mouse_down(b) for b in range(3)):
            return
        now = time.monotonic()
        if self._form_since is None:
            self._form_since = now
        if now - self._form_since < _LAYOUT_SETTLE:
            return
        self._form_since = None
        self._show_form(wanted)

    def _show_form(self, form: str) -> None:
        params = hello_imgui.get_runner_params().docking_params
        _keep_window_sections(params)
        if self._form == "wide":
            # Shown again when there is room, also after a restart (see _restore_wide_layout).
            self._wide_layout = {
                "docks": {
                    _dock_window_name(w): w.dock_space_name
                    for w in params.dockable_windows
                },
                "ratios": self._wide_ratios
                or _current_ratios(params, self.bottom_expanded),
                "expanded": self.bottom_expanded,
                "selected": [
                    _dock_window_name(w)
                    for w in params.dockable_windows
                    if w.focus_window_at_next_frame
                ],
            }
        from_wide = self._form == "wide"
        self._form = form
        key, default = self._context_help_setting()
        self._project_plugin.show_context_help = bool(
            load_settings("app").get(key, default)
        )
        if form == "wide":
            _restore_wide_layout(params, self._wide_layout)
            self._order_tabs(params)
            return
        data = load_settings("app")
        data["wide_layout"] = self._wide_layout
        save_settings("app", data)
        self._show_compact_layout(form, from_wide=from_wide)

    def start_with_stored_sections(self, size: tuple[float, float] | None) -> None:
        """Before the first frame: the stored section sizes belong to a dock space of ``size``, or
        the layout is built anew (None), as it is when the stored one is damaged."""
        if drop_damaged_layout(config_dir() / "XKNX_Editor.ini"):
            self._log.warning(
                "the stored layout is damaged: starting with the default one"
            )
            self._stored_layout_damaged = True
            size = None
        self._section_proportions = SectionProportions(size)
        self._stored_layout_replaced = size is None

    def _keep_section_shares(self) -> None:
        if self._stored_layout_replaced:
            # The first frame still has the stored sections, the next one those of the new layout.
            self._stored_layout_replaced = False
            if self._stored_layout_damaged:
                self._stored_layout_damaged = False
                self._rebuild_layout(self.bottom_expanded, {})
            return
        params = hello_imgui.get_runner_params().docking_params

        def node(name: str) -> imgui.internal.DockNode | None:
            node_id = params.dock_space_id_from_name(name)
            return imgui.internal.dock_builder_get_node(node_id) if node_id else None

        self._section_proportions.update(
            node("MainDockSpace"), (node(name) for name in _SECTIONS)
        )

    def _show_compact_layout(self, form: str, *, from_wide: bool) -> None:
        """Build the smaller layout ``form``; its sections take the panels of the usual layout's
        sections (see compact_section). Coming ``from_wide``, each shows the tab its usual
        section of the same name showed; otherwise the tabs shown stay."""
        params = hello_imgui.get_runner_params().docking_params
        docks: dict[str, str] = self._wide_layout.get("docks", {})
        selected: set[str] = set(self._wide_layout.get("selected") or [])
        for w in params.dockable_windows:
            name = _dock_window_name(w)
            wide = docks.get(name, w.dock_space_name)
            w.dock_space_name = compact_section(wide, form)
            if from_wide:
                w.focus_window_at_next_frame = (
                    name in selected and w.dock_space_name == wide
                )
        # A section's tabs come in the order its windows are docked: a shared section lists the
        # main section's tabs first, then those of the top right, the bottom right and the
        # bottom left one (the usual sections keep their own order).
        rank = {section: i for i, section in enumerate(_SECTION_ORDER)}
        params.dockable_windows = sorted(
            params.dockable_windows,
            key=lambda w: rank.get(
                docks.get(_dock_window_name(w), w.dock_space_name), len(rank)
            ),
        )
        # A shared section shows the first of the tabs its sections showed (the main one's).
        shown: set[str] = set()
        for w in params.dockable_windows:
            if w.focus_window_at_next_frame:
                if w.dock_space_name in shown:
                    w.focus_window_at_next_frame = False
                shown.add(w.dock_space_name)
        _forget_tab_order(params)
        self._order_tabs(params)
        params.docking_splits = compact_docking_splits(form)
        params.layout_reset = True

    def _order_tabs(self, params: hello_imgui.DockingParams) -> None:
        """Have the tabs of the layout being built come in the order of the dockable windows."""
        self._tab_order = [_dock_window_name(w) for w in params.dockable_windows]
        # hello_imgui builds it in the next frame.
        self._tab_order_from = imgui.get_frame_count() + 2
        self._tab_order_until = imgui.get_frame_count() + 300

    def _settle_tab_order(self) -> None:
        """After a layout switch: move the tabs of each section into the order of the dockable
        windows, one tab per section and frame. Imgui keeps the place a window's tab had in a
        section whose id the new layout uses again, so the order of docking is not enough."""
        if not self._tab_order or imgui.get_frame_count() < self._tab_order_from:
            return
        if imgui.get_frame_count() > self._tab_order_until:
            self._tab_order = []
            return
        rank = {name: i for i, name in enumerate(self._tab_order)}
        internal = imgui.internal
        seen: set[int] = set()
        settled = True
        for w in hello_imgui.get_runner_params().docking_params.dockable_windows:
            window = internal.find_window_by_name(w.label)
            # The bindings type these as non-optional, but they can be None.
            node = window.dock_node if window is not None else None  # pyright: ignore[reportUnnecessaryComparison]
            bar = node.tab_bar if node is not None else None  # pyright: ignore[reportUnnecessaryComparison]
            if bar is None or bar.id_ in seen:  # pyright: ignore[reportUnnecessaryComparison]
                continue
            seen.add(bar.id_)
            tabs = list(bar.tabs)
            places = [
                i
                for i, tab in enumerate(tabs)
                if tab.window is not None  # pyright: ignore[reportUnnecessaryComparison]
                and tab.window.name.split("###")[-1] in rank
            ]
            wanted = sorted(
                places, key=lambda i: rank[tabs[i].window.name.split("###")[-1]]
            )
            for place, tab_index in zip(places, wanted, strict=True):
                if place != tab_index:
                    internal.tab_bar_queue_reorder(
                        bar, tabs[tab_index], place - tab_index
                    )
                    settled = False
                    break
        if settled and seen:
            self._tab_order = []

    def _restore_default_layout(self) -> None:
        params = hello_imgui.get_runner_params()
        docks = {panel.name: panel.dock for panel in self.get_all_panels()}
        if self._form != "wide":
            # The smaller layout from the start, and the usual one when there is room.
            self._wide_layout = {"docks": docks, "ratios": {}, "expanded": False}
            if self.bottom_expanded:
                self._toggle_bottom_expanded()
            self._show_compact_layout(self._form, from_wide=True)
        else:
            for w in params.docking_params.dockable_windows:
                w.dock_space_name = docks.get(_dock_window_name(w), w.dock_space_name)
            self._rebuild_layout(expanded=False, ratios={})
        reset_all_tables()
        self._project_plugin.reset_layout()

    def _refresh_dock_titles(self) -> None:
        """Update docked panel/tab titles to the current language without recreating windows.

        The visible title is rebuilt from the translated string while the ``###name`` id stays fixed,
        so imgui keeps each window's identity and dock position across the language switch."""
        params = hello_imgui.get_runner_params()
        for w in params.docking_params.dockable_windows:
            name = _dock_window_name(w)
            getter = _DOCK_LABELS.get(name)
            if getter is not None:
                w.label = f"{getter()}###{name}"
