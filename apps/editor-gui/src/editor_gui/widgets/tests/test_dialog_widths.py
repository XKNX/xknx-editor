"""A dialog with wrapped text needs a width: the text has none of its own, so without one it gets only
as wide as the buttons, in many short lines."""

import ast
from collections.abc import Iterator
from pathlib import Path

import editor_gui

_ROOT = Path(editor_gui.__file__).parent


def _name(call: ast.Call) -> str:
    return getattr(call.func, "attr", getattr(call.func, "id", ""))


def _without_width(source: str) -> Iterator[int]:
    """The lines of ``source`` that begin a dialog without a width in a function that wraps text at
    the dialog's edge."""
    for function in ast.walk(ast.parse(source)):
        if not isinstance(function, ast.FunctionDef):
            continue
        calls = [node for node in ast.walk(function) if isinstance(node, ast.Call)]
        # A width of its own for the text: push_text_wrap_pos(px(420.0)), not (0.0).
        fixed = any(
            _name(call) == "push_text_wrap_pos"
            and call.args
            and isinstance(call.args[0], ast.Call)
            for call in calls
        )
        if fixed or all(_name(call) != "text_wrapped" for call in calls):
            continue
        for call in calls:
            given = {keyword.arg for keyword in call.keywords}
            if _name(call) == "begin_dialog" and not given & {"width", "min_width"}:
                yield call.lineno


def test_a_dialog_with_wrapped_text_has_a_width() -> None:
    missing = [
        f"{path.relative_to(_ROOT).as_posix()}:{line}"
        for path in _ROOT.rglob("*.py")
        if "tests" not in path.parts
        for line in _without_width(path.read_text(encoding="utf-8"))
    ]
    assert not missing, "begin_dialog without a width (see QUESTION_WIDTH)"


def test_the_check_finds_one() -> None:
    source = """
def render(title):
    if begin_dialog(title{}):
        imgui.text_wrapped("Really?")
"""
    assert list(_without_width(source.format(""))) == [3]
    assert not list(_without_width(source.format(", width=QUESTION_WIDTH")))
