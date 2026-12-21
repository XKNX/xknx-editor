"""Logic gates: the folder 'Verknüpfungs-Kontroller' with up to 4 gates of 1..8 inputs and one
output each."""

from __future__ import annotations

from itertools import count

from xknxeditor.vendor.lkext import RecordType
from xknxeditor.vendor.lkext.smartsensor.model import (
    NAME,
    ChildRule,
    Choice,
    Element,
    ElementClass,
    Field,
    Kind,
    ObjectSpec,
    Text,
    param,
)

__all__ = ["CLASSES", "GATES", "INPUTS", "MESSAGES"]

GATES = 4
INPUTS = 8
_NAME_LENGTH = 33
MESSAGES: tuple[Text, ...] = ()

_POSITION = param(1)
_INDEX = param(4)
_LOGIC = param(5)
_BLOCKING_OBJECT = param(6)
_BLOCKING_BEHAVIOUR = param(7)
_SEND = param(9)
_FILTER = param(10)
_BEHAVIOUR = param(5)
# Position of the output among the children of its gate.
_OUTPUT_POSITION = 9

_SIGNIFICATION = Text("Signification", "Bezeichnung")
_BEHAVIOURS = (
    Choice(1, Text("Normal", "Normal")),
    Choice(2, Text("Inverted", "Invertiert")),
)


def _lowest_free(element: Element, record_type: int) -> int:
    """The lowest number from 1 that no other child of this type of the element's parent has."""
    parent = element.parent
    taken = set[int]()
    if parent is not None:
        taken = {
            int(other.get(_POSITION))
            for other in parent.children(record_type)
            if other.handle != element.handle
        }
    return next(n for n in count(1) if n not in taken)


def _gate_created(gate: Element) -> None:
    number = _lowest_free(gate, RecordType.LOGIC_GATE)
    gate.put(_POSITION, number)
    gate.put(_INDEX, number)
    gate.put(_LOGIC, 2)
    gate.put(_BLOCKING_OBJECT, 0)
    gate.put(_BLOCKING_BEHAVIOUR, 1)
    gate.put(_SEND, 1)
    gate.put(_FILTER, 1)
    gate.create(RecordType.LOGIC_GATE_INPUT)
    gate.create(RecordType.LOGIC_GATE_INPUT)
    gate.create(RecordType.LOGIC_GATE_OUTPUT)


def _gate_objects(gate: Element) -> list[ObjectSpec]:
    if not gate.get(_BLOCKING_OBJECT):
        return []
    blocking = Text("Blocking object", "Sperrobjekt")
    return [ObjectSpec(0x19, 1, None, blocking, (0, 1, 0, 1, 0, 0), -10)]


def _input_created(input_: Element) -> None:
    number = _lowest_free(input_, RecordType.LOGIC_GATE_INPUT)
    input_.put(_POSITION, number)
    input_.put(_INDEX, number)
    input_.put(_BEHAVIOUR, 1)


def _output_created(output: Element) -> None:
    output.put(_POSITION, _OUTPUT_POSITION)
    output.put(_INDEX, 1)
    output.put(_BEHAVIOUR, 1)


_INPUT_OBJECT = ObjectSpec(
    0x1A,
    1,
    None,
    Text("Logic gate input", "Logikgatter-Eingang"),
    (0, 1, 0, 1, 0, 0),
    -10,
)
_OUTPUT_OBJECT = ObjectSpec(
    0x1B,
    1,
    None,
    Text("Logic gate output", "Logikgatter-Ausgang"),
    (1, 1, 1, 1, 0, 0),
    -10,
)

CLASSES = (
    ElementClass(
        RecordType.LOGIC_FOLDER,
        Text("Logical link controller", "Verknüpfungs-Kontroller"),
        children=(
            ChildRule(
                RecordType.LOGIC_GATE,
                Text("Logicgate add", "Logikgatter hinzufügen"),
                Text("Logicgate delete", "Logikgatter löschen"),
                GATES,
                Text(
                    "max. number of logic gates is reached",
                    "Maximale Anzahl an Logikgattern ist erreicht.",
                ),
            ),
        ),
        created=lambda folder: folder.put(_POSITION, 4),
    ),
    ElementClass(
        RecordType.LOGIC_GATE,
        Text("Logic gate", "Logikgatter"),
        (
            Field(
                "name",
                _SIGNIFICATION,
                Kind.TEXT,
                NAME,
                max_length=_NAME_LENGTH,
                renames_objects=True,
            ),
            Field(
                "logic",
                Text("Type of logical connection", "Art der Verknüpfung"),
                Kind.CHOICE,
                _LOGIC,
                choices=(
                    Choice(1, Text("AND", "UND")),
                    Choice(2, Text("OR", "ODER")),
                    Choice(3, Text("ExOR", "Exclusiv-ODER")),
                ),
            ),
            Field(
                "send",
                Text("Send at", "Senden bei"),
                Kind.CHOICE,
                _SEND,
                choices=(
                    Choice(1, Text("Each input event", "Jedem Eingangsereignis")),
                    Choice(2, Text("change of the output", "Änderung des Ausgangs")),
                ),
            ),
        ),
        children=(
            ChildRule(
                RecordType.LOGIC_GATE_INPUT,
                Text("Logicgate input add", "Logikgatter-Eingang hinzufügen"),
                Text("Logicgate input delete", "Logikgatter-Eingang löschen"),
                INPUTS,
                Text(
                    "max. number of inputs is reached",
                    "Maximale Anzahl an Eingängen ist erreicht.",
                ),
                minimum=1,
                minimum_message=Text(
                    "Input can't be deleted, because a logic gate must have one input min.",
                    "Der Eingang kann nicht gelöscht werden, da ein Gatter mindestens über "
                    "einen Eingang verfügen muss.",
                ),
            ),
        ),
        objects=_gate_objects,
        created=_gate_created,
    ),
    ElementClass(
        RecordType.LOGIC_GATE_INPUT,
        Text("Input", "Eingang"),
        (
            Field(
                "behaviour",
                Text("Behaviour input", "Verhalten Eingang"),
                Kind.CHOICE,
                _BEHAVIOUR,
                choices=_BEHAVIOURS,
            ),
            Field("name", _SIGNIFICATION, Kind.TEXT, NAME, renames_objects=True),
        ),
        objects=lambda input_: [_INPUT_OBJECT],
        created=_input_created,
    ),
    ElementClass(
        RecordType.LOGIC_GATE_OUTPUT,
        Text("Output", "Ausgang"),
        (
            Field(
                "behaviour",
                Text("Behaviour output", "Verhalten Ausgang"),
                Kind.CHOICE,
                _BEHAVIOUR,
                choices=_BEHAVIOURS,
            ),
            Field("name", _SIGNIFICATION, Kind.TEXT, NAME, renames_objects=True),
        ),
        objects=lambda output: [_OUTPUT_OBJECT],
        created=_output_created,
    ),
)
