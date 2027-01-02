"""Extended Copy (#447): how numbers and names are given out, and how the options are kept,
without a project."""

from __future__ import annotations

import pytest

from xknxeditor.app.plugins.project.extended_copy import (
    AddressOption,
    AddressStrategy,
    CopyOptionsError,
    ExtendedCopyOptions,
    Extension,
    General,
    Numbering,
    PageOptions,
    RenameOptions,
    Renamer,
    Renaming,
    Taken,
    copy_options_error_text,
    counter_text,
)


def _numbers(strategy: AddressStrategy, *parts: int) -> list[Taken | None]:
    return [strategy.take(f"source{i}", part) for i, part in enumerate(parts)]


def test_fill_up_takes_the_lowest_free_then_the_next_free_one() -> None:
    strategy = AddressStrategy(AddressOption.FILL_UP, 0, 0, 7, [0, 2, 3])
    assert _numbers(strategy, 5, 5, 5) == [Taken(1), Taken(4), Taken(5)]


def test_fill_up_wraps_to_the_start_past_the_end() -> None:
    strategy = AddressStrategy(AddressOption.FILL_UP, 0, 0, 3, [1, 2])
    strategy.take("a", 0)  # 0
    assert strategy.take("b", 0) == Taken(3)
    assert strategy.take("c", 0) is None


def test_append_starts_after_the_highest_used_and_falls_back_to_the_first_free() -> (
    None
):
    strategy = AddressStrategy(AddressOption.APPEND, 0, 0, 7, [1, 5])
    assert _numbers(strategy, 0, 0, 0) == [
        Taken(6),
        Taken(7),
        Taken(0, fallback=True),
    ]


def test_start_with_takes_the_first_free_from_the_value() -> None:
    strategy = AddressStrategy(AddressOption.START_WITH, 3, 0, 7, [3, 4])
    assert _numbers(strategy, 0, 0) == [Taken(5), Taken(6)]
    # Nothing free from the value on: the first free one.
    full = AddressStrategy(AddressOption.START_WITH, 6, 0, 7, [6, 7])
    assert full.take("a", 0) == Taken(0, fallback=True)


def test_start_with_and_reuse_takes_existing_groups_over() -> None:
    strategy = AddressStrategy(AddressOption.START_WITH, 2, 0, 7, [2], reuse=True)
    assert _numbers(strategy, 0, 0) == [Taken(2, reused=True), Taken(3)]


def test_fixed_takes_the_value_then_the_first_free_after_it() -> None:
    strategy = AddressStrategy(AddressOption.FIXED, 4, 0, 7, [5])
    assert _numbers(strategy, 0, 0) == [Taken(4), Taken(6, fallback=True)]


def test_fixed_and_reuse_puts_every_copy_into_that_group() -> None:
    strategy = AddressStrategy(AddressOption.FIXED, 4, 0, 7, [4], reuse=True)
    assert _numbers(strategy, 0, 0) == [Taken(4, reused=True), Taken(4, reused=True)]


def test_offset_adds_the_value_to_what_the_source_got_before() -> None:
    strategy = AddressStrategy(AddressOption.OFFSET, 2, 0, 31, [3])
    # Copy 1: the source's 3 + 2, copy 2: 5 + 2, copy 3: 7 + 2.
    assert [strategy.take("main", 3) for _ in range(3)] == [
        Taken(5),
        Taken(7),
        Taken(9),
    ]


def test_offset_falls_back_to_the_first_free_and_goes_on_from_there() -> None:
    strategy = AddressStrategy(AddressOption.OFFSET, 1, 0, 7, [0, 1, 4])
    # 3 + 1 = 4 is taken: the first free (2); the next copy goes on from 2 + 1.
    assert [strategy.take("g", 3) for _ in range(2)] == [
        Taken(2, fallback=True),
        Taken(3),
    ]
    # Outside the group: the first free one.
    out = AddressStrategy(AddressOption.OFFSET, -5, 0, 7, [])
    assert out.take("g", 2) == Taken(0, fallback=True)


def test_offset_zero_is_the_first_free_number_beside_the_source() -> None:
    strategy = AddressStrategy(AddressOption.OFFSET, 0, 1, 255, [1, 10])
    assert [strategy.take("device", 10) for _ in range(2)] == [
        Taken(2, fallback=True),
        Taken(3, fallback=True),
    ]


def test_offset_and_reuse_takes_the_taken_group_over() -> None:
    strategy = AddressStrategy(AddressOption.OFFSET, 0, 0, 31, [3], reuse=True)
    assert strategy.take("main", 3) == Taken(3, reused=True)


def test_a_full_group_gives_nothing() -> None:
    strategy = AddressStrategy(AddressOption.OFFSET, 0, 0, 1, [0, 1])
    assert strategy.room() == 0
    assert strategy.take("x", 0) is None


