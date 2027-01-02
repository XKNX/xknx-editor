from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from typing import Any
from xml.etree import ElementTree as ET

import pytest
from editor_mcp.tests.server_support import _build_ctx

from xknxeditor.app.device_plugins import ConfigurationApp
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.service_mixins.config_app import (
    ConfigEdit,
    Module,
    ObjectEdit,
    VerifiedEdit,
    preview_config_app_result,
)
from xknxeditor.app.plugins.project.tests.import_unreadable_product_support import (
    product_file,
)
from xknxeditor.app.plugins.project.tests.parameter_reset_support import (
    device_of,
    rows_of,
)
from xknxeditor.config_app_host import service
from xknxeditor.config_app_host.archive import Archive, read_archive
from xknxeditor.config_app_host.service import ConfigAppService
from xknxeditor.proj.core.knxproj_import import ObjectOverrides
from xknxeditor.proj.core.project_secrets import ProjectCipher
from xknxeditor.proj.core.service import BinaryDataEntry

APP = "M-00FA_A-0001-01-0000"
PARAM = APP + "_P-1_R-1"
OBJECT = ("O-1_R-1", None)


@pytest.fixture
def setup(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[ConfigAppService, ProjectService, int]]:
    ctx = _build_ctx(tmp_path)
    project = ctx.api.project
    catalog = ctx.api.catalog
    from xknxeditor.app.plugins.project.tests import (
        import_unreadable_product_support as products,
    )

    if getattr(request, "param", None) == "conditional":
        original = products._application

        def conditional(number):
            app = f"M-00FA_A-000{number}-01-0000"
            return (
                original(number)
                .replace(
                    "<ComObjectRefRef ",
                    f'<choose ParamRefId="{app}_P-1_R-1"><when test="17"><ComObjectRefRef ',
                )
                .replace("</ParameterBlock>", "</when></choose></ParameterBlock>")
            )

        monkeypatch.setattr(products, "_application", conditional)
    catalog.import_knxprod(product_file(tmp_path / "products.knxprod", 1, 2))
    project.new(tmp_path / "example.xknx")
    node = project.add_device(
        "M-00FA_H-1_P-1", "M-00FA_H-1_HP-1", "Lamp", catalog.get_application(APP)
    )
    assert node is not None
    project.set_param(device_of(project, node), PARAM, "17")
    monkeypatch.setattr(service, "binary", lambda: tmp_path / "host")
    monkeypatch.setattr(service, "config_dir", lambda: tmp_path)
    monkeypatch.setattr(service, "load_settings", lambda _: {})
    monkeypatch.setattr(service, "save_settings", lambda *_: True)
    package = ConfigurationApp("TEST-1", "Test", (APP,), data=b"test")
    monkeypatch.setattr(project, "configuration_packages", lambda _=None: [package])
    with monkeypatch.context() as patches:
        patches.setattr(
            service.running_tasks, "start", lambda _, work, **kwargs: work()
        )
        apps = ConfigAppService(ctx.api)
    yield apps, project, node
    project.close()


