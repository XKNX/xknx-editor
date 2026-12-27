"""Deflated values are unpacked up to a size."""

import tracemalloc
import zlib

import pytest

from xknxeditor.prod.inflate import inflate


def _deflated(content: bytes) -> bytes:
    packer = zlib.compressobj(wbits=-15)
    return packer.compress(content) + packer.flush()


@pytest.mark.parametrize("content", [b"", b"a", bytes(1000)])
def test_the_content_up_to_the_limit(content: bytes) -> None:
    assert inflate(_deflated(content), 1000) == content
    # What follows the stream does not matter, as for zlib.decompress.
    assert inflate(_deflated(content) + b"more", 1000) == content


def test_more_than_the_limit_is_not_unpacked() -> None:
    data = _deflated(bytes(50_000_000))
    tracemalloc.start()
    try:
        with pytest.raises(zlib.error, match="more than 1000 bytes"):
            inflate(data, 1000)
        assert tracemalloc.get_traced_memory()[1] < 1_000_000
    finally:
        tracemalloc.stop()


@pytest.mark.parametrize("data", [b"", _deflated(b"content")[:-2], b"\xff\xff"])
def test_damaged_data_is_refused(data: bytes) -> None:
    with pytest.raises(zlib.error):
        inflate(data)
