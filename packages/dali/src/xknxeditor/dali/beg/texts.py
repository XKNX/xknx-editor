"""English texts of the vendor's text keys, and the set of texts the model shows."""

from __future__ import annotations

from collections.abc import Callable
from functools import cache

from xknxeditor.dali.beg.data.gateways import GATEWAY_MODELS
from xknxeditor.dali.beg.data.parameters import PARAMETERS
from xknxeditor.dali.beg.data.texts import TEXTS

Translate = Callable[[str], str]
"""Turns an English text into the text of the user's language."""

# Device names that the vendor replaces by a text key.
DEVICE_NAME_KEYS: dict[str, str] = {
    "Fluorescent Lamp": "LNG_FLUORESCENT_LAMP",
    "Emergency Light": "LNG_DLG_EM_CONTROL",
    "LED Module": "LNG_LED_MODULE",
    "Switching": "LNG_SWITCH",
    "Colour Control": "LNG_PARAM_COLOR_CONTROL",
}

_FIXED_KEYS = (
    "LNG_UNKNOWN",
    "LNG_PARAM_DISABLE",
    "LNG_PARAM_DEACTIVE",
    "LNG_PARAM_BROADCAST",
    "LNG_DLG_DEVICE_TYPE_NOT_MATCH",
    "LNG_MENU_PROJECT",
    *(f"LNG_PARAM_GROUP_{n}" for n in range(16)),
    *(f"LNG_PARAM_SCENE_{n}" for n in range(16)),
)


def text(key: str, translate: Translate | None = None) -> str:
    """The English text of ``key`` (passed through ``translate``); a key without a
    text is returned as it is, as the vendor does."""
    found = TEXTS.get(key)
    if found is None:
        return key
    return translate(found) if translate is not None else found


@cache
def labels() -> frozenset[str]:
    """Every text from the vendor's text table that the model shows: names and
    sections of the visible parameters, their choices, device and gateway names and
    fixed texts."""
    keys: set[str] = set(_FIXED_KEYS) | set(DEVICE_NAME_KEYS.values())
    keys.update(model.name_key for model in GATEWAY_MODELS)
    for definition in PARAMETERS:
        if not definition.dca:
            continue
        keys.update((definition.name, definition.section))
        keys.update(choice.text for choice in definition.choices or ())
    found = {TEXTS[key] for key in keys if key in TEXTS}
    found.discard("")
    return frozenset(found)
