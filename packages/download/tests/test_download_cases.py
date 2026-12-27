"""Test cases from ETS recordings (``tools/download_cases``): what a case keeps and leaves
out, what it refuses, and the comparison of a folder of them. All recordings are made here."""

from __future__ import annotations

import base64
import importlib
import json
import shutil
import sqlite3
import sys
from collections.abc import Callable, Iterator
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from xknx.cemi.cemi_frame import CEMIFrame, CEMILData
from xknx.telegram import GroupAddress, IndividualAddress, Telegram
from xknx.telegram.apci import (
    APCI,
    AuthorizeRequest,
    DeviceDescriptorRead,
    GroupValueWrite,
    IndividualAddressSerialWrite,
    KeyWrite,
    MemoryExtendedWrite,
    MemoryRead,
    MemoryResponse,
    MemoryWrite,
    PropertyExtValueWriteCon,
    PropertyValueRead,
    PropertyValueResponse,
    PropertyValueWrite,
    Restart,
    SecureAPDU,
)
from xknx.telegram.tpci import TDataBroadcast, TDataConnected, TDataGroup

from .compare_download_capture_support import (
    _DEVICE,
    _TOOL,
    Exchange,
    _frame,
    _project,
    _recording,
    _system_b_exchange,
)

_TOOLS = (
    Path(__file__).parents[1] / "tools",
    Path(__file__).parents[3] / "tools" / "download_cases",
)
_MODULES = ("download_cases", "compare_download_capture", "capture_replay")
_SERIAL = bytes.fromhex("00fa12345678")
_NAMES = ("Hallway Smith", "Behind the mirror", "Ceiling lamp Smith")
_APP = "M-0008_A-7072-21-5CC3-O000A"
_PARAMETER = (f"{_APP}_P-106_R-153", "1")
_TEXT = f"{_APP}_P-43_R-9"
_TIME = "2026-12-23T10:11:12"


@pytest.fixture(name="tool")
def _tool(monkeypatch: pytest.MonkeyPatch) -> Iterator[ModuleType]:
    for folder in _TOOLS:
        monkeypatch.syspath_prepend(str(folder))
    yield importlib.import_module("download_cases")
    for name in _MODULES:
        sys.modules.pop(name, None)


@dataclass
class Setup:
    """A saved project, the catalog with its product and the exchange of its download."""

    project: Path
    catalog: Path
    exchange: Exchange


@pytest.fixture(name="made", scope="module")
def _made(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Setup]:
    from xknxeditor.catalog import CatalogService
    from xknxeditor.proj import ProjectService

    folder = tmp_path_factory.mktemp("made")
    project, catalog = _project(folder)
    product = CatalogService(catalog).list_products()[0]
    application = CatalogService(catalog).get_application(product.application_id)
    assert application is not None
    refs = application.program.static.com_object_refs
    assert refs is not None

    projects = ProjectService()
    pid = projects.open(project)
    segment = projects.devices(pid)[0].segment_id
    projects.remove_device(pid, projects.devices(pid)[0].id)
    projects.add_device(
        pid,
        segment,
        product.product_ref_id,
        address=5,
        name=_NAMES[0],
        hardware2program_ref_id=product.hardware2program_ref_id,
        application_program_ref_id=product.application_id,
        com_objects=[(ref.id, None) for ref in refs.com_object_ref[:4]],
    )
    (device,) = projects.devices(pid)
    projects.set_device_description(pid, device.id, _NAMES[1])
    projects.set_parameter(pid, device.id, *_PARAMETER)
    for number, row in enumerate(device.com_objects, 0x0901):
        address = projects.create_group_address(pid, 0, number, _NAMES[2])
        projects.link_com_object(pid, row.id, address, sending=True)
    projects.close(pid)
    with closing(sqlite3.connect(project)) as db, db:
        db.execute(
            "UPDATE devices SET serial_number = ?, last_download = ?",
            (base64.b64encode(_SERIAL).decode(), _TIME),
        )
    with pytest.MonkeyPatch.context() as patch:
        for path in _TOOLS:
            patch.syspath_prepend(str(path))
        compare = importlib.import_module("compare_download_capture")
        exchange = _system_b_exchange(compare, patch, project, catalog)
    for name in _MODULES:
        sys.modules.pop(name, None)
    exchange[2:2] = [
        (False, PropertyValueRead(0, 11, 1, 1)),
        (True, PropertyValueResponse(0, 11, 1, 1, _SERIAL)),
    ]
    yield Setup(project, catalog, exchange)


