"""Complete resource preparation, pointer-based transfers and read-only preflight."""

import struct
from dataclasses import replace
from zipfile import ZipFile

import pytest
from xknx.telegram.apci import MemoryWrite, PropertyValueWrite, UserMemoryWrite

from packages.download.tests.conftest import FakeDevice
from packages.vendor.tests.test_rcp_compiler import compiler_database, local_project
from xknxeditor.download.download import prepared_controls
from xknxeditor.download.errors import UnsupportedProcedureError
from xknxeditor.download.procedure import LoadProcedureRunner
from xknxeditor.download.programmer import DeviceProgrammer
from xknxeditor.download.scope import DownloadScope
from xknxeditor.namespaces.intermediate.ld_ctrl_abs_segment_t import LdCtrlAbsSegment
from xknxeditor.namespaces.intermediate.ld_ctrl_load_completed_t import (
    LdCtrlLoadCompleted,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_load_t import LdCtrlLoad
from xknxeditor.namespaces.intermediate.ld_ctrl_rel_segment_t import LdCtrlRelSegment
from xknxeditor.namespaces.intermediate.ld_ctrl_task_segment_t import LdCtrlTaskSegment
from xknxeditor.namespaces.intermediate.ld_ctrl_unload_t import LdCtrlUnload
from xknxeditor.namespaces.intermediate.ld_ctrl_write_rel_mem_t import LdCtrlWriteRelMem
from xknxeditor.prod import parse_application_xml
from xknxeditor.vendor.rcp.assets import Language
from xknxeditor.vendor.rcp.blob import RcpError
from xknxeditor.vendor.rcp.compiler import compile_project
from xknxeditor.vendor.rcp.defaults import create_project
from xknxeditor.vendor.rcp.pdb import read_database
from xknxeditor.vendor.rcp.prepare import prepare_image
from xknxeditor.vendor.rcp.profiles import profile_for_code, project_profile

MAPPING = {0: 0, 1: 1, 2: 2, 3: 9, 4: 3, 5: 4}


def applications(manufacturer="M-0007", family="6136", version=0x22):
    from xknxeditor.namespaces.intermediate.load_procedure_style_t import (
        LoadProcedureStyle,
    )
    from xknxeditor.namespaces.intermediate.load_procedures_t import LoadProcedures
    from xknxeditor.namespaces.intermediate.load_procedures_t_load_procedure import (
        LoadProceduresLoadProcedure,
    )

    result = []
    for second in (False, True):
        number = "6136" if second else family
        revision = version + int(second)
        mask = "17B0" if not second and family == "6936" else "07B0"
        program_type = "PeiProgram" if second else "ApplicationProgram"
        xml = f'''<KNX xmlns="http://knx.org/xml/project/20"><ManufacturerData>
          <Manufacturer RefId="{manufacturer}"><ApplicationPrograms>
            <ApplicationProgram Id="{manufacturer}_A-{number}-{revision:02X}-0000"
             ApplicationNumber="{int(number, 16)}" ApplicationVersion="{revision}"
             ProgramType="{program_type}" MaskVersion="MV-{mask}" Name="Panel"
             LoadProcedureStyle="ProductProcedure" PeiType="0" DefaultLanguage="en-US"
             DynamicTableManagement="true" Linkable="false"><Static/><Dynamic/>
            </ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>'''
        app = parse_application_xml(xml.encode(), manufacturer)[0]
        app.program.load_procedure_style = LoadProcedureStyle.PRODUCT_PROCEDURE
        indices = (4,) if second else (1, 2, 3)
        commands = [LdCtrlUnload(lsm_idx=i) for i in reversed(indices)]
        for index in indices:
            address, size = {
                1: (0x4000, 4096),
                2: (0x5000, 16384),
                3: (0x9000, 28160),
                4: (0x1000, 29),
            }[index]
            commands.extend(
                (
                    LdCtrlLoad(lsm_idx=index),
                    LdCtrlAbsSegment(
                        lsm_idx=index,
                        seg_type=0,
                        address=address,
                        size=size,
                        access=48,
                        mem_type=3,
                        seg_flags=128,
                    ),
                )
            )
            if index in (3, 4):
                commands.append(LdCtrlTaskSegment(lsm_idx=index, address=address))
            commands.append(LdCtrlLoadCompleted(lsm_idx=index))
        app.program.static.load_procedures = LoadProcedures(
            load_procedure=[LoadProceduresLoadProcedure(choice=commands)]
        )
        result.append(app)
    return result


def compiled():
    database = compiler_database()
    return compile_project(
        create_project(database, 7),
        database,
        individual_address=0x1101,
        language=Language(True),
    ).image


@pytest.mark.parametrize("manufacturer", ["M-0007", "M-0002"])
async def test_full_offline_transfer_uses_allocated_pointers_and_preflight_only_reads(
    manufacturer,
):
    app, pei = applications(manufacturer)
    image = compiled()
    prepared = prepare_image(image, profile_for_code(7), app, pei)
    assert prepared.programming_allowed
    controls = prepared_controls(app, prepared, application2=pei)
    assert [c.lsm_idx for c in controls if isinstance(c, LdCtrlRelSegment)] == [
        5,
        4,
        3,
        1,
        2,
    ]
    assert [c.obj_idx for c in controls if isinstance(c, LdCtrlWriteRelMem)] == [
        5,
        4,
        3,
        1,
        2,
    ]
    with pytest.raises(UnsupportedProcedureError, match="full download"):
        prepared.check_scope(DownloadScope.PARAMETERS)
    fake = FakeDevice(MAPPING, 0x07B0)
    fake.table_references = {1: 0x4000, 2: 0x5000, 3: 0x9000, 4: 0xFFF0, 5: 0x20000}
    for p in prepared.image.properties:
        fake.property_element_sizes[p.object_index, p.property_id] = p.element_size
    # A longer speaker bitmap from an earlier download.
    fake.properties[1, 53] = b"\xff" * 20
    runner = LoadProcedureRunner(
        app,
        prepared.image,
        DeviceProgrammer(fake),
        controls=controls,
        object_types=MAPPING,
        application2=pei,
    )
    report = await runner.preflight()
    # Each object's memory is previewed, but for what the allocation fills it with (zeros).
    for index, data in prepared.image.object_segments.items():
        base = fake.table_references[index]
        assert any(
            base <= s.address < base + len(data) for s in report.segments
        ) == any(data)
    assert not any(
        isinstance(p, (MemoryWrite, UserMemoryWrite, PropertyValueWrite))
        for p in fake.sent
    )
    await runner.run()
    assert fake.restarted
    for index, data in prepared.image.object_segments.items():
        base = fake.table_references[index]
        assert bytes(fake.memory.get(base + i, 0) for i in range(len(data))) == data
    number = manufacturer.removeprefix("M-")
    assert fake.properties[4, 13] == bytes.fromhex(number + "613622")
    assert fake.properties[5, 13] == bytes.fromhex(number + "613623")
    speakers = next(
        p.data for p in image.properties if (p.object_index, p.pid) == (1, 53)
    )
    writes = [
        (p.start_index, p.data)
        for p in fake.sent
        if isinstance(p, PropertyValueWrite) and p.property_id == 53
    ]
    assert writes[0] == (0, len(speakers).to_bytes(2, "big"))
    assert fake.properties[1, 53] == speakers
    assert max(fake.memory) < 0x5A1000


EMPTY_FONTS = struct.pack(">7I", 28, 0, 0, 0, 0, 0, 0)


def first_generation(image, header=EMPTY_FONTS):
    """``image`` as application 1.0 compiles it: object 5 is only the empty header."""
    return replace(
        image,
        resources=tuple(
            replace(r, address=0, data=header, mask=b"\xff" * len(header))
            if r.index == 5
            else r
            for r in image.resources
        ),
    )


async def test_first_generation_loads_four_resources_without_fonts():
    app, pei = applications(version=0x10)
    profile = profile_for_code(3)
    image = first_generation(compiled())
    with pytest.raises(RcpError, match="no font/symbol application"):
        prepare_image(image, profile, app, pei)
    with pytest.raises(RcpError, match="no font/symbol resource"):
        prepare_image(
            first_generation(compiled(), EMPTY_FONTS + bytes(2)),
            profile,
            app,
            None,
        )
    prepared = prepare_image(image, profile, app, None)
    assert prepared.programming_allowed
    controls = prepared_controls(app, prepared)
    assert [c.lsm_idx for c in controls if isinstance(c, LdCtrlUnload)] == [4, 3, 1, 2]
    assert [c.obj_idx for c in controls if isinstance(c, LdCtrlWriteRelMem)] == [
        4,
        3,
        1,
        2,
    ]
    fake = FakeDevice(MAPPING, 0x07B0)
    fake.table_references = {1: 0x4000, 2: 0x5000, 3: 0x9000, 4: 0xFFF0}
    for p in prepared.image.properties:
        fake.property_element_sizes[p.object_index, p.property_id] = p.element_size
    runner = LoadProcedureRunner(
        app,
        prepared.image,
        DeviceProgrammer(fake),
        controls=controls,
        object_types=MAPPING,
    )
    await runner.run()
    assert fake.restarted
    for index, data in prepared.image.object_segments.items():
        base = fake.table_references[index]
        assert bytes(fake.memory.get(base + i, 0) for i in range(len(data))) == data
    assert fake.properties[4, 13] == bytes.fromhex("0007613610")
    assert (5, 13) not in fake.properties


@pytest.mark.parametrize(
    "change", ["address", "mask", "resource", "version", "fill", "pointer"]
)
def test_unqualified_image_is_refused_before_any_transport(change):
    app, pei = applications()
    image = compiled()
    if change == "address":
        image = replace(
            image,
            resources=(
                image.resources[0],
                replace(image.resources[1], address=0x1000),
                *image.resources[2:],
            ),
        )
    elif change == "mask":
        image = replace(
            image,
            resources=(
                replace(
                    image.resources[0], mask=b"\x01" * len(image.resources[0].data)
                ),
                *image.resources[1:],
            ),
        )
    elif change == "resource":
        image = replace(image, resources=image.resources[:-1])
    elif change == "version":
        image = replace(image, version=3)
    elif change == "fill":
        image = replace(
            image,
            resources=(
                replace(image.resources[0], mask=bytes(len(image.resources[0].data))),
                *image.resources[1:],
            ),
        )
    else:
        payload = bytearray(image.resources[1].data)
        payload[36:40] = (0x5A1001).to_bytes(4, "big")
        image = replace(
            image,
            resources=(
                image.resources[0],
                replace(image.resources[1], data=bytes(payload)),
                *image.resources[2:],
            ),
        )
    with pytest.raises(RcpError):
        prepare_image(image, profile_for_code(7), app, pei)


def test_missing_secondary_unknown_procedure_and_altered_resolved_controls_refuse():
    app, pei = applications()
    image = compiled()
    with pytest.raises(RcpError, match="linked"):
        prepare_image(image, profile_for_code(7), app, None)
    prepared = prepare_image(image, profile_for_code(7), app, pei)
    with pytest.raises(RcpError, match="resolved"):
        prepared.materialize([], DownloadScope.FULL)
    pei.program.static.load_procedures.load_procedure[0].choice.pop()
    with pytest.raises(RcpError, match="procedure"):
        prepare_image(image, profile_for_code(7), app, pei)


@pytest.mark.parametrize(
    "manufacturer,family,code,reason",
    [
        ("M-0007", "6936", 10, "domain"),
        ("M-0002", "6936", 10, "domain"),
    ],
)
def test_unqualified_commissioning_allows_inspection_but_refuses_writes(
    manufacturer, family, code, reason
):
    app, pei = applications(manufacturer, family)
    prepared = prepare_image(compiled(), profile_for_code(code), app, pei)
    assert prepared_controls(app, prepared, application2=pei)
    prepared.check_scope(DownloadScope.FULL)
    with pytest.raises(UnsupportedProcedureError, match=reason):
        prepared.check_scope(DownloadScope.FULL, writing=True)


@pytest.mark.parametrize(("capacity", "written"), [(32, False), (33, True)])
async def test_a_speaker_bitmap_the_panel_cannot_hold_is_refused_before_writing(
    monkeypatch, capacity, written
):
    from xknxeditor.download.errors import DownloadError
    from xknxeditor.vendor.rcp import compiler
    from xknxeditor.vendor.rcp.recipes import Context
    from xknxeditor.vendor.rcp.tables import Address, Association
    from xknxeditor.vendor.rcp.tables import Object as TableObject

    # 257 group addresses take 33 bitmap elements.
    context = Context(
        addresses=[Address(n + 1) for n in range(257)],
        associations=[Association(n, 0, False) for n in range(257)],
        objects=[TableObject(7, 0)],
        additional={"App2StartAddress": 0x5A1000},
    )
    monkeypatch.setattr(compiler, "compile_device", lambda device, **_: context)
    app, pei = applications()
    prepared = prepare_image(compiled(), profile_for_code(7), app, pei)
    assert prepared.programming_allowed
    fake = FakeDevice(MAPPING, 0x07B0)
    fake.table_references = {1: 0x4000, 2: 0x5000, 3: 0x9000, 4: 0xFFF0, 5: 0x20000}
    for p in prepared.image.properties:
        fake.property_element_sizes[p.object_index, p.property_id] = p.element_size
    fake.property_max_counts[1, 53] = capacity
    runner = LoadProcedureRunner(
        app,
        prepared.image,
        DeviceProgrammer(fake),
        controls=prepared_controls(app, prepared, application2=pei),
        object_types=MAPPING,
        application2=pei,
    )
    if written:
        await runner.run()
        assert len(fake.properties[1, 53]) == 33
        return
    with pytest.raises(DownloadError, match="at most 32 elements"):
        await runner.run()
    assert not any(
        isinstance(p, (MemoryWrite, UserMemoryWrite, PropertyValueWrite))
        for p in fake.sent
    )


@pytest.mark.parametrize("source", ["DI-9", "DI-10"])
def test_optional_original_project_prepares_complete_resources(source):
    root, project = local_project(source)
    profile = project_profile(project)
    dll = root / "bin" / (profile.assembly + ".dll")
    archives = tuple(root.glob("*.knxproj"))
    if not dll.exists() or not archives:
        pytest.skip("Local product files are not installed")
    manufacturer = "M-0007" if source == "DI-9" else "M-0002"
    with ZipFile(archives[0]) as archive:
        names = [
            next(
                n
                for n in archive.namelist()
                if n.startswith(manufacturer + "/")
                and f"_A-{code}-" in n
                and n.endswith(".xml")
            )
            for code in (profile.family + "-30", "6136-31")
        ]
        app, pei = [
            parse_application_xml(archive.read(n), manufacturer)[0] for n in names
        ]
    result = compile_project(project, read_database(dll), individual_address=0x1101)
    prepared = prepare_image(result.image, profile, app, pei)
    assert len(prepared.image.application_segments) == 5
    assert prepared_controls(app, prepared, application2=pei)
    assert prepared.programming_allowed == (source == "DI-9")


@pytest.mark.parametrize("source", ["DI-12", "DI-13"])
def test_optional_first_generation_project_prepares_without_fonts(source):
    root, project = local_project(source)
    profile = project_profile(project)
    dll = root / "bin" / (profile.assembly + ".dll")
    archives = tuple(root.glob("*.knxproj"))
    if profile.code > 6 or not dll.exists() or not archives:
        pytest.skip("Local first-generation product files are not installed")
    with ZipFile(archives[0]) as archive:
        name = next(
            n
            for n in archive.namelist()
            if n.startswith("M-0007/") and "_A-6136-10-" in n and n.endswith(".xml")
        )
        app = parse_application_xml(archive.read(name), "M-0007")[0]
    result = compile_project(project, read_database(dll), individual_address=0x1101)
    prepared = prepare_image(result.image, profile, app, None)
    assert len(prepared.image.application_segments) == 4
    assert prepared.programming_allowed