@pytest.mark.parametrize("outcome", ["apply", "undo", "secret", "catalog"])
def test_private_export_preview_apply(
    setup: tuple[ConfigAppService, ProjectService, int],
    monkeypatch: pytest.MonkeyPatch,
    outcome: str,
) -> None:
    apps, project, node = setup
    paths = []
    capture = service.capture_export

    def track(*args, **kwargs):
        snapshot = capture(*args, **kwargs)
        paths.append(snapshot.source)
        assert snapshot.source.is_file()
        return snapshot

    monkeypatch.setattr(service, "capture_export", track)
    project.set_project_password("temporary")

    def forbidden(*args: Any) -> None:
        pytest.fail("No reveal during export")

    monkeypatch.setattr(ProjectCipher, "reveal", forbidden)

    def save(
        _path: Path, folder: Path, _run_id: str, device: str, *args: Any
    ) -> tuple[str, Archive]:
        assert paths[0].is_relative_to(folder) and not paths[0].exists()
        assert not list(folder.rglob("*.xknx"))
        archive = read_archive(folder / "in.knxproj")
        root = archive.xml("0")
        target = root.find(f".//{{*}}DeviceInstance[@Id='{device}']")
        assert target is not None
        if outcome == "secret":
            target.set("ToolKey", "")
        target.set("Name", "New")
        parameter = target.find(f".//{{*}}ParameterInstanceRef[@RefId='{PARAM}']")
        assert parameter is not None
        parameter.set("Value", "21")
        archive.files[archive.pid + "/0.xml"] = ET.tostring(root, encoding="utf-8")
        return "saved", archive

    monkeypatch.setattr(service.run, "execute", save)
    monkeypatch.setattr(
        service.running_tasks, "start", lambda _, work, **kwargs: work()
    )
    device = device_of(project, node)
    package = apps.assigned(device)
    with pytest.raises(ValueError, match="Approve"):
        apps.start(device, package.sha256)
    apps.approve(package)
    run_id = apps.start(device, package.sha256)
    if outcome == "secret":
        assert apps.status(run_id)["status"] == "blocked"
        assert "SecretInProject" in apps.status(run_id)["blocks"]
    else:
        assert apps.status(run_id)["can_apply"], apps.status(run_id)
    if outcome == "undo":
        project.set_param(device, PARAM, "19")
        assert project.undo()
    elif outcome == "catalog":
        monkeypatch.setattr(
            ProjectService, "model_catalog_stamp", property(lambda _: (-1, "changed"))
        )
    if outcome != "apply":
        assert not apps.status(run_id)["can_apply"]
        with pytest.raises(ValueError):
            apps.apply(run_id)
        assert device_of(project, node).name == "Lamp"
        assert device_of(project, node).get_param_value(PARAM) == "17"
        apps.discard(run_id)
        assert apps.current is None
        return
    assert not apps.apply(run_id, dry_run=True)["applied"]
    assert device_of(project, node).name == "Lamp"
    apps.apply(run_id)
    assert device_of(project, node).name == "New"
    assert device_of(project, node).get_param_value(PARAM) == "21"
    assert project.undo()
    assert device_of(project, node).name == "Lamp"
    assert device_of(project, node).get_param_value(PARAM) == "17"
    assert project.redo()
    assert device_of(project, node).name == "New"
    with pytest.raises(ValueError):
        apps.apply(run_id)


def test_reversible_instances_and_objects(
    setup: tuple[ConfigAppService, ProjectService, int],
) -> None:
    _, project, node = setup
    before = rows_of(project, node)
    module = Module("MD-1_M-1", "2", (("ARG-1", "12"),))
    edit = ConfigEdit(
        node,
        APP,
        parameters={PARAM: None},
        modules={"MD-1_M-1_MI-2": module},
        binary={"one": BinaryDataEntry("one", b"data", "BD-1", True)},
        objects={
            OBJECT: ObjectEdit(ObjectOverrides(text="Changed", read_flag=True), ())
        },
    )
    verified = VerifiedEdit(edit, project.config_app_stamp())
    project.apply_config_app_result(verified)
    after = rows_of(project, node)
    assert device_of(project, node).get_param_value(PARAM) == "5"
    assert any(row.get("text_override") == "Changed" for row in after)
    assert any(
        row.get("repeat_index") == "2"
        and row["arguments"] == [{"ref_id": "ARG-1", "value": "12"}]
        for row in after
    )
    assert project.undo()
    assert before == rows_of(project, node)
    assert project.redo()
    assert after == rows_of(project, node)
    with pytest.raises(ValueError, match="changed"):
        project.apply_config_app_result(verified)
    project.apply_config_app_result(
        VerifiedEdit(
            ConfigEdit(
                node, APP, modules={"MD-1_M-1_MI-2": None}, binary={"one": None}
            ),
            project.config_app_stamp(),
        )
    )
    assert not any(row.get("repeat_index") for row in rows_of(project, node))
    assert project.undo()
    assert after == rows_of(project, node)


