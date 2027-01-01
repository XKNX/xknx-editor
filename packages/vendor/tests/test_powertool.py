"""Byte-exact originals and native model boundaries."""

import json
from dataclasses import replace

import pytest

from packages.vendor.tests.powertool_fixtures import (
    archive_cases,
    open_archive,
    reference_config,
)
from xknxeditor.vendor.powertool import (
    Association,
    ChannelConfig,
    HostProfile,
    PowerToolConfig,
    compile_image,
    default_config,
    from_json_bytes,
    to_json_bytes,
)

CASES = archive_cases("original-images.zip", manifest=False)


@pytest.mark.parametrize("case", CASES)
def test_original_pid(case: str) -> None:
    with open_archive("original-images.zip") as archive:
        config = from_json_bytes(reference_config(archive.read(case + "/config.json")))
        host = json.loads(archive.read(case + "/host.json"))
        associations = [Association(**a) for a in host.pop("associations")]
        assert compile_image(
            config, HostProfile(**host), associations
        ).pid == archive.read(case + "/image.pid")
        assert from_json_bytes(to_json_bytes(config)) == config


def test_configuration_rejects_unmodelled_profiles() -> None:
    with pytest.raises(ValueError):
        replace(default_config("01"), schema_version=2)
    with pytest.raises(ValueError):
        ChannelConfig("unknown")
    with pytest.raises(ValueError):
        from_json_bytes(b'{"format":1,"format":2}')
    with pytest.raises(ValueError):
        compile_image(default_config("01"), flags={"absent": 1})


def test_missing_timer_default_matches_explicit_milliseconds() -> None:
    from xknxeditor.vendor.powertool.model import edit_config
    from xknxeditor.vendor.powertool.native import from_original
    from xknxeditor.vendor.powertool.project_writer import write_project_blob

    config = edit_config(default_config("02"), 2, "function", "blind_rocker")
    explicit = edit_config(config, 2, "duration_of_long_operation_s", "400")
    expected = compile_image(explicit).pid
    assert compile_image(config).pid == expected
    restored = from_original(write_project_blob(None, config))
    assert compile_image(restored).pid == expected


def test_allocation_holes_are_not_visible_number_offsets() -> None:
    cfg = replace(
        default_config("02"),
        channels=(
            ChannelConfig("hvac_button"),
            ChannelConfig("switch_button"),
            ChannelConfig("switch_rocker"),
            ChannelConfig("inactive"),
        ),
    )
    image = compile_image(cfg)
    assert any(o.index != o.number + 1 for o in image.objects if o.visible)
    assert (0, 0) in image.allocation[1:]


def _value_button() -> PowerToolConfig:
    """A push button that sends a 2-byte float (from -671088.6 to 670760.938)."""
    from xknxeditor.vendor.powertool.model import edit_config, functions

    config = edit_config(default_config("02"), 0, "function", "value_rocker")
    function = functions()["value_rocker"]
    return edit_config(config, 0, function.fields[0].key, "3")


def test_a_comma_is_a_decimal_separator() -> None:
    from xknxeditor.vendor.powertool.model import edit_config

    config = _value_button()
    comma = edit_config(config, 0, "value_1_8", "0,1")
    point = edit_config(config, 0, "value_1_8", "0.1")
    assert comma == point != config
    assert compile_image(comma).pid == compile_image(point).pid
    assert edit_config(comma, 0, "value_1_8", "0,10") is comma
    # The shown default, entered again.
    assert edit_config(config, 0, "value_2_9", "1") is config


def test_numbers_are_checked_and_the_bounds_named() -> None:
    from xknxeditor.vendor.powertool.model import edit_config

    config = _value_button()
    for text in ("abc", "1.000,5", "1_0"):
        with pytest.raises(ValueError, match="is not a number"):
            edit_config(config, 0, "value_1_8", text)
    for text in ("670761", "1e39"):
        with pytest.raises(ValueError, match=r"-671088\.6\.\.670760\.938"):
            edit_config(config, 0, "value_1_8", text)
    timer = edit_config(config, 2, "function", "blind_rocker")
    with pytest.raises(ValueError, match="is not a whole number"):
        edit_config(timer, 2, "duration_of_long_operation_s", "400,5")
