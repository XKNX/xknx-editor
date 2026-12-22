"""What the search of the parameter views finds: a parameter by its label or its shown value."""

from __future__ import annotations

from collections.abc import Callable

from editor_gui.device import Device
from editor_gui.local_time import format_date
from editor_gui.regional import regional_format
from editor_gui.widgets.float_format import format_float
from editor_gui.widgets.time_format import format_time
from xknxeditor.namespaces.intermediate.access_t import Access
from xknxeditor.prod.parser_v2.ui import UiParameter
from xknxeditor.prod.parser_v2.ui.parameter import (
    CheckBoxWidget,
    DateWidget,
    EnumChoice,
    EnumWidget,
    FloatSliderWidget,
    FloatWidget,
    PictureWidget,
    RawDataWidget,
    TimeWidget,
)


def choice_text(choice: EnumChoice) -> str:
    """The text of an enumeration entry; one shown only as its icon (a colour) has the icon's
    name where no icon can be drawn."""
    return choice.label or choice.icon or str(choice.value)


def value_display(param: UiParameter, value: str) -> str:
    """``value`` as shown for ``param``: an enum value as its label, a float, date or time in
    its format."""
    widget = param.widget
    if isinstance(widget, EnumWidget):
        for choice in widget.choices:
            if str(choice.value) == value:
                return choice_text(choice)
    if isinstance(widget, FloatWidget | FloatSliderWidget) and value:
        return format_float(value, decimal=regional_format().decimal)
    if isinstance(widget, DateWidget):
        return format_date(value, widget.display_the_year, regional_format())
    if isinstance(widget, TimeWidget):
        hint = widget.hint.value if widget.hint is not None else None
        return format_time(value, widget.unit.value, hint)
    return value


def shows_as_text(param: UiParameter) -> bool:
    """A read-only parameter is shown as its value; a checkbox keeps its (disabled) box."""
    return param.access == Access.READ and not isinstance(
        param.widget, CheckBoxWidget | PictureWidget
    )


def _value_texts(param: UiParameter) -> tuple[str, ...]:
    """The texts the value is found by: as it is shown, a float also with a point. Empty for a
    value that shows no text."""
    match param.widget:
        case CheckBoxWidget() | PictureWidget():
            return ()
        case RawDataWidget() | None if not shows_as_text(param):
            return ()
        case FloatWidget() | FloatSliderWidget():
            return value_display(param, param.value), param.value
        case _:
            return (value_display(param, param.value),)


def parameter_matches(param: UiParameter, needle: str) -> bool:
    """Whether the parameter's label or shown value contains ``needle``, in any case."""
    needle = needle.casefold()
    return any(
        needle in text.casefold() for text in (param.label, *_value_texts(param))
    )


class SearchHits:
    """What a view's search shows: the parameters that match, and those edited since the search
    text was entered. A row whose new value no longer matches so stays, and no other row moves
    under the mouse (a second click on a spin arrow would change that one)."""

    def __init__(self) -> None:
        self._search: tuple[int, str] | None = None
        self._edited: set[str] = set()

    def start(self, node_id: int, needle: str) -> bool:
        """Call before drawing; whether the device or the search text is another one."""
        if self._search == (node_id, needle):
            return False
        self._search = (node_id, needle)
        self._edited.clear()
        return True

    def keep_edited(
        self, on_change: Callable[[Device, str, str], None]
    ) -> Callable[[Device, str, str], None]:
        """``on_change`` that also keeps the edited parameter shown."""

        def changed(device: Device, ref_id: str, value: str) -> None:
            self._edited.add(ref_id)
            on_change(device, ref_id, value)

        return changed

    def matches(self, param: UiParameter, needle: str) -> bool:
        return param.ref_id in self._edited or parameter_matches(param, needle)
