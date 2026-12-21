"""Light scenes: the scene function with its 12 outputs and up to 8 scenes."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from decimal import Decimal
from itertools import count

from xknxeditor.vendor.lkext import RecordType
from xknxeditor.vendor.lkext.smartsensor.model import (
    NAME,
    ON_OFF,
    YES_NO,
    ChildRule,
    Choice,
    Element,
    ElementClass,
    Field,
    Kind,
    ObjectSpec,
    Slot,
    Text,
    boolean,
    param,
    string,
)

__all__ = ["CLASSES", "MESSAGES", "OUTPUTS", "SCENES"]

OUTPUTS = 12
SCENES = 8
# A padded text is stored with this many characters before the "%"; it is read back cut to
# the longest text that can be entered.
_PADDED = 21
_TEXT_LENGTH = 16
_MAPPING_LENGTH = 6
_SCENE_TEXT_LENGTH = 22

_GENERAL = Text("General", "Allgemein")
_OUTPUT = Text("Output {n}", "Ausgang {n}")
_SIGNIFICATION = Text("Signification", "Bezeichnung")
_TOO_LONG = Text(
    "Text of the line is too long.", "Die maximale Zeilenlänge wurde überschritten."
)
_SWITCH_OFF = Text(
    "By switching off lightscene function, all scenes are deleted.\n"
    "Switching off lightscene function?",
    "Durch das Ausschalten der Lichtszenen-Funktion werden alle\n"
    "vorhandenen Lichtszenen gelöscht.\n\n"
    "Soll die Lichtszenen-Funktion ausgeschaltet werden?",
)
_DATA_TYPE_CHANGE = Text(
    "Datatype changing of output {n} causes\na deactivation of the output.",
    "Die Datentypänderung des Ausgangs {n} hat in den folgenden\n"
    "Lichtszenen eine Deaktivierung des Ausgangs zur Folge.",
)
_DATA_TYPE_QUESTION = Text("Change data type?", "Soll der Datentyp geändert werden?")
_VALUE_TYPE_CHANGE = Text(
    "Value type changing of output {n} causes in the following\n"
    "lightscenes a changing of the values.",
    "Die Änderung des Werte-Typs des Ausgangs {n} hat in den folgenden\n"
    "Lichtszenen eine Änderung der Werte zur Folge.",
)
_VALUE_TYPE_QUESTION = Text("Change value type?", "Soll der Werte-Typ geändert werden?")
MESSAGES = (
    _SWITCH_OFF,
    _DATA_TYPE_CHANGE,
    _DATA_TYPE_QUESTION,
    _VALUE_TYPE_CHANGE,
    _VALUE_TYPE_QUESTION,
)

_SWITCHING, _VALUE, _BLINDS = 1, 2, 3
_PERCENT, _BYTE = 1, 2
_UP, _DOWN = 0, 1
_DATA_TYPES = (
    Choice(_SWITCHING, Text("Switching", "Schalten")),
    Choice(_VALUE, Text("Value", "Wert")),
    Choice(_BLINDS, Text("Blinds", "Jalousie")),
)
_VALUE_TYPES = (
    Choice(_PERCENT, Text("0..100%", "0..100%")),
    Choice(_BYTE, Text("0..255", "0..255")),
)
_POLARITIES = (
    Choice(0, Text("Inverted (object = 0: ON)", "Invertiert (Objekt = 0: EIN)")),
    Choice(
        1, Text("Not inverted (object = 1: ON)", "Nicht Invertiert (Objekt = 1: EIN)")
    ),
)
_BLIND_POSITIONS = (Choice(_UP, Text("Up", "Auf")), Choice(_DOWN, Text("Down", "Ab")))
# The four texts a switching output or another output shows for its two values.
_MAPPINGS = {_SWITCHING: ("Aus", "Off", "Ein", "On")}
_OTHER_MAPPING = ("Auf", "Up", "Ab", "Down")

_INPUT_OBJECT = ObjectSpec(
    0x14,
    8,
    Text("Lightscene-extention input", "Lichtszenennebenstellen-Eingang"),
    Text("Value, EIS 6", "Wert, EIS 6"),
    (0, 1, 0, 1, 0, 0),
    -1000,
)
_OUTPUT_NAME = Text("Lightscene output {n}", "Lichtszenen-Ausgang {n}")
# Ident offset, object type and function of an output object per data type.
_OUTPUT_OBJECTS = {
    _SWITCHING: (0x92, 1, Text("Switching, EIS 1", "Schalten, EIS 1")),
    _VALUE: (0x9F, 8, Text("Value transmitter, EIS 6", "Wertgeber, EIS 6")),
    _BLINDS: (0xAC, 1, Text("Blinds, EIS 1", "Jalousie, EIS 1")),
}
_SCENE_NAME = Text("Lightscene", "Lichtszene")
_REQUEST_OBJECT_NAME = Text("Lightscene {n}", "Lichtszene {n}")
_REQUEST_FUNCTION = Text("Lightscene request, EIS 1", "Lichtszenenabruf, EIS 1")

# Scene function: the record holds the function and the delay, then two continuation records
# per output: the data type, value type and texts, then the four texts of the values.
_POSITION = param(1)
_FUNCTION = boolean(4)
_DELAY = param(3)


def _data_type(n: int) -> Slot:
    return param(4, 2 * n - 1)


def _value_type(n: int) -> Slot:
    return param(5, 2 * n - 1)


def _text(n: int, language: int) -> Slot:
    return string(1 + language, 2 * n - 1)


def _mapping(n: int, index: int) -> Slot:
    return string(1 + index, 2 * n)


# Scene: the record holds the texts, the request object and its polarity, then one
# continuation record per output.
_TEXT_1 = string(4)
_TEXT_2 = string(5)
_REQUEST = boolean(4)
_POLARITY = param(4)


def _send(n: int) -> Slot:
    return boolean(3, n)


def _switch(n: int) -> Slot:
    return boolean(4, n)


def _percent(n: int) -> Slot:
    return param(3, n)


def _byte(n: int) -> Slot:
    return param(4, n)


def _blind(n: int) -> Slot:
    return param(5, n)


def _on(function: Element) -> bool:
    return bool(function.get(_FUNCTION))


def _scenes(function: Element) -> list[Element]:
    return function.children(RecordType.SCENE)


def _confirm_function(function: Element, value: str) -> Sequence[Text | str] | None:
    return (_SWITCH_OFF,) if value == "0" and _scenes(function) else None


def _function_changed(function: Element, old: str) -> None:
    if _on(function):
        if len(_scenes(function)) < SCENES:
            function.create(RecordType.SCENE)
        return
    for scene in _scenes(function):
        scene.delete()
    for n in range(1, OUTPUTS + 1):
        _reset_output(function, n)


def _reset_output(function: Element, n: int) -> None:
    function.put(_data_type(n), _SWITCHING)
    function.put(_value_type(n), _PERCENT)
    function.put(_text(n, 1), f"Ausgang {n}")
    function.put(_text(n, 2), f"Port {n}")
    _reset_mapping(function, n)


def _reset_mapping(function: Element, n: int) -> None:
    texts = _MAPPINGS.get(int(function.get(_data_type(n))), _OTHER_MAPPING)
    for index, text in enumerate(texts, 1):
        function.put(_mapping(n, index), text)


def _reset_scene_output(scene: Element, n: int, send: bool) -> None:
    if send:
        scene.put(_send(n), 0)
    scene.put(_switch(n), 1)
    scene.put(_percent(n), 0)
    scene.put(_byte(n), 0)
    scene.put(_blind(n), _DOWN)


def _confirm_type(
    n: int, change: Text, question: Text
) -> Callable[[Element, str], Sequence[Text | str] | None]:
    def confirm(function: Element, value: str) -> Sequence[Text | str] | None:
        names = [scene.name for scene in _scenes(function) if scene.get(_send(n))]
        return (change(n=n), "", *names, "", question) if names else None

    return confirm


def _type_changed(n: int, data_type: bool) -> Callable[[Element, str], None]:
    def changed(function: Element, old: str) -> None:
        if data_type:
            _reset_mapping(function, n)
        for scene in _scenes(function):
            _reset_scene_output(scene, n, send=data_type)

    return changed


def _function_created(function: Element) -> None:
    function.put(_POSITION, 4)
    for n in range(1, OUTPUTS + 1):
        _reset_output(function, n)


def _pad_texts(function: Element) -> None:
    """Stores the texts of a 0..100 % value output padded and followed by "%"."""
    for n in range(1, OUTPUTS + 1):
        padded = (
            function.get(_data_type(n)) == _VALUE
            and function.get(_value_type(n)) == _PERCENT
        )
        for language in (1, 2):
            text = str(function.get(_text(n, language)))[:_TEXT_LENGTH]
            function.put(
                _text(n, language), text.ljust(_PADDED) + "%" if padded else text
            )


def _function_objects(function: Element) -> list[ObjectSpec]:
    if not _on(function):
        return []
    specs = [_INPUT_OBJECT]
    for n in range(1, OUTPUTS + 1):
        data_type = int(function.get(_data_type(n)))
        ident, object_type, text = _OUTPUT_OBJECTS.get(
            data_type, _OUTPUT_OBJECTS[_SWITCHING]
        )
        specs.append(
            ObjectSpec(
                ident + n,
                object_type,
                _OUTPUT_NAME(n=n),
                text,
                (1, 1, 0, 1, 0, 0),
                -2000,
            )
        )
    return specs


def _shown_text(text: str) -> str:
    return text[:_TEXT_LENGTH]


# Labels of the four value texts of a switching output, then of a blinds output.
_MAPPING_LABELS = {
    _SWITCHING: (
        (
            "off_1",
            Text(
                "Display text for '0' (Language 1)",
                "Abbildungstext für '0' (Sprache 1)",
            ),
        ),
        (
            "off_2",
            Text(
                "Display text for '0' (Language 2)",
                "Abbildungstext für '0' (Sprache 2)",
            ),
        ),
        (
            "on_1",
            Text(
                "Display text for '1' (Language 1)",
                "Abbildungstext für '1' (Sprache 1)",
            ),
        ),
        (
            "on_2",
            Text(
                "Display text for '1' (Language 2)",
                "Abbildungstext für '1' (Sprache 2)",
            ),
        ),
    ),
    _BLINDS: (
        (
            "up_1",
            Text(
                "Display text for 'Up' (Language 1)",
                "Abbildungstext für 'Auf' (Sprache 1)",
            ),
        ),
        (
            "up_2",
            Text(
                "Display text for 'Up' (Language 2)",
                "Abbildungstext für 'Auf' (Sprache 2)",
            ),
        ),
        (
            "down_1",
            Text(
                "Display text for 'Down' (Language 1)",
                "Abbildungstext für 'Ab' (Sprache 1)",
            ),
        ),
        (
            "down_2",
            Text(
                "Display text for 'Down' (Language 2)",
                "Abbildungstext für 'Ab' (Sprache 2)",
            ),
        ),
    ),
}


def _output_has_type(n: int, data_type: int) -> Callable[[Element], bool]:
    return lambda function: _on(function) and function.get(_data_type(n)) == data_type


def _output_fields(n: int) -> list[Field]:
    caption = _OUTPUT(n=n)
    fields = [
        Field(
            f"output_{n}_data_type",
            Text("Data type", "Datentyp"),
            Kind.CHOICE,
            _data_type(n),
            caption=caption,
            choices=_DATA_TYPES,
            visible=_on,
            confirm=_confirm_type(n, _DATA_TYPE_CHANGE, _DATA_TYPE_QUESTION),
            changed=_type_changed(n, data_type=True),
        ),
        Field(
            f"output_{n}_value_type",
            Text("Value type", "Werte-Typ"),
            Kind.CHOICE,
            _value_type(n),
            caption=caption,
            choices=_VALUE_TYPES,
            visible=_output_has_type(n, _VALUE),
            confirm=_confirm_type(n, _VALUE_TYPE_CHANGE, _VALUE_TYPE_QUESTION),
            changed=_type_changed(n, data_type=False),
        ),
    ]
    for language, label in (
        (1, Text("Text (Language 1)", "Text (Sprache 1)")),
        (2, Text("Text (Language 2)", "Text (Sprache 2)")),
    ):
        fields.append(
            Field(
                f"output_{n}_text_{language}",
                label,
                Kind.TEXT,
                _text(n, language),
                caption=caption,
                max_length=_TEXT_LENGTH,
                too_long=_TOO_LONG,
                show=_shown_text,
                visible=_on,
            )
        )
    for data_type, labels in _MAPPING_LABELS.items():
        for index, (key, label) in enumerate(labels, 1):
            fields.append(
                Field(
                    f"output_{n}_{key}",
                    label,
                    Kind.TEXT,
                    _mapping(n, index),
                    caption=caption,
                    max_length=_MAPPING_LENGTH,
                    too_long=_TOO_LONG,
                    visible=_output_has_type(n, data_type),
                )
            )
    return fields


_FUNCTION_FIELDS = (
    Field(
        "function",
        Text("Lightscene function", "Lichtszenen-Funktion"),
        Kind.CHOICE,
        _FUNCTION,
        caption=_GENERAL,
        choices=ON_OFF,
        confirm=_confirm_function,
        changed=_function_changed,
    ),
    Field(
        "delay",
        Text(
            "Delay time between telegrams (0..25,5) * 1 sec",
            "Verzögerungszeit zwischen den Telegrammen (0..25,5) * 1 sek",
        ),
        Kind.DECIMAL,
        _DELAY,
        caption=_GENERAL,
        minimum=Decimal(0),
        maximum=Decimal("25.5"),
        step=Decimal("0.1"),
        decimals=1,
        truncate=True,
        visible=_on,
    ),
    *(field for n in range(1, OUTPUTS + 1) for field in _output_fields(n)),
)


def _scene_created(scene: Element) -> None:
    function = scene.parent
    taken = set[int]()
    if function is not None:
        taken = {int(other.get(_POSITION)) for other in _scenes(function)}
    number = next(n for n in count(1) if n not in taken)
    name = f"{_SCENE_NAME.de} {number}"
    scene.put(NAME, name)
    scene.put(_POSITION, number)
    scene.put(_TEXT_1, name)
    scene.put(_TEXT_2, name)
    scene.put(_POLARITY, 1)
    for n in range(1, OUTPUTS + 1):
        _reset_scene_output(scene, n, send=True)


def _scene_objects(scene: Element) -> list[ObjectSpec]:
    if not scene.get(_REQUEST):
        return []
    name = _REQUEST_OBJECT_NAME(n=int(scene.get(_POSITION)))
    return [ObjectSpec(0x10, 1, name, _REQUEST_FUNCTION, (0, 1, 0, 1, 0, 0), -1000)]


def _scene_output_visible(
    n: int, data_type: int, value_type: int = 0
) -> Callable[[Element], bool]:
    def visible(scene: Element) -> bool:
        function = scene.parent
        if function is None or not scene.get(_send(n)):
            return False
        if function.get(_data_type(n)) != data_type:
            return False
        return not value_type or function.get(_value_type(n)) == value_type

    return visible


def _scene_output_fields(n: int) -> list[Field]:
    caption = _OUTPUT(n=n)
    value = Text("Value", "Wert")
    return [
        Field(
            f"output_{n}_send",
            Text("Send output", "Ausgang senden"),
            Kind.CHOICE,
            _send(n),
            caption=caption,
            choices=YES_NO,
        ),
        Field(
            f"output_{n}_switch",
            value,
            Kind.CHOICE,
            _switch(n),
            caption=caption,
            choices=ON_OFF,
            visible=_scene_output_visible(n, _SWITCHING),
        ),
        Field(
            f"output_{n}_percent",
            Text("Value (0..100) * 1%", "Wert (0..100) * 1%"),
            Kind.INTEGER,
            _percent(n),
            caption=caption,
            minimum=Decimal(0),
            maximum=Decimal(100),
            step=Decimal(1),
            visible=_scene_output_visible(n, _VALUE, _PERCENT),
        ),
        Field(
            f"output_{n}_byte",
            Text("Value (0..255)", "Wert (0..255)"),
            Kind.INTEGER,
            _byte(n),
            caption=caption,
            minimum=Decimal(0),
            maximum=Decimal(255),
            step=Decimal(1),
            visible=_scene_output_visible(n, _VALUE, _BYTE),
        ),
        Field(
            f"output_{n}_blind",
            Text("Blind position", "Jalousie Position"),
            Kind.CHOICE,
            _blind(n),
            caption=caption,
            choices=_BLIND_POSITIONS,
            visible=_scene_output_visible(n, _BLINDS),
        ),
    ]


def _scene_text(key: str, label: Text, slot: Slot) -> Field:
    return Field(
        key,
        label,
        Kind.TEXT,
        slot,
        caption=_GENERAL,
        max_length=_SCENE_TEXT_LENGTH,
        too_long=_TOO_LONG,
    )


_SCENE_FIELDS = (
    Field(
        "name", _SIGNIFICATION, Kind.TEXT, NAME, caption=_GENERAL, renames_objects=True
    ),
    _scene_text(
        "text_1",
        Text("Lightscene text (Language 1)", "Lichtszenen-Text (Sprache 1)"),
        _TEXT_1,
    ),
    _scene_text(
        "text_2",
        Text("Lightscene text (Language 2)", "Lichtszenen-Text (Sprache 2)"),
        _TEXT_2,
    ),
    Field(
        "request",
        Text("Lightscene request via object", "Lichtszenenabruf über Objekt"),
        Kind.CHOICE,
        _REQUEST,
        caption=_GENERAL,
        choices=YES_NO,
    ),
    Field(
        "polarity",
        Text("Polarity lightscene request object", "Polarität Lichtszenenabruf-Objekt"),
        Kind.CHOICE,
        _POLARITY,
        caption=_GENERAL,
        choices=_POLARITIES,
        visible=lambda scene: bool(scene.get(_REQUEST)),
    ),
    *(field for n in range(1, OUTPUTS + 1) for field in _scene_output_fields(n)),
)

CLASSES = (
    ElementClass(
        RecordType.SCENE_FUNCTION,
        Text("Lightscene function", "Lichtszenen-Funktion"),
        _FUNCTION_FIELDS,
        chain=2 * OUTPUTS,
        children=(
            ChildRule(
                RecordType.SCENE,
                Text("Add lightscene", "Lichtszene hinzufügen"),
                Text("Delete lightscene", "Lichtszene löschen"),
                SCENES,
                Text(
                    "Max. number of lightscenes is reached.",
                    "Maximale Anzahl an Lichtszenen ist erreicht.",
                ),
            ),
        ),
        objects=_function_objects,
        created=_function_created,
        written=_pad_texts,
    ),
    ElementClass(
        RecordType.SCENE,
        _SCENE_NAME,
        _SCENE_FIELDS,
        chain=OUTPUTS,
        objects=_scene_objects,
        created=_scene_created,
    ),
)
