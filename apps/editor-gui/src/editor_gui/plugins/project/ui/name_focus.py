"""F2 on the element selected in a tree: the Device tab, which shows its details, comes to the
front and its name field takes the keyboard with all of its text selected, so typing replaces
the name. Enter and Escape give the tree the keyboard back (see ``tree_rows``), so the next element
can be renamed. The same for the name a dialog suggests, when the dialog appears."""

from imgui_bundle import imgui

from editor_gui.plugins.project.ui.refused_edit import entered_by_user
from editor_gui.plugins.project.ui.tree_rows import TreeRows

# How many frames the name field has to show up after F2 (the tab comes to the front first),
# and to take the keyboard after that.
_FRAMES = 5


class _Pending:
    tab = False
    # The frame F2 was pressed in, None when no name field is to take the keyboard.
    frame: int | None = None
    # The frame the name field was given the keyboard in, None when nothing is to be selected.
    focused: int | None = None
    # The tree F2 was pressed in, and the name field it began to edit (0: none).
    tree: TreeRows | None = None
    field: int = 0
    # The name field just left without Enter or Escape: the app does so to store its text.
    left: int = 0
    # The name was refused: the keyboard stays with it.
    refused = False
    # The panel of the tree that takes the keyboard back.
    panel = ""


def request(tree: TreeRows | None = None) -> None:
    """Bring the Device tab to the front and give its name field the keyboard; ``tree`` gets it
    back afterwards."""
    _Pending.tab = True
    _Pending.frame = imgui.get_frame_count()
    _Pending.tree = tree
    _Pending.field = _Pending.left = 0
    if tree is not None:
        tree.rename()


def take_tab_request() -> bool:
    """Whether the Device tab is to come to the front, once."""
    asked, _Pending.tab = _Pending.tab, False
    return asked


def focus_name_field() -> None:
    """Called right before a name field of the details: it takes the keyboard when F2 asked for
    it a moment ago."""
    frame = _Pending.frame
    if frame is None:
        return
    _Pending.frame = None
    if imgui.get_frame_count() - frame <= _FRAMES:
        imgui.set_keyboard_focus_here()
        _Pending.focused = imgui.get_frame_count()


def focus_name_when_appearing() -> None:
    """Called right before the name field of a dialog, with :func:`select_name` right after it:
    it takes the keyboard when the dialog appears."""
    if imgui.is_window_appearing():
        imgui.set_keyboard_focus_here()
        _Pending.focused = imgui.get_frame_count()


def select_name() -> None:
    """Called right after a name field: when it took the keyboard for F2 or as its dialog
    appeared, all of its text is selected."""
    if not imgui.is_item_activated():
        return
    # The app gives the field the keyboard back after Ctrl+S: F2 still began the edit.
    resumed = imgui.get_item_id() == _Pending.left and not entered_by_user()
    _Pending.field = _Pending.left if resumed else 0
    _Pending.left = 0
    focused, _Pending.focused = _Pending.focused, None
    if focused is None or imgui.get_frame_count() - focused > _FRAMES:
        return
    _Pending.field = imgui.get_item_id()
    state = imgui.internal.get_input_text_state(imgui.get_item_id())
    # The bindings type the state as non-optional, but it is None without an active edit.
    if state is not None:  # pyright: ignore[reportUnnecessaryComparison]
        state.reload_user_buf_and_select_all()


def name_refused() -> None:
    """The name just typed is not stored, and the user was told why: the keyboard stays there."""
    _Pending.refused = True


def give_keyboard_back() -> None:
    """Called right after a name field of the details stored its text: when F2 began the edit and
    Enter or Escape ended it, the tree F2 was pressed in has the keyboard again. Not when the
    field was left in another way, or its name was refused."""
    if not imgui.is_item_deactivated():
        return
    refused, _Pending.refused = _Pending.refused, False
    field, _Pending.field = _Pending.field, 0
    if field == 0 or field != imgui.get_item_id():
        return
    if not any(
        imgui.is_key_pressed(key, False)
        for key in (imgui.Key.enter, imgui.Key.keypad_enter, imgui.Key.escape)
    ):
        _Pending.left = field
        return
    tree = _Pending.tree
    if tree is not None and not refused and tree.give_back():
        _Pending.panel = tree.panel


def take_panel_request() -> str:
    """The window of the tree that takes the keyboard back, once; "" for none. It comes to the
    front when the Device tab hides it."""
    panel, _Pending.panel = _Pending.panel, ""
    return panel
