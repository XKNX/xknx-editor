"""Which paths count as a network drive, from the mount tables Linux and macOS report."""

from __future__ import annotations

import io
import subprocess
from pathlib import Path, PurePosixPath
from typing import cast

import pytest

from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.service_mixins import project_file

# The kernel writes a space, tab, line feed and backslash in a path as an octal escape.
MOUNTINFO = r"""22 1 8:1 / / rw,relatime shared:1 - ext4 /dev/sda1 rw
30 22 0:40 / /mnt/projects rw,relatime shared:2 - cifs //nas/projects rw,vers=3.1.1
31 22 0:41 / /mnt/Shared\040Projects rw,relatime shared:3 - cifs //nas/Shared\040Projects rw
32 22 0:42 / /mnt/tab\011line\012back\134slash rw,relatime - nfs4 nas:/odd rw
33 22 0:43 / /mnt/literal\134040text rw,relatime - nfs4 nas:/literal rw
34 31 8:2 / /mnt/Shared\040Projects/Local\040Disk rw,relatime - ext4 /dev/sdb1 rw
35 34 0:44 / /mnt/Shared\040Projects/Local\040Disk/nas rw,relatime - nfs nas:/inner rw
36 22 8:3 / /media/USB\040Stick rw,relatime - vfat /dev/sdc1 rw
"""

MOUNT_OUTPUT = """/dev/disk3s1s1 on / (apfs, sealed, local, read-only, journaled)
//user@nas/projects on /Volumes/projects (smbfs, nodev, nosuid, mounted by user)
//user@nas/Shared%20Projects on /Volumes/Shared Projects (smbfs, nodev, nosuid, mounted by user)
//user@nas/Work on /Volumes/Work on Site (2) (smbfs, nodev, nosuid, mounted by user)
/dev/disk4s1 on /Volumes/Shared Projects/Local Disk (apfs, local, nodev, journaled)
nas:/inner on /Volumes/Shared Projects/Local Disk/nas (nfs, nodev, nosuid)
/dev/disk5s1 on /Volumes/USB Stick (msdos, local, nodev, nosuid, noowners)
"""


def _posix(path: str) -> Path:
    """``path`` spelled as on Linux and macOS, also when the test runs on Windows."""
    return cast("Path", PurePosixPath(path))


@pytest.mark.parametrize(
    ("path", "network"),
    [
        ("/home/user/house.xknx", False),
        ("/mnt/projects/house.xknx", True),
        ("/mnt/projects", True),
        ("/mnt/projects-old/house.xknx", False),
        ("/mnt/Shared Projects/house.xknx", True),
        ("/mnt/Shared Projects/Sub Folder/house.xknx", True),
        ("/mnt/Shared Projects", True),
        ("/mnt/Shared/house.xknx", False),
        ("/mnt/tab\tline\nback\\slash/house.xknx", True),
        ("/mnt/literal\\040text/house.xknx", True),
        ("/mnt/literal text/house.xknx", False),
        ("/mnt/Shared Projects/Local Disk/house.xknx", False),
        ("/mnt/Shared Projects/Local Disk/nas/house.xknx", True),
        ("/media/USB Stick/house.xknx", False),
    ],
)
def test_linux_network_drive(
    monkeypatch: pytest.MonkeyPatch, path: str, network: bool
) -> None:
    def open_mountinfo(file: str, encoding: str) -> io.StringIO:
        assert file == "/proc/self/mountinfo"
        return io.StringIO(MOUNTINFO)

    monkeypatch.setattr(project_file, "open", open_mountinfo, raising=False)
    assert ProjectService._is_network_fs_linux(_posix(path)) is network


@pytest.mark.parametrize(
    ("path", "network"),
    [
        ("/Users/user/house.xknx", False),
        ("/Volumes/projects/house.xknx", True),
        ("/Volumes/projects-old/house.xknx", False),
        ("/Volumes/Shared Projects/house.xknx", True),
        ("/Volumes/Shared Projects", True),
        ("/Volumes/Shared/house.xknx", False),
        ("/Volumes/Work on Site (2)/house.xknx", True),
        ("/Volumes/Shared Projects/Local Disk/house.xknx", False),
        ("/Volumes/Shared Projects/Local Disk/nas/house.xknx", True),
        ("/Volumes/USB Stick/house.xknx", False),
    ],
)
def test_macos_network_drive(
    monkeypatch: pytest.MonkeyPatch, path: str, network: bool
) -> None:
    def run_mount(
        args: list[str], **_kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        assert args == ["/sbin/mount"]
        return subprocess.CompletedProcess(args, 0, stdout=MOUNT_OUTPUT)

    monkeypatch.setattr(subprocess, "run", run_mount)
    assert ProjectService._is_network_fs_darwin(_posix(path)) is network
