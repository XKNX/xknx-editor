"""An application program that cannot be read ends the load of a ``.knxprod``; with ``unreadable`` (as
for the product data of a project) it is left out, and the others are loaded."""

from __future__ import annotations

import io
import threading
import zipfile
from concurrent.futures import Future
from pathlib import Path
from typing import Any

import pytest

from xknxeditor.prod import load, parse_cache
from xknxeditor.prod.errors import ImportCancelled

_MASTER = (
    '<?xml version="1.0" encoding="utf-8"?>'
    '<KNX xmlns="http://knx.org/xml/project/20"><MasterData Id="MD-1" Version="1" '
    'Signature="QUJD"><Manufacturers><Manufacturer Id="M-00FA" KnxManufacturerId="250" '
    'Name="Test" DefaultLanguage="en-US" /></Manufacturers></MasterData></KNX>'
)
_IDS = [f"M-00FA_A-000{number}-01-0000" for number in (1, 2, 3)]
_FIRST, _BROKEN, _LAST = _IDS


def _application(app_id: str, dynamic: str = "") -> bytes:
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<KNX xmlns="http://knx.org/xml/project/20"><ManufacturerData>'
        '<Manufacturer RefId="M-00FA"><ApplicationPrograms>'
        f'<ApplicationProgram Id="{app_id}" ApplicationNumber="1" ApplicationVersion="1" '
        'ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="App" '
        'LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US" '
        'DynamicTableManagement="false" Linkable="false"><Static />'
        f"<Dynamic>{dynamic}</Dynamic></ApplicationProgram></ApplicationPrograms>"
        "</Manufacturer></ManufacturerData></KNX>"
    ).encode()


_UNKNOWN_ELEMENT = _application(_BROKEN, "<NoSuchElement />")
_NEWER_SCHEMA = _application(_BROKEN).replace(b"project/20", b"project/99")


def _archive(**changed: bytes) -> bytes:
    """A product archive of the three applications, those in ``changed`` with other content."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("knx_master.xml", _MASTER)
        for app_id in _IDS:
            archive.writestr(
                f"M-00FA/{app_id}.xml", changed.get(app_id) or _application(app_id)
            )
    return buffer.getvalue()


def _damaged_member() -> bytes:
    """An archive whose second application does not match its checksum."""
    return _archive(**{_BROKEN: _application(_BROKEN, "<!--intact-->")}).replace(
        b"<!--intact-->", b"<!--broken-->"
    )


@pytest.fixture(params=["no cache", "this process", "helper process"])
def cache_dir(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Path | None:
    helpers = request.param == "helper process"
    monkeypatch.setattr(
        parse_cache, "worker_processes", lambda sizes: int(helpers and bool(sizes))
    )
    return None if request.param == "no cache" else tmp_path


@pytest.mark.parametrize(
    "content",
    [
        _archive(**{_BROKEN: _UNKNOWN_ELEMENT}),
        _archive(**{_BROKEN: _NEWER_SCHEMA}),
        _archive(**{_BROKEN: b"no XML"}),
        _damaged_member(),
    ],
    ids=["unknown element", "newer schema", "no XML", "damaged member"],
)
def test_one_that_cannot_be_read_is_left_out(
    content: bytes, cache_dir: Path | None
) -> None:
    left_out: list[str] = []
    done: list[tuple[int, int]] = []
    registry = load(
        content,
        require_catalog=False,
        cache_dir=cache_dir,
        progress=lambda *counts: done.append(counts),
        unreadable=lambda app_id, _error: left_out.append(app_id),
    )
    assert left_out == [_BROKEN]
    assert sorted(registry.applications) == [_FIRST, _LAST]
    assert registry.applications[_LAST].program.id == _LAST
    assert done[-1] == (3, 3)


def test_all_of_them(cache_dir: Path | None) -> None:
    left_out: list[str] = []
    registry = load(
        _archive(**{i: _application(i, "<NoSuchElement />") for i in _IDS}),
        require_catalog=False,
        cache_dir=cache_dir,
        unreadable=lambda app_id, _error: left_out.append(app_id),
    )
    assert left_out == _IDS
    assert registry.applications == {}


@pytest.mark.parametrize("content", [_UNKNOWN_ELEMENT, _NEWER_SCHEMA])
def test_without_the_callback_it_ends_the_load(
    content: bytes, cache_dir: Path | None
) -> None:
    with pytest.raises(Exception, match=r"NoSuchElement|99"):
        load(_archive(**{_BROKEN: content}), require_catalog=False, cache_dir=cache_dir)


def test_one_that_only_a_helper_process_cannot_read_is_there(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    class FailingPool:
        def __init__(self, **_kwargs: Any) -> None: ...

        def __enter__(self) -> FailingPool:
            return self

        def __exit__(self, *_args: object) -> None: ...

        def submit(self, *_args: object) -> Future[Any]:
            handed_over.append(True)
            future = Future[Any]()
            future.set_exception(ValueError("only here"))
            return future

    handed_over: list[bool] = []
    monkeypatch.setattr(parse_cache, "worker_processes", lambda sizes: int(bool(sizes)))
    monkeypatch.setattr(parse_cache, "ProcessPoolExecutor", FailingPool)
    left_out: list[str] = []
    registry = load(
        _archive(),
        require_catalog=False,
        cache_dir=tmp_path,
        unreadable=lambda app_id, _error: left_out.append(app_id),
    )
    assert handed_over
    assert left_out == []
    assert sorted(registry.applications) == _IDS


def _wrapped(cause: BaseException) -> Exception:
    error = ValueError("cannot parse")
    error.__cause__ = cause
    return error


@pytest.mark.parametrize(
    "error",
    [
        ImportCancelled(),
        MemoryError(),
        OSError("disk"),
        _wrapped(MemoryError()),
    ],
    ids=["cancel", "memory", "disk", "memory, wrapped"],
)
@pytest.mark.parametrize("where", ["to_ir", "detect_version"])
def test_what_is_no_fault_of_the_program_ends_the_load(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: Exception, where: str
) -> None:
    real = getattr(parse_cache, where)

    def fail(xml: bytes, *args: object) -> object:
        if b"<ApplicationProgram " in xml:  # not the master data
            raise error
        return real(xml, *args)

    if where == "detect_version":  # when the helper processes are prepared
        monkeypatch.setattr(
            parse_cache, "worker_processes", lambda sizes: int(bool(sizes))
        )
    monkeypatch.setattr(parse_cache, where, fail)
    left_out: list[str] = []
    with pytest.raises(type(error)):
        load(
            _archive(),
            require_catalog=False,
            cache_dir=tmp_path,
            unreadable=lambda app_id, _error: left_out.append(app_id),
        )
    assert left_out == []


def test_cancel_after_one_was_left_out(cache_dir: Path | None) -> None:
    cancel = threading.Event()
    with pytest.raises(ImportCancelled):
        load(
            _archive(**{_BROKEN: _UNKNOWN_ELEMENT}),
            require_catalog=False,
            cache_dir=cache_dir,
            cancel=cancel,
            unreadable=lambda _app_id, _error: cancel.set(),
        )
