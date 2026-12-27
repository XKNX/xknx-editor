"""No test reads or writes the user's settings, catalog and other data (see the root conftest)."""

import subprocess
import sys
import tempfile
from pathlib import Path

import platformdirs
import pytest

from xknxeditor.app.settings import config_dir


def _in_temp_folder(folder: Path) -> bool:
    return folder.resolve().is_relative_to(Path(tempfile.gettempdir()).resolve())


def test_the_data_folder_is_never_the_users(monkeypatch: pytest.MonkeyPatch) -> None:
    folder = config_dir()
    with monkeypatch.context() as patch:
        patch.delenv("XDG_DATA_HOME", raising=False)
        patch.delenv("WIN_PD_OVERRIDE_LOCAL_APPDATA", raising=False)
        users = Path(platformdirs.user_data_dir("xknx-editor"))
    assert folder != users
    assert _in_temp_folder(folder)


def test_a_process_a_test_starts_has_the_same_data_folder() -> None:
    code = "from xknxeditor.app.settings import config_dir; print(config_dir())"
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    assert Path(result.stdout.strip()) == config_dir()
    assert _in_temp_folder(config_dir())
