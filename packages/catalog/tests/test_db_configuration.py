"""Catalog configuration must stay local to the catalog."""

import os
import subprocess
import sys
from pathlib import Path

import pytest


@pytest.mark.parametrize("mode", ["configured", "file", "disabled"])
def test_db_url_does_not_export_dotenv(tmp_path: Path, mode: str) -> None:
    (tmp_path / ".env").write_text(
        "CATALOG_DB_NAME=file.db\nDATABASE_URL=sqlite:///${CATALOG_DB_NAME}\nCATALOG_TEST_SENTINEL=yes\n"
    )
    env = os.environ.copy()
    env.pop("CATALOG_TEST_SENTINEL", None)
    env["PYTHON_DOTENV_DISABLED"] = "YES" if mode == "disabled" else "0"
    env["CATALOG_DB_NAME"] = "expanded.db"
    if mode == "configured":
        env["DATABASE_URL"] = "sqlite:///env.db"
    else:
        env.pop("DATABASE_URL", None)
    script = """
import os
before = dict(os.environ)
from xknxeditor.catalog import default_db_url
print(default_db_url())
assert dict(os.environ) == before
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=tmp_path,
        env=env,
        text=True,
        capture_output=True,
    )
    assert result.returncode == 0, result.stderr
    if mode == "disabled":
        assert Path(result.stdout.strip().removeprefix("sqlite:///")).parts[-2:] == (
            "data",
            "catalog.db",
        )
    else:
        expected = "env.db" if mode == "configured" else "expanded.db"
        assert result.stdout.strip() == f"sqlite:///{expected}"
