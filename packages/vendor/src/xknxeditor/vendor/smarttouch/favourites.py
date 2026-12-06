"""Favourite controls: a control's type, size and parameters kept in the navigation data, to
place copies of it on pages."""

from __future__ import annotations

from collections.abc import Sequence

from .blob import Favourite
from .layout import Slot
from .model import Control, Edits, SmartTouch, copied
from .project_data import Values, snapshots
from .stpl import colour_types, rehashed, value_text


def free_index(favourites: Sequence[Favourite]) -> int:
    """The index a new favourite takes: the first from 1 the list, in its order, leaves out (it
    goes in at that place of the list)."""
    index = 1
    for favourite in favourites:
        if favourite.index != index:
            break
        index += 1
    return index


def _control(touch: SmartTouch, control_id: int) -> tuple[Control, Slot]:
    control = touch.item(control_id)
    if not isinstance(control, Control):
        raise ValueError(f"{control_id} is not a control")
    channel, n = touch.layout.slots[control.instance]
    return control, channel.slots[n]


def favourite(
    touch: SmartTouch, value: Values, control_id: int, name: str, index: int
) -> Favourite:
    """A favourite of the control ``control_id`` named ``name``: its type, its width and height
    beyond the smallest one plus 1, and every parameter of its module instance, active or not,
    with its value (``value`` gives a ref's current value)."""
    control, slot = _control(touch, control_id)
    kind = touch.layout.controls.get(control.function_code)
    if touch.profile.size_text:
        # A size naming rows and columns is kept as its value plus 1.
        column, row = touch.size_value(control.id) + 1, 1
    else:
        column = control.columns - (kind.min_columns if kind else 1) + 1
        row = control.rows - (kind.min_rows if kind else 1) + 1
    return Favourite(
        bubble=False,
        name=name,
        index=index,
        function_code=control.function_code,
        control_size_column=column,
        control_size_row=row,
        parameters=snapshots(
            touch.layout.instance_refs(slot),
            lambda ref_id: touch.layout.definition_ref(slot, ref_id),
            value,
        ),
    )


def size(touch: SmartTouch, item: Favourite) -> tuple[int, int]:
    """The columns and rows a control placed from ``item`` covers."""
    kind = touch.layout.controls.get(item.function_code)
    least = (kind.min_columns if kind else 1, kind.min_rows if kind else 1)
    if touch.profile.size_text:
        sizes = touch.type_sizes(item.function_code)
        return sizes.get(item.control_size_column - 1, least)
    return (
        least[0] + max(item.control_size_column - 1, 0),
        least[1] + max(item.control_size_row - 1, 0),
    )


def values(touch: SmartTouch, value: Values, item: Favourite, control_id: int) -> Edits:
    """The edits that give the control ``control_id`` (placed from ``item``) the favourite's
    parameters, matched by their ref of the module definition and set as they are, without
    what a copy leaves out, and then the favourite's name (``value`` gives a ref's current
    value)."""
    _, slot = _control(touch, control_id)
    layout = touch.layout
    colours = colour_types(touch.program)
    edits: dict[str, str] = {}
    for snapshot in item.parameters or ():
        ref = layout.refs.get(rehashed(snapshot.parameter_ref_id or "", layout))
        if (
            ref is None
            or not ref.id.startswith(f"{slot.definition}_")
            or not copied(ref)
            # The favourite's own name replaces the one of the control it was made of.
            or (item.name is not None and ref.parameter_name.endswith("ControlName"))
        ):
            continue
        ref_id = slot.qualify(ref.id)
        current = value(ref_id)
        text = value_text(ref, snapshot.value, colours)
        if current is not None and text != current:
            edits.setdefault(ref_id, text)
    named = touch.rename(control_id, item.name) if item.name is not None else []
    return [*edits.items(), *named]
