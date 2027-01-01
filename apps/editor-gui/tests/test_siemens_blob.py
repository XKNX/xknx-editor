"""Regression tests for the Siemens N141 BLOB_PARA reader/writer/download pipeline.

The fixture ``siemens_n141_blob_para.dat`` is a real ``BLOB_PARA`` entry extracted from a
Siemens DALI gateway in an exported .knxproj (raw-deflate over UTF-16-LE XML in the
``N141_21_Parameters`` namespace). Until now only the bus scan was covered, so the reader,
the ``apply_edit``/``add_item``/``remove_item`` writer path, and the download property builder
had no tests - which is how a batch of type errors went unnoticed. These lock the functional
contract against real data.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
import zlib
from functools import partial
from pathlib import Path

import pytest

from xknxeditor.app.plugin_blob_readers.siemens_dali import download, reader, writer
from xknxeditor.app.plugin_blob_readers.siemens_dali.download import (
    compile_configuration,
)
from xknxeditor.app.plugin_params import CollectionBinding
from xknxeditor.app.plugins.project.messages import S
from xknxeditor.prod.inflate import inflate

_BLOB = Path(__file__).parent / "fixtures" / "siemens_n141_blob_para.dat"


def _blob() -> bytes:
    return _BLOB.read_bytes()


def _all_rows(sections: list) -> list:  # type: ignore[type-arg]
    return [p for s in sections for p in s.parameters]


def test_reader_parses_real_blob() -> None:
    sections = reader.read(_blob())
    assert sections, "reader produced no sections"
    rows = _all_rows(sections)
    assert rows, "reader produced no rows"
    # Every reader row carries a stable siemens_blob locator the writer can target.
    assert all(p.ref_id.startswith("siemens_blob:") for p in rows if p.ref_id)


def test_apply_edit_same_value_is_idempotent() -> None:
    data = _blob()
    rows = _all_rows(reader.read(data))
    row = next(p for p in rows if p.ref_id.startswith("siemens_blob:") and p.value)
    out = writer.apply_edit(data, row.ref_id, row.value)
    # Re-read preserves the value (and the blob stays valid).
    again = {p.ref_id: p.value for s in reader.read(out) for p in s.parameters}
    assert again[row.ref_id] == row.value


def test_apply_edit_changes_value_and_blob() -> None:
    data = _blob()
    rows = _all_rows(reader.read(data))
    target = next(
        p
        for p in rows
        if p.ref_id.startswith("siemens_blob:") and p.value and p.value.isdigit()
    )
    new_value = str(int(target.value) + 1)
    out = writer.apply_edit(data, target.ref_id, new_value)
    assert out != data
    got = {p.ref_id: p.value for s in reader.read(out) for p in s.parameters}
    assert got[target.ref_id] == new_value


def test_add_and_remove_collection_item_round_trip() -> None:
    data = _blob()
    sections = reader.read(data)
    binding = next(s.collection for s in sections if s.collection is not None)
    assert binding.item_types, "collection offers no item types"
    type_id = binding.item_types[0][0]  # (id, label)

    added = writer.add_item(data, binding, type_id, "TestItem")
    assert added != data
    # The mutated blob is still parseable.
    assert reader.read(added)

    # Removing the freshly-added slot (nr 1 on a previously empty SensorList) stays valid.
    removed = writer.remove_item(added, binding, "1")
    assert reader.read(removed)


def _groups(data: bytes, line: int) -> tuple[list[str], CollectionBinding]:
    """The groups of a DALI line as the list shows them, and the list."""
    section = [
        s
        for s in reader.read(data)
        if s.collection is not None and s.collection.container_tag == "Group"
    ][line]
    assert section.collection is not None
    return [p.label for p in section.parameters], section.collection


def _lamps_in_groups(data: bytes) -> list[str]:
    """The group (from 0, 255: none) of each lamp of the first DALI line."""
    root = ET.fromstring(inflate(data).decode("utf-16-le"))
    table = next(e for e in root.iter() if e.tag.endswith("}GenericEcg"))
    return [
        e.get("Value", "")
        for e in table.iter()
        if e.tag.endswith("}GenericEcgEcgGroupAddress")
    ]


def test_only_the_groups_in_use_are_listed() -> None:
    data = _blob()
    assert _groups(data, 0)[0] == [
        "#1: Group 1",
        "#2: Group 2",
        "#3: Group 3",
        "#4: Group 4",
    ]
    assert _groups(data, 1)[0] == []


def test_the_chosen_group_is_removed_and_its_lamps_leave_it() -> None:
    data = _blob()
    lamps = [
        p.ref_id
        for p in _all_rows(reader.read(data))
        if "GenericEcgEcgGroupAddress" in p.ref_id
    ]
    for lamp, group in zip(lamps, ("1", "0", "1"), strict=False):
        data = writer.apply_edit(data, lamp, group)
    before = _lamps_in_groups(data)
    assert before[:3] == ["1", "0", "1"]
    removed = writer.remove_item(data, _groups(data, 0)[1], "2")
    assert _groups(removed, 0)[0] == ["#1: Group 1", "#3: Group 3", "#4: Group 4"]
    assert _lamps_in_groups(removed) == ["255" if g == "1" else g for g in before]


def test_a_new_group_takes_the_first_free_number() -> None:
    data = _blob()
    added = writer.add_item(data, _groups(data, 0)[1], "", "Kitchen")
    assert _groups(added, 0)[0][-1] == "#5: Kitchen"
    removed = writer.remove_item(added, _groups(added, 0)[1], "2")
    again = writer.add_item(removed, _groups(removed, 0)[1], "", "Hall")
    assert _groups(again, 0)[0][1] == "#2: Hall"
    # The other line has groups of its own.
    other = writer.add_item(again, _groups(again, 1)[1], "", "Attic")
    assert _groups(other, 1)[0] == ["#1: Attic"]
    assert len(_groups(other, 0)[0]) == 5


def test_download_builds_complete_property_map() -> None:
    config = compile_configuration(_blob(), "M-0001_A-9837-11-449E")
    assert len(config.writes) == 350
    assert {w.odx for w in config.writes} == {
        0,
        11,
        14,
        15,
        17,
        18,
        20,
        22,
        24,
        26,
        28,
        30,
        32,
        33,
        34,
        42,
    }


def test_programming_reuses_validated_blob_and_refreshes_timestamp(monkeypatch):
    from datetime import datetime
    from types import SimpleNamespace
    from unittest.mock import Mock

    from xknxeditor.app.plugin_blob_readers.siemens_dali import download
    from xknxeditor.app.plugin_blob_readers.siemens_dali.encoder import (
        encode_date,
        encode_time,
    )
    from xknxeditor.app.plugins.connection.service import ConnectionService

    data = _blob()
    service = ConnectionService()
    device = SimpleNamespace(
        name="Fixture",
        individual_address="1.1.1",
        app=SimpleNamespace(id="M-0001_A-9837-11-449E"),
        binary_data=[SimpleNamespace(name="BLOB_PARA", data=data)],
    )
    monkeypatch.setattr(service, "_log", Mock(), raising=False)
    monkeypatch.setattr(service, "not_connected", lambda _: False)
    monkeypatch.setattr(service, "local_device_refused", lambda *_: False)
    monkeypatch.setattr(service, "writes_refused", lambda _: False)
    monkeypatch.setattr(service, "begin_operation", lambda *_: False)

    stamps = [datetime(2025, 1, 1, 12, 0), datetime(2025, 1, 2, 13, 0)]
    monkeypatch.setattr(download, "datetime", Mock(now=Mock(side_effect=stamps)))
    original_compile = download.compile_configuration
    compiled = []

    def compile_at_stage(data, app_id):
        result = original_compile(data, app_id)
        compiled.append(result)
        return result

    monkeypatch.setattr(download, "compile_configuration", compile_at_stage)
    download._compile_configuration.cache_clear()
    parser = Mock(wraps=download.ET.fromstring)
    monkeypatch.setattr(download.ET, "fromstring", parser)
    try:
        # Stop just before taking the bus slot, after queue and execution validation.
        service.run_siemens_dca_program(device, data)
        parser.assert_called_once()
        assert len(compiled) == 2
        for config, stamp in zip(compiled, stamps, strict=True):
            assert {w.data for w in config.writes if w.pid == 51} == {
                encode_time(stamp)
            }
            assert {w.data for w in config.writes if w.pid == 52} == {
                encode_date(stamp)
            }
    finally:
        download._compile_configuration.cache_clear()


def test_content_over_the_limit_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    data = _blob()
    row = next(p for p in _all_rows(reader.read(data)) if p.ref_id and p.value)
    limit = len(zlib.decompress(data, -15)) - 1
    for module in (reader, writer, download):
        monkeypatch.setattr(module, "inflate", partial(inflate, limit=limit))
    assert reader.read(data) == []
    with pytest.raises(writer.EditError, match="more than"):
        writer.apply_edit(data, row.ref_id, row.value)
    download._compile_configuration.cache_clear()
    with pytest.raises(ValueError, match="Damaged Siemens DALI configuration"):
        download._compile_configuration(data, "M-0001_A-9837-10-0000")


def test_a_name_xml_cannot_hold_is_refused() -> None:
    data = _blob()
    sections = reader.read(data)
    row = next(p for p in _all_rows(sections) if p.value == "Group 1")
    binding = next(s.collection for s in sections if s.collection is not None)
    for attempt in (
        lambda: writer.apply_edit(data, row.ref_id, "Ha\x01ll"),
        lambda: writer.add_item(data, binding, binding.item_types[0][0], "Ha\x01ll"),
    ):
        with pytest.raises(writer.EditError) as refused:
            attempt()
        assert refused.value.reason == S.TEXT_NOT_SAVABLE


def test_data_damaged_by_such_a_name_is_shown_and_can_be_corrected() -> None:
    text = inflate(_blob()).decode("utf-16-le")
    assert 'Value="Group 1"' in text
    text = text.replace('Value="Group 1"', 'Value="Ha\x01ll"', 1)
    compressor = zlib.compressobj(6, zlib.DEFLATED, -15)
    damaged = compressor.compress(text.encode("utf-16-le")) + compressor.flush()
    row = next(p for p in _all_rows(reader.read(damaged)) if p.value == "Ha ll")
    assert compile_configuration(damaged, "M-0001_A-9837-11-449E").writes
    corrected = writer.apply_edit(damaged, row.ref_id, "Hall")
    ET.fromstring(inflate(corrected).decode("utf-16-le"))
    values = {p.ref_id: p.value for p in _all_rows(reader.read(corrected))}
    assert values[row.ref_id] == "Hall"
