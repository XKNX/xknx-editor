"""The data-block linker of the LkExt plug-ins: placement and S19 / Intel HEX output.

The expected records are written out from the record format (length, address, data,
checksum), not produced by the code under test.
"""

import pytest

from xknxeditor.vendor.lkext.asm import Assembler, AssemblerError, MemoryClass

S0 = "S00600004844521B"
S9 = "S9030000FC"
INTEL_END = ":00000001FF"


def test_words_follow_the_block_byte_order() -> None:
    assembler = Assembler()
    little = assembler.new_block("Little", MemoryClass("A", 0, 0xFF))
    big = assembler.new_block("Big", MemoryClass("B", 0, 0xFF), big_endian=True)
    for block in (little, big):
        block.add_byte(0x1FF)
        block.add_word(0x1234)
        block.add_dword(0x89ABCDEF)
    assert little.data == bytes.fromhex("FF 3412 EFCDAB89")
    assert big.data == bytes.fromhex("FF 1234 89ABCDEF")


def test_link_places_classes_from_their_start_with_even_addresses() -> None:
    assembler = Assembler()
    first, second = (
        MemoryClass("First", 0x101, 0x1FF),
        MemoryClass("Second", 0x300, 0x3FF),
    )
    a = assembler.new_block("A", first)
    b = assembler.new_block("B", second)
    c = assembler.new_block("C", first)
    empty = assembler.new_block("Empty", first)
    d = assembler.new_block("D", first)
    a.add(b"\x01\x02\x03")
    b.add(b"\x04")
    c.add(b"\x05")
    d.add(b"\x06")
    assembler.link()
    # The first block starts at an odd class start; the address after a block is rounded up
    # to even, and an empty block takes no space.
    assert (a.origin, c.origin, empty.origin, d.origin) == (0x101, 0x104, 0x106, 0x106)
    assert b.origin == 0x300


def test_s19_writes_16_bytes_per_record_from_each_block_start() -> None:
    assembler = Assembler()
    memory = MemoryClass("Table", 0x116, 0x1FA)
    block = assembler.new_block("Table", memory)
    block.add(bytes(range(1, 19)))
    second = assembler.new_block("Second", memory)
    second.add(b"\x01\x02")
    assembler.link()
    assert assembler.make_s19() == (
        S0,
        "S1130116" + bytes(range(1, 17)).hex().upper() + "4D",
        "S10501261112B0",
        "S10501280102CE",
        S9,
    )


def test_s19_of_the_linker_example() -> None:
    assembler = Assembler()
    assembler.new_block("Block", MemoryClass("Block", 0x116, 0x116 + 1)).add(
        b"\x01\x02"
    )
    assembler.link()
    assert assembler.make_s19() == (S0, "S10501160102E0", S9)


def test_s19_rejects_a_block_ending_at_0xffff() -> None:
    assembler = Assembler()
    fits = assembler.new_block("Fits", MemoryClass("Top", 0xFFF0, 0xFFFF))
    fits.add(bytes(15))
    assembler.link()
    assert assembler.make_s19()[1].startswith("S112FFF0")
    fits.add(b"\x00")
    with pytest.raises(AssemblerError) as error:
        assembler.make_s19()
    assert error.value.vendor_text == (
        "MakeS19: BlockLauf->dwOrg + BlockLauf->dwSize > 0xFFFF"
    )


def test_intel_hex_records_and_segments() -> None:
    assembler = Assembler()
    low = assembler.new_block("Low", MemoryClass("Low", 0x0116, 0x01FF))
    high = assembler.new_block("High", MemoryClass("High", 0xFFF8, 0x1FFFF))
    back = assembler.new_block("Back", MemoryClass("Back", 0x0200, 0x02FF))
    low.add(b"\x01\x02")
    high.add(bytes(range(0x18)))
    back.add(b"\xaa")
    assembler.link()
    assert assembler.make_intel_hex() == (
        # No segment record below 0x10000; a chunk crossing 0x10000 is not split.
        ":020116000102E4",
        ":10FFF800" + bytes(range(16)).hex().upper() + "81",
        ":020000021000EC",
        ":08000800101112131415161754",
        # Leaving the segment downwards selects segment 0 again.
        ":020000020000FC",
        ":01020000AA53",
        INTEL_END,
    )


def test_intel_hex_of_an_empty_assembler() -> None:
    assembler = Assembler()
    assembler.new_block("Empty", MemoryClass("Empty", 0x10000, 0x1FFFF))
    assembler.link()
    assert assembler.make_intel_hex() == (INTEL_END,)


def test_intel_hex_rejects_addresses_above_one_megabyte() -> None:
    assembler = Assembler()
    block = assembler.new_block("Far", MemoryClass("Far", 0xFFFF0, 0x10000F))
    block.add(bytes(16))
    assembler.link()
    with pytest.raises(AssemblerError, match="outside"):
        assembler.make_intel_hex()


def test_a_class_overflow_names_the_block() -> None:
    assembler = Assembler()
    memory = MemoryClass("Small", 0x10, 0x12)
    first = assembler.new_block("First", memory)
    second = assembler.new_block("Second", memory)
    first.add(b"\x00\x00")
    with pytest.raises(AssemblerError) as error:
        second.add_word(0)
    assert error.value.vendor_text == "Block: 'Second'"
    # The bytes are counted and kept as the original does.
    assert memory.used == 4
    assert second.data == b"\x00\x00"
