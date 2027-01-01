"""The colours of scenes read from a gateway, saved in a new gc16 backup and programmed again."""

from __future__ import annotations

from xml.etree import ElementTree as ET

import pytest

from xknxeditor.dali.configuration import (
    COLOR_TYPES,
    color_bytes,
    compile_configuration,
)
from xknxeditor.dali.configuration_readback import color_text, merge_scenes
from xknxeditor.dali.connection import DaliCommissioningError
from xknxeditor.dali.model import DaliBusState, Scene, SceneValue
from xknxeditor.dali.project_persistence import (
    build_backup_store_xml,
    merge_commissioning_blob,
)
from xknxeditor.dali.verification import verify_scenes

_KELVIN = (3000).to_bytes(4, "little")
# What each colour type of a group or an ECG can hold, by its first and its second mode.
_COLORS = {
    1: [bytes((0x7A, 0x54, 0xFF, 0xFF)), bytes((0, 0, 1, 0))],
    2: [_KELVIN, bytes((255, 255, 0, 0))],
    4: [bytes((184, 11, 7, 0)), bytes((255, 0, 0, 0))],
    8: [bytes((1, 2, 3, 4)), bytes((0, 0, 0, 255))],
    16: [bytes((85, 128, 254, 0))],
    32: [bytes((85, 128, 254, 3))],
}


def _saved(value: SceneValue, color_types: dict[int, int] | None) -> bytes:
    """A new backup with ``value`` as the only one of the gateway's scenes."""
    return merge_commissioning_blob(
        existing=None,
        state=DaliBusState(channel=0),
        assignments=[],
        scenes=[],
        individual_address="1.1.5",
        color_types=color_types,
        gateway_scenes=[Scene(value.scene, 5, 7, [value])],
    )


def _programmed(blob: bytes) -> list[Scene]:
    return list(compile_configuration(blob).scenes)


def _item(blob: bytes) -> ET.Element:
    item = ET.fromstring(blob.decode("utf-16-le")).find("scenes/Scene/SceneItem")
    assert item is not None
    return item


@pytest.mark.parametrize("target", [2, 16 + 9])
@pytest.mark.parametrize(
    ("color_type", "kind", "flags"),
    [
        (color_type, kind, 4 * index)
        for color_type, kinds in COLOR_TYPES.items()
        for index, kind in enumerate(kinds)
    ],
)
def test_a_scene_colour_is_programmed_as_it_was_read(
    target: int, color_type: int, kind: int, flags: int
) -> None:
    for color in [*_COLORS[kind], bytes(4)]:
        read = SceneValue(3, target, 255, color, flags)
        blob = _saved(read, {target: color_type})
        assert _item(blob).get("color-type") == str(kind)
        scenes = _programmed(blob)
        assert scenes[3] == Scene(3, 5, 7, [read])
        verify_scenes([scenes[3]], [Scene(3, 5, 7, [read])])


def test_a_colour_temperature_is_saved_in_kelvin() -> None:
    item = _item(_saved(SceneValue(0, 2, 255, _KELVIN), {2: 4}))
    assert (item.get("color-type"), item.get("color")) == ("2", "3000")


@pytest.mark.parametrize(
    "color_types",
    [
        None,
        {},
        {3: 4},  # only another group's
        {2: 0},  # no colour control in the project
        {2: 4},  # a colour temperature, which has no third and fourth byte
        {2: 7},  # RGB, which has no fourth byte
        {2: 14},  # a type without a colour of its own
    ],
)
def test_a_colour_of_an_unknown_type_is_not_lost(
    color_types: dict[int, int] | None,
) -> None:
    read = SceneValue(0, 2, 255, bytes((184, 11, 3, 4)), 1)
    blob = _saved(read, color_types)
    assert _programmed(blob)[0].values == [read]
    item = _item(blob)
    assert (item.get("color-type"), item.get("color")) == ("8", "184;11;3;4")


@pytest.mark.parametrize("color_types", [None, {2: 0}])
def test_a_value_without_colour_gets_none(color_types: dict[int, int] | None) -> None:
    read = SceneValue(0, 2, 255)
    blob = _saved(read, color_types)
    assert "color-type" not in _item(blob).attrib
    assert _programmed(blob)[0].values == [read]


