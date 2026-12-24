from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZIP_LZMA, ZipFile

import pytest

from xknxeditor.vendor.mdt import encode_symbol, profile_for_application
from xknxeditor.vendor.mdt.symbol_resources import prepare_default_library
from xknxeditor.vendor.mdt.symbols import (
    export_symbol_library,
    import_symbol_library,
    read_symbol_library,
)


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


def test_only_validated_pixels_and_identity_are_retained():
    app = "M-0083_A-0054-14-0D63"
    profile = profile_for_application(app)
    raw = symbol_archive()
    packed = prepare_default_library(raw, app)
    assert prepare_default_library(packed, app) == packed
    with ZipFile(BytesIO(packed)) as z:
        assert len(z.namelist()) == 21
        assert b"AddInAssembly" not in z.read("AddInManifest.xml")
        with ZipFile(BytesIO(raw)) as original:
            for slot in range(20):
                name = f"images/Symbol_{slot}.data"
                assert z.read(name) == original.read(name)
    assert (
        len(
            read_symbol_library(
                packed, profile, new_library=False, second_generation=False
            )
        )
        == 20
    )


@pytest.mark.parametrize(
    "options",
    [
        {"app_id": "M0083-A0041"},
        {"application": "M-0083_A-0054-13-0000"},
        {"missing": True},
        {"corrupt": True},
        {"duplicate": True},
    ],
)
def test_invalid_library_is_rejected(options):
    with pytest.raises(ValueError):
        prepare_default_library(symbol_archive(**options), "M-0083_A-0054-14-0D63")


@pytest.mark.parametrize(
    "filename,application",
    [
        ("MDT_DCA_BE_01_Push_Button_II_Smart_v4_5_2_0.etsapp", "M-0083_A-008A-25-83B3"),
        (
            "MDT_DCA_BE_01_Central_Operation_Unit_Smart_v13.etsapp",
            "M-0083_A-0054-14-0D63",
        ),
    ],
)
def test_original_app_libraries_remain_byte_exact(filename, application):
    root = Path(__file__).resolve().parents[3] / ".references/mdtdca"
    source = root / filename
    if not source.exists():
        pytest.skip("Optional original symbol app not installed")
    raw = source.read_bytes()
    packed = prepare_default_library(raw, application)
    profile = profile_for_application(application)
    assert len(packed) < 50_000
    for newer in (False, True):
        for second in (False, True):
            assert read_symbol_library(
                packed, profile, new_library=newer, second_generation=second
            ) == read_symbol_library(
                raw, profile, new_library=newer, second_generation=second
            )


@pytest.mark.parametrize("method", [ZIP_DEFLATED, ZIP_LZMA])
def test_damaged_compressed_library_is_reported(method):
    """A compressed block that cannot be read is an error of its own in ``zlib`` and
    ``lzma``, not one of the ZIP archive."""
    app = "M-0083_A-0054-14-0D63"
    profile = profile_for_application(app)
    library = export_symbol_library(
        dict.fromkeys(range(20), encode_symbol(bytes(4096))), profile
    )
    readers = {
        "images/Symbol_3.data": (
            symbol_archive(),
            lambda data: prepare_default_library(data, app),
            lambda data: read_symbol_library(
                data, profile, new_library=False, second_generation=False
            ),
        ),
        "Symbol_3.bmp": (library, lambda data: import_symbol_library(data, profile)),
    }
    for member, (archive, *read) in readers.items():
        output = BytesIO()
        with (
            ZipFile(BytesIO(archive)) as source,
            ZipFile(output, "w", method) as target,
        ):
            for name in source.namelist():
                target.writestr(name, source.read(name))
            start = target.getinfo(member).header_offset + 30 + len(member)
        data = bytearray(output.getvalue())
        for function in read:
            function(bytes(data))
        # LZMA has a header of nine bytes in front.
        start += 9 if method == ZIP_LZMA else 0
        data[start : start + 12] = b"\xff" * 12
        for function in read:
            with pytest.raises(ValueError, match=r"library|archive"):
                function(bytes(data))
