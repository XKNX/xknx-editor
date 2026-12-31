"""The manuals ``catalog_docs_fetch`` keeps: each is there completely or not at all, and one that
cannot be kept is read all the same."""

from __future__ import annotations

import json
import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from typing import Any

import pytest
from fastmcp import Client

from editor_mcp.tests.server_support import _build, _data
from editor_mcp.tools import catalog
from xknxeditor.app.tests.full_disk_support import fill_disk

_URL = "https://knx.org/manual.md"
_OTHER = "https://knx.org/other.md"
_MANUAL = b"# Manual\n" + b"a line of the manual\n" * 5000


class Web:
    """Answers each download with ``content`` and notes its URL."""

    def __init__(self) -> None:
        self.content = _MANUAL
        self.asked: list[str] = []

    def get(self, url: str) -> bytes:
        self.asked.append(url)
        return self.content


@pytest.fixture
def folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "docs"
    monkeypatch.setattr(catalog, "docs_cache_dir", lambda: folder)
    monkeypatch.setattr(catalog, "_MEM_CACHE", {})
    return folder


@pytest.fixture
def online(folder: Path, monkeypatch: pytest.MonkeyPatch) -> Web:
    web = Web()
    monkeypatch.setattr(catalog, "_http_get", web.get)
    return web


def _restart() -> None:
    catalog._MEM_CACHE.clear()


def _listed() -> list[str]:
    return sorted(catalog._read_index().values())


def test_a_manual_that_cannot_be_kept_is_read_and_downloaded_again(
    folder: Path,
    online: Web,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    with monkeypatch.context() as patch, caplog.at_level(logging.WARNING):
        failed = fill_disk(patch)
        assert catalog._download_doc(_URL) == _MANUAL
        assert failed
    assert f"The manual {_URL} could not be kept" in caplog.text
    assert list(folder.iterdir()) == []

    _restart()
    assert catalog._download_doc(_URL) == _MANUAL
    assert online.asked == [_URL, _URL]
    assert _listed() == [_URL]
    _restart()
    assert catalog._download_doc(_URL) == _MANUAL
    assert online.asked == [_URL, _URL]


def test_a_refresh_that_cannot_be_kept_leaves_the_older_manual(
    folder: Path, online: Web, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalog._download_doc(_URL)
    before = {file: file.read_bytes() for file in folder.iterdir()}
    online.content = b"# Newer\n" * 5000
    with monkeypatch.context() as patch:
        fill_disk(patch)
        assert catalog._download_doc(_URL, refresh=True) == online.content
    assert {file: file.read_bytes() for file in folder.iterdir()} == before


def test_a_list_that_cannot_be_written_stays_and_gets_the_manual_later(
    folder: Path,
    online: Web,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    catalog._download_doc(_URL)
    before = catalog._index_path().read_bytes()
    with monkeypatch.context() as patch, caplog.at_level(logging.WARNING):
        # Only the list has the URL in it.
        failed = fill_disk(patch, _OTHER)
        assert catalog._download_doc(_OTHER) == _MANUAL
        assert failed
    assert f"The manual {_OTHER} is not in the list" in caplog.text
    assert catalog._index_path().read_bytes() == before
    assert len(list(folder.iterdir())) == 3

    _restart()
    assert catalog._download_doc(_OTHER) == _MANUAL
    assert online.asked == [_URL, _OTHER]
    assert _listed() == [_URL, _OTHER]


@pytest.mark.parametrize("damaged", [None, b"", b'{"a": "htt', b"\xff\xfe", b"[]"])
async def test_manuals_are_listed_after_the_list_was_lost(
    tmp_path: Path, online: Web, folder: Path, damaged: bytes | None
) -> None:
    catalog._download_doc(_URL)
    if damaged is None:
        catalog._index_path().unlink()
    else:
        catalog._index_path().write_bytes(damaged)
    _restart()

    async def listed(client: Client[Any]) -> list[str]:
        cached = await _data(client, "catalog_docs_cached")
        return sorted(item["url"] for item in cached["items"])

    mcp, _project = _build(tmp_path)
    async with Client(mcp) as client:
        assert await listed(client) == []
        await _data(client, "catalog_docs_fetch", url=_OTHER)
        assert await listed(client) == [_OTHER]
        # One from before is read without a download, and is in the list again.
        result = await _data(client, "catalog_docs_fetch", url=_URL)
        assert result["total_chars"] == len(_MANUAL)
        assert await listed(client) == [_URL, _OTHER]
    assert online.asked == [_URL, _OTHER]


def test_a_list_that_cannot_be_read_is_not_replaced(
    online: Web, monkeypatch: pytest.MonkeyPatch
) -> None:
    catalog._download_doc(_URL)
    index = catalog._index_path()
    read_text = Path.read_text

    def locked(path: Path, *args: Any, **kwargs: Any) -> str:
        if path == index:
            raise PermissionError("in use")
        return read_text(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "read_text", locked)
        assert catalog._download_doc(_OTHER) == _MANUAL
    assert list(json.loads(index.read_bytes()).values()) == [_URL]


def test_a_manual_is_read_without_a_folder_to_keep_it(
    folder: Path, online: Web
) -> None:
    folder.write_bytes(b"a file in the place of the folder")
    assert catalog._download_doc(_URL) == _MANUAL
    assert folder.read_bytes() == b"a file in the place of the folder"


def test_manuals_fetched_at_the_same_time_are_all_listed(
    online: Web, monkeypatch: pytest.MonkeyPatch
) -> None:
    urls = [f"https://knx.org/{number}.md" for number in range(8)]
    together = Barrier(len(urls), timeout=60)

    def get(url: str) -> bytes:
        together.wait()
        return _MANUAL

    monkeypatch.setattr(catalog, "_http_get", get)
    with ThreadPoolExecutor(len(urls)) as pool:
        assert list(pool.map(catalog._download_doc, urls)) == [_MANUAL] * len(urls)
    assert _listed() == urls
