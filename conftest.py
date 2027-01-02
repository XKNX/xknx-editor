"""Shared by the tests of all packages and the app: the same application XML is
parsed only once per process, and no test uses the data folder of the user."""

import hashlib
import os
import pickle
import tempfile
from pathlib import Path

import pytest

from xknxeditor.app.translation_files import compile_outdated
from xknxeditor.namespaces import current_parse_progress
from xknxeditor.namespaces.intermediate.knx import Knx
from xknxeditor.prod import parse_cache
from xknxeditor.prod.data import to_ir
from xknxeditor.prod.gc_pause import gc_paused

# These test the parser itself, so they always parse.
_PARSER_TESTS = [
    Path(__file__).parent / "packages" / name for name in ("namespaces", "prod")
]
# The pickled parses by the hash of their XML and its schema version.
_parsed: dict[tuple[bytes, str], bytes] = {}


def pytest_configure(config: pytest.Config) -> None:
    """The editor's data folder (``xknxeditor.app.settings.config_dir``) is a temporary one, one per
    test process: many tests open a project or the catalog, which read and write there.

    Set in the environment, it also holds for modules that imported ``config_dir`` themselves and
    for the processes a test starts. A test can still replace ``config_dir`` with a folder of its own.
    """
    folder = tempfile.TemporaryDirectory(
        prefix="xknx-editor-tests-", ignore_cleanup_errors=True
    )
    config.add_cleanup(folder.cleanup)
    # What platformdirs asks first: on Linux and macOS, and on Windows.
    for name in ("XDG_DATA_HOME", "WIN_PD_OVERRIDE_LOCAL_APPDATA"):
        os.environ[name] = folder.name
    # Once, before the test processes of pytest-xdist start: a fresh checkout has none compiled.
    if not hasattr(config, "workerinput"):
        compile_outdated(Path(__file__).parent)


def _parse_once(xml_bytes: bytes, version: str) -> Knx:
    """``to_ir``, parsing the same XML only once. Every call returns objects of its own, so a test
    can change them."""
    key = (hashlib.sha256(xml_bytes).digest(), version)
    if (stored := _parsed.get(key)) is not None:
        if (report := current_parse_progress()) is not None:
            report(len(xml_bytes))
        with gc_paused():
            return pickle.loads(stored)
    knx = to_ir(xml_bytes, version)
    _parsed[key] = pickle.dumps(knx, pickle.HIGHEST_PROTOCOL)
    return knx


@pytest.fixture(autouse=True)
def _parse_products_once(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Most tests with a product use the same few files, and parsing one takes about a second."""
    if not any(request.path.is_relative_to(folder) for folder in _PARSER_TESTS):
        monkeypatch.setattr(parse_cache, "to_ir", _parse_once)
