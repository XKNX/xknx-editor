from __future__ import annotations

import io
import zipfile


def _vd(dump: bytes) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("Data/db.vd_", dump)
    return buffer.getvalue()
