"""Pure tests for the device-vs-device diff (:mod:`device_diff.diff_devices`)."""

from __future__ import annotations

from xknxeditor.app.plugins.project.device_diff import (
    CoCell,
    DeviceSnapshot,
    ParamCell,
    diff_devices,
    walk_parameters,
)
from xknxeditor.prod.parser_v2.ui import UiNode, UiParameter, UiParameterBlock, UiTab
from xknxeditor.prod.parser_v2.ui.parameter import TextWidget


def _snap(
    *,
    header: dict[str, str] | None = None,
    params: dict[str, ParamCell] | None = None,
    cos: dict[str, CoCell] | None = None,
) -> DeviceSnapshot:
    return DeviceSnapshot(
        header=header or {"Name": "Dev", "Application": "App (1.0)"},
        parameters=params or {},
        com_objects=cos or {},
    )


def _kinds(rows) -> dict[str, str]:  # type: ignore[no-untyped-def]
    return {r.key: r.kind for r in rows}


def test_identical_devices_are_all_same() -> None:
    params = {"P-1_R-1": ParamCell("Delay", "5")}
    cos = {"O-1_R-1": CoCell("Switch", "1.001", "C - W T -", "Low", (("1/1/1", True),))}
    a = _snap(params=params, cos=cos)
    b = _snap(params=dict(params), cos=dict(cos))
    result = diff_devices(a, b)
    assert result.difference_count == 0
    assert all(r.kind == "same" for s in result.sections for r in s)


def test_changed_parameter_reports_both_values() -> None:
    a = _snap(params={"P-1_R-1": ParamCell("Delay", "5")})
    b = _snap(params={"P-1_R-1": ParamCell("Delay", "10")})
    (row,) = diff_devices(a, b).parameters
    assert row.kind == "changed"
    assert row.label == "Delay"
    assert (row.a, row.b) == ("5", "10")


def test_parameter_only_on_one_side_is_added_or_removed() -> None:
    a = _snap(params={"P-1_R-1": ParamCell("Only A", "1")})
    b = _snap(params={"P-2_R-1": ParamCell("Only B", "2")})
    kinds = _kinds(diff_devices(a, b).parameters)
    assert kinds == {"P-1_R-1": "removed", "P-2_R-1": "added"}


def test_com_object_flag_and_dpt_changes_are_changed() -> None:
    a = _snap(
        cos={
            "O-1_R-1": CoCell("Switch", "1.001", "C - W T -", "Low", (("1/1/1", True),))
        }
    )
    b = _snap(
        cos={
            "O-1_R-1": CoCell("Switch", "1.002", "C R W T -", "Low", (("1/1/1", True),))
        }
    )
    (row,) = diff_devices(a, b).com_objects
    assert row.kind == "changed"
    assert "1.001" in row.a and "1.002" in row.b
    assert "C - W" in row.a and "C R W" in row.b


def test_different_applications_fall_out_as_added_removed() -> None:
    a = _snap(params={"A-1_P-1_R-1": ParamCell("x", "1")})
    b = _snap(params={"A-2_P-1_R-1": ParamCell("y", "1")})
    kinds = _kinds(diff_devices(a, b).parameters)
    assert set(kinds.values()) == {"added", "removed"}


def test_equal_value_with_different_label_is_not_a_difference() -> None:
    # Same parameter (same key) and same value, but the label carries a per-device channel name
    # ("Kuechengang" vs "Arbeit"). That is NOT a difference — the value is equal.
    a = _snap(params={"P-1_R-1": ParamCell("Kuechengang > Scenes", "0")})
    b = _snap(params={"P-1_R-1": ParamCell("Arbeit > Scenes", "0")})
    (row,) = diff_devices(a, b).parameters
    assert row.kind == "same"


def test_room_mapped_link_differs_only_in_address() -> None:
    # Two mirror devices: the SAME object, same flags/dpt, each linked sending — only the room GA
    # differs (2/1/27 vs 2/1/38). The diff flags it changed (the GA target differs); the structured
    # links let a consumer see the structure is identical and only the address differs.
    a = _snap(
        cos={"O-1_R-1": CoCell("S", "1.001", "C - W T -", "Low", (("2/1/27", True),))}
    )
    b = _snap(
        cos={"O-1_R-1": CoCell("S", "1.001", "C - W T -", "Low", (("2/1/38", True),))}
    )
    (row,) = diff_devices(a, b).com_objects
    assert row.kind == "changed"
    assert a.com_objects["O-1_R-1"].links == (("2/1/27", True),)
    assert b.com_objects["O-1_R-1"].links == (("2/1/38", True),)


