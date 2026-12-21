"""The element classes of the SmartSensor plug-in, one module per plug-in module.

Each module lists its classes in ``CLASSES`` (a tuple of ``ElementClass``) and the texts of its
messages in ``MESSAGES``; registering the module below is all it takes to add classes.
``recovery`` holds the texts of the reconstruction's closing message that are no row.

An ``ElementClass`` describes the records of one ``record_type``:

- ``name``: the name of a new element (stored in German, like every text the plug-in stores).
- ``fields``: the rows of the property grid in their order. A ``Field`` has a key, a label, a
  ``Kind`` and the ``Slot`` it is stored in (``NAME``, ``param(n, chain)``, ``boolean(n,
  chain)`` or ``string(n, chain)``; ``chain`` k is the k-th continuation record), plus its
  caption, choices, range, decimals or text length, and hooks for visibility, editability, the
  question before a change and the side effects after it.
- ``chain``: how many continuation records a new element gets.
- ``children``: the Add/Delete menu entries (``ChildRule``) with their limits and messages.
- ``objects``: a function giving the communication objects (``ObjectSpec``) the element owns in
  its current state; after every change the model deletes the objects no longer listed and
  creates the new ones (number, RAM position and record as the plug-in assigns them).
- ``created``: fills in the defaults of a new element and creates its default children.
- ``written``: brings the stored values up to date after a change (e.g. padded texts).
- ``chain_label``: the text in the names of the continuation records, if not the element name.
- ``role``: makes the element a part of its parent (the function of a key or of a display
  line): not a node of the tree, its rows are shown after its parent's, keyed ``role.key``.

Hooks get an ``Element``, which reads and writes slots (``get``/``put``) and creates or deletes
children. A made-up class with one yes/no field and one object while it is set::

    from xknxeditor.vendor.lkext.smartsensor.model import (
        YES_NO, ElementClass, Field, Kind, ObjectSpec, Text, boolean,
    )

    _ENABLED = boolean(4)
    CLASSES = (
        ElementClass(
            6377,
            Text("Switch", "Schalten"),
            (Field("enabled", Text("Enabled", "Freigegeben"), Kind.CHOICE, _ENABLED,
                   choices=YES_NO),),
            chain=1,
            objects=lambda element: [
                ObjectSpec(0x20, 1, None, Text("Switching, EIS 1", "Schalten, EIS 1"),
                           (0, 1, 0, 1, 0, 0), -10)
            ] if element.get(_ENABLED) else [],
        ),
    )
"""

from __future__ import annotations

from collections.abc import Iterator

from xknxeditor.vendor.lkext import LkExtError
from xknxeditor.vendor.lkext.smartsensor import images, model, resources
from xknxeditor.vendor.lkext.smartsensor.catalog import (
    display,
    iop_system,
    iopfkt,
    recovery,
    rtr,
    sz,
    ts,
    vk,
)
from xknxeditor.vendor.lkext.smartsensor.model import ElementClass, Text

__all__ = ["CLASSES", "labels"]

_MODULES = (iop_system, display, iopfkt, ts, rtr, sz, vk)

CLASSES: dict[int, ElementClass] = {
    cls.record_type: cls for module in _MODULES for cls in module.CLASSES
}


def labels() -> dict[str, str]:
    """The German text of every English label, choice, caption and message."""
    texts: dict[str, str] = {}
    for text in _texts():
        if texts.setdefault(text.english, text.german) != text.german:
            raise LkExtError(
                f"Text {text.english!r} has two German texts: "
                f"{texts[text.english]!r} and {text.german!r}"
            )
    return texts


def _texts() -> Iterator[Text]:
    yield from model.MESSAGES
    yield from (choice.text for choice in (*model.YES_NO, *model.ON_OFF))
    for module in _MODULES:
        yield from module.MESSAGES
    yield from recovery.MESSAGES
    yield from resources.LABELS
    yield from images.MESSAGES
    for cls in CLASSES.values():
        yield cls.name
        for field in cls.fields:
            yield field.label
            yield from (choice.text for choice in field.choices)
            if field.caption is not None:
                yield field.caption
            if field.too_long is not None:
                yield field.too_long
        for rule in cls.children:
            yield rule.add
            yield rule.delete
            yield rule.limit_message
            if rule.minimum_message is not None:
                yield rule.minimum_message