def test_no_step_of_an_xy_colour_is_rounded_away() -> None:
    for x in range(65536):
        color = x.to_bytes(2, "little") + (65535 - x).to_bytes(2, "little")
        assert color_bytes(1, color_text(1, color)) == color


@pytest.mark.parametrize(
    "color", [_KELVIN, bytes((1, 2, 3, 4)), bytes((255, 0, 0, 0)), bytes((0, 0, 0, 9))]
)
def test_the_colours_an_earlier_version_saved_are_read(color: bytes) -> None:
    """It saved the bytes of every colour as a colour temperature."""
    assert color_bytes(2, ";".join(map(str, color))) == color


def _read_into(blob: bytes, scenes: list[Scene]) -> bytes:
    return merge_scenes(blob.decode("utf-16-le").encode(), scenes)


def _typed(target: int, color_type: str | None) -> bytes:
    """An empty backup in which ``target`` has ``color_type``, as Recover makes it."""
    root = ET.fromstring(
        build_backup_store_xml(
            state=DaliBusState(channel=0), individual_address="1.1.5"
        ).decode("utf-16-le")
    )
    section, index = ("groups", target) if target < 16 else ("ecgs", target - 16)
    row = root.find(f"{section}/*[@index='{index}']")
    assert row is not None
    if color_type is not None:
        row.set("ctype", color_type)
    return ET.tostring(root, encoding="unicode").encode("utf-16-le")


@pytest.mark.parametrize("target", [2, 16 + 9])
@pytest.mark.parametrize("color_type", [None, "0"])
@pytest.mark.parametrize("flags", [0, 4])
def test_a_scene_read_from_an_mdt_gateway_keeps_a_colour_of_an_unknown_type(
    target: int, color_type: str | None, flags: int
) -> None:
    read = Scene(3, 5, 7, [SceneValue(3, target, 255, bytes((184, 11, 3, 4)), flags)])
    saved = _read_into(_typed(target, color_type), [read])
    item = ET.fromstring(saved).find("scenes/Scene[@index='3']/SceneItem")
    assert item is not None
    assert (item.get("color-type"), item.get("color")) == ("8", "184;11;3;4")
    assert _programmed(saved)[3] == read
    # Read again, now with the colour type of the value before.
    assert _programmed(merge_scenes(saved, [read]))[3] == read


def test_a_colour_that_does_not_fit_the_one_before_is_kept_too() -> None:
    before = _saved(SceneValue(3, 2, 255, _KELVIN), {2: 4})
    read = Scene(3, 5, 7, [SceneValue(3, 2, 255, bytes((1, 2, 3, 4)))])
    saved = _read_into(before, [read])
    assert _programmed(saved)[3] == read
    kelvin = Scene(3, 5, 7, [SceneValue(3, 2, 255, _KELVIN)])
    item = ET.fromstring(_read_into(before, [kelvin])).find("scenes/Scene/SceneItem")
    assert item is not None
    assert (item.get("color-type"), item.get("color")) == ("2", "3000")


def test_a_value_read_without_colour_gets_none() -> None:
    read = Scene(3, 5, 7, [SceneValue(3, 2, 255)])
    saved = _read_into(_typed(2, "0"), [read])
    item = ET.fromstring(saved).find("scenes/Scene[@index='3']/SceneItem")
    assert item is not None and "color-type" not in item.attrib
    assert _programmed(saved)[3] == read


@pytest.mark.parametrize(
    ("color_type", "kind", "color"), [("4", "8", "1;2;3;4"), ("0", "2", "3000")]
)
def test_a_colour_that_does_not_match_its_target_is_still_refused(
    color_type: str, kind: str, color: str
) -> None:
    read = Scene(3, 5, 7, [SceneValue(3, 2, 255, bytes((1, 2, 3, 4)))])
    root = ET.fromstring(_read_into(_typed(2, color_type), [read]))
    item = root.find("scenes/Scene[@index='3']/SceneItem")
    assert item is not None
    item.attrib.update({"color-type": kind, "color": color})
    with pytest.raises(DaliCommissioningError, match="does not match target"):
        compile_configuration(root)
