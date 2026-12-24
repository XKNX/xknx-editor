"""An imported group address goes into the smallest folder that contains it, found without going
through all folders for each address."""

import random
from collections import Counter
from collections.abc import Callable
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from xknxeditor.proj import import_knxproj
from xknxeditor.proj.core.ga_export import import_ga_export
from xknxeditor.proj.core.group_range_search import GroupRangeSearch
from xknxeditor.proj.core.knxproj_export import export_knxproj
from xknxeditor.proj.db import make_engine, url_for
from xknxeditor.proj.models import GroupAddress, GroupRange


def _by_going_through_all(
    ranges: list[GroupRange], address: int, *, last_of_equal: bool
) -> GroupRange | None:
    """The search both imports used before."""
    best: GroupRange | None = None
    for gr in ranges:
        if gr.range_start <= address <= gr.range_end:
            size = gr.range_end - gr.range_start
            best_size = None if best is None else best.range_end - best.range_start
            if (
                best_size is None
                or size < best_size
                or (last_of_equal and size == best_size)
            ):
                best = gr
    return best


def _ranges(*spans: tuple[int, int]) -> list[GroupRange]:
    return [
        GroupRange(name=str(i), range_start=start, range_end=end)
        for i, (start, end) in enumerate(spans)
    ]


def _made_up_tree(rng: random.Random, highest: int) -> list[GroupRange]:
    """Folders in document order: nested, and also overlapping, of the same size, twice the same
    and (like a damaged file) ending before they start."""
    spans: list[tuple[int, int]] = []

    def add(low: int, high: int, depth: int) -> None:
        for _ in range(rng.randint(0, 4)):
            kind = rng.random()
            if kind < 0.15:
                start, end = low, high  # the same as its parent
            elif kind < 0.3 and spans:
                start, end = rng.choice(spans)
            elif kind < 0.45 and spans:  # as large as another one, somewhere else
                other = rng.choice(spans)
                start = rng.randint(1, highest)
                end = start + other[1] - other[0]
            elif kind < 0.5:
                start, end = rng.randint(2, highest), 1
            else:
                start, end = sorted((rng.randint(low, high), rng.randint(low, high)))
            spans.append((start, end))
            if depth < 3 and start <= end:
                add(start, end, depth + 1)

    add(1, highest, 0)
    return _ranges(*spans)


@pytest.mark.parametrize("last_of_equal", [False, True])
def test_the_same_folder_is_found_as_by_going_through_all(last_of_equal: bool) -> None:
    rng = random.Random(1032)
    outside = equal = 0
    for _ in range(400):
        highest = rng.choice((5, 30, 120))
        ranges = _made_up_tree(rng, highest)
        search = GroupRangeSearch(ranges, last_of_equal=last_of_equal)
        for address in range(-1, 2 * highest + 3):
            expected = _by_going_through_all(
                ranges, address, last_of_equal=last_of_equal
            )
            assert search.find(address) is expected
            outside += expected is None
            equal += expected is not _by_going_through_all(
                ranges, address, last_of_equal=not last_of_equal
            )
    # The made-up trees do hold the cases that matter.
    assert outside > 100
    assert equal > 100


def test_no_folder_is_found_without_folders() -> None:
    assert GroupRangeSearch([]).find(1) is None


def _folder(name: str, start: int, end: int, *content: str) -> str:
    return (
        f'<GroupRange Name="{name}" RangeStart="{start}" RangeEnd="{end}">'
        + "".join(content)
        + "</GroupRange>"
    )


def _addresses(style: str, *addresses: int) -> str:
    def text(address: int) -> str:
        if style == "three":
            return f"{address >> 11}/{address >> 8 & 7}/{address & 255}"
        if style == "two":
            return f"{address >> 11}/{address & 2047}"
        return str(address)

    return "".join(
        f'<GroupAddress Name="A{address}" Address="{text(address)}" />'
        for address in addresses
    )


def _file(tmp_path: Path, *content: str) -> Path:
    path = tmp_path / "addresses.xml"
    path.write_text(
        '<GroupAddress-Export xmlns="http://knx.org/xml/ga-export/01">'
        + "".join(content)
        + "</GroupAddress-Export>",
        encoding="utf-8",
    )
    return path


def _three_levels() -> list[str]:
    return [
        _folder(
            f"Main {main}",
            max(1, main << 11),
            (main << 11) + 2047,
            *(
                _folder(
                    f"Middle {main}/{middle}",
                    max(1, base := (main << 11) + (middle << 8)),
                    base + 255,
                    _addresses("three", base + 1, base + 7, base + 255),
                )
                for middle in range(3)
            ),
        )
        for main in range(4)
    ]


