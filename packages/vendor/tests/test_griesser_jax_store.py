import base64

import pytest

from packages.vendor.tests.griesser_jax_support import CONFIG_FILE, fixture
from xknxeditor.vendor.griesser.jax import (
    Store,
    StoreItem,
    configuration,
    parse_store,
    serialize_store,
)

ZSTD = b"\x28\xb5\x2f\xfd\x20\x00"


def _container(*items: str) -> bytes:
    body = ["  <Items>", *items, "  </Items>"] if items else ["  <Items />"]
    return "\r\n".join(
        [
            '<?xml version="1.0"?>',
            '<EtsDataStoreItemContainer xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"'
            ' xmlns:xsd="http://www.w3.org/2001/XMLSchema">',
            *body,
            "</EtsDataStoreItemContainer>",
        ]
    ).encode()


def _item(identifier: str, counter: int, data: str) -> str:
    data_line = f"<Data>{data}</Data>" if data else "<Data />"
    return "\r\n".join(
        [
            "    <EtsDataStoreItem>",
            f"      <Identifier>{identifier}</Identifier>",
            f"      <ChangeIdentifier>{counter}</ChangeIdentifier>",
            f"      {data_line}",
            "    </EtsDataStoreItem>",
        ]
    )


def test_a_container_is_read_and_written_back_byte_for_byte():
    data = _container(
        _item("M-00EE-fref1", 3, base64.b64encode(b"<FunctionRef />").decode()),
        _item("A &amp; B", 255, ""),
    )
    store = parse_store(data)
    assert store.items == (
        StoreItem(
            identifier="M-00EE-fref1", change_identifier=3, data=b"<FunctionRef />"
        ),
        StoreItem(identifier="A & B", change_identifier=255, data=b""),
    )
    assert store.get("A & B") is store.items[1]
    assert store.get("missing") is None
    assert serialize_store(store) == data
    assert not data.endswith(b"\n")


def test_an_empty_container_and_items_without_identifier_or_data():
    assert serialize_store(Store()) == _container()
    assert parse_store(_container()) == Store()
    assert parse_store(b"<EtsDataStoreItemContainer />") == Store()
    item = StoreItem(identifier=None, change_identifier=0, data=None)
    written = serialize_store(Store((item,)))
    assert b"<Identifier" not in written
    assert b"<Data" not in written
    assert parse_store(written).items == (item,)
    assert item.text() == ""


def test_the_first_of_two_items_with_one_identifier_is_found():
    first = StoreItem(identifier="x", change_identifier=1, data=b"1")
    store = Store((first, StoreItem(identifier="x", change_identifier=2, data=b"2")))
    assert store.get("x") is first


def test_a_byte_order_mark_is_not_part_of_the_text():
    item = StoreItem(identifier="x", change_identifier=0, data=b"\xef\xbb\xbf<A />")
    assert item.text() == "<A />"


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"not xml", "Not a configuration store"),
        (
            b'<?xml version="1.0" encoding="x-unknown"?><A />',
            "Not a configuration store: unknown encoding",
        ),
        (b"<Other />", "root element Other"),
        (_container(_item("x", 1, "!!!")), "Unreadable store item"),
        (_container(_item("x", 256, "")), "out of range"),
        (_container(_item("x", -1, "")), "out of range"),
    ],
)
def test_other_data_is_refused(data: bytes, message: str):
    with pytest.raises(ValueError, match=message):
        parse_store(data)


def test_compressed_items_are_refused():
    item = StoreItem(identifier="M-00EE-func1", change_identifier=0, data=ZSTD)
    assert item.compressed
    with pytest.raises(ValueError, match=r"compressed \(zstd\)"):
        item.text()
    version = StoreItem(
        identifier="M-00EE-version1",
        change_identifier=0,
        data=b"<StorageVersion><Version>10</Version></StorageVersion>",
    )
    with pytest.raises(ValueError, match="zstd"):
        configuration(serialize_store(Store((version, item))))
    plain = StoreItem(identifier="x", change_identifier=0, data=b"<A />")
    assert not plain.compressed


def test_text_that_is_not_utf_8_is_refused():
    with pytest.raises(ValueError, match="not UTF-8"):
        StoreItem(identifier="x", change_identifier=0, data=b"\xff\xfe").text()


def test_the_project_s_container_is_written_back_byte_for_byte():
    data = fixture(CONFIG_FILE)
    store = parse_store(data)
    assert len(store.items) == 220
    assert serialize_store(store) == data
    assert not any(i.compressed for i in store.items)
