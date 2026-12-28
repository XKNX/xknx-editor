"""Tests for the check of archive member names."""

from pathlib import Path

import pytest

from xknxeditor.proj.core import _dll_signer
from xknxeditor.proj.core.member_names import is_safe_member


@pytest.mark.parametrize(
    "name",
    [
        "M-0083.signature",
        "M-0083/Hardware.xml",
        "M-0083/Baggages/a b/..data..x.txt",
        "M-0083/Baggages/.hidden",
        "UserFiles/Größe (1).pdf",
    ],
)
def test_plain_paths_are_safe(name: str) -> None:
    assert is_safe_member(name)


@pytest.mark.parametrize(
    "name",
    [
        "",
        "/x",
        "//server/share/x",
        "M-0083//x",
        "M-0083/./x",
        "M-0083/../x",
        "M-0083/.. /x",
        "M-0083/..",
        "M-0083\\..\\x",
        "\\\\server\\share\\x",
        "C:/x",
        "C:x",
        "D:/x",
        "M-0083/C:/x",
        "M-0083/D:x",
        "M-0083/x\0y",
    ],
)
def test_other_paths_are_not_safe(name: str) -> None:
    assert not is_safe_member(name)


class _Assembly:
    """Writes the signature beside the folder, as the vendor assembly does."""

    calls = 0

    @classmethod
    def SignDirectory(cls, path: str, *_: object) -> None:
        cls.calls += 1
        Path(f"{path}.signature").write_bytes(b"signed")


@pytest.mark.parametrize("name", ["../../out.txt", "D:out.txt", "C:/out.txt"])
def test_a_folder_with_an_invalid_path_is_not_written_for_the_assembly(
    name: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_dll_signer, "_load_signer", lambda: _Assembly)
    monkeypatch.setattr(_dll_signer.tempfile, "tempdir", str(tmp_path / "temp"))
    (tmp_path / "temp").mkdir()
    monkeypatch.setattr(_Assembly, "calls", 0)
    members = {
        "M-0001/ok.xml": b"x",
        "M-0002/ok.xml": b"x",
        f"M-0002/{name}": b"x",
    }

    _dll_signer.sign_member_map(members)

    assert members["M-0001.signature"] == b"signed"
    assert "M-0002.signature" not in members
    assert _Assembly.calls == 1
    # Compared by name: on Windows a pattern with a drive is refused.
    assert not [p for p in tmp_path.rglob("*") if p.name.endswith("out.txt")]
