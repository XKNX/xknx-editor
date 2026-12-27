"""File versions of baggage files (installer packages, programs) and the runtime's sort."""

from __future__ import annotations

import random
import struct
from collections.abc import Callable

import pytest

from packages.prod.tests.vd.coverage_files_support import msi
from xknxeditor.prod.vd import netsort
from xknxeditor.prod.vd.msi import cabinets, product_version
from xknxeditor.prod.vd.netsort import list_sort
from xknxeditor.prod.vd.pefile import file_version, pe_version


def test_installer_product_version() -> None:
    assert (
        product_version(msi({"ProductName": "Plugin", "ProductVersion": "2.1.7"}))
        == "2.1.7"
    )
    assert product_version(msi({"ProductVersion": "1.0"}, long_refs=True)) == "1.0"
    assert product_version(msi({"ProductVersion": "4.5.6.7"}, difat=True)) == "4.5.6.7"
    # string data beyond the mini stream cutoff; the entry form of strings over 64 KB
    assert product_version(msi({"ProductVersion": "3.3"}, padding=5000)) == "3.3"
    assert product_version(msi({"ProductVersion": "9.9"}, long_strings=True)) == "9.9"
    # texts in the package's code page
    assert (
        product_version(msi({"ProductVersion": "Версия 1"}, codepage=1251))
        == "Версия 1"
    )
    assert product_version(msi({"Manufacturer": "x"})) is None


def test_installer_cabinets() -> None:
    small = b"MSCF" + bytes(range(200))
    big = b"MSCF" + bytes(range(256)) * 20
    package = msi(
        {"ProductVersion": "1.0"},
        extra=(("!Small", small), ("!Readme", b"text"), ("!Big", big)),
    )
    assert cabinets(package) == [small, big]
    assert product_version(package) == "1.0"
    assert cabinets(msi({"ProductVersion": "1.0"})) == []
    with pytest.raises(ValueError, match="not a compound file"):
        cabinets(b"not an installer package")
    with pytest.raises(ValueError, match="damaged"):
        cabinets(package[:600])


def test_installer_errors() -> None:
    assert product_version(b"not an installer package") is None
    damaged = bytearray(msi({"ProductVersion": "1.0"}))
    damaged[0x30:0x34] = struct.pack("<I", 40)  # directory sector beyond the file
    assert product_version(bytes(damaged)) is None
    assert product_version(msi({"ProductVersion": "1.0"})[:600]) is None


def test_file_version_of_an_installer_package() -> None:
    assert file_version("Setup.MSI", msi({"ProductVersion": "2.1"})) == "2.1.0.0"
    assert file_version("setup.msi", msi({"ProductVersion": "1.2.3.4.5"})) == "1.2.3.4"
    assert file_version("setup.msi", msi({"ProductName": "x"})) is None
    # only installer packages are read as such
    assert file_version("setup.bin", msi({"ProductVersion": "2.1"})) is None


def test_program_without_version_resource() -> None:
    assert pe_version(b"MZ" + bytes(200)) is None
    info = "VS_VERSION_INFO".encode("utf-16-le")
    # the fixed file info must follow the resource name closely
    far = b"MZ" + info + bytes(100) + b"\xbd\x04\xef\xfe" + bytes(16)
    assert pe_version(far) is None
    assert pe_version(b"MZ" + info + bytes(20)) is None


def _killer(n: int) -> list[int]:
    """An input that drives the depth limited quicksort into its worst case (an adversary
    that fixes values only when compared)."""
    gas = n
    values = [gas] * n
    solid = 0
    candidate = 0

    def compare(x: int, y: int) -> int:
        nonlocal solid, candidate
        if values[x] == gas and values[y] == gas:
            if x == candidate:
                values[x] = solid
            else:
                values[y] = solid
            solid += 1
        if values[x] == gas:
            candidate = x
        elif values[y] == gas:
            candidate = y
        return (values[x] > values[y]) - (values[y] > values[x])

    list_sort(list(range(n)), compare)
    return values


def test_list_sort_falls_back_to_heapsort(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[int] = []
    original = netsort._heapsort  # pyright: ignore[reportPrivateUsage]

    def counting(
        a: list[int], lo: int, hi: int, cmp: Callable[[int, int], int]
    ) -> None:
        calls.append(hi - lo + 1)
        original(a, lo, hi, cmp)

    monkeypatch.setattr(netsort, "_heapsort", counting)
    values = _killer(400)
    list_sort(values, lambda a, b: (a > b) - (a < b))
    assert values == sorted(values)
    assert calls  # the recursion depth ran out
    for _ in range(3):
        items = [random.Random(7).randrange(1000) for _ in range(500)]
        expected = sorted(items)
        list_sort(items, lambda a, b: (a > b) - (a < b))
        assert items == expected


def test_list_sort_small_lists() -> None:
    empty: list[int] = []
    list_sort(empty, lambda a, b: a - b)
    assert empty == []
    one = [5]
    list_sort(one, lambda a, b: a - b)
    assert one == [5]
