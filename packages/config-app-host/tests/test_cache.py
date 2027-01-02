import pytest
from app_support import app_file

from xknxeditor.config_app_host.cache import Cache


def test_cache_survives_source_removal_and_refuses_modified_bytes(tmp_path):
    cache = Cache(tmp_path / "cache")
    path = app_file(tmp_path / "test.etsapp", "2", "One")
    expected = path.read_bytes()
    entry = cache.add(path)
    path.unlink()
    reopened = Cache(cache.folder)
    reopened.load()
    assert reopened.verified(entry.sha256) == expected
    (cache.folder / f"{entry.sha256}.etsapp").write_bytes(b"changed")
    with pytest.raises(ValueError):
        reopened.verified(entry.sha256)
    reopened.remove(entry.sha256)
    assert not reopened.entries


def test_only_device_declarations_that_the_host_can_match(tmp_path):
    import zipfile

    from app_support import APP

    cache = Cache(tmp_path / "cache")
    for nested in (True, False):
        path = tmp_path / "demo.etsapp"
        data = f'<ApplicationProgram Id="{APP}"/>'
        if nested:
            data = f"<Other>{data}</Other>"
        with zipfile.ZipFile(path, "w") as file:
            file.writestr(
                "addinmanifest.xml",
                f'<Knxapp AppId="T"><DeviceConfiguration>{data}</DeviceConfiguration></Knxapp>',
            )
        if nested:
            with pytest.raises(ValueError):
                cache.add(path)
        else:
            assert cache.add(path).app.applies_to(APP)


@pytest.mark.parametrize(
    ("manifest", "reason", "name"),
    [
        (
            '<Knxapp AppId="M00C9-A0001"><DisplayNames><DisplayName Name="Service"/>'
            "</DisplayNames></Knxapp>",
            "project",
            "Service",
        ),
        (
            '<Knxapp AppId="M00C9-A0001"><DeviceConfiguration/></Knxapp>',
            "no_application",
            "M00C9-A0001",
        ),
        ("<Knxapp/>", "unreadable", ""),
        ("<Knxapp", "unreadable", ""),
        (None, "unreadable", ""),
    ],
)
def test_refusal_tells_why(tmp_path, manifest, reason, name):
    import zipfile

    from xknxeditor.config_app_host.cache import Refused

    path = tmp_path / "demo.etsapp"
    if manifest is None:
        path.write_bytes(b"no zip")
    else:
        with zipfile.ZipFile(path, "w") as file:
            file.writestr("AddInManifest.xml", manifest)
    with pytest.raises(Refused) as refused:
        Cache(tmp_path / "cache").add(path)
    assert (refused.value.reason, refused.value.name) == (reason, name)
    assert not (tmp_path / "cache").exists()
