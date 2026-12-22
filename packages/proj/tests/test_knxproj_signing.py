"""Tests for the folder-signature audit (knxproj_signing).

Flat folders are signed byte-exact (verified elsewhere against genuine ETS archives). Here we
cover the audit that ensures every folder in an archive carries a signature and reports the ones
we cannot verify offline (nested/baggage folders, whose ETS digest order needs Windows-NLS
collation).
"""

from __future__ import annotations

import base64
import hashlib
import random
import unicodedata

import pytest

from xknxeditor.proj.core import knxproj_signing
from xknxeditor.proj.core.knxproj_signing import (
    audit_and_sign_folders,
    directory_digest,
    directory_signature,
    nls_directory_digest,
    nls_directory_signature,
    verify_directory_signature,
)


def test_verify_roundtrip_flat() -> None:
    files = {"project.xml": b"<a/>", "0.xml": b"<b/>"}
    sig = directory_signature(files)
    assert verify_directory_signature(files, sig)
    # tampered content no longer verifies
    assert not verify_directory_signature({**files, "0.xml": b"<c/>"}, sig)
    # garbage signature is rejected, not crashing
    assert not verify_directory_signature(files, b"not-base64!!")


def test_audit_signs_flat_folder_without_signature() -> None:
    members = {"P-1/project.xml": b"<a/>", "P-1/0.xml": b"<b/>"}
    audit = audit_and_sign_folders(members)
    assert audit.signed == ["P-1"]
    assert audit.unverifiable == []
    assert "P-1.signature" in members
    assert verify_directory_signature(
        {"project.xml": b"<a/>", "0.xml": b"<b/>"}, members["P-1.signature"]
    )


def test_audit_keeps_valid_flat_signature() -> None:
    files = {"project.xml": b"<a/>"}
    members = {"P-1/project.xml": b"<a/>", "P-1.signature": directory_signature(files)}
    audit = audit_and_sign_folders(members)
    assert audit.signed == []
    assert audit.unverifiable == []


def test_audit_resigns_invalid_flat_signature() -> None:
    members = {"P-1/project.xml": b"<a/>", "P-1.signature": b"stale-wrong"}
    audit = audit_and_sign_folders(members)
    assert audit.signed == ["P-1"]
    assert verify_directory_signature(
        {"project.xml": b"<a/>"}, members["P-1.signature"]
    )


def test_audit_keeps_valid_nested_signature() -> None:
    # A nested folder whose signature already verifies (NLS order, covered charset) is untouched.
    files = {"Catalog.xml": b"<c/>", "Baggages/icon.png": b"\x89PNG"}
    valid = nls_directory_signature(files)
    assert valid is not None
    members = {
        "M-0083/Catalog.xml": b"<c/>",
        "M-0083/Baggages/icon.png": b"\x89PNG",
        "M-0083.signature": valid,
    }
    audit = audit_and_sign_folders(members)
    assert audit.signed == []
    assert audit.unverifiable == []
    assert members["M-0083.signature"] == valid


def test_audit_resigns_invalid_nested_signature() -> None:
    # Covered charset: an invalid nested signature is replaced with a reproducible, valid one.
    members = {
        "M-0083/Catalog.xml": b"<c/>",
        "M-0083/Baggages/icon.png": b"\x89PNG",
        "M-0083.signature": b"stale-wrong",
    }
    audit = audit_and_sign_folders(members)
    assert audit.signed == ["M-0083"]
    assert audit.unverifiable == []
    assert verify_directory_signature(
        {"Catalog.xml": b"<c/>", "Baggages/icon.png": b"\x89PNG"},
        members["M-0083.signature"],
    )


def test_audit_reports_nested_folder_with_uncovered_characters() -> None:
    # Both names start with a character outside the embedded NLS table: their order is unknown.
    members = {
        "M-0083/Catalog.xml": b"<c/>",
        "M-0083/Baggages/あ.png": b"\x89PNG",
        "M-0083/Baggages/い.png": b"\x89PNG",
        "M-0083/Baggages/icon.png": b"\x89PNG",
    }
    audit = audit_and_sign_folders(members)
    assert audit.signed == []
    assert audit.unverifiable == ["M-0083"]
    assert audit.unverifiable_files == [
        "M-0083/Baggages/あ.png",
        "M-0083/Baggages/い.png",
    ]
    assert "M-0083.signature" in members  # best-effort still written


# Cyrillic, Japanese and an umlaut stored as a letter with a combining diaeresis (as macOS does)
_UNCOVERED_NAMES = ["план.pdf", "図面.pdf", "pla\u0308n.pdf"]


@pytest.mark.parametrize("name", _UNCOVERED_NAMES)
def test_an_uncovered_name_is_signed_when_the_order_is_certain(name: str) -> None:
    # The paths differ before the uncovered character, so its sort key does not matter: the
    # digest is that of the same folder with a covered name in the same place.
    files = {"0.xml": b"0", f"UserFiles/{name}": b"plan", "project.xml": b"p"}
    order = ["0.xml", "project.xml", f"UserFiles\\{name}"]
    contents = {path.replace("/", "\\"): data for path, data in files.items()}
    joined = ",".join(
        f"{path}:{base64.b64encode(hashlib.sha1(contents[path]).digest()).decode()}"
        for path in order
    )

    assert directory_digest(files) == hashlib.sha1(joined.encode()).digest()
    members = {f"P-1/{path}": data for path, data in files.items()}
    audit = audit_and_sign_folders(members)
    assert (audit.signed, audit.unverifiable) == (["P-1"], [])
    assert audit.unverifiable_files == []
    assert verify_directory_signature(files, members["P-1.signature"])


