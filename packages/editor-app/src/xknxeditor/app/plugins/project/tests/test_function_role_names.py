"""The role of a group address in a building function is shown by a name in every language."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from xknxeditor.app.i18n import set_locale
from xknxeditor.app.languages import TRANSLATED
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.app.plugins.project.space_text import (
    function_link_text,
    function_roles_of,
    with_role_name,
)
from xknxeditor.proj.core.function_preview import NOT_IN_FUNCTION
from xknxeditor.proj.core.function_roles import FUNCTION_POINTS
from xknxeditor.proj.core.service import FunctionGroupAddressInfo


@pytest.fixture(autouse=True)
def _english() -> Iterator[None]:
    set_locale("en")
    yield
    set_locale("en")


def _types() -> dict[str, list[str]]:
    """The roles of each function type, with those a blind has besides."""
    types = {code: [role for role, _dpt in p] for code, p in FUNCTION_POINTS.items()}
    types["FT-7"] += NOT_IN_FUNCTION
    return types


@pytest.mark.parametrize("language", ["en", *TRANSLATED])
def test_every_role_has_a_name_of_its_own_in_its_function(language: str) -> None:
    set_locale(language)
    for code, roles in _types().items():
        names = [S.FUNCTION_ROLE(role) for role in roles]
        assert all(names), code
        assert not set(names) & set(roles), code
        assert len(set(names)) == len(names), (code, names)


def test_a_row_shows_the_name_of_the_role() -> None:
    def text(role: str) -> str:
        return function_link_text(
            FunctionGroupAddressInfo(1, 2, "2/0/8", role, "Blind")
        )

    assert text("MoveUpDown") == "2/0/8  Blind  (Up/Down)"
    set_locale("de")
    assert text("MoveUpDown") == "2/0/8  Blind  (Auf/Ab)"
    # One the editor does not know, such as of another program, as it is; none without one.
    assert text("Special") == "2/0/8  Blind  (Special)"
    assert text("") == "2/0/8  Blind"


def test_a_group_address_that_ends_with_its_role_gets_the_name_of_it() -> None:
    assert with_role_name("1/1/1 (InfoOnOff)", "InfoOnOff") == "1/1/1 (State)"
    assert with_role_name("1/1/1 (Special)", "Special") == "1/1/1 (Special)"
    assert with_role_name("1/1/1", "") == "1/1/1"
    assert with_role_name("", "") == ""


def test_the_roles_of_a_type_have_their_names() -> None:
    assert function_roles_of("FT-1") == [
        ("SwitchOnOff", "Switching"),
        ("InfoOnOff", "State"),
    ]
    assert function_roles_of("FT-0") == function_roles_of("FT-99") == []
