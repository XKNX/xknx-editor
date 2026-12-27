"""The cache folder: its size and clearing it, and the product data cache kept elsewhere before."""

from __future__ import annotations

from pathlib import Path

import pytest

from xknxeditor.app import cache
from xknxeditor.app.log_file import log_dir
from xknxeditor.app.settings import config_dir


@pytest.fixture
def cache_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "cache"
    monkeypatch.setattr(
        cache.platformdirs, "user_cache_dir", lambda *_a, **_k: str(root)
    )
    return root


def _entries(folder: Path, *names: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    for name in names:
        (folder / name).write_bytes(b"x" * 10)


def test_the_old_product_cache_is_deleted_and_not_taken_over(
    tmp_path: Path, cache_root: Path
) -> None:
    old = tmp_path / "data" / "ir_cache"
    _entries(old, "a.pkl", "b.pkl")
    cache.remove_old_product_cache(old)
    assert not old.exists()
    assert old.parent.is_dir()
    assert not cache.product_cache_dir().exists()


def test_the_present_product_cache_stays_as_it_is(
    tmp_path: Path, cache_root: Path
) -> None:
    old = tmp_path / "data" / "ir_cache"
    _entries(old, "a.pkl", "b.pkl")
    _entries(cache.product_cache_dir(), "b.pkl", "c.pkl")
    (old / "b.pkl").write_bytes(b"old")
    cache.remove_old_product_cache(old)
    assert not old.exists()
    names = sorted(p.name for p in cache.product_cache_dir().iterdir())
    assert names == ["b.pkl", "c.pkl"]
    assert (cache.product_cache_dir() / "b.pkl").read_bytes() == b"x" * 10


def test_an_old_product_cache_that_can_not_be_deleted_is_not_taken_over(
    tmp_path: Path, cache_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = tmp_path / "data" / "ir_cache"
    _entries(old, "a.pkl")

    def refuse(*_args: object, **_kwargs: object) -> None:
        raise PermissionError

    for name in ("unlink", "rmdir", "rename"):
        monkeypatch.setattr(cache.os, name, refuse)
    cache.remove_old_product_cache(old)
    assert (old / "a.pkl").exists()
    assert not cache.product_cache_dir().exists()


def test_no_old_product_cache(tmp_path: Path, cache_root: Path) -> None:
    cache.remove_old_product_cache(tmp_path / "missing")
    assert not cache.product_cache_dir().exists()


def test_clear_frees_every_file(cache_root: Path) -> None:
    _entries(cache.product_cache_dir(), "a.pkl", "b.pkl")
    _entries(cache.docs_cache_dir(), "manual.pdf")
    assert cache.cache_size() == 30
    assert cache.clear_cache() == 30
    assert cache.cache_size() == 0
    # The folders stay, for whatever is cached next.
    assert cache.product_cache_dir().is_dir()


def test_cache_has_files_only_with_a_file(cache_root: Path) -> None:
    # No folder yet, then only empty folders: nothing to clear.
    assert not cache.cache_has_files()
    (cache_root / "products" / "nested").mkdir(parents=True)
    assert not cache.cache_has_files()
    _entries(cache_root / "products" / "nested", "a.pkl")
    assert cache.cache_has_files()


def _link(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
    except OSError:
        pytest.skip("this user may not make links")


def test_clear_leaves_alone_what_links_in_the_cache_lead_to(
    tmp_path: Path, cache_root: Path
) -> None:
    projects = tmp_path / "projects"
    _entries(projects, "house.xknx", "house.xknx.bak")
    _entries(cache.docs_cache_dir(), "manual.pdf")
    _link(cache_root / "linked folder", projects)
    _link(cache.docs_cache_dir() / "linked file", projects / "house.xknx")
    (projects / "house.xknx").write_bytes(b"x" * 100_000)
    # The linked project is neither counted nor deleted.
    assert cache.cache_size() < 100_000
    assert cache.clear_cache() < 100_000
    assert not (cache.docs_cache_dir() / "manual.pdf").exists()
    assert (projects / "house.xknx").stat().st_size == 100_000
    assert (projects / "house.xknx.bak").exists()
    assert not cache.cache_has_files()


def test_a_file_that_cannot_be_deleted_is_not_counted(
    cache_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _entries(cache.docs_cache_dir(), "a.pdf", "in use.pdf", "z.pdf")
    unlink = Path.unlink

    def refuse(path: Path, missing_ok: bool = False) -> None:
        if path.name == "in use.pdf":
            raise PermissionError
        unlink(path, missing_ok)

    monkeypatch.setattr(Path, "unlink", refuse)
    assert cache.clear_cache() == 20
    assert [p.name for p in cache.docs_cache_dir().iterdir()] == ["in use.pdf"]


def test_the_cache_is_apart_from_projects_settings_and_logs() -> None:
    folder = cache.cache_dir()
    for other in (config_dir(), log_dir()):
        assert folder != other
        assert folder not in other.parents
