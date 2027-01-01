"""The direction of a group object by its flags."""

from __future__ import annotations

from itertools import product

import pytest

from xknxeditor.app.device import ComObjectFlags, ObjectDirection, object_direction


@pytest.mark.parametrize("flags", list(product((False, True), repeat=6)))
def test_every_combination_of_flags(flags: tuple[bool, ...]) -> None:
    communication, read, write, transmit, update, read_on_init = flags
    direction = object_direction(
        ComObjectFlags(communication, read, write, transmit, update, read_on_init)
    )
    if not communication:
        assert direction is ObjectDirection.NONE
        return
    assert (
        direction
        is {
            (False, False): ObjectDirection.NONE,
            (False, True): ObjectDirection.INPUT,
            (True, False): ObjectDirection.OUTPUT,
            (True, True): ObjectDirection.INPUT_OUTPUT,
        }[transmit or read, write or update]
    )


def test_the_names_over_mcp() -> None:
    assert [direction.value for direction in ObjectDirection] == [
        "input",
        "output",
        "input_output",
        "none",
    ]


def test_locked_flags_count_as_the_others() -> None:
    flags = ComObjectFlags.default_output()
    flags.read_locked = flags.transmit_locked = flags.write_locked = True
    assert object_direction(flags) is ObjectDirection.OUTPUT
