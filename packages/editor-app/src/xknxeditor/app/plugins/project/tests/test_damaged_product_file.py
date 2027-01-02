"""A product file of the catalog that cannot be read whole adds nothing to an export."""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest

from xknxeditor.app.plugins.project.knxproj_manufacturer import (
    ProductSource,
    read_manufacturer_bundle,
)
from xknxeditor.proj.core.manufacturer_xml import DeviceProduct

_MID = "M-0001"
_NS = "http://knx.org/xml/project/20"


def _hardware(name: str) -> str:
    return (
        f'<KNX xmlns="{_NS}"><ManufacturerData><Manufacturer RefId="{_MID}"><Hardware>'
        f'<Hardware Id="{_MID}_H-{name}"/></Hardware></Manufacturer></ManufacturerData></KNX>'
    )


def _product_file(path: Path, name: str) -> None:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("knx_master.xml", f'<KNX xmlns="{_NS}"><!--{name}--></KNX>')
        archive.writestr(f"{_MID}/Hardware.xml", _hardware(name))
        archive.writestr(f"{_MID}/{_MID}_A-{name}.xml", f"<KNX>{name * 500}</KNX>")


def _break_last(path: Path, how: str) -> None:
    """Damage the last member: its content, or the way it is packed."""
    with zipfile.ZipFile(path) as archive:
        info = archive.infolist()[-1]
    data = bytearray(path.read_bytes())
    start = info.header_offset + 30 + len(info.filename)
    if how == "content":
        data[start : start + info.compress_size] = b"\xff" * info.compress_size
    else:
        directory = data.rindex(b"PK\x01\x02")
        data[info.header_offset + 8] = data[directory + 10] = 99
    path.write_bytes(data)


@pytest.mark.parametrize("how", ["content", "method"])
def test_nothing_of_it_is_taken_and_it_is_named(tmp_path: Path, how: str) -> None:
    good, bad = tmp_path / "good.knxprod", tmp_path / "bad.knxprod"
    _product_file(good, "a")
    _product_file(bad, "b")
    _break_last(bad, how)
    bundle = read_manufacturer_bundle({str(good): {_MID}, str(bad): {"M-0001"}})
    alone = read_manufacturer_bundle({str(good): {_MID}})
    assert dict(bundle.extra_files) == dict(alone.extra_files)
    assert bundle.master_xml == alone.master_xml
    assert bundle.damaged_files == [str(bad)]
    assert bundle.skipped_refs == {_MID}


def test_nothing_of_it_is_taken_for_chosen_devices(tmp_path: Path) -> None:
    bad = tmp_path / "bad.knxprod"
    _product_file(bad, "b")
    _break_last(bad, "content")
    device = DeviceProduct(
        product=f"{_MID}_H-b_P-1",
        hardware2program=f"{_MID}_H-b_HP-1",
        application=f"{_MID}_A-b",
        imported=False,
    )
    bundle = read_manufacturer_bundle({str(bad): {_MID}}, {str(bad): {_MID: [device]}})
    assert not bundle.extra_files
    assert bundle.master_xml is None
    assert not bundle.has_product_members
    assert bundle.damaged_files == [str(bad)]


def test_a_damaged_file_of_a_variant_is_named(tmp_path: Path) -> None:
    good, bad = tmp_path / "good.knxprod", tmp_path / "bad.knxprod"
    _product_file(good, "a")
    _product_file(bad, "b")
    with zipfile.ZipFile(bad, "a", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(f"{_MID}/Baggages/help.pdf", b"help" * 500)
    _break_last(bad, "content")
    variant = ProductSource(str(bad), f"{_MID}_H-b_P-1", f"{_MID}_H-a_HP-1")
    bundle = read_manufacturer_bundle({str(good): {_MID}}, variants=[variant])
    assert bundle.damaged_files == [str(bad)]
    assert (
        bundle.extra_files == read_manufacturer_bundle({str(good): {_MID}}).extra_files
    )


def test_a_file_that_is_gone_is_not_called_damaged(tmp_path: Path) -> None:
    bundle = read_manufacturer_bundle({str(tmp_path / "gone.knxprod"): {_MID}})
    assert bundle.skipped_refs == {_MID}
    assert bundle.damaged_files == []
