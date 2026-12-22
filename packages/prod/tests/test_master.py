"""The master data through the parse cache: the same master XML is parsed only once."""

from __future__ import annotations

from pathlib import Path

import pytest

from xknxeditor.prod import master, parse_cache

_MASTER = (
    b'<?xml version="1.0"?>\n'
    b'<KNX xmlns="http://knx.org/xml/project/23">'
    b'<MasterData Id="MD-1" Version="123" Signature="QUJD"/></KNX>'
)
_MASTER_WITH_PROCEDURES = (
    b'<?xml version="1.0"?>\n'
    b'<KNX xmlns="http://knx.org/xml/project/23">'
    b'<MasterData Id="MD-1" Version="123" Signature="QUJD"><MaskVersions>'
    b'<MaskVersion Id="MV-07B0" MaskVersion="1968" Name="7.B0" ManagementModel="SystemB"'
    b' MediumTypeRefId="MT-0"><HawkConfigurationData><Procedures>'
    b'<Procedure ProcedureType="Load" ProcedureSubType="all" Access="remote">'
    b"<LdCtrlConnect /></Procedure>"
    b'<Procedure ProcedureType="Load" ProcedureSubType="ap1" Access="remote">'
    b"<LdCtrlConnect /></Procedure>"
    b"</Procedures></HawkConfigurationData></MaskVersion></MaskVersions></MasterData></KNX>"
)


def test_the_master_xml_is_parsed_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = master.parse_master_xml(_MASTER, tmp_path)
    assert first.raw is not None and first.raw.version == 123

    def _no_parse(*_args: object) -> None:
        raise AssertionError("parsed again")

    monkeypatch.setattr(parse_cache, "to_ir", _no_parse)
    again = master.parse_master_xml(_MASTER, tmp_path)
    assert again.raw is not None and again.raw.version == 123


def test_without_a_cache_directory_nothing_is_written(tmp_path: Path) -> None:
    parsed = master.parse_master_xml(_MASTER)
    assert parsed.raw is not None and parsed.raw.version == 123
    assert list(tmp_path.iterdir()) == []


def test_a_cached_master_needs_no_model_of_its_schema_version(tmp_path: Path) -> None:
    """Every start reads the cached master: an entry naming a class of ``files.v23`` would import
    all of that model's modules with it."""
    parsed = master.parse_master_xml(_MASTER_WITH_PROCEDURES, tmp_path)
    assert parsed.raw is not None and parsed.raw.mask_versions is not None
    procedures = (
        parsed.raw.mask_versions.mask_version[0]
        .hawk_configuration_data[0]
        .procedures.procedure
    )
    assert [p.procedure_sub_type.value for p in procedures] == ["all", "ap1"]

    (entry,) = tmp_path.glob("ir_*.pkl")
    content = entry.read_bytes()
    assert b"xknxeditor.namespaces.intermediate." in content
    assert b"xknxeditor.namespaces.files." not in content
