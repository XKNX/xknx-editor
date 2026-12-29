"""The import reads only the flags of the group objects from the application programs, with the
same result as xknxproject, which reads each program completely."""

from __future__ import annotations

import io
import re
import time
import zipfile
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from xknxproject.exceptions import UnexpectedFileContent
from xknxproject.loader import ApplicationProgramLoader
from xknxproject.models.models import ComObjectInstanceRef

from xknxeditor.proj import import_knxproj
from xknxeditor.proj.core.application_flags import FLAGS, read_application_flags
from xknxeditor.proj.db import make_engine, url_for
from xknxeditor.proj.models import ComObject

_FIXTURES = Path(__file__).parent / "fixtures"
_PROJECT = _FIXTURES / "xknx_test_project_no_password.knxproj"
_PRODUCT = (
    _FIXTURES.parents[2] / "prod/tests/fixtures/gira_2gang_button_interface.knxprod"
)


def _program(archive: Path) -> bytes:
    """The application program XML in ``archive``."""
    with zipfile.ZipFile(archive) as zf:
        [name] = [n for n in zf.namelist() if re.fullmatch(r"M-\w+/M-\w+_A-.*\.xml", n)]
        return zf.read(name)


def _instance(ref_id: str, **flags: bool) -> ComObjectInstanceRef:
    """A group object of a device as the project has it, with only the ``flags`` changed there."""
    own = dict.fromkeys(FLAGS) | flags
    return ComObjectInstanceRef(
        identifier=None,
        ref_id=ref_id,
        text=None,
        function_text=None,
        datapoint_types=[],
        description=None,
        channel=None,
        links=[],
        com_object_ref_id=ref_id,
        **own,
    )


def _flags(instance: ComObjectInstanceRef) -> list[bool | None]:
    return [getattr(instance, name) for name in FLAGS]


def _as_xknxproject(xml: bytes, instances: list[ComObjectInstanceRef]) -> None:
    class Device:
        com_object_instance_refs = instances

        def module_instance_arguments(self) -> list[object]:
            return []

        def folders(self) -> list[object]:
            return []

    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as zf:
        zf.writestr("a.xml", xml)
    program = ApplicationProgramLoader.load(
        zipfile.Path(packed, "a.xml"),
        [Device()],  # pyright: ignore[reportArgumentType]
        None,
    )
    for instance in instances:
        instance.merge_application_program_info(program, {}, {})


@pytest.mark.parametrize("archive", [_PROJECT, _PRODUCT], ids=["project", "product"])
def test_every_group_object_has_the_flags_xknxproject_finds(archive: Path) -> None:
    xml = _program(archive)
    refs = [i.decode() for i in re.findall(rb'<ComObjectRef Id="([^"]+)"', xml)]
    assert refs
    expected = [_instance(ref) for ref in refs]
    _as_xknxproject(xml, expected)
    program = read_application_flags(xml, set(refs))
    assert program is not None
    found = [_instance(ref) for ref in refs]
    for instance in found:
        program.fill(instance)
    assert [_flags(i) for i in found] == [_flags(i) for i in expected]
    # Also what a group object is named by (xknxproject has put in the defaults of parameters).
    assert [
        (i.number, re.sub(r"\{\{\d+:([^{}]*)\}\}", r"\1", i.text or "")) for i in found
    ] == [(i.number, i.text or "") for i in expected]
    assert all(i.number is not None for i in found)


def _xml(objects: str, *, head: str = '<?xml version="1.0"?>', tail: str = "") -> bytes:
    return (
        f'{head}<KNX xmlns="http://knx.org/xml/project/20"><ManufacturerData>'
        f"<ApplicationProgram>{objects}</ApplicationProgram></ManufacturerData></KNX>{tail}"
    ).encode()


_OBJECT = '<ComObject Id="O-1" ReadFlag="Enabled" WriteFlag="Disabled" />'
_REF = '<ComObjectRef Id="R-1" RefId="O-1" TransmitFlag="Enabled" />'


@pytest.mark.parametrize(
    ("objects", "number", "text"),
    [
        (
            '<ComObject Id="O-1" Number="5" Text="Up &amp; Down"/>' + _REF,
            5,
            "Up & Down",
        ),
        (
            '<ComObject Id="O-1" Number="5" Text="Object"/>'
            '<ComObjectRef Id="R-1" RefId="O-1" Text="Reference"/>',
            5,
            "Reference",
        ),
        ('<ComObject Id="O-1" Number="odd"/>' + _REF, None, None),
        (_REF, None, None),
    ],
)
def test_the_number_and_text_of_a_group_object(
    objects: str, number: int | None, text: str | None
) -> None:
    program = read_application_flags(_xml(objects), {"R-1"})
    assert program is not None
    found, renamed = _instance("R-1"), _instance("R-1")
    renamed.text = "Own"
    program.fill(found)
    program.fill(renamed)
    assert (found.number, found.text) == (number, text)
    assert (renamed.number, renamed.text) == (number, "Own")


