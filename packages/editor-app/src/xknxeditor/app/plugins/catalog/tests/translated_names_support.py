from __future__ import annotations

import io
import zipfile

from xknxeditor.app.plugins.catalog.tests.delete_product_support import _fixture

# pyright: reportPrivateUsage=false

_PRODUCT = "M-0008_H-8.20.2F.2F.205192.2000-0-O000A_P-5192.2000"
_GERMAN = "Tasterschnittstelle 2fach"


def product_file() -> bytes:
    """The test product with a German translation, which the original has not."""
    german = (
        '<Language Identifier="de-DE"><TranslationUnit RefId="x">'
        f'<TranslationElement RefId="{_PRODUCT}">'
        f'<Translation AttributeName="Text" Text="{_GERMAN}" />'
        "</TranslationElement></TranslationUnit></Language></Languages>"
    ).encode()
    buffer = io.BytesIO()
    with (
        zipfile.ZipFile(_fixture()) as src,
        zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as out,
    ):
        for name in src.namelist():
            data = src.read(name)
            if name.endswith("/Hardware.xml"):
                data = data.replace(b"</Languages>", german)
            out.writestr(name, data)
    return buffer.getvalue()
