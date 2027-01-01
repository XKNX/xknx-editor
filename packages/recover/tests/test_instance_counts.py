"""The number of module instances (tiles, messages) the device keeps no copy of: told by what it
holds in the bytes of further instances, or reported as bytes the result does not explain."""

from __future__ import annotations

import pytest

from packages.recover.tests.instance_count_support import (
    APP,
    MESSAGE_BYTES,
    MESSAGES,
    MODE,
    PAGE_BYTES,
    PAGES,
    SEGMENT,
    TILE_BYTES,
    TILES,
    application,
    image,
    member,
    module,
    repeat,
    xml,
)
from xknxeditor.prod.application import Application
from xknxeditor.recover import parameters
from xknxeditor.recover.parameters import (
    RecoveredParameters,
    RecoveryEffort,
    recover_parameters,
)


@pytest.fixture(scope="module")
def app() -> Application:
    return application(xml())


def _recover(
    app: Application, data: bytes | bytearray, **options: RecoveryEffort
) -> RecoveredParameters:
    return recover_parameters(app, {SEGMENT: bytes(data)}, **options)


def _number(result: RecoveredParameters, setting: str) -> str:
    return result.values.get(setting, "1")


def _surplus(result: RecoveredParameters) -> dict[int, str | None]:
    return {found.offset: found.beyond for found in result.differences}


@pytest.mark.parametrize("effort", [RecoveryEffort.FAST, RecoveryEffort.MEDIUM])
def test_the_numbers_are_told_by_the_bytes_of_the_instances(
    app: Application, effort: RecoveryEffort
) -> None:
    planned = {
        MODE: "2",
        PAGES: "3",
        TILES: "6",
        MESSAGES: "4",
        member(2, 2, 2): "7",
        member(2, 6, 3): "9",
        member(3, 4, 1): "200",
    }
    data = image(app, planned)

    result = _recover(app, data, effort=effort)

    assert result.complete
    assert planned.items() <= result.values.items()
    # A full download of the result leaves the device as it is.
    assert image(app, result.values) == data


def test_one_instance_stays_one(app: Application) -> None:
    result = _recover(app, image(app, {MODE: "2", member(2, 1, 4): "3"}))
    assert result.complete
    assert (_number(result, TILES), _number(result, MESSAGES)) == ("1", "1")


def test_a_last_instance_at_its_defaults_counts(app: Application) -> None:
    result = _recover(app, image(app, {TILES: "4", member(2, 2, 2): "7"}))
    assert result.complete
    assert result.values[TILES] == "4"


def test_a_last_instance_that_writes_what_a_download_leaves_cannot_be_told(
    app: Application,
) -> None:
    # A message's defaults are the fill: three or four messages are the same bytes.
    data = image(app, {MESSAGES: "4", member(3, 3, 1): "200"})
    result = _recover(app, data)
    assert result.complete
    assert result.values[MESSAGES] == "3"
    assert image(app, result.values) == data


def test_the_fill_of_the_segment_tells_no_instance() -> None:
    app = application(xml(fill=255))
    assert _number(_recover(app, image(app, {}, 255)), TILES) == "1"
    data = image(app, {TILES: "3", MESSAGES: "2"}, 255)
    result = _recover(app, data)
    assert result.complete
    assert (result.values[TILES], result.values[MESSAGES]) == ("3", "2")


@pytest.mark.parametrize("pages", ["1", "2"])
def test_a_number_the_device_holds_is_not_changed(app: Application, pages: str) -> None:
    data = bytearray(image(app, {PAGES: pages}))
    # What an earlier configuration left behind the last page.
    data[PAGE_BYTES + 2 : PAGE_BYTES + 4] = b"\x01\x01"
    result = _recover(app, data)
    assert result.complete
    assert result.values[PAGES] == pages


def test_bytes_outside_the_instances_are_still_the_devices_own(
    app: Application,
) -> None:
    data = bytearray(image(app, {TILES: "2"}))
    data[6:8] = b"\x11\x22"
    data[40:44] = b"\x33\x44\x55\x66"
    result = _recover(app, data)
    assert result.complete
    assert result.values[TILES] == "2"


def test_bytes_no_instance_can_hold_are_told(app: Application) -> None:
    data = bytearray(image(app, {MODE: "2"}))
    # No function and no level of a tile.
    data[TILE_BYTES + 4 : TILE_BYTES + 6] = b"\xee\xee"

    result = _recover(app, data)

    assert not result.complete
    assert _number(result, TILES) == "1"
    assert result.values[MODE] == "2"
    assert result.differing_bytes == 2
    assert _surplus(result) == dict.fromkeys(
        (TILE_BYTES + 4, TILE_BYTES + 5), "Number of tiles"
    )
    first = result.differences[0]
    assert (first.device, first.planned, first.setting) == (0xEE, 0, True)
    assert first.parameters == ("Function",)


