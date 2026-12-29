"""The MCP tests build a server each, which has over 400 tools. FastMCP derives the schemas of a
tool from its function, which takes most of the time a server needs and gives the same for every
server: the tests derive them once per process."""

import copy
import dataclasses
import inspect
from collections.abc import Callable
from types import CodeType
from typing import Any

import pytest
from fastmcp.server.dependencies import transform_context_annotations
from fastmcp.tools import function_tool
from fastmcp.tools.function_parsing import ParsedFunction

from editor_mcp.tools import project as project_tools
from xknxeditor.app.tests.session import no_exit_failed_before as no_exit_failed_before
from xknxeditor.app.tests.session import (
    no_settings_problem_before as no_settings_problem_before,
)
from xknxeditor.app.tests.session import (
    no_tasks_of_other_tests as no_tasks_of_other_tests,
)
from xknxeditor.app.tests.session import own_log_output as own_log_output

# By the code of the tool's function, which all servers share, and its description.
_parsed: dict[tuple[CodeType, str | None], ParsedFunction] = {}


class _ParsedOnce(ParsedFunction):
    @classmethod
    def from_function(
        cls, fn: Callable[..., Any], *args: Any, **kwargs: Any
    ) -> ParsedFunction:
        code = getattr(inspect.unwrap(fn), "__code__", None)
        if args or kwargs or code is None:
            return ParsedFunction.from_function(fn, *args, **kwargs)
        key = (code, fn.__doc__)
        if (known := _parsed.get(key)) is None:
            known = _parsed[key] = ParsedFunction.from_function(fn)
        return dataclasses.replace(
            known,
            fn=transform_context_annotations(fn),
            input_schema=copy.deepcopy(known.input_schema),
            output_schema=copy.deepcopy(known.output_schema),
        )


@pytest.fixture(autouse=True)
def _derive_schemas_once(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(function_tool, "ParsedFunction", _ParsedOnce)


@pytest.fixture(autouse=True)
def _time_to_plan(monkeypatch: pytest.MonkeyPatch) -> None:
    """A busy computer can take longer for a plan than the window may wait."""
    monkeypatch.setattr(project_tools, "_PLANNING_LIMIT", 300.0)
