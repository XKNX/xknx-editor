"""Unit tests for MDT Glass Touch Smart layout mapping, 4" display and status pages."""

from __future__ import annotations

import pytest

from xknxeditor.vendor.mdt import profile_for_application
from xknxeditor.vendor.mdt.layout import (
    Layout,
    Page,
    Tile,
    parameter_map,
    status_map,
)


def _page_values(
    app_id: str,
    *,
    device_choice: str | None = None,
    orientation: str = "0",
    standby: str = "1",
    night: str = "0",
    include_status: bool = True,
    include_status_control: bool = True,
) -> dict[str, str]:
    values: dict[str, str] = {
        f"{app_id}_P-28_R-128": orientation,
        f"{app_id}_P-569_R-352": standby,
        f"{app_id}_P-336_R-353": night,
    }
    if device_choice is not None:
        values[f"{app_id}_P-646_R-1"] = device_choice
    if include_status_control:
        values[f"{app_id}_P-570_R-408"] = "0"
    for (param, ref), (kind, _slot, _ori) in parameter_map().items():
        r = max(1, ref)
        values[f"{app_id}_MD-3_M-3_MI-1_P-{param}_R-{r}"] = (
            "Page 1" if kind == "PageName" else "0"
        )
    if include_status:
        for param, ref in status_map():
            values[f"{app_id}_P-{param}_R-{ref}"] = "0"
    return values


def test_glass_touch_smart_4_inch_profile_recognition() -> None:
    profile = profile_for_application("M-0083_A-018C-30-9DCB")
    assert profile is not None
    assert profile.app_id == "M0083-A0228"
    assert profile.kind == "layout"
    assert profile_for_application("M-0083_A-018C-31-0000") is None


@pytest.mark.parametrize(
    ("app_id", "device_choice", "expected_height"),
    [
        ("M-0083_A-018C-30-9DCB", None, 720),
        ("M-0083_A-018C-30-9DCB", "2", 720),
        ("M-0083_A-018C-30-9DCB", "3", 720),
        ("M-0083_A-018C-23-81D7", "0", 1440),
        ("M-0083_A-018C-23-81D7", "1", 1440),
        ("M-0083_A-018C-23-81D7", "2", 720),
        ("M-0083_A-018C-23-81D7", None, 1440),
    ],
)
def test_layout_height_matches_display_size(
    app_id: str, device_choice: str | None, expected_height: int
) -> None:
    layout = Layout(_page_values(app_id, device_choice=device_choice))
    assert layout.height == expected_height


def test_four_inch_tile_validation_and_round_trip() -> None:
    values = _page_values("M-0083_A-018C-30-9DCB", device_choice="2")
    layout = Layout(values)
    assert layout.height == 720
    assert layout.orientation == "V"

    # Fits inside 720x720 (369+1+330 = 700 <= 720).
    changes = layout.changes(
        Page(
            1,
            "Living",
            "V",
            (Tile(19, 19, 2, 1, 255, 1), Tile(369, 369, 2, 2, 32, 2)),
        )
    )
    updated = Layout({**values, **changes})
    page = next(p for p in updated.pages("V") if p.number == 1)
    assert page.name == "Living"
    assert page.tiles == (Tile(19, 19, 2, 1, 255, 1), Tile(369, 369, 2, 2, 32, 2))
    assert updated.changes(page) == {}

    # A tile that fits on 6" (1440) is rejected on 4" (720).
    with pytest.raises(ValueError, match="outside the display"):
        layout.changes(Page(1, "Living", "V", (Tile(19, 500, 2),)))

    # Horizontal 4" coordinates work as well.
    h_changes = layout.changes(Page(1, "Living", "H", (Tile(19, 19, 2),)))
    h_page = next(
        p for p in Layout({**values, **h_changes}).pages("H") if p.number == 1
    )
    assert h_page.tiles == (Tile(19, 19, 2),)


