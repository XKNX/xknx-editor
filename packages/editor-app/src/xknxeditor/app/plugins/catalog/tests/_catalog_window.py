from __future__ import annotations

import io
import zipfile
from functools import cache

from xknxeditor.app.plugins.catalog.tests.delete_product_support import _fixture

_HARDWARE = "M-0008_H-8.20.2F.2F.205192.2000-0-O000A"
_APPLICATION = "M-0008_A-7072-21-5CC3-O000A"
OLD = f"{_HARDWARE}_HP-7072-21-5CC3-O000A"
NEW = f"{_HARDWARE}_HP-7072-22-5CC3-O000A"
WHITE = f"{_HARDWARE}_P-5192.2000"
BLACK = f"{_HARDWARE}_P-5192.2001"


Version = tuple[str, str]  # the product and its hardware program


@cache
def knxprod(*versions: Version) -> bytes:
    """A product file with these versions."""
    buffer = io.BytesIO()
    with (
        zipfile.ZipFile(_fixture()) as src,
        zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as out,
    ):
        for name in src.namelist():
            data = src.read(name)
            if name.endswith("/Hardware.xml"):
                data = _hardware(data, versions)
            elif name.endswith("/Catalog.xml"):
                data = _catalog(data, versions)
            elif name.endswith(f"/{_APPLICATION}.xml"):
                new = _APPLICATION.replace("-21-", "-22-")
                newer = data.replace(_APPLICATION.encode(), new.encode())
                assert b'ApplicationVersion="33"' in newer
                newer = newer.replace(
                    b'ApplicationVersion="33"', b'ApplicationVersion="34"', 1
                )
                out.writestr(name.replace(_APPLICATION, new), newer)
            elif "/Baggages/" in name:
                continue
            out.writestr(name, data)
    return buffer.getvalue()


def _hardware(data: bytes, versions: tuple[Version, ...]) -> bytes:
    def without(data: bytes, tag: str, ids: set[str], ref: str) -> bytes:
        """``data`` without the element of this id, when no version has it."""
        if ref in ids:
            return data
        start = data.index(f'<{tag} Id="{ref}"'.encode())
        end = data.index(f"</{tag}>".encode(), start) + len(tag) + 3
        return data[:start] + data[end:]

    products, programs = ({version[i] for version in versions} for i in (0, 1))
    black = (
        f'<Product Id="{BLACK}" Text="Black" OrderNumber="5192 01"'
        ' IsRailMounted="false" DefaultLanguage="en-US" /></Products>'
    )
    program = (
        f'<Hardware2Program Id="{NEW}" MediumTypes="MT-0"><ApplicationProgramRef'
        f' RefId="{_APPLICATION.replace("-21-", "-22-")}" />'
        "</Hardware2Program></Hardware2Programs>"
    )
    if BLACK in products:
        data = data.replace(b"</Products>", black.encode())
    if NEW in programs:
        data = data.replace(b"</Hardware2Programs>", program.encode())
    data = without(data, "Product", products, WHITE)
    data = without(data, "Hardware2Program", programs, OLD)
    # Without its texts, which name a product that may not be there.
    return _without_texts(data)


def _catalog(data: bytes, versions: tuple[Version, ...]) -> bytes:
    start = data.index(b"<CatalogItem ")
    end = data.index(b"/>", start) + 2
    items = "".join(
        f'<CatalogItem Id="{program}_CI-{product.rpartition("_P-")[2]}-1"'
        f' Name="{"Black" if product == BLACK else "White"}" Number="1"'
        f' ProductRefId="{product}" Hardware2ProgramRefId="{program}"'
        ' DefaultLanguage="en-US" />'
        for product, program in versions
    )
    return _without_texts(data[:start] + items.encode() + data[end:])


def _without_texts(data: bytes) -> bytes:
    start, end = data.index(b"<Languages>"), data.index(b"</Languages>") + 12
    return data[:start] + data[end:]
