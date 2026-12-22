"""The tests share the parse of a product's XML (see the conftest.py of the repository)."""

from pathlib import Path

import pytest

from xknxeditor.prod import heal, load

_FIXTURE = (
    Path(__file__).resolve().parents[2]
    / "prod"
    / "tests"
    / "fixtures"
    / "gira_2gang_button_interface.knxprod"
)


def test_every_load_has_objects_of_its_own() -> None:
    (first,) = load(_FIXTURE).applications.values()
    (second,) = load(_FIXTURE).applications.values()
    assert first.program == second.program
    number = second.program.application_number
    first.program.application_number = 0x1234
    (third,) = load(_FIXTURE).applications.values()
    assert second.program.application_number == number
    assert third.program.application_number == number


def test_an_application_is_parsed_only_once(monkeypatch: pytest.MonkeyPatch) -> None:
    load(_FIXTURE)
    parsed: list[bytes] = []
    real = heal.heal_application_xml

    def healing(xml: bytes) -> bytes:  # the first step of every parse
        parsed.append(xml)
        return real(xml)

    monkeypatch.setattr(heal, "heal_application_xml", healing)
    load(_FIXTURE)
    assert parsed  # the hardware and the catalog, which are small
    assert not any(b"<ApplicationProgram " in xml for xml in parsed)