@pytest.mark.parametrize(
    "objects",
    [
        _OBJECT + _REF,
        _REF + _OBJECT,
        _REF,  # its object is missing
        _OBJECT,  # the reference is missing
        _OBJECT + '<ComObjectRef Id="R-1" />',
        "<ComObject ReadFlag='Enabled' Name='a > b' Id='O-1'/>\n<ComObjectRef\n Id = 'R-1'\n RefId='O-1'></ComObjectRef>",
        # What looks like an attribute in the text of another one.
        '<ComObject Name="Kanal Id=\'7\'" Id="O-1" Text="setzt ReadFlag=\'Enabled\'" />'
        + _REF,
        '<ComObject Id="O-1" ReadFlag="Enabled"/><ComObject Id="O-1" WriteFlag="Enabled"/>'
        + _REF,
        '<ComObject Id="O-1" Name="&lt;Rolladen&gt;" ReadFlag="Enabled"/>' + _REF,
        _OBJECT
        + _REF
        + '<Languages><ComObject Id="O-1" ReadFlag="Disabled"/></Languages>',
    ],
)
def test_the_flags_are_those_xknxproject_finds(objects: str) -> None:
    xml = _xml(objects)
    expected, changed = _instance("R-1"), _instance("R-1", read_flag=False)
    _as_xknxproject(xml, [expected, changed])
    program = read_application_flags(xml, {"R-1"})
    assert program is not None
    found, found_changed = _instance("R-1"), _instance("R-1", read_flag=False)
    program.fill(found)
    program.fill(found_changed)
    assert _flags(found) == _flags(expected)
    assert _flags(found_changed) == _flags(changed)


@pytest.mark.parametrize(
    "xml",
    [
        _xml(_OBJECT + _REF)[:-20],  # cut off
        b"",
        _xml(f"<!-- {_OBJECT} -->" + _REF),
        _xml(f"<Text><![CDATA[{_OBJECT}]]></Text>" + _REF),
        _xml(f"<?note {_OBJECT}?>" + _REF),
        _xml(_OBJECT + _REF, head='<!DOCTYPE KNX [<!ENTITY e "Enabled">]>'),
        _xml(_OBJECT.replace("Enabled", "&#69;nabled") + _REF),
        _xml(_OBJECT.replace("O-1", "O&#45;1") + _REF),
        _xml(_REF.replace("R-1", "R&#45;1") + _OBJECT),
        _xml('<x:ComObject xmlns:x="http://knx.org/xml/project/20" Id="O-1" />' + _REF),
        _xml('<Other xmlns="urn:other"><ComObject Id="O-1" /></Other>' + _REF),
        _xml(_OBJECT + _REF).decode().encode("utf-16"),
        _xml(_OBJECT + _REF, head="<?xml version='1.0' encoding='iso-8859-1'?>"),
    ],
)
def test_what_a_simple_search_could_read_wrongly_is_left_to_xknxproject(
    xml: bytes,
) -> None:
    assert read_application_flags(xml, {"R-1"}) is None


def test_a_damaged_element_is_searched_only_once() -> None:
    """Without this, the search takes minutes: it began anew at each letter of the long name."""
    xml = _xml(f"<ComObject {'a' * 50_000} /><ComObjectRef {'a' * 50_000} />")
    started = time.process_time()
    read_application_flags(xml, {"R-1"})
    assert time.process_time() - started < 1


def test_another_thread_reads_with_xknxproject_as_always() -> None:
    from concurrent.futures import ThreadPoolExecutor

    from xknxeditor.proj.core.application_flags import only_flags_read

    found = _instance("R-1")
    with only_flags_read(), ThreadPoolExecutor(1) as other:
        other.submit(_as_xknxproject, _xml(_OBJECT + _REF), [found]).result()
    assert found.read_flag is True


def _group_objects(project: Path) -> list[tuple[object, ...]]:
    engine = make_engine(url_for(project))
    try:
        with Session(engine) as session:
            return [
                tuple(row) for row in session.execute(select(*ComObject.__table__.c))
            ]
    finally:
        engine.dispose()


def test_an_import_reads_no_program_completely(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from xknxeditor.proj.core import application_flags

    with monkeypatch.context() as patch:
        # Every program is left to xknxproject, as before.
        patch.setattr(application_flags, "read_application_flags", lambda *_: None)
        import_knxproj(_PROJECT, tmp_path / "complete.xknx")

    def load(**_kwargs: object) -> None:
        raise AssertionError("the program was read completely")

    monkeypatch.setattr(ApplicationProgramLoader, "load", staticmethod(load))
    import_knxproj(_PROJECT, tmp_path / "flags.xknx")
    assert ApplicationProgramLoader.load is load
    objects = _group_objects(tmp_path / "flags.xknx")
    assert objects
    assert objects == _group_objects(tmp_path / "complete.xknx")


def _with_program(dest: Path, change: str) -> Path:
    """The test project at ``dest`` with its application program cut off or damaged."""
    with zipfile.ZipFile(_PROJECT) as zf, zipfile.ZipFile(dest, "w") as out:
        for info in zf.infolist():
            data = zf.read(info)
            if "_A-" in info.filename:
                data = data[: len(data) // 2] if change == "cut" else data
            out.writestr(info.filename, data)
    if change == "damaged":  # its checksum no longer fits
        raw = bytearray(dest.read_bytes())
        raw[raw.index(b'"', raw.index(b"<ComObject "))] ^= 1
        dest.write_bytes(raw)
    return dest


@pytest.mark.parametrize("change", ["cut", "damaged"])
def test_a_damaged_program_is_told(tmp_path: Path, change: str) -> None:
    source = _with_program(tmp_path / "p.knxproj", change)
    with pytest.raises(UnexpectedFileContent, match="damaged or incomplete"):
        import_knxproj(source, tmp_path / "p.xknx")
