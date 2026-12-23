"""The time control read from a gateway beside the one its app saved in the project."""

from __future__ import annotations

from dataclasses import replace
from xml.etree import ElementTree as ET

import pytest
from _dali_fakes import FakeProgrammer

from xknxeditor.dali.backup_store import BackupStore, backup_store_element
from xknxeditor.dali.commissioning import MdtDaliCommissioner
from xknxeditor.dali.configuration import templates_from_xml
from xknxeditor.dali.connection import DaliCommissioningError, MdtDaliConnection
from xknxeditor.dali.model import Template, TemplateCommand
from xknxeditor.dali.profiles import PROFILES
from xknxeditor.dali.properties import PropertyType
from xknxeditor.dali.template_comparison import command_text, compare_templates

_COMMANDS = (
    '<TplCmd func="ColourTemp" value="2888" fadeIn="CFadeIn90" time="06:15" weekdays="1111111"/>'
    '<TplCmd func="SetMaxOnValue" value="30" fadeIn="VFadeIn200" time="06:00" weekdays="0011111"/>'
)


def _root(*, member: str = "Group", index: int = 2) -> ET.Element:
    """A gc16 backup whose first template has two commands and one member."""
    root = backup_store_element(BackupStore.defaults(individual_address="1.1.5"))
    slot = root.find("templates/Tpl[@index='0']")
    assert slot is not None
    for child in list(slot):
        slot.remove(child)
    slot.set("mode", "Controlled")
    slot.append(
        ET.fromstring(
            f'<Members><TplItem itemtype="Dali.DcaApp.{member}" itemindex="{index}"/></Members>'
        )
    )
    slot.append(ET.fromstring(f"<Commands>{_COMMANDS}</Commands>"))
    return root


@pytest.mark.parametrize("profile", PROFILES, ids=lambda p: p.key)
async def test_a_gateway_that_holds_the_saved_templates_is_the_same(profile):
    saved = templates_from_xml(_root())
    writer = FakeProgrammer()
    writer.set_read(PropertyType.COMMAND, bytes(3))
    await MdtDaliCommissioner(MdtDaliConnection(writer)).write_templates(saved)
    prog = FakeProgrammer()
    for prop in (PropertyType.COLOUR_C_EVENT, PropertyType.COLOUR_C_ASSIGN):
        prog.set_read(prop, b"".join(bytes(w["data"]) for w in writer.writes_for(prop)))
    comm = MdtDaliCommissioner(MdtDaliConnection(prog, 1, profile=profile))
    (entry,) = compare_templates(await comm.read_templates(), saved)
    assert entry.same
    # In the order of the day, in the app's units.
    assert [(t.time, t.function, t.value, t.fade) for t, _ in entry.commands] == [
        ("06:00", "SetMaxOnValue", "30", "200 s"),
        ("06:15", "ColourTemp", "2888", "90 s"),
    ]
    assert not prog.writes


def _template(*commands: TemplateCommand, **changes) -> Template:
    return replace(Template(0, mode=1, groups=(1,), commands=list(commands)), **changes)


def _level(hour: int, byte: int) -> TemplateCommand:
    return TemplateCommand(16, hour, 0, bytes((byte, 0, 0, 0)), 0, 127)


def test_commands_of_one_side_are_named():
    (entry,) = compare_templates(
        [_template(_level(7, 255), _level(9, 128), _level(9, 128))],
        [_template(_level(7, 255), _level(8, 128), _level(9, 128))],
    )
    assert [(t.time, origin) for t, origin in entry.commands] == [
        ("07:00", "both"),
        ("08:00", "project"),
        ("09:00", "both"),
        ("09:00", "gateway"),  # twice in the gateway, once in the project
    ]
    assert not entry.same and not entry.members_differ and not entry.options_differ


def test_a_percentage_rounded_to_another_byte_is_the_same():
    (entry,) = compare_templates([_template(_level(7, 76))], [_template(_level(7, 77))])
    assert (
        command_text(_level(7, 76)).value == command_text(_level(7, 77)).value == "30"
    )
    assert entry.same


def test_members_and_options_are_compared():
    one = _template(_level(7, 255))
    for changes, members, options in (
        ({"groups": (1, 2)}, True, False),
        ({"ecgs": (27,)}, True, False),
        ({"mode": 2}, False, True),
        ({"overwritable": True}, False, True),
        ({"reset_on_midnight": False}, False, True),
    ):
        (entry,) = compare_templates([one], [_template(_level(7, 255), **changes)])
        assert (entry.members_differ, entry.options_differ) == (members, options)
        assert not entry.same


def test_a_gateway_without_commands_has_no_mode_to_compare():
    (entry,) = compare_templates([_template(mode=1)], [_template(mode=2)])
    assert entry.same


def test_only_used_templates_are_listed_and_nothing_saved_is_no_difference():
    empty = Template(3)
    assert compare_templates([empty], [Template(3)]) == []
    # Used only in the project: still listed.
    (entry,) = compare_templates([empty], [Template(3, groups=(1,))])
    assert entry.members_differ
    (entry,) = compare_templates([_template(_level(7, 255))], None)
    assert entry.project is None and not entry.same and not entry.members_differ


@pytest.mark.parametrize(
    "change",
    [
        {"fade_time": 11},
        {"fade_time": 5},  # not a code of the app: not its "5 s", which is code 7
        {"weekdays": 31},
        {"minute": 1},
        {"value": bytes((0xB9, 0x0B, 0, 0))},
    ],
)
def test_a_command_that_differs_in_one_field_is_not_the_same(change):
    command = TemplateCommand(4, 6, 0, bytes((0xB8, 0x0B, 0, 0)), 7, 127)
    (entry,) = compare_templates(
        [_template(replace(command, **change))], [_template(command)]
    )
    assert not entry.same
    assert {origin for _, origin in entry.commands} == {"gateway", "project"}
    # The two rows can be told apart.
    assert len({text for text, _ in entry.commands}) == 2


def test_an_xy_colour_is_compared_in_the_four_decimals_the_app_saves():
    def colour(x: int, y: int) -> Template:
        value = x.to_bytes(2, "little") + y.to_bytes(2, "little")
        return _template(TemplateCommand(5, 6, 0, value, 0, 127))

    # 0.3127 and 0.3290 as the app saves them, and the more exact value it was picked from.
    saved = colour(round(0.3127 * 65535), round(0.3290 * 65535))
    assert compare_templates([colour(20495, 21562)], [saved])[0].same
    assert not compare_templates([colour(20600, 21562)], [saved])[0].same


def test_unknown_codes_stay_numbers():
    text = command_text(TemplateCommand(4, 6, 5, bytes((0xB8, 0x0B, 0, 0)), 3, 1))
    assert (text.value, text.fade) == ("3000", "#3")
    assert command_text(TemplateCommand(12, 0, 0)).function == "12"
    assert (
        command_text(TemplateCommand(18, 0, 0, bytes((2, 1, 0, 0)))).value == "2 start"
    )


def test_an_ecg_of_a_group_is_kept_only_to_be_shown():
    root = _root(member="ECG", index=27)
    ecg = root.find("ecgs/ECG[@index='27']")
    assert ecg is not None
    ecg.set("groupindex", "8")
    with pytest.raises(DaliCommissioningError, match="belongs to a group"):
        templates_from_xml(root)
    assert templates_from_xml(root, grouped_ecgs=True)[0].ecgs == (27,)
