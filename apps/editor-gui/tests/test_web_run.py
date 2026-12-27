"""The start script of the web image (docker/web-run.sh), run with stand-ins for the editor and for
the programs that need root."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

_SCRIPT = Path(__file__).resolve().parents[3] / "docker" / "web-run.sh"

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="a Linux shell script")

# The editor: notes how it was started and saves a project.
_PYTHON = """#!/bin/sh
echo "$FAKE_USER $*" >> "$RESULT/started"
echo x > "$RESULT/project.xknx"
"""
# Root until setpriv has changed the user.
_ID = """#!/bin/sh
[ -n "$FAKE_USER" ] && [ "$1" = -u ] && { echo "$FAKE_USER"; exit; }
exec /usr/bin/id "$@"
"""
_SETPRIV = """#!/bin/sh
FAKE_USER=${1#--reuid=}
export FAKE_USER
shift 3
exec "$@"
"""
_STAT = """#!/bin/sh
echo "$OWNER"
"""
# Notes the permissions of the data folder and what is left in it.
_CHOWN = """#!/bin/sh
{ echo "$*"; ls -ld "$XDG_DATA_HOME" | cut -c1-10; cd "$XDG_DATA_HOME"; find . -type f | sort; } \\
  >> "$RESULT/chown"
"""


def _run(
    tmp_path: Path, *, user: str = "", **environment: str
) -> subprocess.CompletedProcess[str]:
    """Run the script as ``user`` ("0" for one that takes itself for root). It is a copy that uses a
    data folder in ``tmp_path``."""
    data = tmp_path / "data"
    script = tmp_path / "web-run.sh"
    script.write_text(_SCRIPT.read_text().replace(" /data", f" {data}"))
    programs = tmp_path / "bin"
    programs.mkdir(exist_ok=True)
    for name, text in (
        ("python", _PYTHON),
        ("id", _ID),
        ("setpriv", _SETPRIV),
        ("stat", _STAT),
        ("chown", _CHOWN),
    ):
        (programs / name).write_text(text)
        (programs / name).chmod(0o755)
    return subprocess.run(
        ["sh", str(script)],
        env={
            "PATH": f"{programs}{os.pathsep}{os.defpath}",
            "RESULT": str(tmp_path),
            "FAKE_USER": user,
            "OWNER": "99:100",
            "XDG_DATA_HOME": str(data),
            "XDG_CACHE_HOME": str(data / "cache"),
            "XKNX_WEB_PASSWORD": "x",
            **environment,
        },
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def _mode(path: Path) -> int:
    return path.stat().st_mode & 0o777


@pytest.mark.parametrize("existing", [False, True])
@pytest.mark.parametrize(
    ("user", "ids"),
    [
        ("", {}),
        ("0", {"PUID": "0"}),
        ("0", {"PUID": "00"}),
        ("0", {"PUID": "99", "PGID": "100"}),
        ("0", {"PUID": "099", "PGID": "0100"}),
    ],
)
def test_the_data_folder_is_private_with_an_open_umask(
    tmp_path: Path, user: str, ids: dict[str, str], existing: bool
) -> None:
    data = tmp_path / "data"
    data.mkdir()
    data.chmod(0o777)
    if existing:
        (data / "cache").mkdir()
        (data / "cache").chmod(0o777)

    result = _run(tmp_path, user=user, UMASK="000", **ids)

    assert (result.returncode, result.stderr) == (0, "")
    assert _mode(data / "cache") == 0o700
    assert _mode(data) == 0o700
    # The files the user saves keep the permissions asked for.
    assert _mode(tmp_path / "project.xknx") == 0o666
    (started,) = (tmp_path / "started").read_text().splitlines()
    as_user = str(int(ids["PUID"])) if ids else user
    assert started == (
        f"{as_user} -m editor_gui.main --web=0.0.0.0:8080 --web-no-browser"
        " --web-files=/projects"
    )


@pytest.mark.parametrize("owner", ["0:0", "1000:100", "99:99", "99:100"])
def test_a_data_folder_handed_over_keeps_all_but_the_product_cache(
    tmp_path: Path, owner: str
) -> None:
    data = tmp_path / "data"
    kept = [
        "cache/xknx-editor/docs/manual.pdf",
        "state/xknx-editor/log/editor.log",
        "xknx-editor/catalog.xknxcatalog",
        "xknx-editor/product-data/file",
        "xknx-editor/projects/house.xknx",
        "xknx-editor/settings.json",
    ]
    product = "cache/xknx-editor/product-data/ir_1.pkl"
    for name in (*kept, product):
        (data / name).parent.mkdir(parents=True, exist_ok=True)
        (data / name).write_text(name)
    data.chmod(0o777)

    result = _run(tmp_path, user="0", PUID="99", PGID="100", OWNER=owner)

    assert (result.returncode, result.stderr) == (0, "")
    changed = owner != "99:100"
    assert (data / product).exists() != changed
    assert [(data / name).read_text() for name in kept] == kept
    assert (tmp_path / "started").read_text().startswith("99 ")
    assert (tmp_path / "chown").exists() == changed
    if changed:
        # The folder is closed and the cache gone before anything belongs to the new user.
        arguments, mode, *files = (tmp_path / "chown").read_text().splitlines()
        assert arguments == f"-R 99:100 {data}"
        assert mode == "drwx------"
        assert files == [f"./{name}" for name in kept]


def test_the_editor_starts_with_a_data_folder_of_another_user(tmp_path: Path) -> None:
    data = tmp_path / "data"
    data.mkdir()
    data.chmod(0o770)
    # Only the owner may change the permissions of a folder.
    chmod = tmp_path / "bin" / "chmod"
    chmod.parent.mkdir()
    chmod.write_text(
        f'#!/bin/sh\n[ "$2" = "{data}" ] && exit 1\nexec /bin/chmod "$@"\n'
    )
    chmod.chmod(0o755)

    result = _run(tmp_path, UMASK="000")

    assert (result.returncode, result.stderr) == (0, "")
    assert _mode(data) == 0o770
    assert _mode(data / "cache") == 0o700
    assert (tmp_path / "started").exists()


def test_the_editor_starts_without_a_usable_cache(tmp_path: Path) -> None:
    (tmp_path / "data").write_text("no folder")

    result = _run(tmp_path)

    assert result.returncode == 0
    assert "Warning" in result.stderr
    assert (tmp_path / "started").exists()


def test_no_start_without_protection(tmp_path: Path) -> None:
    result = _run(tmp_path, XKNX_WEB_PASSWORD="")

    assert result.returncode == 2
    assert not (tmp_path / "started").exists()