@pytest.fixture(name="setup")
def _setup(made: Setup, tmp_path: Path) -> Setup:
    """``made`` with files of its own."""
    project = tmp_path / "project.xknx"
    shutil.copyfile(made.project, project)
    return replace(made, project=project, exchange=list(made.exchange))


def _create(
    tool: ModuleType, setup: Setup, tmp_path: Path, ets: Path | None = None, *more: str
) -> int:
    ets = ets or _recording(tmp_path / "ets.xml", setup.exchange)
    arguments = ["--ets", str(ets), "--project", str(setup.project)]
    arguments += ["--catalog", str(setup.catalog), "--cases", str(tmp_path / "cases")]
    if "--device" not in more:
        arguments += ["--device", _DEVICE]
    return tool.main(["create", *arguments, *more])


def _compare(tool: ModuleType, setup: Setup, tmp_path: Path, *more: str) -> int:
    arguments = ["--catalog", str(setup.catalog), "--cases", str(tmp_path / "cases")]
    return tool.main(["compare", *arguments, *more])


def _cases(tmp_path: Path) -> list[Path]:
    """All the folder has, also what a failed run would leave there."""
    folder = tmp_path / "cases"
    return sorted(folder.iterdir()) if folder.is_dir() else []


def _other_frame(source: str, target: Any, payload: APCI, tpci: Any) -> str:
    telegram = Telegram(
        target, payload=payload, source_address=IndividualAddress(source), tpci=tpci
    )
    frame = CEMIFrame.from_knx(
        bytes.fromhex(_frame(False, DeviceDescriptorRead(0), TDataConnected(0)))
    )
    frame.data = CEMILData.init_from_telegram(telegram)
    return frame.to_knx().hex()


def _with_traffic(path: Path) -> Path:
    """The recording as ETS exports it from a busy bus: times, additional information, other
    devices and group telegrams."""
    head, *rows = path.read_text().split("<Telegram ")
    timed: list[str] = []
    for row in rows:
        raw = row.split('"')[1]
        # Additional information 4: a time stamp.
        raw = raw[:2] + "0404021122" + raw[4:]
        timed.append(f'Timestamp="{_TIME}Z" Service="L_Data.ind" RawData="{raw}" />')
    other = [
        _other_frame(
            _TOOL,
            IndividualAddress("1.1.9"),
            MemoryWrite(0x100, b"\x77"),
            TDataConnected(0),
        ),
        _other_frame(
            "1.1.77",
            GroupAddress("4/5/6"),
            GroupValueWrite(importlib.import_module("xknx.dpt").DPTBinary(1)),
            TDataGroup(),
        ),
        # Another device gets its address.
        _other_frame(
            _TOOL,
            GroupAddress("0/0/0"),
            IndividualAddressSerialWrite(
                b"\x00\xc5\x01\x02\x03\x04", IndividualAddress("1.1.8")
            ),
            TDataBroadcast(),
        ),
        # Cannot be decoded, and is not about the device.
        "2900b4e01101110901",
    ]
    extra = [f'Timestamp="{_TIME}Z" RawData="{raw}" />' for raw in other]
    middle = len(timed) // 2
    timed[middle:middle] = extra
    path.write_text("<Telegram ".join([head, *timed]) + "</CommunicationLog>")
    return path