def test_header_difference_is_counted() -> None:
    a = _snap(header={"Name": "A", "Application": "App (1.0)"})
    b = _snap(header={"Name": "B", "Application": "App (1.0)"})
    result = diff_devices(a, b)
    kinds = _kinds(result.header)
    assert kinds["Name"] == "changed"
    assert kinds["Application"] == "same"
    assert result.difference_count == 1


def _level(ref_id: str = "P-1_R-1") -> UiParameter:
    return UiParameter(ref_id=ref_id, label="Level", value="", widget=TextWidget())


def _channel(module: str, text: str = "Channel") -> UiTab:
    """A channel of the module instance ``module`` with one page, named as the channel is."""
    page = UiParameterBlock(id=f"{module}_PB-1", text=text, children=(_level(),))
    return UiTab(id=f"{module}_CH-1", text=text, children=(page,))


def _sections(*nodes: UiNode, once: bool = False) -> list[str]:
    return [" > ".join(path) for _, path in walk_parameters(nodes, [], once=once)]


def test_the_instances_of_a_module_are_named_as_on_the_parameter_page() -> None:
    channels = [_channel(f"A_MD-1_M-1_MI-{n}") for n in (1, 2, 16)]
    assert _sections(*channels) == [
        "Channel 1 > Channel",
        "Channel 2 > Channel",
        "Channel 16 > Channel",
    ]


def test_separate_modules_of_one_name_are_told_apart() -> None:
    """Each module counts its instances from 1."""
    channels = [_channel(f"A_MD-1_M-{n}_MI-1") for n in (1, 4)]
    assert _sections(*channels, _channel("A_MD-1_M-4_MI-2")) == [
        "Channel 1 (1) > Channel",
        "Channel 1 (2) > Channel",
        "Channel 2 > Channel",
    ]


def test_the_submodules_of_one_module_instance_are_told_apart() -> None:
    inner = [_channel(f"A_MD-1_M-1_MI-3_SM-1_M-1_MI-3-{n}") for n in (1, 2)]
    assert _sections(*inner) == [
        "Channel 3 (1) > Channel",
        "Channel 3 (2) > Channel",
    ]


def test_the_blocks_of_one_module_instance_have_one_name() -> None:
    blocks = [
        UiParameterBlock(
            id=f"A_MD-1_M-{module}_MI-1_PB-{n}", text="Page", children=(_level(),)
        )
        for module in (1, 2)
        for n in (1, 2)
    ]
    assert _sections(*blocks) == [
        "Page 1 (1)",
        "Page 1 (1)",
        "Page 1 (2)",
        "Page 1 (2)",
    ]


def test_names_that_do_not_repeat_stay() -> None:
    nodes = (
        _channel("A_MD-1_M-1_MI-1", " Channel A "),
        _channel("A_MD-1_M-2_MI-1", "Channel B"),
        # Without a name, and blocks of the application itself that share one.
        UiParameterBlock(id="A_PB-7", children=(_level(),)),
        UiParameterBlock(id="A_PB-8", text="Times", children=(_level(),)),
        UiParameterBlock(id="A_PB-9", name="Times", children=(_level(),)),
    )
    assert _sections(*nodes) == [
        "Channel A > Channel A",
        "Channel B > Channel B",
        "",
        "Times",
        "Times",
    ]


def test_a_page_named_as_its_channel_can_be_told_once() -> None:
    channels = [_channel(f"A_MD-1_M-1_MI-{n}") for n in (1, 2)]
    assert _sections(*channels, once=True) == ["Channel 1", "Channel 2"]
    assert _sections(_channel("A", "Channel A"), once=True) == ["Channel A"]
    # A number that only the inner block has stays.
    outer = UiTab(id="A_CH-1", text="Channel", children=tuple(channels))
    assert _sections(outer, once=True) == [
        "Channel > Channel 1",
        "Channel > Channel 2",
    ]