def _two_levels() -> list[str]:
    return [
        _folder(
            f"Main {main}",
            max(1, main << 11),
            (main << 11) + 2047,
            _addresses("two", *((main << 11) + sub for sub in (1, 300, 2047))),
        )
        for main in range(4)
    ]


def _free() -> list[str]:
    return [
        _folder(
            "House",
            1,
            1000,
            _folder(
                "Ground floor", 10, 99, _folder("Hall", 20, 29, _addresses("free", 25))
            ),
            _folder("Upper floor", 100, 199, _addresses("free", 100, 199)),
            _addresses("free", 1, 15, 500, 1000),
        ),
        _folder("Garden", 1001, 65535, _addresses("free", 1001, 40000, 65535)),
    ]


def _folders_of_addresses(path: Path) -> dict[int, str]:
    engine = make_engine(url_for(path))
    try:
        with Session(engine) as session:
            return {
                ga.address: ga.group_range.name for ga in session.query(GroupAddress)
            }
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        pytest.param(
            _three_levels,
            {
                (main << 11) + (middle << 8) + sub: f"Middle {main}/{middle}"
                for main in range(4)
                for middle in range(3)
                for sub in (1, 7, 255)
            },
            id="three levels",
        ),
        pytest.param(
            _two_levels,
            {
                (main << 11) + sub: f"Main {main}"
                for main in range(4)
                for sub in (1, 300, 2047)
            },
            id="two levels",
        ),
        pytest.param(
            _free,
            {
                1: "House",
                15: "Ground floor",
                25: "Hall",
                100: "Upper floor",
                199: "Upper floor",
                500: "House",
                1000: "House",
                1001: "Garden",
                40000: "Garden",
                65535: "Garden",
            },
            id="free",
        ),
    ],
)
def test_both_imports_put_each_address_into_its_folder(
    tmp_path: Path, content: Callable[[], list[str]], expected: dict[int, str]
) -> None:
    from_addresses = tmp_path / "from_addresses.xknx"
    import_ga_export(_file(tmp_path, *content()), from_addresses)
    assert _folders_of_addresses(from_addresses) == expected

    project = tmp_path / "project.knxproj"
    export_knxproj(from_addresses, project)
    from_project = tmp_path / "from_project.xknx"
    import_knxproj(project, from_project)
    assert _folders_of_addresses(from_project) == expected


def test_of_equal_folders_each_import_keeps_its_choice(tmp_path: Path) -> None:
    """An address file puts the address into the inner folder, a project into the outer one."""
    source = _file(
        tmp_path,
        _folder("Outer", 1, 2047, _folder("Inner", 1, 2047, _addresses("free", 5))),
    )
    from_addresses = tmp_path / "from_addresses.xknx"
    import_ga_export(source, from_addresses)
    assert _folders_of_addresses(from_addresses) == {5: "Inner"}

    project = tmp_path / "project.knxproj"
    export_knxproj(from_addresses, project)
    from_project = tmp_path / "from_project.xknx"
    import_knxproj(project, from_project)
    assert _folders_of_addresses(from_project) == {5: "Outer"}


def _looked_at(monkeypatch: pytest.MonkeyPatch, action: Callable[[], object]) -> int:
    """How often ``action`` reads where a folder starts."""
    read: Counter[str] = Counter()

    def counting(self: GroupRange, name: str) -> object:
        read[name] += 1
        return object.__getattribute__(self, name)

    with monkeypatch.context() as patch:
        patch.setattr(GroupRange, "__getattribute__", counting, raising=False)
        action()
    return read["range_start"]


def test_more_addresses_do_not_look_at_more_folders(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folders = 64

    def looked_at(addresses: int) -> tuple[int, int]:
        source = _file(
            tmp_path,
            *(
                _folder(
                    f"Folder {i}",
                    1 + i * 100,
                    100 + i * 100,
                    _addresses("free", *(1 + i * 100 + n for n in range(addresses))),
                )
                for i in range(folders)
            ),
        )
        first = tmp_path / f"first{addresses}.xknx"
        project = tmp_path / f"project{addresses}.knxproj"
        by_file = _looked_at(monkeypatch, lambda: import_ga_export(source, first))
        export_knxproj(first, project)
        second = tmp_path / f"second{addresses}.xknx"
        by_project = _looked_at(monkeypatch, lambda: import_knxproj(project, second))
        assert len(_folders_of_addresses(second)) == folders * addresses
        return by_file, by_project

    few = looked_at(1)
    assert all(few)  # the count does see the folders
    assert looked_at(5) == few
    assert max(few) <= 3 * folders