def test_a_case_keeps_the_download_and_nothing_else(
    tool: ModuleType,
    setup: Setup,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    ets = _with_traffic(_recording(tmp_path / "ets.xml", setup.exchange))
    before = setup.project.read_bytes()
    assert _create(tool, setup, tmp_path, ets) == 0
    assert setup.project.read_bytes() == before
    out = capsys.readouterr().out
    assert "Result: match" in out
    assert "the group addresses of the device (4)" in out

    (case,) = _cases(tmp_path)
    assert case.name.startswith("M-0008_A-")
    assert {path.name for path in case.iterdir()} == {"ets.xml", "device.json"}
    text = "".join(path.read_text() for path in case.iterdir())
    for name in _NAMES:
        assert name not in text
        assert name.encode().hex() not in text
        assert name.encode("utf-16-le").hex() not in text
    for part in ("Smith", "2026", "Timestamp", "P-ABCD", "0404021122"):
        assert part not in text
    assert _SERIAL.hex() not in text.lower()
    assert base64.b64encode(_SERIAL).decode() not in text
    device = json.loads((case / "device.json").read_text())
    assert device.keys() == {"format", "application", "number", "version", "device"}
    assert "access_key" not in device["device"]
    assert device["device"]["parameters"] == [list(_PARAMETER)]
    assert [row["links"] for row in device["device"]["group_objects"]] == [
        [[address, True]] for address in range(0x0901, 0x0905)
    ]

    frames, undecoded = tool.capture.read_frames(case / "ets.xml")
    assert undecoded == []
    assert {str(end) for f in frames for end in (f.source, f.target)} == {
        _DEVICE,
        _TOOL,
    }
    # All of the device's telegrams are still there.
    assert len(frames) == 1 + 2 * len(setup.exchange)

    assert _compare(tool, setup, tmp_path) == 0
    out = capsys.readouterr().out
    assert f"match    {case.name}" in out
    assert "1 match, 0 differs, 0 failed, 0 skipped" in out


def test_giving_the_address_by_serial_number_is_kept_without_it(
    tool: ModuleType, setup: Setup, tmp_path: Path
) -> None:
    setup.exchange.insert(0, (False, Restart()))
    ets = _recording(tmp_path / "ets.xml", setup.exchange)
    write = _other_frame(
        _TOOL,
        GroupAddress("0/0/0"),
        IndividualAddressSerialWrite(_SERIAL, IndividualAddress(_DEVICE)),
        TDataBroadcast(),
    )
    ets.write_text(
        ets.read_text().replace(
            "<Telegram", f'<Telegram RawData="{write}" /><Telegram', 1
        )
    )
    assert _create(tool, setup, tmp_path, ets) == 0
    (case,) = _cases(tmp_path)
    assert _SERIAL.hex() not in (case / "ets.xml").read_text()
    # The restart after it is still no step of the download.
    assert tool.capture.decode_ets(case / "ets.xml", _DEVICE).addressed


def test_a_difference_is_told_and_other_cases_still_count(
    tool: ModuleType,
    setup: Setup,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert _create(tool, setup, tmp_path, None, "--name", "a-good") == 0
    index = next(
        n
        for n, (_, p) in enumerate(setup.exchange)
        if isinstance(p, MemoryExtendedWrite)
    )
    write = setup.exchange[index][1]
    assert isinstance(write, MemoryExtendedWrite)
    data = bytes([write.data[0] ^ 1]) + write.data[1:]
    setup.exchange[index] = (False, MemoryExtendedWrite(write.address, data))
    assert _create(tool, setup, tmp_path, None, "--name", "b-other") == 0
    assert "Result: memory bytes that differ: 1" in capsys.readouterr().out
    # A damaged one, which must not stop the rest.
    (tmp_path / "cases" / "c-broken").mkdir()

    assert _compare(tool, setup, tmp_path) == 1
    out = capsys.readouterr().out
    assert "match    a-good" in out
    assert "differs  b-other  memory bytes that differ: 1" in out
    assert "failed   c-broken  FileNotFoundError" in out
    assert "1 match, 1 differs, 1 failed, 0 skipped" in out
    assert "RESULT" not in out
    assert _compare(tool, setup, tmp_path, "--details") == 1
    out = capsys.readouterr().out
    assert out.count("RESULT diffs") == 1


def test_a_later_change_of_the_editor_is_found(
    tool: ModuleType,
    setup: Setup,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert _create(tool, setup, tmp_path) == 0
    original = tool.capture.device_download

    def without_links(device: Any, catalog: Path) -> Any:
        return original(replace(device, group_objects=()), catalog)

    monkeypatch.setattr(tool.capture, "device_download", without_links)
    capsys.readouterr()
    assert _compare(tool, setup, tmp_path) == 1
    assert "0 match, 1 differs" in capsys.readouterr().out


def test_missing_product_data_skips_the_case(
    tool: ModuleType,
    setup: Setup,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from xknxeditor.catalog import CatalogService

    assert _create(tool, setup, tmp_path) == 0
    empty = tmp_path / "empty" / "catalog.xknxcatalog"
    empty.parent.mkdir()
    CatalogService(empty)
    capsys.readouterr()
    assert _compare(tool, replace(setup, catalog=empty), tmp_path) == 0
    out = capsys.readouterr().out
    assert "skipped" in out
    assert f"application {_APP}" in out
    assert "number 0x7072, version 2.1" in out
    assert "0 match, 0 differs, 0 failed, 1 skipped" in out


def test_a_product_file_that_is_gone_skips_the_case(
    tool: ModuleType,
    setup: Setup,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert _create(tool, setup, tmp_path) == 0
    folder = tmp_path / "copy"
    folder.mkdir()
    # The catalog without the product files beside it.
    for name in ("catalog.xknxcatalog", "knx_master.xml"):
        shutil.copyfile(setup.catalog.parent / name, folder / name)
    with closing(sqlite3.connect(folder / "catalog.xknxcatalog")) as db, db:
        db.execute("UPDATE hardware_programs SET knxprod_path = 'gone.knxprod'")
    capsys.readouterr()
    copied = replace(setup, catalog=folder / "catalog.xknxcatalog")
    assert _compare(tool, copied, tmp_path) == 0
    assert f"the catalog lacks application {_APP}" in capsys.readouterr().out


def _sql(statement: str) -> Callable[[Path], None]:
    def change(project: Path) -> None:
        with closing(sqlite3.connect(project)) as db, db:
            db.execute(statement)

    return change


@pytest.mark.parametrize(
    ("statement", "reason"),
    [
        (
            "UPDATE group_addresses SET security_key = 'AAECAwQFBgcICQoLDA0ODw=='",
            "KNX Secure keys",
        ),
        (
            """UPDATE installations SET extra_attributes = '{"BCUKey": "305419896"}'""",
            "BCU key",
        ),
        (
            "UPDATE projects SET extra_attributes = "
            """'{"ProjectTracingPassword": "secret"}'""",
            "password of the project log",
        ),
    ],
)
def test_a_project_with_keys_is_refused(
    tool: ModuleType,
    setup: Setup,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    statement: str,
    reason: str,
) -> None:
    _sql(statement)(setup.project)
    assert _create(tool, setup, tmp_path) == 2
    err = capsys.readouterr().err
    assert "the project holds" in err
    assert reason in err
    assert _cases(tmp_path) == []


_KEY = bytes(range(16))


@pytest.mark.parametrize(
    ("payload", "reason"),
    [
        (AuthorizeRequest(0x12345678), "BCU key"),
        (KeyWrite(3, 0x12345678), "BCU key"),
        # The security interface object, by its type and by an index nothing tells about.
        (PropertyExtValueWriteCon(17, 1, 56, 1, 1, _KEY), "KNX Secure key"),
        (PropertyValueWrite(40, 56, 1, 1, _KEY), "KNX Secure key"),
        # The key table of a coupler used as Security Proxy.
        (PropertyExtValueWriteCon(6, 1, 81, 1, 1, _KEY), "KNX Secure key"),
        (PropertyExtValueWriteCon(11, 1, 76, 1, 1, b"Hall"), "IP settings"),
        (
            SecureAPDU.from_knx(bytes.fromhex("03f1100000000000010203040506070809")),
            "KNX Data Secure",
        ),
    ],
)
def test_a_recording_with_keys_is_refused(
    tool: ModuleType,
    setup: Setup,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    payload: APCI,
    reason: str,
) -> None:
    setup.exchange.insert(4, (False, payload))
    assert _create(tool, setup, tmp_path) == 2
    assert reason in capsys.readouterr().err
    assert _cases(tmp_path) == []


def test_a_serial_number_elsewhere_in_the_recording_is_refused(
    tool: ModuleType,
    setup: Setup,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Read in two parts, so that no telegram has all of it, and written over afterwards.
    setup.exchange[4:4] = [
        (False, MemoryRead(0x0300, 3)),
        (True, MemoryResponse(0x0300, _SERIAL[:3])),
        (False, MemoryRead(0x0303, 3)),
        (True, MemoryResponse(0x0303, _SERIAL[3:])),
        (False, MemoryWrite(0x0300, bytes(6))),
    ]
    assert _create(tool, setup, tmp_path) == 2
    assert "serial number" in capsys.readouterr().err
    assert _cases(tmp_path) == []


def test_a_name_in_the_memory_of_the_device_needs_a_yes(
    tool: ModuleType,
    setup: Setup,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    setup.exchange[4:4] = [
        (False, MemoryRead(0x0300, 8)),
        (True, MemoryResponse(0x0300, _NAMES[0].encode()[:8])),
        (False, MemoryRead(0x0308, 5)),
        (True, MemoryResponse(0x0308, _NAMES[0].encode()[8:])),
    ]
    assert _create(tool, setup, tmp_path) == 2
    err = capsys.readouterr().err
    assert _NAMES[0] in err
    assert "--keep-names" in err
    assert _cases(tmp_path) == []
    assert _create(tool, setup, tmp_path, None, "--keep-names") == 0
    assert f"names of the project: {_NAMES[0]}" in capsys.readouterr().out


def test_texts_in_parameters_are_pointed_out(
    tool: ModuleType,
    setup: Setup,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from xknxeditor.proj import ProjectService

    def set_text(text: str) -> None:
        projects = ProjectService()
        pid = projects.open(setup.project)
        projects.set_parameter(pid, projects.devices(pid)[0].id, _TEXT, text)
        projects.close(pid)

    # Made of a name of the project, and another text.
    set_text(f"{_NAMES[2]} 2")
    assert _create(tool, setup, tmp_path) == 2
    assert _NAMES[2] in capsys.readouterr().err
    set_text("Foyer")
    assert _create(tool, setup, tmp_path) == 0
    out = capsys.readouterr().out
    assert "check them for names and passwords: 'Foyer'" in out


def test_a_device_that_is_not_there(
    tool: ModuleType,
    setup: Setup,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert _create(tool, setup, tmp_path, None, "--device", "1.1.9") == 2
    assert "1.1.9 received no management writes" in capsys.readouterr().err
    _sql("UPDATE devices SET address = 6")(setup.project)
    assert _create(tool, setup, tmp_path) == 2
    assert f"{_DEVICE} is not in the project" in capsys.readouterr().err
    assert _cases(tmp_path) == []


def test_an_incomplete_recording(
    tool: ModuleType,
    setup: Setup,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    whole = _recording(tmp_path / "whole.xml", setup.exchange).read_text()
    rows = whole.split("<Telegram ")
    # One telegram in the middle is missing.
    middle = next(
        n for n, row in enumerate(rows) if n > 20 and len(row.split('"')[1]) > 30
    )
    gap = tmp_path / "gap.xml"
    gap.write_text("<Telegram ".join(rows[:middle] + rows[middle + 1 :]))
    assert _create(tool, setup, tmp_path, gap) == 2
    assert "the recording is incomplete" in capsys.readouterr().err
    assert _cases(tmp_path) == []

    # One that ends too early has no gap: the steps after it are the difference.
    early = _recording(tmp_path / "early.xml", setup.exchange[:-6])
    assert _create(tool, setup, tmp_path, early) == 0
    assert "Result: match" not in capsys.readouterr().out
    assert _compare(tool, setup, tmp_path) == 1


def test_a_reduced_recording_that_compares_differently_is_refused(
    tool: ModuleType,
    setup: Setup,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    write = tool._write_recording
    # Without the restart and its acknowledgement at the end.
    monkeypatch.setattr(
        tool, "_write_recording", lambda path, frames: write(path, frames[:-2])
    )
    assert _create(tool, setup, tmp_path) == 2
    assert "does not compare like the whole one" in capsys.readouterr().err
    assert _cases(tmp_path) == []


def test_names_and_folders_of_cases(
    tool: ModuleType,
    setup: Setup,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert _compare(tool, setup, tmp_path) == 2
    assert "No test cases in" in capsys.readouterr().err
    assert _create(tool, setup, tmp_path, None, "--name", "../elsewhere") == 2
    assert "is not a folder name" in capsys.readouterr().err
    assert _create(tool, setup, tmp_path, None, "--name", "one") == 0
    assert _create(tool, setup, tmp_path, None, "--name", "one") == 2
    assert "exists already" in capsys.readouterr().err
    assert [path.name for path in _cases(tmp_path)] == ["one"]
    assert _compare(tool, replace(setup, catalog=tmp_path / "no"), tmp_path) == 2
    assert "Catalog not found" in capsys.readouterr().err


def test_the_default_folder_is_outside_the_repository(tool: ModuleType) -> None:
    repository = Path(__file__).parents[3].resolve()
    assert repository not in tool.default_cases().resolve().parents
