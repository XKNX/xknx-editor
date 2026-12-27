"""Which FUSE mounts count as a network drive, by the type names Linux reports."""

from __future__ import annotations

import io
from pathlib import Path, PurePosixPath
from typing import cast

import pytest

from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.service_mixins import project_file

MOUNTINFO = """22 1 8:1 / / rw,relatime shared:1 - ext4 /dev/sda1 rw
30 22 0:40 / /mnt/sshfs rw,nosuid,nodev,relatime - fuse.sshfs user@nas:/projects rw,user_id=1000,group_id=1000
31 22 0:41 / /mnt/rclone rw,nosuid,nodev,relatime - fuse.rclone cloud:projects rw,user_id=1000,group_id=1000
32 22 0:42 / /mnt/gluster rw,relatime - fuse.glusterfs nas:/volume rw,user_id=0,group_id=0
33 22 0:43 / /mnt/ftp rw,nosuid,nodev,relatime - fuse.curlftpfs curlftpfs#ftp://nas/ rw,user_id=1000,group_id=1000
34 22 0:44 / /mnt/bucket rw,nosuid,nodev,relatime - fuse.s3fs s3fs rw,user_id=1000,group_id=1000
35 22 0:45 / /run/user/1000/gvfs rw,nosuid,nodev,relatime - fuse.gvfsd-fuse gvfsd-fuse rw,user_id=1000,group_id=1000
36 22 0:46 / /run/user/1000/kio-fuse-abc rw,nosuid,nodev,relatime - fuse.kio-fuse kio-fuse rw,user_id=1000,group_id=1000
40 22 8:17 / /media/ntfs rw,nosuid,nodev,relatime - fuseblk /dev/sdb1 rw,user_id=0,group_id=0,blksize=4096
41 22 0:50 / /mnt/plain rw,relatime - fuse /dev/fuse rw,user_id=0,group_id=0
42 22 0:51 / /mnt/pool rw,relatime - fuse.mergerfs disk1:disk2 rw,user_id=0,group_id=0
"""


@pytest.mark.parametrize(
    ("folder", "network"),
    [
        ("/mnt/sshfs", True),
        ("/mnt/rclone", True),
        ("/mnt/gluster", True),
        ("/mnt/ftp", True),
        ("/mnt/bucket", True),
        ("/run/user/1000/gvfs/smb-share:server=nas,share=projects", True),
        ("/run/user/1000/kio-fuse-abc/smb/nas/projects", True),
        # Local drives: NTFS, a file system without a name of its own, several disks as one.
        ("/media/ntfs", False),
        ("/mnt/plain", False),
        ("/mnt/pool", False),
        ("/home/user", False),
    ],
)
def test_fuse_mount(
    monkeypatch: pytest.MonkeyPatch, folder: str, network: bool
) -> None:
    def open_mountinfo(file: str, encoding: str) -> io.StringIO:
        assert file == "/proc/self/mountinfo"
        return io.StringIO(MOUNTINFO)

    monkeypatch.setattr(project_file, "open", open_mountinfo, raising=False)
    # Spelled as on Linux, also when the test runs on Windows.
    path = cast("Path", PurePosixPath(folder) / "house.xknx")
    assert ProjectService._is_network_fs_linux(path) is network
