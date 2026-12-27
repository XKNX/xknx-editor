"""The texts of checkboxes and radio buttons are in sentence case (see "UI Texts" in AGENTS.md):
only their first word and names start with an upper case letter."""

from __future__ import annotations

import ast
import importlib
import re
from collections.abc import Iterator
from pathlib import Path

import editor_gui

_ROOT = Path(editor_gui.__file__).parent
_OPTION = re.compile(r"(?:^|_)(?:checkbox|radio_button|radio_beside_field)$")
# A word behind the first one that starts with an upper case letter and goes on in lower case.
_CAPITAL = re.compile(r"(?<=[\w,)}] )[A-Z][a-z]+")
# Names: KNX calls the feature so.
_NAMES = {"Secure Tunneling"}


def _options() -> Iterator[tuple[str, str]]:
    """Where an option gets its text from a ``strings`` object, and the English text."""
    for path in sorted(_ROOT.rglob("*.py")):
        if "tests" in path.parts:
            continue
        source = path.read_text(encoding="utf-8")
        if "checkbox(" not in source and "radio_" not in source:
            continue
        tree = ast.parse(source)
        origin = {
            alias.asname or alias.name: (node.module, alias.name)
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom) and node.module and not node.level
            for alias in node.names
        }
        for call in ast.walk(tree):
            if not isinstance(call, ast.Call) or not call.args:
                continue
            func = call.func
            name = func.attr if isinstance(func, ast.Attribute) else ""
            name = func.id if isinstance(func, ast.Name) else name
            if not _OPTION.search(name):
                continue
            for node in ast.walk(call.args[0]):
                if (
                    isinstance(node, ast.Attribute)
                    and isinstance(node.value, ast.Name)
                    and node.attr.isupper()
                    and node.value.id in origin
                ):
                    module, strings = origin[node.value.id]
                    holder = getattr(importlib.import_module(module), strings)
                    text = getattr(holder, node.attr)
                    if callable(text):
                        text = text(2)
                    if isinstance(text, str):
                        where = path.relative_to(_ROOT).as_posix()
                        yield f"{where}:{call.lineno} {node.attr}", text


def test_options_are_in_sentence_case() -> None:
    options = dict(_options())
    # Most options name their text directly: the search finds them.
    assert len(options) > 60
    wrong = {
        where: text
        for where, text in options.items()
        if text not in _NAMES and (_CAPITAL.search(text) or text[:1].islower())
    }
    assert not wrong