@pytest.mark.parametrize(
    "names",
    [
        ("план.pdf", "схема.pdf"),
        ("план.pdf", "plan.pdf"),
        # no precomposed letter: "q" may sort differently with the mark
        ("q\u0308a.pdf", "ra.pdf"),
        # composed and decomposed compare as equal
        ("pl\u00e4n.pdf", "pla\u0308n.pdf"),
    ],
)
def test_no_digest_when_the_order_depends_on_an_uncovered_character(
    names: tuple[str, str],
) -> None:
    files = {f"UserFiles/{name}": b"" for name in names}
    assert nls_directory_digest(files) is None
    with pytest.raises(KeyError):
        directory_digest(files)


@pytest.mark.parametrize(
    ("names", "reported"),
    [
        (["план", "схема", "pla\u0308n", "plan"], ["план", "схема"]),
        (["pl\u00e4n", "pla\u0308n", "plan"], ["pla\u0308n"]),
    ],
)
def test_audit_reports_only_the_names_that_make_the_order_unknown(
    names: list[str], reported: list[str]
) -> None:
    members = {f"P-1/UserFiles/{name}": b"" for name in names}
    audit = audit_and_sign_folders(members)
    assert audit.unverifiable == ["P-1"]
    assert audit.unverifiable_files == [f"P-1/UserFiles/{name}" for name in reported]


def test_decomposed_letters_sort_like_the_composed_ones() -> None:
    names = ["o\u0308l.pdf", "plan.pdf", "pla\u0308n.pdf", "plbn.pdf", "u\u0308ber.pdf"]
    order = knxproj_signing._nls_order  # pyright: ignore[reportPrivateUsage]
    composed = order(unicodedata.normalize("NFC", name) for name in reversed(names))

    assert composed == [unicodedata.normalize("NFC", name) for name in names]
    assert order(reversed(names)) == names


def test_the_order_found_without_a_character_is_the_order_with_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Take characters out of the table: a digest that is still found must be the genuine one."""
    rng = random.Random(1)
    alphabet = "abzABZäéß019 -_.'()"
    genuine = dict(knxproj_signing._CHAR_SECTIONS)  # pyright: ignore[reportPrivateUsage]
    found = 0
    for _ in range(2000):
        files = {
            "".join(rng.choices(alphabet, k=rng.randint(1, 6))): b"%d" % i
            for i in range(3)
        }
        expected = directory_digest(files)
        removed = {ord(c) for c in rng.sample(alphabet, 2)}
        monkeypatch.setattr(
            knxproj_signing,
            "_CHAR_SECTIONS",
            {cp: key for cp, key in genuine.items() if cp not in removed},
        )
        digest = nls_directory_digest(files)
        monkeypatch.setattr(knxproj_signing, "_CHAR_SECTIONS", genuine)
        if digest is not None and any(
            ord(c) in removed for path in files for c in path
        ):
            found += 1
            assert digest == expected, files
    assert found > 100


def test_dll_signer_signs_uncovered_folder_via_assembly(monkeypatch) -> None:
    """The vendor-assembly path (OpenKNXproducer's SignDirectory) is the primary signer;
    the offline audit only fills what the assembly leaves unsigned."""
    from xknxeditor.proj.core import _dll_signer as d

    calls: list[str] = []

    class _FakeSigner:
        def SignDirectory(self, path: str, casing: bool, excl: object) -> None:
            # Mimic the assembly: write a valid signature as a sibling of the folder.
            calls.append(path)
            rel: dict[str, bytes] = {}
            root = d.Path(path)
            for p in sorted(root.rglob("*")):
                if p.is_file():
                    rel[str(p.relative_to(root))] = p.read_bytes()
            (root.parent / (root.name + ".signature")).write_bytes(
                directory_signature(rel)
            )

    monkeypatch.setattr(d, "_load_signer", lambda: _FakeSigner())
    members = {"P-9/project.xml": b"<a/>", "P-9/0.xml": b"<b/>"}
    d.sign_member_map(members)
    assert calls, "SignDirectory should have been invoked for the unsigned folder"
    assert verify_directory_signature(
        {"project.xml": b"<a/>", "0.xml": b"<b/>"}, members["P-9.signature"]
    )


def test_dll_signer_leaves_already_valid_signature(monkeypatch) -> None:
    """A folder whose signature already verifies is not re-signed through the assembly."""
    from xknxeditor.proj.core import _dll_signer as d

    files = {"project.xml": b"<a/>"}
    called = []

    class _FakeSigner:
        def SignDirectory(self, path: str, casing: bool, excl: object) -> None:
            called.append(path)

    monkeypatch.setattr(d, "_load_signer", lambda: _FakeSigner())
    members = {"P-9/project.xml": b"<a/>", "P-9.signature": directory_signature(files)}
    d.sign_member_map(members)
    assert called == [], "a valid signature must not trigger SignDirectory"


def test_dll_signer_noop_without_assembly(monkeypatch) -> None:
    """Without a usable assembly (non-Windows / no signing DLL) the map is left untouched."""
    from xknxeditor.proj.core import _dll_signer as d

    monkeypatch.setattr(d, "_load_signer", lambda: None)
    members = {"P-9/project.xml": b"<a/>"}
    d.sign_member_map(members)
    assert "P-9.signature" not in members
