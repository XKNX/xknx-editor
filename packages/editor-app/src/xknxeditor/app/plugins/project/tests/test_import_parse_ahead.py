"""While a .knxproj's project is read, helper processes already parse its application programs."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from xknxproject.exceptions import InvalidPasswordException

import xknxeditor.proj
from packages.proj.tests.project_model_fixture import knxproj_fixture, knxproj_variant
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.prod import parse_cache
from xknxeditor.prod.errors import ImportCancelled


@pytest.fixture
def service(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> ProjectService:
    """With a helper process also for an application program as small as the fixture's."""
    monkeypatch.setattr(parse_cache, "worker_processes", lambda sizes: int(bool(sizes)))
    project = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    project.set_logger(Logger(LogService(), "project"))
    return project


def _while_reading(monkeypatch: pytest.MonkeyPatch, step: Any) -> None:
    """Call ``step`` once the project has been read, before the import goes on."""
    read = xknxeditor.proj.import_knxproj

    def then(*args: Any, **kwargs: Any) -> str:
        pid = read(*args, **kwargs)
        step()
        return pid

    monkeypatch.setattr(xknxeditor.proj, "import_knxproj", then)


def _parsing(
    service: ProjectService, monkeypatch: pytest.MonkeyPatch, parse: Any
) -> None:
    monkeypatch.setattr(service._catalog, "parse_project_products", parse)  # pyright: ignore[reportPrivateUsage]


def test_the_programs_are_parsed_while_the_project_is_read(
    service: ProjectService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    parsed = threading.Event()
    service.product_import_share = lambda share: parsed.set() if share == 1 else None

    def parsed_by_now() -> None:
        assert parsed.wait(60)

        def no_pool(*_args: Any, **_kwargs: Any) -> Any:
            raise AssertionError("parsed again")

        monkeypatch.setattr(parse_cache, "ProcessPoolExecutor", no_pool)

    _while_reading(monkeypatch, parsed_by_now)
    service.import_knxproj(knxproj_fixture(), tmp_path / "p.xknx")
    assert [d.app is not None for d in service.devices] == [True]
    assert service.unloaded_devices == []


@pytest.mark.parametrize("password", [None, "wrong"])
def test_nothing_is_parsed_without_the_right_password(
    service: ProjectService,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    password: str | None,
) -> None:
    def parse(*_args: Any, **_kwargs: Any) -> Any:
        calls.append("parsed")

    calls: list[str] = []
    _parsing(service, monkeypatch, parse)
    source = knxproj_variant(tmp_path / "p.knxproj", password="secret")
    with pytest.raises(InvalidPasswordException):
        service.import_knxproj(source, tmp_path / "p.xknx", password=password)
    for thread in threading.enumerate():
        if thread.name == "parse-ahead":
            thread.join(30)
    assert calls == []


def test_an_import_goes_on_when_parsing_ahead_fails(
    service: ProjectService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def parse(*_args: Any, **_kwargs: Any) -> Any:
        raise OSError("no helper process")

    _parsing(service, monkeypatch, parse)
    service.import_knxproj(knxproj_fixture(), tmp_path / "p.xknx")
    assert [d.app is not None for d in service.devices] == [True]


@pytest.mark.parametrize("ends", ["cancelled", "failed"])
def test_parsing_stops_with_the_import(
    service: ProjectService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ends: str
) -> None:
    stopped = threading.Event()

    def parse(*_args: Any, cancel: threading.Event, **_kwargs: Any) -> Any:
        while not cancel.is_set():
            time.sleep(0.01)
        stopped.set()
        raise ImportCancelled

    _parsing(service, monkeypatch, parse)
    cancel = threading.Event()

    def end() -> None:
        if ends == "failed":
            raise OSError("disk full")
        # While the import already waits for the parse.
        threading.Timer(0.3, cancel.set).start()

    _while_reading(monkeypatch, end)
    with pytest.raises(OSError if ends == "failed" else ImportCancelled):
        service.import_knxproj(knxproj_fixture(), tmp_path / "p.xknx", cancel=cancel)
    assert stopped.wait(10)
    assert not (tmp_path / "p.xknx").exists()


def test_cancel_stops_the_parsing_while_the_project_is_still_read(
    service: ProjectService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def parse(*_args: Any, cancel: threading.Event, **_kwargs: Any) -> Any:
        while not cancel.is_set():  # as the parse asks between two looks at its helpers
            time.sleep(0.01)
        stopped.set()
        raise ImportCancelled

    def still_reading() -> None:
        cancel.set()
        assert stopped.wait(10)

    stopped, cancel = threading.Event(), threading.Event()
    _parsing(service, monkeypatch, parse)
    _while_reading(monkeypatch, still_reading)
    with pytest.raises(ImportCancelled):
        service.import_knxproj(knxproj_fixture(), tmp_path / "p.xknx", cancel=cancel)


@pytest.mark.parametrize("ends", ["cancelled", "failed"])
def test_no_progress_is_told_once_the_import_has_ended(
    service: ProjectService, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, ends: str
) -> None:
    """A helper that is done just then would write into the window of what follows."""
    heard: list[object] = []
    ended, told = threading.Event(), threading.Event()

    def parse(
        *_args: Any,
        progress: Callable[[int, int], None],
        parsed_share: Callable[[float], None],
        **_kwargs: Any,
    ) -> Any:
        parsed_share(0.5)
        begun.set()
        assert ended.wait(60)
        progress(1, 1)
        parsed_share(1.0)
        told.set()
        raise ImportCancelled

    def end() -> None:
        assert begun.wait(60)
        if ends == "failed":
            raise OSError("disk full")
        cancel.set()

    begun, cancel = threading.Event(), threading.Event()
    _parsing(service, monkeypatch, parse)
    _while_reading(monkeypatch, end)
    service.product_import_progress = lambda done, total: heard.append((done, total))
    service.product_import_share = heard.append
    with pytest.raises(OSError if ends == "failed" else ImportCancelled):
        service.import_knxproj(knxproj_fixture(), tmp_path / "p.xknx", cancel=cancel)
    ended.set()
    assert told.wait(10)
    assert heard == [0.5]
