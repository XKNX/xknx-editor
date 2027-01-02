import importlib.util
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest


@pytest.fixture
def build():
    path = Path(__file__).resolve().parents[3] / "scripts/build_config_app_host.py"
    spec = importlib.util.spec_from_file_location("build_host", path)
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    return build


def test_generated_projects(tmp_path, monkeypatch, build):
    monkeypatch.setattr(build, "PROJECTS", tmp_path)
    build.generate_projects()
    projects = {p.stem: p for p in tmp_path.glob("*/*.csproj")}
    versions = ET.parse(tmp_path / "Directory.Packages.props")
    packages = {
        name
        for item in versions.iter("PackageVersion")
        for name in item.attrib["Include"].split(";")
    }
    pending = ["Launcher", "TestApp", "BuildTools"]
    seen = set()
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        seen.add(name)
        path = projects[name]
        for item in ET.parse(path).iter():
            if item.tag == "PackageReference":
                assert item.attrib["Include"] in packages
            if item.tag in {"ProjectReference", "StandIn"}:
                ref = item.attrib["Include"]
                if not ref.startswith("@("):
                    target = path.parent / ref
                    assert target.is_file()
                    pending.append(target.stem)
    assert seen == set(projects)


def test_symlinked_package_inventory(tmp_path, monkeypatch, build):
    monkeypatch.setattr(build, "HOST", tmp_path / "host")
    commands = []
    monkeypatch.setattr(
        build.subprocess, "run", lambda command, **_: commands.append(command)
    )
    root = Path("xknxeditor/config_app_host/_prebuilt/osx-arm64")
    source = tmp_path / "src" / root
    dest = tmp_path / "bundle" / root
    (source / "compat").mkdir(parents=True)
    (source / "compat/test.dylib").write_bytes(b"sample")
    dest.mkdir(parents=True)
    (dest / "compat").symlink_to(source / "compat", target_is_directory=True)
    build.check_bundle("osx-arm64", tmp_path / "bundle")
    assert ["codesign", "--verify", dest / "compat/test.dylib"] in commands
