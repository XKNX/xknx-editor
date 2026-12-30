"""What the exports of a project tell about characters its file cannot hold (the texts written
without them, and the parameter values that stop the export) and about damaged product files."""

from __future__ import annotations

import io
import sqlite3
import zipfile
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import pytest
from sqlalchemy.orm import Session

from editor_gui import classic as main
from editor_gui.strings import S
from editor_gui.tests.app_patch import patch_app_global
from xknxeditor.app.concurrency import MainThreadExecutor
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.proj import export_knxproj
from xknxeditor.proj.core.project_store import StoreFormat
from xknxeditor.proj.db import make_engine, url_for
from xknxeditor.proj.models import Device, GroupAddress, Line, Parameter, Segment

_WAIT_SECONDS = 60
_MODES = pytest.mark.parametrize("mode", ["archive", "local", "store"])


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    path = tmp_path / "p.xknx"
    project = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    project.new(path)
    project.create_group_address("1/0/1", "Licht")
    project.close()
    with Session(make_engine(url_for(path))) as session:
        session.query(GroupAddress).one().name = "Licht\x0bKüche"
        session.commit()
    project.open(path)

    def offline(*args: Any, **kwargs: Any) -> Any:
        return export_knxproj(*args, **{**kwargs, "fetch_master": False})

    patch_app_global(monkeypatch, "export_knxproj", offline)
    signed = SimpleNamespace(
        certificate_written=True,
        validation_ok=True,
        license_name="Owner",
        licensed_devices=1,
        notes=(),
    )
    patch_app_global(monkeypatch, "ets_local_sign", lambda *_, **__: signed)
    yield SimpleNamespace(
        _project_service=project,
        _catalog_service=project._catalog,  # pyright: ignore[reportPrivateUsage]
        _projectstore_format=StoreFormat.ETS6,
        _progress_running=False,
        _myknx_thread=None,
        _ui_executor=MainThreadExecutor(),
        _export_remove_unused=False,
        _export_schema="23",
        _export_for_editor=False,
        _ets_is5=False,
        _signing_warning_acknowledged=True,
        _export_summary=None,
        _log=Mock(),
        _begin_progress=Mock(),
        set_progress=Mock(),
        _show_ets_result=Mock(),
        _show_export_failure=Mock(),
        _warn_toast=Mock(),
    )
    project.close()


def _export(app: Any, mode: str, tmp_path: Path) -> None:
    session = app._project_service.download_generation
    if mode == "store":
        main.KnxGuiApp._export_to_ets6_projectstore(  # pyright: ignore[reportPrivateUsage]
            app,
            tmp_path / "store",
            "8084aff1-f6d2-4368-b7f8-186ae9dadcaa",
            session,
            create_copy=False,
        )
    elif mode == "archive":
        main.KnxGuiApp._do_export_knxproj(app, str(tmp_path / "out.knxproj"), session)  # pyright: ignore[reportPrivateUsage]
    else:
        main.KnxGuiApp._do_export_via_ets(  # pyright: ignore[reportPrivateUsage]
            app, str(tmp_path / "out.knxproj"), session, accept_untested=True
        )
    app._myknx_thread.join(timeout=_WAIT_SECONDS)
    assert not app._myknx_thread.is_alive()


@_MODES
def test_the_texts_are_named(app: Any, tmp_path: Path, mode: str) -> None:
    _export(app, mode, tmp_path)
    app._show_export_failure.assert_not_called()
    app._log.error.assert_not_called()
    notice = f'{S.EXPORT_CLEANED_TEXTS} "Licht Küche"'
    if mode == "archive":
        # The window after the export lists them.
        assert [str(t) for t in app._export_summary.cleaned_texts] == ["Licht Küche"]
    elif mode == "local":
        (message,) = app._show_ets_result.call_args.args
        assert message.endswith(notice)
    else:
        app._warn_toast.assert_called_once_with(notice)


@_MODES
def test_a_parameter_value_stops_the_export_and_is_named(
    app: Any, tmp_path: Path, mode: str
) -> None:
    project = app._project_service
    path = project.path
    project.close()
    with Session(make_engine(url_for(path))) as session:
        line = session.query(Line).filter(Line.address != 0).first()
        assert line is not None
        segment = line.segments[0] if line.segments else Segment(number=0, line=line)
        device = Device(address=9, name="Display", product_ref_id="M-0001_H-1_P-1")
        device.parameters = [
            Parameter(ref_id=f"M-0001_A-1_P-{n}_R-{n}", value=f"Hello\x0b{n}")
            for n in range(1, 8)
        ]
        segment.devices.append(device)
        session.commit()
        address = f"{line.area.address}.{line.address}.9"
    project.open(path)

    _export(app, mode, tmp_path)

    if mode == "store":
        (reason,) = app._warn_toast.call_args.args
        assert not (tmp_path / "store").exists() or not list(
            (tmp_path / "store").iterdir()
        )
    else:
        _dest, reason = app._show_export_failure.call_args.args
        assert not (tmp_path / "out.knxproj").exists()
    lines = reason.split("\n")
    assert lines[0] == S.EXPORT_FAILED_CONTROL_CHARACTERS
    assert lines[2] == f'{address} Display: "Hello 1"'
    assert lines[-2:] == [f'{address} Display: "Hello 5"', "…"]


@_MODES
@pytest.mark.parametrize("count", [1, 7])
def test_damaged_product_files_stop_the_export_and_are_named(
    app: Any, tmp_path: Path, mode: str, count: int
) -> None:
    names = [f"M-0001/Baggages/{n}.bin" for n in range(count)]
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name in names:
            archive.writestr(name, b"product data")
    damaged = buffer.getvalue().replace(b"product data", b"product_data")
    project = app._project_service
    path = project.path
    project.close()
    with closing(sqlite3.connect(path)) as db:
        db.execute("UPDATE projects SET imported_product_members = ?", (damaged,))
        db.commit()
    project.open(path)

    _export(app, mode, tmp_path)

    if mode == "store":
        (reason,) = app._warn_toast.call_args.args
        assert not list(tmp_path.glob("store/*"))
    else:
        _dest, reason = app._show_export_failure.call_args.args
        assert not (tmp_path / "out.knxproj").exists()
    heading, _blank, *listed = reason.split("\n")
    assert heading == S.EXPORT_FAILED_DAMAGED_FILES(count)
    assert listed == (names if count == 1 else [*names[:5], "…"])