def test_bytes_behind_the_last_instance_leave_the_number_open(
    app: Application,
) -> None:
    # Two tiles would fit, but not what lies behind them: nothing is guessed.
    data = bytearray(image(app, {TILES: "2"}))
    data[TILE_BYTES + 9] = 0xEE
    result = _recover(app, data)
    assert not result.complete
    assert _number(result, TILES) == "1"
    assert set(_surplus(result)) == {TILE_BYTES + 4, TILE_BYTES + 5, TILE_BYTES + 9}


@pytest.mark.parametrize(
    ("offset", "value"),
    [
        # A tile's function and level are written for each tile, but missing in tile 2 ...
        (TILE_BYTES + 9, 50),
        # ... and in the tile itself, where only its scene holds something.
        (TILE_BYTES + 6, 9),
    ],
)
def test_remains_behind_a_gap_are_no_instances(
    app: Application, offset: int, value: int
) -> None:
    data = bytearray(image(app, {}))
    data[offset] = value
    result = _recover(app, data)
    assert _number(result, TILES) == "1"
    assert _surplus(result) == {offset: "Number of tiles"}


def test_one_number_is_found_beside_one_that_is_not(app: Application) -> None:
    data = bytearray(image(app, {TILES: "3"}))
    data[MESSAGE_BYTES + 3] = 0xEE
    result = _recover(app, data)
    assert result.values[TILES] == "3"
    assert _number(result, MESSAGES) == "1"
    assert _surplus(result) == {MESSAGE_BYTES + 3: "Number of messages"}


def test_two_numbers_for_the_same_bytes_are_not_guessed() -> None:
    # Further tiles and pages are placed in the same bytes, one behind the other.
    app = application(xml(messages=repeat(3, MESSAGES, 2)))
    data = image(app, {TILES: "1", MESSAGES: "3", member(3, 2, 1): "1"})
    result = _recover(app, data)
    assert not result.complete
    assert (_number(result, TILES), _number(result, MESSAGES)) == ("1", "1")


def test_a_number_whose_modules_are_placed_by_chooses() -> None:
    placed = module(2, 11) + "".join(
        f'<choose ParamRefId="{TILES}"><when test="&gt;={n}">{module(2, 10 + n)}</when></choose>'
        for n in range(2, 7)
    )
    app = application(xml(tiles=placed))
    scene = f"{APP}_MD-2_M-14_MI-1_P-3_R-3"
    data = image(app, {TILES: "4", scene: "9"})
    result = _recover(app, data)
    assert result.complete
    assert (result.values[TILES], result.values[scene]) == ("4", "9")


def test_a_setting_that_picks_one_of_several_modules_is_no_number() -> None:
    placed = (
        f'<choose ParamRefId="{TILES}">'
        + "".join(f'<when test="{n}">{module(2, 10 + n)}</when>' for n in range(2, 7))
        + "</choose>"
    )
    app = application(xml(tiles=placed))
    data = bytearray(image(app, {}))
    data[TILE_BYTES] = 0xEE
    result = _recover(app, data)
    assert _number(result, TILES) == "1"
    assert not _surplus(result)


def test_the_settings_of_the_further_instances_are_found_too() -> None:
    # "Kind" of a tile, which the device keeps no copy of, shows its level or its scene: both
    # are stored in the same byte, and a level has no value above 100.
    scope = f"{APP}_MD-2"
    text = xml(function=1)
    kind = f"{scope}_P-9_R-9"
    text = (
        text.replace(
            f'<Parameter Id="{scope}_P-1"',
            f'<Parameter Id="{scope}_P-9" Name="Kind" Text="Kind"'
            f' ParameterType="{APP}_PT-Mode" Value="0" /><Parameter Id="{scope}_P-1"',
        )
        .replace(
            f'<ParameterRef Id="{scope}_P-1_R-1"',
            f'<ParameterRef Id="{kind}" RefId="{scope}_P-9" />'
            f'<ParameterRef Id="{scope}_P-1_R-1"',
        )
        .replace(
            f'<ParameterRefRef RefId="{scope}_P-2_R-2" />'
            f'<ParameterRefRef RefId="{scope}_P-3_R-3" />',
            f'<ParameterRefRef RefId="{kind}" /><choose ParamRefId="{kind}">'
            f'<when test="0"><ParameterRefRef RefId="{scope}_P-2_R-2" /></when>'
            f'<when test="1"><ParameterRefRef RefId="{scope}_P-3_R-3" /></when></choose>',
        )
    )
    scene = text.index(f'<Parameter Id="{scope}_P-3"')
    text = text[:scene] + text[scene:].replace('Offset="2"', 'Offset="1"', 1)
    app = application(text)
    kinds = {f"{APP}_MD-2_M-2_MI-{n}_P-9_R-9": "1" for n in (2, 3)}
    scenes = {member(2, 2, 3): "150", member(2, 3, 3): "160"}
    data = image(app, {TILES: "3", **kinds, **scenes})
    assert data[TILE_BYTES : TILE_BYTES + 10].hex() == "01320000019600000" + "1a0"

    result = _recover(app, data)

    assert result.complete
    assert {TILES: "3", **kinds, **scenes}.items() <= result.values.items()


