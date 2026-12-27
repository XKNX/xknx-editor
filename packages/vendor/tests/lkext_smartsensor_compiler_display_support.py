from collections.abc import Mapping, Sequence

from xknxeditor.vendor.lkext import Record, RecordType
from xknxeditor.vendor.lkext.x19 import CompilerOutput, parse_hex

T = RecordType
SYS, UNIT, DISPLAY, MORE, LEVEL0, CALLS, SCENES = 1, 2, 3, 4, 5, 7, 8
OUTPUT = 100  # the records continuing the scene function: name and texts of each output
CHARSET = bytes(range(256)) * 8


def rec(
    handle: int,
    record_type: int,
    parent: int = 0,
    *,
    next: int = 0,
    params: Mapping[int, int] | None = None,
    bools: tuple[int, ...] = (),
    strings: Mapping[int, str] | None = None,
) -> Record:
    """A record; ``params`` and ``strings`` by column number (4 is Param4), ``bools`` the
    true columns."""
    values = [0] * 19
    for column, value in (params or {}).items():
        values[column - 1] = value
    texts = [""] * 5
    for column, text in (strings or {}).items():
        texts[column - 1] = text
    flags = tuple(column in bools for column in range(1, 11))
    return Record(
        handle,
        "",
        int(record_type),
        parent,
        1,
        next,
        tuple(values),
        flags,
        tuple(texts),
    )


def outputs(*kinds: tuple[int, int]) -> list[Record]:
    """The scene function's outputs: data type and value type of the first ones, switch
    outputs after them; output ``j`` is named ``Outj`` / ``outj``."""
    kinds = kinds + ((1, 0),) * (12 - len(kinds))
    records: list[Record] = []
    for index, (data_type, value_type) in enumerate(kinds):
        name = OUTPUT + 2 * index
        last = index == len(kinds) - 1
        records += [
            rec(
                name,
                T.CONTINUATION,
                next=name + 1,
                params={4: data_type, 5: value_type},
                strings={2: f"Out{index}", 3: f"out{index}"},
            ),
            rec(name + 1, T.CONTINUATION, next=0 if last else name + 2),
        ]
    return records


def unit(
    *extra: Record,
    replace: Mapping[int, Record | None] | None = None,
    scene_outputs: Sequence[Record] | None = None,
) -> list[Record]:
    """A display unit with the records its blocks need; ``replace`` swaps (or with None drops)
    records by handle."""
    base = [
        rec(SYS, T.SYSTEM),
        rec(UNIT, T.ROOM_CONTROL_UNIT, SYS),
        rec(DISPLAY, T.DISPLAY, UNIT, next=MORE),
        rec(MORE, T.CONTINUATION, DISPLAY),
        rec(LEVEL0, T.DISPLAY_LEVEL_0, DISPLAY),
        rec(CALLS, T.CALL_SYSTEM, UNIT),
        rec(SCENES, T.SCENE_FUNCTION, UNIT, next=OUTPUT),
    ]
    changes = replace or {}
    kept = [changes.get(r.handle, r) for r in base]
    chain = outputs() if scene_outputs is None else scene_outputs
    return [r for r in kept if r is not None] + list(chain) + list(extra)


def flash(output: CompilerOutput, start: int, length: int) -> bytes:
    data = parse_hex(output.section("UserSoftwareRBG"))
    return bytes(data[start + i] for i in range(length))
