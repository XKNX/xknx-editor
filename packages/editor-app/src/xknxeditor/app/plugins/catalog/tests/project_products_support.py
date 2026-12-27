from __future__ import annotations

import io
import re
import zipfile

from ._catalog_window import NEW, OLD, Version, knxprod


def project_archive(*versions: Version, needs_none: bool = False) -> bytes:
    """The product data of these versions as a project has them: without ``Catalog.xml``, and with
    the application programs of their hardware programs only. With ``needs_none`` the hardware
    programs name no application program, like that of a power supply."""
    unused = {OLD: "-22-", NEW: "-21-"}
    programs = {program for _product, program in versions}
    left_out = [mark for program, mark in unused.items() if programs == {program}]
    buffer = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(knxprod(*versions))) as src,
        zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as out,
    ):
        for name in src.namelist():
            if name.endswith("/Catalog.xml") or any(
                f"_A-7072{mark}" in name for mark in left_out
            ):
                continue
            data = src.read(name)
            if needs_none:
                if "_A-7072-" in name:
                    continue
                if name.endswith("/Hardware.xml"):
                    data, found = re.subn(rb"<ApplicationProgramRef [^>]*/>", b"", data)
                    assert found
            out.writestr(name, data)
        out.writestr("P-0001/0.xml", b"project")
    return buffer.getvalue()