def test_counters() -> None:
    assert [counter_text(Numbering.NUMERIC, "", i) for i in range(3)] == [
        "1",
        "2",
        "3",
    ]
    assert counter_text(Numbering.NUMERIC, "7", 1) == "8"
    assert counter_text(Numbering.NUMERIC, "x", 0) == "1"
    assert counter_text(Numbering.NUMERIC_DOT, "1", 1) == "2."
    assert counter_text(Numbering.ALPHABETICAL, "", 0) == "A"
    assert counter_text(Numbering.ALPHABETICAL, "Y", 1) == "Z"
    assert counter_text(Numbering.ALPHABETICAL, "Y", 2) == "AA"
    assert counter_text(Numbering.ALPHABETICAL, "z", 1) == "aa"
    assert counter_text(Numbering.ALPHABETICAL, "z", 2) == "bb"
    assert counter_text(Numbering.ALPHABETICAL, "7", 0) == "A"


def test_plain_replacement_is_case_sensitive_and_replaces_every_occurrence() -> None:
    renamer = Renamer(RenameOptions(Renaming.REPLACE, "DA3", "DA4"))
    assert renamer.name("DA3 da3 DA3") == "DA4 da3 DA4"


def test_regular_expression_replacement_uses_dollar_groups() -> None:
    renamer = Renamer(RenameOptions(Renaming.REGEX, r"Room (\d+)", r"Room $1b \$$"))
    assert renamer.name("Room 12 light") == r"Room 12b \$ light"
    named = Renamer(RenameOptions(Renaming.REGEX, r"(?<floor>\d)F", "${floor}. floor"))
    assert named.name("2F hall") == "2. floor hall"
    whole = Renamer(RenameOptions(Renaming.REGEX, "Light", "[$&]"))
    assert whole.name("Light 1") == "[Light] 1"


def test_a_broken_regular_expression_is_refused() -> None:
    with pytest.raises(CopyOptionsError) as caught:
        Renamer(RenameOptions(Renaming.REGEX, "(", ""))
    assert caught.value.reason == "regex"
    assert copy_options_error_text(caught.value).startswith(
        "Invalid regular expression"
    )


def test_prefix_and_suffix() -> None:
    text = Renamer(RenameOptions(extension=Extension.PREFIX, text="New "))
    assert text.name("Light") == "New Light"
    suffix = Renamer(
        RenameOptions(
            extension=Extension.SUFFIX,
            automatic=True,
            numbering=Numbering.NUMERIC,
            start_value="5",
        )
    )
    # No separator is added.
    assert [suffix.name("Light", i) for i in range(2)] == ["Light5", "Light6"]


def test_names_are_cut_to_255_characters() -> None:
    renamer = Renamer(RenameOptions(extension=Extension.SUFFIX, text="x" * 10))
    assert len(renamer.name("a" * 250)) == 255
    assert renamer.description("a" * 250) == "a" * 250 + "x" * 10


def test_options_round_trip_and_defaults() -> None:
    options = ExtendedCopyOptions()
    assert options.associations is General.KEEP
    assert options.keep_central
    assert options.group_addresses.address is AddressOption.OFFSET
    assert options.group_addresses.value == 0
    assert options.group_addresses.rename.restart
    changed = ExtendedCopyOptions(
        count=3,
        associations=General.CREATE,
        main_groups=PageOptions(General.CREATE, AddressOption.FIXED, 4, reuse=True),
        group_addresses=PageOptions(
            General.CREATE,
            AddressOption.START_WITH,
            9,
            rename=RenameOptions(Renaming.REGEX, "a", "b", Extension.PREFIX),
        ),
    )
    assert ExtendedCopyOptions.from_dict(changed.to_dict()) == changed
    remembered = changed.remembered()
    assert "count" not in remembered and "target_id" not in remembered
    assert ExtendedCopyOptions.from_dict(remembered) == ExtendedCopyOptions(
        associations=General.CREATE,
        main_groups=changed.main_groups,
        group_addresses=changed.group_addresses,
    )


@pytest.mark.parametrize(
    "data",
    [
        {"associations": "nothing"},
        {"keep_central": "yes"},
        {"count": "2"},
        {"main_groups": {"address": "sideways"}},
        {"group_addresses": {"colour": 1}},
        {"devices": []},
    ],
)
def test_bad_option_values_are_refused(data: dict[str, object]) -> None:
    with pytest.raises(CopyOptionsError):
        ExtendedCopyOptions.from_dict(data)


@pytest.mark.parametrize(
    "options",
    [
        ExtendedCopyOptions(count=0),
        ExtendedCopyOptions(count=1000),
        ExtendedCopyOptions(group_addresses=PageOptions(address=AddressOption.FIXED)),
        ExtendedCopyOptions(devices=PageOptions(address=AddressOption.FIXED)),
        ExtendedCopyOptions(main_groups=PageOptions(General.LOSE)),
    ],
)
def test_options_a_page_does_not_offer_are_refused(
    options: ExtendedCopyOptions,
) -> None:
    with pytest.raises(CopyOptionsError):
        options.validated()
