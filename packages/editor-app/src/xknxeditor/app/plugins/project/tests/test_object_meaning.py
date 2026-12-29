"""Which group objects matched by Replace Device mean something else."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from xknxeditor.app.dpt import dpt_from_token
from xknxeditor.app.plugins.project.object_meaning import (
    Difference,
    ObjectMeaning,
    channel_numbers,
    differences,
)
from xknxeditor.app.plugins.project.service import ProjectService

from .object_meaning_support import (
    BLINDS,
    CHANNEL_F,
    NAME,
    NO_TYPE,
    SENDS,
    SENDS_F,
    SWITCH,
    WORDING,
    add_in_mode,
    device_of,
    modes_project,
    object_of,
)
from .powertool_support import current, native_project

TYPE, DIRECTION, CHANNEL = Difference


def _meaning(
    name: str = "Channel A",
    function: str = "Switch",
    types: tuple[str, ...] = ("DPST-1-1",),
    flags: str = "W",
) -> ObjectMeaning:
    return ObjectMeaning(
        (name, function),
        tuple(map(dpt_from_token, types)),
        transmits="T" in flags,
        writable="W" in flags,
    )


@pytest.fixture
def project(tmp_path: Path) -> Iterator[ProjectService]:
    service = modes_project(tmp_path)
    yield service
    service.close()


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        pytest.param(_meaning(), _meaning(), (), id="identical"),
        pytest.param(
            _meaning(), _meaning(function="On/Off command"), (), id="only the wording"
        ),
        pytest.param(
            _meaning(), _meaning(types=("DPST-1-8",)), (TYPE,), id="1.001 to 1.008"
        ),
        pytest.param(
            _meaning(), _meaning(types=("DPST-5-1",)), (TYPE,), id="another main type"
        ),
        pytest.param(
            _meaning(types=("DPT-1",)),
            _meaning(types=("DPST-1-8",)),
            (),
            id="a main type fits its subtypes",
        ),
        pytest.param(
            _meaning(types=("DPT-1",)),
            _meaning(types=("DPT-5",)),
            (TYPE,),
            id="other main types without a subtype",
        ),
        pytest.param(
            _meaning(types=("DPST-1-1", "DPST-1-8")),
            _meaning(types=("DPST-1-8", "DPST-1-9")),
            (),
            id="one type in common",
        ),
        pytest.param(_meaning(types=()), _meaning(), (), id="old type unknown"),
        pytest.param(_meaning(), _meaning(types=()), (), id="new type unknown"),
        pytest.param(
            _meaning(flags="T"),
            _meaning(flags="W"),
            (DIRECTION,),
            id="sending to receiving",
        ),
        pytest.param(
            _meaning(flags="W"),
            _meaning(flags="T"),
            (DIRECTION,),
            id="receiving to sending",
        ),
        pytest.param(
            _meaning(flags="TW"), _meaning(flags="W"), (), id="sends and receives"
        ),
        pytest.param(
            _meaning(flags="T"), _meaning(flags="TW"), (), id="to sends and receives"
        ),
        pytest.param(_meaning(flags=""), _meaning(flags="T"), (), id="does neither"),
        pytest.param(_meaning("Channel A"), _meaning("Channel 1"), (), id="A to 1"),
        pytest.param(
            _meaning("Channel 5"), _meaning("Channel 6"), (CHANNEL,), id="5 to 6"
        ),
        pytest.param(
            _meaning("Channel 5"), _meaning("Channel"), (), id="no channel on one side"
        ),
        pytest.param(
            _meaning("Output 5"), _meaning("Output 5+6"), (), id="one has more"
        ),
        pytest.param(
            _meaning("Output", "Switch 5"),
            _meaning("Output 5", "Switch"),
            (),
            id="in the name or the function",
        ),
        pytest.param(
            _meaning("Channel 1", flags="T"),
            _meaning("Channel 2", types=("DPST-1-8",)),
            (TYPE, DIRECTION, CHANNEL),
            id="in everything",
        ),
    ],
)
def test_what_differs(
    old: ObjectMeaning, new: ObjectMeaning, expected: tuple[Difference, ...]
) -> None:
    assert differences(old, new) == expected
    assert differences(new, old) == expected


@pytest.mark.parametrize(
    ("text", "numbers"),
    [
        ("Channel C", {3}),
        ("Channel_P, 07", {16, 7}),
        ("A1", {1}),
        ("Channel Q", set()),
        ("send a value", set()),
        ("ABC", set()),
        ("Ä B", {2}),
    ],
)
def test_numbers_and_single_letters_name_a_channel(
    text: str, numbers: set[int]
) -> None:
    assert channel_numbers([text]) == numbers


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        (SWITCH, ()),
        (WORDING, ()),
        (BLINDS, (TYPE,)),
        (SENDS, (DIRECTION,)),
        (CHANNEL_F, (CHANNEL,)),
        (NO_TYPE, ()),
        (SENDS_F, (TYPE, DIRECTION, CHANNEL)),
    ],
)
def test_the_objects_of_devices(
    project: ProjectService, mode: int, expected: tuple[Difference, ...]
) -> None:
    old, new = (
        project.object_meanings(device_of(project, add_in_mode(project, m)))
        for m in (SWITCH, mode)
    )
    assert differences(*old.values(), *new.values()) == expected


def test_what_the_user_changed_does_not_count(project: ProjectService) -> None:
    node = add_in_mode(project, SWITCH)
    before = project.object_meanings(device_of(project, node))
    reference = object_of(project, node).id
    # The name of the channel, typed as a parameter.
    project.set_param(device_of(project, node), NAME, "Lamp 9")
    assert object_of(project, node).name == "Lamp 9"
    assert project.object_meanings(device_of(project, node)) == before

    device = device_of(project, node)
    project.set_flag(device, reference, "write", False)
    project.set_flag(device_of(project, node), reference, "transmit", True)
    project.set_com_object_datapoint_type(device_of(project, node), reference, "1.008")
    db_id = object_of(project, node).db_id
    assert project._pid is not None and db_id is not None
    texts = {"text_override": "Channel 8", "function_text_override": "Status 7"}
    project._svc.set_fields(project._pid, [["com_object", db_id, texts]])
    project._bump()
    shown = object_of(project, node)
    assert (shown.name, shown.function_text) == ("Channel 8", "Status 7")
    assert (shown.flags.write, shown.flags.transmit) == (False, True)
    assert shown.dpt.code == "1.008"
    assert project.object_meanings(device_of(project, node)) == before


def test_a_plugin_tells_what_its_objects_are(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project, node = native_project(tmp_path, monkeypatch)
    try:
        project.setup_plugin(current(project, node))
        device = current(project, node)
        meanings = project.object_meanings(device)
        shown = {co.id: co for co in device.get_visible_com_objects()}
        assert shown and set(meanings) == set(shown)
        for reference, meaning in meanings.items():
            co = shown[reference]
            assert meaning.transmits is co.flags.transmit
            assert meaning.writable is co.flags.write
            assert meaning.texts[0] == co.name
        reference = next(iter(shown))
        flag = not shown[reference].flags.write
        project.set_flag(device, reference, "write", flag)
        device = current(project, node)
        co = device.find_com_object(reference)
        assert co is not None and co.flags.write is flag
        assert project.object_meanings(device) == meanings
    finally:
        project.close()