def test_a_number_a_calculation_makes_the_count_from() -> None:
    hidden = f"{APP}_P-9_R-9"
    text = (
        xml(tiles=repeat(2, hidden))
        .replace(
            "</Parameters>\n        <ParameterRefs>",
            f'<Parameter Id="{APP}_P-9" Name="Count" Text="" Access="None"'
            f' ParameterType="{APP}_PT-Tiles" Value="1" /></Parameters>\n'
            f'        <ParameterRefs><ParameterRef Id="{hidden}" RefId="{APP}_P-9" />',
        )
        .replace(
            "<Allocators>",
            f"""<ParameterCalculations>
              <ParameterCalculation Id="{APP}_PC-1" Name="Count" Language="JavaScript">
                <LRTransformation>n = c;</LRTransformation>
                <LParameters><ParameterRefRef RefId="{TILES}" AliasName="c" /></LParameters>
                <RParameters><ParameterRefRef RefId="{hidden}" AliasName="n" /></RParameters>
              </ParameterCalculation></ParameterCalculations><Allocators>""",
        )
    )
    app = application(text)
    data = image(app, {TILES: "4", hidden: "4", member(2, 3, 2): "7"})
    result = _recover(app, data)
    assert result.complete
    assert (result.values[TILES], result.values[member(2, 3, 2)]) == ("4", "7")


def test_a_number_the_product_has_no_room_for_is_not_tried() -> None:
    # The type allows nine tiles, the allocator six.
    app = application(xml(counts=(9, 4)))
    result = _recover(app, image(app, {TILES: "6"}))
    assert result.complete
    assert result.values[TILES] == "6"


def test_numbers_left_at_the_limit_are_told(
    app: Application, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(parameters, "_COUNT_ROUNDS", 1)
    data = image(app, {TILES: "3", MESSAGES: "2", member(3, 2, 1): "9"})
    result = _recover(app, data)
    assert (result.values[TILES], _number(result, MESSAGES)) == ("3", "1")
    assert _surplus(result) == {MESSAGE_BYTES + 2: "Number of messages"}
    assert result.limited


def test_erased_memory_no_download_writes_tells_no_instance() -> None:
    # An absolute segment without data: a download writes only the bytes of the settings.
    text = xml()
    start = text.index("<RelativeSegment")
    end = text.index("/>", start) + 2
    app = application(
        text[:start]
        + f'<AbsoluteSegment Id="{SEGMENT}" Address="16384" Size="48" />'
        + text[end:]
    )
    erased = _recover(app, image(app, {}, 255))
    assert erased.complete
    assert _number(erased, TILES) == "1"
    data = image(app, {TILES: "3", member(2, 3, 3): "9"}, 255)
    result = _recover(app, data)
    assert result.complete
    assert (result.values[TILES], result.values[member(2, 3, 3)]) == ("3", "9")


def test_a_known_number_is_kept(app: Application) -> None:
    data = image(app, {TILES: "3"})
    result = recover_parameters(app, {SEGMENT: data}, known_values={TILES: "2"})
    assert result.values[TILES] == "2"


@pytest.mark.parametrize("checks", range(0, 40, 3))
def test_a_stopped_search_does_not_call_the_bytes_recovered(
    app: Application, checks: int
) -> None:
    asked = 0

    def cancel() -> bool:
        nonlocal asked
        asked += 1
        return asked > checks

    data = image(app, {TILES: "3"})
    result = recover_parameters(app, {SEGMENT: data}, cancel=cancel)
    assert result.complete == (_number(result, TILES) == "3")
    if not result.complete:
        assert result.limited