def test_status_page_rejects_mismatched_orientation() -> None:
    # Vertical 6" device: Tile(10, 1200, 5) fits H (x=26..239, y=21..351) but not V (y=1201..1531).
    v_values = _page_values("M-0083_A-018C-23-81D7", device_choice="0", orientation="0")
    v_layout = Layout(v_values)
    Tile(10, 1200, 5).validate("H", 1440)
    with pytest.raises(ValueError, match="outside the display"):
        Tile(10, 1200, 5).validate("V", 1440)
    with pytest.raises(ValueError, match="orientation must match"):
        v_layout.changes(Page(0, "", "H", (Tile(10, 1200, 5),), True))

    # Horizontal 6" device: Tile(19, 1200, 6) fits V (y=1201..1316) but not H (x=-441).
    h_values = _page_values(
        "M-0083_A-018C-23-81D7", device_choice="0", orientation="1", night="1"
    )
    h_layout = Layout(h_values)
    Tile(19, 1200, 6).validate("V", 1440)
    with pytest.raises(ValueError, match="outside the display"):
        Tile(19, 1200, 6).validate("H", 1440)
    with pytest.raises(ValueError, match="orientation must match"):
        h_layout.changes(Page(-1, "", "V", (Tile(19, 1200, 6),), True))

    # Matching orientation succeeds and round-trips cleanly.
    changes = h_layout.changes(Page(-1, "", "H", (Tile(19, 1079, 2, 1),), True))
    after = Layout({**h_values, **changes})
    night = next(p for p in after.pages("H") if p.number == -1)
    assert night.tiles == (Tile(19, 1079, 2, 1),)


def test_disabled_or_invalid_status_pages_are_hidden_and_rejected() -> None:
    # Standby disabled.
    disabled = Layout(
        _page_values("M-0083_A-018C-30-9DCB", device_choice="2", standby="0")
    )
    assert [p.number for p in disabled.pages("V")] == [1]
    with pytest.raises(ValueError, match="not enabled"):
        disabled.changes(Page(0, "", "V", (Tile(19, 19, 2),), True))

    # Night page disabled (day/night equal).
    day_only = Layout(
        _page_values("M-0083_A-018C-30-9DCB", device_choice="2", night="0")
    )
    assert [p.number for p in day_only.pages("V")] == [0, 1]
    with pytest.raises(ValueError, match="not enabled"):
        day_only.changes(Page(-1, "", "V", (Tile(19, 19, 2),), True))

    # No device selected yet (_P-646_R-1 == "255"): status pages are not enabled.
    unselected = Layout(_page_values("M-0083_A-018C-30-9DCB", device_choice="255"))
    assert [p.number for p in unselected.pages("V")] == [1]
    with pytest.raises(ValueError, match="not enabled"):
        unselected.changes(Page(0, "", "V", (Tile(19, 19, 2),), True))

    # Unknown negative page number and bool page number.
    enabled = Layout(
        _page_values("M-0083_A-018C-30-9DCB", device_choice="2", night="1")
    )
    with pytest.raises(ValueError, match="not enabled"):
        enabled.changes(Page(-2, "", "V", (), True))
    with pytest.raises(ValueError, match="Invalid page"):
        enabled.changes(Page(False, "", "V", ()))  # type: ignore[arg-type]


def test_missing_status_control_and_ambiguous_page_refs() -> None:
    values = _page_values(
        "M-0083_A-018C-30-9DCB", device_choice="2", include_status_control=False
    )
    with pytest.raises(ValueError, match="Missing status page control"):
        Layout(values).changes(Page(0, "", "V", (Tile(19, 19, 2),), True))

    duplicate = {
        "M-0083_A-018C-30-9DCB_MD-3_M-3_MI-1_P-152_R-1": "A",
        "M-0083_A-018C-30-9DCB_MD-3_M-3_MI-1_P-152_R-2": "B",
    }
    with pytest.raises(ValueError, match="Ambiguous"):
        Layout(duplicate)


def test_stored_out_of_bounds_status_tile_remains_readable_and_non_str_name_rejected() -> (
    None
):
    values = _page_values("M-0083_A-018C-23-81D7", device_choice="0", orientation="0")
    changes = Layout(values).changes(Page(0, "", "V", (Tile(19, 1200, 6),), True))
    flipped = {**values, **changes, "M-0083_A-018C-23-81D7_P-28_R-128": "1"}
    layout = Layout(flipped)
    assert layout.orientation == "H"
    day = next(p for p in layout.pages("H") if p.number == 0)
    assert day.tiles == (Tile(19, 1200, 6),)
    with pytest.raises(ValueError, match="Invalid page"):
        layout.changes(Page(1, None, "H", ()))  # type: ignore[arg-type]
