"""Tests for the injectable signing key and the ETS-DLL key extractor.

The signer ships a placeholder key; a genuine key can be injected at runtime. The DLL extraction is
exercised against the real ``Knx.Ets.XmlSigning.dll`` when Mono is available (skipped otherwise).
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from xknxeditor.proj import (
    KeyExtractionError,
    current_signing_key,
    extract_converter_key,
    extract_oauth_credentials,
    extract_trace_key,
    extraction_backend,
    reset_signing_key,
    set_signing_key,
    signing_key_is_placeholder,
)
from xknxeditor.proj.core import key_extract
from xknxeditor.proj.core.knxproj_signing import (
    directory_signature,
    verify_directory_signature,
)

# Path to a real Knx.Ets.XmlSigning.dll, supplied out-of-band via env var for the extraction test.
_REAL_DLL_ENV = os.environ.get("XKNX_TEST_SIGNING_DLL", "")
_REAL_DLL = Path(_REAL_DLL_ENV) if _REAL_DLL_ENV else None


@pytest.fixture(autouse=True)
def _restore_key():
    yield
    reset_signing_key()


def test_default_is_placeholder() -> None:
    reset_signing_key()
    assert signing_key_is_placeholder()


def test_set_and_reset_signing_key() -> None:
    reset_signing_key()
    files = {"project.xml": b"<a/>"}
    placeholder_sig = directory_signature(files)

    # A different (valid) key changes the signature and clears the placeholder flag.
    set_signing_key(_TEST_N, _TEST_D, 65537)
    assert not signing_key_is_placeholder()
    assert current_signing_key() == (_TEST_N, _TEST_D, 65537)
    sig = directory_signature(files)
    assert sig != placeholder_sig
    assert verify_directory_signature(files, sig)

    reset_signing_key()
    assert signing_key_is_placeholder()
    assert directory_signature(files) == placeholder_sig


def test_extract_missing_file_raises() -> None:
    with pytest.raises(KeyExtractionError):
        extract_converter_key(
            "/no/such/Knx.Ets.XmlSigning.dll", build_dir="/no/such/build"
        )
    assert not Path("/no/such/build").exists()


class _Toolchain:
    """Stands in for the .NET SDK and Mono: notes the commands and writes what a build writes."""

    def __init__(self) -> None:
        self.commands: list[list[str]] = []

    def run(
        self, command: list[str], cwd: str | None = None
    ) -> subprocess.CompletedProcess[str]:
        self.commands.append(command)
        if command == ["dotnet", "--version"]:
            return subprocess.CompletedProcess(command, 0, "10.0.100\n", "")
        if command[:2] == ["dotnet", "build"]:
            project = Path(command[-1])
            assert project.is_file()
            output = project.parent / "bin/Release/net48" / f"{project.stem}.exe"
            output.parent.mkdir(parents=True)
            output.write_bytes(b"")
            return subprocess.CompletedProcess(command, 0, "", "")
        if command[0] == "mcs":
            Path(command[1].removeprefix("-out:")).write_bytes(b"")
            return subprocess.CompletedProcess(command, 0, "", "")
        return subprocess.CompletedProcess(command, 1, "", "no key in it")


@pytest.fixture
def toolchain(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> _Toolchain:
    toolchain = _Toolchain()
    monkeypatch.setattr(key_extract, "_run", toolchain.run)
    monkeypatch.setattr(key_extract, "_PREBUILT_DIR", None)
    (tmp_path / "temp").mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "temp"))
    return toolchain


def _assert_built_in(build_dir: Path, tmp_path: Path) -> None:
    """``build_dir`` holds the build and only the user can enter it; the temp folder is empty."""
    assert any(path.is_file() for path in build_dir.rglob("*"))
    assert list((tmp_path / "temp").iterdir()) == []
    if sys.platform != "win32":
        assert build_dir.stat().st_mode & 0o777 == 0o700


@pytest.mark.parametrize("backend", ["dotnet", "mono"])
@pytest.mark.parametrize(
    "extract", [extract_converter_key, extract_oauth_credentials, extract_trace_key]
)
@pytest.mark.parametrize("existing", [False, True])
def test_the_extractor_is_built_in_the_given_folder(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    toolchain: _Toolchain,
    extract: Callable[..., Any],
    backend: str,
    existing: bool,
) -> None:
    monkeypatch.setattr(key_extract, "extraction_backend", lambda: backend)
    dll = tmp_path / "Knx.dll"
    dll.write_bytes(b"")
    build_dir = tmp_path / "cache" / "helpers"
    if existing:
        build_dir.mkdir(parents=True)
        build_dir.chmod(0o755)

    with pytest.raises(KeyExtractionError, match="no key in it"):
        extract(dll, build_dir=build_dir)

    _assert_built_in(build_dir, tmp_path)
    started = Path(toolchain.commands[-1][1])
    assert started.is_relative_to(build_dir)


@pytest.mark.parametrize(
    ("build", "override"),
    [
        (key_extract.build_ets_export_exe, "XKNX_ETSEXPORT_EXE"),
        (key_extract.build_ets5_export_exe, "XKNX_ETS5EXPORT_EXE"),
    ],
)
def test_the_export_helper_is_built_in_the_given_folder(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    toolchain: _Toolchain,
    build: Callable[[Path], Path],
    override: str,
) -> None:
    monkeypatch.delenv(override, raising=False)
    monkeypatch.setattr(key_extract, "_prebuilt_exe", lambda assembly: None)
    monkeypatch.setattr(key_extract, "dotnet_available", lambda: True)
    build_dir = tmp_path / "cache" / "helpers"

    assert build(build_dir).is_relative_to(build_dir)

    _assert_built_in(build_dir, tmp_path)


def test_a_prebuilt_extractor_needs_no_build_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, toolchain: _Toolchain
) -> None:
    monkeypatch.setattr(key_extract, "extraction_backend", lambda: "dotnet")
    monkeypatch.setattr(key_extract, "_PREBUILT_DIR", str(tmp_path))
    prebuilt = tmp_path / "sign" / "xknxkeyx.dll"
    prebuilt.parent.mkdir()
    prebuilt.write_bytes(b"")

    with pytest.raises(KeyExtractionError, match="no key in it"):
        extract_converter_key(prebuilt, build_dir=tmp_path / "helpers")

    assert toolchain.commands == [["dotnet", str(prebuilt), str(prebuilt)]]
    assert not (tmp_path / "helpers").exists()


@pytest.mark.skipif(
    key_extract.extraction_backend() is None
    or _REAL_DLL is None
    or not _REAL_DLL.is_file(),
    reason="set XKNX_TEST_SIGNING_DLL and have Mono/pythonnet to run this",
)
def test_extract_real_dll_roundtrip(tmp_path: Path) -> None:
    assert _REAL_DLL is not None
    assert extraction_backend() in ("dotnet", "mono", "pythonnet")
    n, d, e = extract_converter_key(_REAL_DLL, build_dir=tmp_path)
    assert e == 65537
    assert n.bit_length() == 1024
    # Feeding the extracted key makes the signer produce a self-consistent signature.
    set_signing_key(n, d, e)
    files = {"project.xml": b"<a/>", "0.xml": b"<b/>"}
    assert verify_directory_signature(files, directory_signature(files))


# A distinct, valid throwaway 1024-bit RSA keypair (e=65537) for the set/reset test.
_TEST_N = 0x985AFB0417C4FAEFB5ECA91953E5D3249B78AD96C754CA4ECCA573B1E914EBF92030DF6C25831A46396BA1B7671DEF4768DDD6891F07D53B12A99087C0BAADB7602A8E832563C515820AAF74FCB9E70C0BD95B240BC64A456AA18AACE679B793E33BCAD6E493C634CA6033356496356E95892E0313D3229F7E7D495D288C0FA3
_TEST_D = 0x2B8B7BC971482383C3036C57BC0E28BC8293234A269843CD8B735E75E306CFCB0C6D1EBB389D7E66909F9DDA924CC3FBC691FAA41FF25861151C6B5114BFDFE316F1467ABA609A043608DC21B419D6C8BF68CBF951E98F0704E3A916E514A0256E2A2F006B5AE0CAD2EDE6B989D1ABCC46440529D1C3C420435638FBB9B925D