def test_rollback_after_earlier_steps(
    setup: tuple[ConfigAppService, ProjectService, int], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, project, node = setup
    before = rows_of(project, node)

    def fail(*args: Any, **kwargs: Any) -> None:
        raise ValueError("Injected failure")

    monkeypatch.setattr(project._svc, "copy_device_binary_data", fail)
    edit = ConfigEdit(
        node,
        APP,
        name="Fail",
        parameters={PARAM: "12"},
        binary={"one": BinaryDataEntry("one", b"data")},
    )
    with pytest.raises(ValueError):
        project.apply_config_app_result(VerifiedEdit(edit, project.config_app_stamp()))
    assert rows_of(project, node) == before
    assert device_of(project, node).get_param_value(PARAM) == "17"


def test_preview_rejects_outside_change(
    setup: tuple[ConfigAppService, ProjectService, int],
) -> None:
    _, project, node = setup
    preview = project.capture_edit_preview()
    assert preview

    def outside(copy: ProjectService) -> None:
        assert copy.create_group_address("1/1/1", "New") is not None

    with pytest.raises(ValueError, match="another project element"):
        preview_config_app_result(
            *preview,
            Event(),
            ConfigEdit(node, APP, name="Rename"),
            project.config_app_stamp(),
            outside,
        )
    assert device_of(project, node).name == "Lamp"
    assert not project.group_addresses


def test_link_that_would_derive_type_is_refused(
    setup: tuple[ConfigAppService, ProjectService, int],
) -> None:
    _, project, node = setup
    address = project.create_group_address("1/1/1", "Untyped")
    assert address is not None
    edit = ConfigEdit(
        node,
        APP,
        name="Fail",
        objects={OBJECT: ObjectEdit(ObjectOverrides(), (address,))},
    )
    with pytest.raises(ValueError):
        project.apply_config_app_result(VerifiedEdit(edit, project.config_app_stamp()))
    assert device_of(project, node).name == "Lamp"
    assert not project.group_addresses[0].datapoint_type


@pytest.mark.parametrize("existing", [False, True])
def test_saved_link_binary_and_reset(
    setup: tuple[ConfigAppService, ProjectService, int],
    monkeypatch: pytest.MonkeyPatch,
    existing: bool,
) -> None:
    apps, project, node = setup
    if existing:
        initial = ConfigEdit(
            node,
            APP,
            binary={"Sample": BinaryDataEntry("Sample", b"prior", "BD-1", True)},
            objects={OBJECT: ObjectEdit(ObjectOverrides(read_flag=True), ())},
        )
        project.apply_config_app_result(
            VerifiedEdit(initial, project.config_app_stamp())
        )
    ga = project.create_group_address("1/1/1", "Typed", "1.001")
    assert ga is not None
    before = rows_of(project, node)

    def save(
        _path: Path, folder: Path, _run_id: str, device: str, *args: Any
    ) -> tuple[str, Archive]:
        archive = read_archive(folder / "in.knxproj")
        root = archive.xml("0")
        target = root.find(f".//{{*}}DeviceInstance[@Id='{device}']")
        assert target is not None
        prefix = target.tag.removesuffix("DeviceInstance")
        group = root.find(".//{*}GroupAddress")
        assert group is not None
        refs = target.find("./{*}ParameterInstanceRefs")
        assert refs is not None
        target.remove(refs)
        objects = target.find("./{*}ComObjectInstanceRefs")
        if objects is not None:
            target.remove(objects)
        objects = ET.SubElement(target, prefix + "ComObjectInstanceRefs")
        ET.SubElement(
            objects,
            prefix + "ComObjectInstanceRef",
            RefId=OBJECT[0],
            Links=group.attrib["Id"].split("_")[-1],
            Text="New",
            DatapointType="DPST-01-001 DPST-1-2",
            **({} if existing else {"ReadFlag": "Enabled"}),
        )
        if existing:
            previous = target.find("./{*}BinaryData")
            assert previous is not None
            assert root.tag.startswith("{http://knx.org/xml/project/23}")
            assert (
                previous[0].get("DoNotCopy") == "true"
                and "AutoCopy" not in previous[0].attrib
            )
            target.remove(previous)
        container = ET.SubElement(target, prefix + "BinaryData")
        ET.SubElement(
            container,
            prefix + "BinaryData",
            Name="Sample",
            Id=device + "_Sample",
            RefId="BD-1",
        )
        archive.files[archive.pid + "/BinaryData/" + device + "_Sample.dat"] = (
            b"example"
        )
        archive.files[archive.pid + "/0.xml"] = ET.tostring(root, encoding="utf-8")
        return "saved", archive

    monkeypatch.setattr(service.run, "execute", save)
    monkeypatch.setattr(
        service.running_tasks, "start", lambda _, work, **kwargs: work()
    )
    device = device_of(project, node)
    package = apps.assigned(device)
    apps.approve(package)
    run_id = apps.start(device, package.sha256)
    assert apps.status(run_id)["can_apply"], apps.status(run_id)
    assert rows_of(project, node) == before
    apps.apply(run_id)
    after = rows_of(project, node)
    assert device_of(project, node).get_param_value(PARAM) == "5"
    assert any(
        row.get("datapoint_type_override") == "DPST-1-1 DPST-1-2" for row in after
    )
    assert any(row.get("text_override") == "New" for row in after)
    assert any(row.get("group_address_id") == ga for row in after)
    assert any(
        row.get("read_flag_override") is (None if existing else True)
        for row in after
        if row.get("text_override") == "New"
    )
    assert project.device_binary_data(device_of(project, node), "Sample") == b"example"
    assert project.undo()
    assert rows_of(project, node) == before
    assert project.redo()
    assert rows_of(project, node) == after


@pytest.mark.parametrize("enable", [False, True])
def test_reset_reconciles_and_new_module_can_be_edited(tmp_path, enable, monkeypatch):
    from types import SimpleNamespace

    from xknxeditor.app import native_pages
    from xknxeditor.app.plugins.project.messages import S
    from xknxeditor.app.plugins.project.tests import parameter_reset_support as sample

    project = sample.open_project(tmp_path)
    try:
        node = sample.add_device(project, sample.reset_application())
        sample.set_value(project, node, sample.FUNCTION, "1")
        before = rows_of(project, node)
        assert sample.object_ref(3) in sample.objects_of(project, node)
        params = {sample.FUNCTION: None}
        modules = {}
        mode = f"{sample.SECOND}_{sample.CHANNEL_MODE}"
        if enable:
            params.update({mode: "4", sample.SECOND_ON: "1"})
            modules["MD-1_M-2_MI-1"] = Module("MD-1_M-2", "", ())
        edit = ConfigEdit(
            node,
            sample.APP,
            parameters=params,
            modules=modules,
            objects={
                ("O-2_R-2", None): ObjectEdit(ObjectOverrides(text="Changed"), ())
            },
        )
        monkeypatch.setattr(
            native_pages,
            "native_pages",
            lambda _: SimpleNamespace(change_confirmation=lambda *_: "Confirm"),
        )
        project.apply_config_app_result(VerifiedEdit(edit, project.config_app_stamp()))
        after = rows_of(project, node)
        assert any(row.get("text_override") == "Changed" for row in after)
        assert sample.object_ref(3) not in sample.objects_of(project, node)
        if enable:
            assert sample.values_of(project, node)[mode] == "4"
            assert sample.SECOND + "_O-2_R-2" in sample.objects_of(project, node)
        assert S.HISTORY_EV_CONFIG_APP in project.history()[0].display_text
        assert project.undo() and rows_of(project, node) == before
        assert project.redo() and rows_of(project, node) == after
    finally:
        project.close()


def test_pending_calculations_do_not_commit_inside_edit(tmp_path):
    from xknxeditor.app.plugins.project.tests import parameter_reset_support as sample

    project = sample.open_project(tmp_path)
    try:
        node = sample.add_device(project, sample.reset_application())
        device = device_of(project, node)
        assert device.dynamic_ui
        project._calculated_pending[node] = (
            device,
            {sample.COPIED: ("0", "1")},
            device.active_parameter_driven_com_object_ref_ids(),
        )
        edit = ConfigEdit(node, sample.APP, parameters={sample.TEXT: "Light"})
        project.apply_config_app_result(VerifiedEdit(edit, project.config_app_stamp()))
        assert device_of(project, node).get_param_value(sample.TEXT) == "Light"
        assert project.undo()
        assert device_of(project, node).get_param_value(sample.TEXT) == "Lamp"
    finally:
        project.close()


def test_project_reset_invalidates_packages(tmp_path):
    import io
    import zipfile

    from xknxeditor.app.plugins.project.tests.parameter_reset_support import (
        open_project,
    )

    project = open_project(tmp_path)
    try:
        for name in ["One", "Two", None]:
            blob = io.BytesIO()
            with zipfile.ZipFile(blob, "w") as files:
                if name:
                    data = io.BytesIO()
                    with zipfile.ZipFile(data, "w") as package:
                        package.writestr(
                            "AddInManifest.xml",
                            f'<Knxapp AppId="{name}"><DeviceConfiguration><ApplicationProgram Id="{APP}"/></DeviceConfiguration></Knxapp>',
                        )
                    files.writestr("Example.etsapp", data.getvalue())
            project._svc.project(project._pid).imported_project_files = blob.getvalue()
            project._reset()
            assert [x.app_id for x in project.configuration_packages(APP)] == (
                [name] if name else []
            )
    finally:
        project.close()


@pytest.fixture
def sdk_app(setup, tmp_path, monkeypatch):
    import os
    import zipfile

    from xknxeditor.app.device_plugins import configuration_apps

    host = os.environ.get("CONFIG_APP_TEST_HOST")
    if not host:
        pytest.skip("Needs the local development host with TestApp")
    apps, project, node = setup
    apps.path = Path(host)
    path = tmp_path / "test.etsapp"
    with zipfile.ZipFile(path, "w") as file:
        file.write(
            Path(__file__).parents[1]
            / "host/artifacts/bin/TestApp/release/TestApp.dll",
            "TestApp.dll",
        )
        file.writestr("help.txt", "Help")
        file.writestr(
            "AddInManifest.xml",
            f'<Knxapp AppId="TEST-1" AddInAssembly="TestApp.dll"><Configuration/><HelpFiles><HelpFile Name="help.txt"/></HelpFiles><DeviceConfiguration><ApplicationProgram Id="{APP}"/></DeviceConfiguration></Knxapp>',
        )
    app = configuration_apps({path.name: path.read_bytes()})[0]
    monkeypatch.setattr(project, "configuration_packages", lambda _=None: [app])
    return apps, project, node


@pytest.mark.parametrize("panel", [False, True, "stream"])
def test_sdk_save_and_verified_apply(sdk_app, tmp_path, monkeypatch, panel):
    import subprocess
    import time
    from threading import Thread

    apps, project, node = sdk_app
    apps.browser = panel == "stream"
    original = subprocess.Popen

    def launch(cmd, **kwargs):
        if apps.browser:
            return original(cmd, **kwargs)
        kwargs["env"]["CONFIG_APP_TEST_SAVE"] = "1"
        return original(
            [cmd[0], "--test-panel" if panel else "--test-app", *cmd[1:]], **kwargs
        )

    monkeypatch.setattr(subprocess, "Popen", launch)
    threads = []

    def start(_, work, **kwargs):
        thread = Thread(target=work, daemon=True)
        threads.append(thread)
        thread.start()

    monkeypatch.setattr(service.running_tasks, "start", start)
    device = device_of(project, node)
    package = apps.assigned(device)
    apps.approve(package)
    run_id = apps.start(device, package.sha256, controlled=bool(panel))
    if panel:
        deadline = time.monotonic() + 30
        while (
            apps.status(run_id)["status"] in ("exporting", "starting")
            and time.monotonic() < deadline
        ):
            time.sleep(0.03)
        use = apps.panel(run_id).use
        text = use([], "all")["panel"]
        assert "private marker" not in text and "password" in text
        for item in ("2", "3"):
            assert "private marker" not in use([], item)["panel"]
            assert use([f"set {item} = ignored"], "all")["state"] == "refused"
        assert "Test change" in use(['press "Change"'], "1")["panel"]
        assert "Hello" in use(["set 1 = Hello", 'wait for "Hello"'], "all")["panel"]
        if apps.browser:
            try:
                _exercise_stage(apps.panel(run_id), tmp_path)
            except BaseException:
                apps.discard(run_id)
                threads[0].join(10)
                raise
        assert use(["leave"], "none")["state"] == "closing"
    threads[0].join(30)
    assert apps.status(run_id)["can_apply"], apps.status(run_id)
    apps.apply(run_id)

    def saved():
        return project.device_binary_data(device_of(project, node), "Gerät")

    if apps.browser:
        assert device_of(project, node).description == "From picker"
        assert project.undo()
        return
    assert saved() == bytes([1, 2, 3])
    assert project.undo() and saved() is None
    assert project.redo() and saved() == bytes([1, 2, 3])


def _exercise_stage(control, tmp_path):
    import time

    def event(key, expected=None):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            msg = control.stage.events.get(timeout=10)
            if "rect" in msg:
                control.send("painted")
            if key in msg and (expected is None or msg[key] == expected):
                return msg
        pytest.fail(key)

    def key(code):
        control.send("key", code=code, down=True)
        control.send("key", code=code, down=False)

    assert event("question")["question"] is None
    control.send("size", x=800, y=600)
    frame = event("rect", [800, 600, 0, 0, 800, 600])
    assert len(frame["pixels"]) == 800 * 600 * 4
    control.send("text", text="Not permitted")
    use = control.use
    assert "Not permitted" not in use([], "1")["panel"]
    assert use(["ask help"], "none")["state"] == "waiting"
    event("question", "help")
    control.send("move", x=45, y=25)
    for down in [True, False]:
        control.send("button", x=45, y=25, code=0, down=down)
    event("caret")
    key(36)
    control.send("text", text="Hello!")
    damage = event("rect")
    assert len(damage["pixels"]) < len(frame["pixels"])
    control.send("done")
    assert event("question")["question"] is None
    assert "Hello!" in use(['wait for "Hello!"'], "1")["panel"]
    assert use(["ask file"], "none")["state"] == "waiting"
    event("question", "file")
    key(113)
    dialog = event("pick", "open")
    assert dialog["filters"] == ["Data", "*.dat", "Text", "*.txt"] and dialog["many"]
    assert dialog["filter"] == 2
    path = tmp_path / "input.txt"
    path.write_text("From picker")
    control.send("files", paths=[str(path)], filter=1)
    event("picked", True)
    key(114)
    dialog = event("pick", "save")
    assert dialog["name"] == "result" and dialog["filter"] == 2
    assert not dialog["completion"]
    out = tmp_path / "result.txt"
    bare = out.with_suffix("")
    control.send("files", paths=[str(bare)], filter=1)
    assert event("renamed", str(bare))["path"] == str(out)
    key(115)
    assert Path(event("file")["file"]).name == "help.txt"
    assert out.read_text() == "From picker"
    for code, name in [(116, "help"), (117, "document"), (118, "link")]:
        key(code)
        assert event("url")["url"] == "https://example.org/" + name
    key(119)
    assert Path(event("file")["file"]).read_text() == "Document"
    key(120)
    assert event("pick", "save")["completion"]
    pdf = tmp_path / "example.pdf"
    control.send("files", paths=[str(pdf)], filter=1)
    event("saved", str(pdf))
    assert pdf.read_bytes().endswith(b"%%EOF")
    control.send("done")
    assert event("question")["question"] is None


@pytest.mark.parametrize("stop", ["modal", "picker", "picture"])
def test_windowless_startup_and_editor_eof(sdk_app, monkeypatch, stop):
    import os
    import subprocess
    import time
    from concurrent.futures import ThreadPoolExecutor
    from types import SimpleNamespace

    from xknxeditor.config_app_host import run

    apps, project, node = sdk_app
    apps.browser = True
    processes = []
    launch = subprocess.Popen

    def start(cmd, **kw):
        kw["env"]["CONFIG_APP_TEST_MODAL"] = "1"
        proc = launch(cmd, **kw)
        processes.append(proc)
        return proc

    monkeypatch.setattr(subprocess, "Popen", start)
    elapsed = 0
    monkeypatch.setattr(
        run, "time", SimpleNamespace(monotonic=lambda: time.monotonic() + elapsed)
    )
    device = device_of(project, node)
    package = apps.assigned(device)
    apps.approve(package)
    with ThreadPoolExecutor() as pool:
        monkeypatch.setattr(
            service.running_tasks, "start", lambda _, work, **kw: pool.submit(work)
        )
        run_id = apps.start(device, package.sha256)
        session = apps.current
        control = session.control

        def event(key, value=None):
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                msg = control.stage.events.get(timeout=15)
                if "rect" in msg and stop != "picture":
                    control.send("painted")
                if key in msg and (value is None or msg[key] == value):
                    return msg
            pytest.fail(key)

        try:
            event("question", "")
            event("waiting", True)
            assert session.status == "starting"
            with pytest.raises(ValueError, match="open"):
                apps.panel(run_id)
            if stop != "modal":
                elapsed = 120
                control.send("apply")
                control.send("key", code=13, down=True)
                control.send("key", code=13, down=False)
                event("waiting", False)
                event("question", "")
                deadline = time.monotonic() + 10
                while session.status == "starting" and time.monotonic() < deadline:
                    time.sleep(0.02)
                assert session.status == "open", apps.status(run_id)
                if stop == "picker":
                    for down in (True, False):
                        control.send("button", x=45, y=25, code=0, down=down)
                    event("caret")
                    control.send("key", code=113, down=True)
                    event("pick", "open")
            (proc,) = processes
            # Close only the editor's end of the pipe. The worker keeps a valid handle.
            with open(os.devnull, "wb") as sink:
                os.dup2(sink.fileno(), proc.stdin.fileno())
            proc.wait(timeout=6)
            assert proc.returncode != -15
        finally:
            session.cancel.set()


def test_new_project_waits_for_old_worker(setup, monkeypatch):
    apps, project, node = setup
    device = device_of(project, node)
    package = apps.assigned(device)
    apps.approve(package)
    queue = []
    monkeypatch.setattr(
        service.running_tasks, "start", lambda _, work, **kwargs: queue.append(work)
    )
    first = apps.start(device, package.sha256)
    assert apps.status(first)["running"]
    apps.close()
    with pytest.raises(ValueError, match="closing"):
        apps.start(device, package.sha256)
    queue.pop()()
    assert apps.start(device, package.sha256) != first
    apps.close()
    queue.pop()()


@pytest.mark.parametrize("controlled", [False, True])
@pytest.mark.parametrize("outcome", ["canceled", "unchanged"])
def test_run_without_result_closes_itself(setup, monkeypatch, outcome, controlled):
    apps, project, node = setup

    def execute(_path: Path, folder: Path, *args: Any) -> tuple[str, Archive | None]:
        if outcome == "canceled":
            return "canceled", None
        return "saved", read_archive(folder / "in.knxproj")

    monkeypatch.setattr(service.run, "execute", execute)
    monkeypatch.setattr(
        service.running_tasks, "start", lambda _, work, **kwargs: work()
    )
    told: list[str] = []
    monkeypatch.setattr(apps.api, "notify", told.append)
    device = device_of(project, node)
    package = apps.assigned(device)
    apps.approve(package)
    run_id = apps.start(device, package.sha256, controlled=controlled)
    if controlled:
        assert apps.status(run_id)["status"] == outcome
        assert told == []
    else:
        assert apps.current is None
        assert told == (["No changes"] if outcome == "unchanged" else [])


def test_open_project_keeps_the_evaluation(setup, monkeypatch):
    apps, project, node = setup
    monkeypatch.setattr(service.run, "execute", lambda *args: ("canceled", None))
    monkeypatch.setattr(
        service.running_tasks, "start", lambda _, work, **kwargs: work()
    )
    submitted = []
    monkeypatch.setattr(
        apps.api, "main_thread", SimpleNamespace(submit=submitted.append)
    )
    stored = []
    monkeypatch.setattr(project, "store_model_export_cache", stored.append)
    device = device_of(project, node)
    package = apps.assigned(device)
    apps.approve(package)
    apps.start(device, package.sha256)
    for action in submitted:
        action()
    assert len(stored) == 1


def test_assigned_package(setup, tmp_path, monkeypatch):
    from app_support import app_file

    apps, project, node = setup
    device = device_of(project, node)
    for later, (version, name) in enumerate(
        [("2.10", "New"), ("2.9", "Old"), ("2.10", "Latest")]
    ):
        entry = apps.cache.add(app_file(tmp_path / "file.etsapp", version, name))
        # Files written right after each other can have the same time.
        apps.cache.entries[entry.sha256] = replace(entry, added=entry.added + later)
    apps.cache.add(app_file(tmp_path / "other.etsapp", "3", "OEM", "-O1234"))
    assert apps.assigned(device).app.app_id == "TEST-1"
    monkeypatch.setattr(project, "configuration_packages", lambda _=None: [])
    assert apps.assigned(device).app.app_id == "Latest"
    package = apps.assigned(device)
    apps.approve(package)
    queue = []
    monkeypatch.setattr(
        service.running_tasks, "start", lambda _, work, **kwargs: queue.append(work)
    )
    run_id = apps.start(device, package.sha256)
    (apps.cache.folder / f"{package.sha256}.etsapp").write_bytes(b"changed")
    queue.pop()()
    assert apps.status(run_id)["status"] == "error"
    assert apps.status(run_id)["error"] == "ValueError: Package changed"
    assert apps.status(run_id)["blocks"] == []


def test_open_project_caches_embedded_package_for_next_project(
    setup, tmp_path, monkeypatch
):
    import io
    import zipfile

    from app_support import app_file
    from sqlalchemy.orm import Session

    from xknxeditor.proj.db import make_engine, url_for
    from xknxeditor.proj.models import Project

    apps, project, _ = setup
    monkeypatch.delattr(project, "configuration_packages")
    monkeypatch.setattr(
        project,
        "configuration_packages",
        type(project).configuration_packages.__get__(project),
    )
    path = project.working_path
    pid = project.pid
    project.close()
    blob = io.BytesIO()
    with zipfile.ZipFile(blob, "w") as file:
        file.write(
            app_file(tmp_path / "package.etsapp", "1", "Embedded"),
            "UserFiles/package.etsapp",
        )
    with Session(make_engine(url_for(path))) as db:
        db.get(Project, pid).imported_project_files = blob.getvalue()
        db.commit()
    monkeypatch.setattr(
        service.running_tasks, "start", lambda _, work, **kwargs: work()
    )
    project.open(path)
    assert "Embedded" in {entry.app.app_id for entry in apps.cache.entries.values()}
    project.new(tmp_path / "empty.xknx")
    node = project.add_device(
        "M-00FA_H-1_P-1",
        "M-00FA_H-1_HP-1",
        "Other",
        apps.api.catalog.get_application(APP),
    )
    package = apps.assigned(device_of(project, node))
    assert (
        package.source == "cache"
        and package.app.app_id == "Embedded"
        and not package.approved
    )


def test_cache_removal_keeps_the_review_visible(setup, tmp_path, monkeypatch):
    from app_support import app_file

    apps, project, node = setup
    monkeypatch.setattr(project, "configuration_packages", lambda _=None: [])
    device = device_of(project, node)
    for sha in apps.cache.entries:
        apps.cache.remove(sha)
    apps.cache.add(app_file(tmp_path / "app.etsapp", "2", "Test"))
    package = apps.assigned(device)
    apps.approve(package)
    queue = []
    monkeypatch.setattr(
        service.running_tasks, "start", lambda _, work, **kwargs: queue.append(work)
    )
    run_id = apps.start(device, package.sha256)
    apps.cache.remove(package.sha256)
    assert not apps.assigned(device) and apps.eligible(device)
    queue.pop()()
    assert not apps.status(run_id)["can_apply"]
    apps.discard(run_id)
    assert not apps.eligible(device)


@pytest.mark.parametrize("setup", ["conditional"], indirect=True)
def test_unlink_and_disable_in_one_edit(setup, monkeypatch):
    from xknxeditor.app.plugins.project.tests.parameter_reset_support import link

    apps, project, node = setup
    link(project, node, APP + "_" + OBJECT[0], 12)
    before = rows_of(project, node)

    def save(_path, folder, *_args):
        archive = read_archive(folder / "in.knxproj")
        root = archive.xml("0")
        target = root.find(".//{*}DeviceInstance")
        assert target.find(".//{*}ComObjectInstanceRef").get("Links")
        target.remove(target.find("{*}ComObjectInstanceRefs"))
        target.find(".//{*}ParameterInstanceRef").set("Value", "5")
        archive.files[archive.pid + "/0.xml"] = ET.tostring(root, encoding="utf-8")
        return "saved", archive

    monkeypatch.setattr(service.run, "execute", save)
    monkeypatch.setattr(
        service.running_tasks, "start", lambda _, work, **kwargs: work()
    )
    device = device_of(project, node)
    package = apps.assigned(device)
    apps.approve(package)
    run_id = apps.start(device, package.sha256)
    assert apps.status(run_id)["can_apply"], apps.status(run_id)
    assert rows_of(project, node) == before
    apps.apply(run_id)
    assert not device_of(project, node).com_objects
    assert project.undo() and rows_of(project, node) == before
