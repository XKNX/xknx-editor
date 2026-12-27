from io import BytesIO
from zipfile import ZipFile

import pytest

from xknxeditor.vendor.mdt import encode_symbol


def symbol_archive(
    *,
    app_id: str = "M0083-A00D1",
    application: str = "M-0083_A-0054-14-0000",
    missing: bool = False,
    corrupt: bool = False,
    duplicate: bool = False,
) -> bytes:
    result = BytesIO()
    with ZipFile(result, "w") as z:
        z.writestr(
            "AddInManifest.xml",
            f'<Knxapp AppId="{app_id}" AddInAssembly="code.dll"><DeviceConfiguration><ApplicationProgram Id="{application}" /></DeviceConfiguration></Knxapp>',
        )
        z.writestr("code.dll", b"executable")
        z.writestr("help/readme.txt", b"unneeded")
        if app_id == "M0083-A0041":
            for library, pixel in (("Old", 0), ("New", 255)):
                data = encode_symbol(bytes([pixel]) * 4096)
                for generation in ("01", "02"):
                    folder = f"images/{library}_Symbol_Lib_v_{generation}"
                    for slot in range(36):
                        z.writestr(f"{folder}/Symbol_{slot}.data", data)
        else:
            for slot in range(19 if missing else 20):
                data = encode_symbol(bytes([slot % 2 * 255]) * 4096)
                if corrupt and slot == 5:
                    data = data[:-1] + bytes([data[-1] ^ 1])
                z.writestr(f"images/Symbol_{slot}.data", data)
            if duplicate:
                with pytest.warns(UserWarning, match="Duplicate"):
                    z.writestr("images/Symbol_0.data", encode_symbol(bytes(4096)))
    return result.getvalue()
