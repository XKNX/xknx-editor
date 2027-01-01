"""A group object whose product clears the data type (an empty DatapointType) passes no type on to a
group address, and fits every address of its size."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from xknxeditor.app.device import ComObject
from xknxeditor.app.dpt import DPT_UNKNOWN
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.health.service import CHECK_SIZE_MISMATCH, HealthService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.prod import parse_application_xml
from xknxeditor.proj.core.application_digest import digest_program

from .module_instance_objects_support import _XML, APP, SWITCH

_REF = f'<ComObjectRef Id="{APP}_MD-1_O-1_R-1"'


def _xml(size: str, ref_type: str = ' DatapointType=""') -> bytes:
    """The object 1 of the module, a percentage, used for another function by its reference."""
    own = 'FunctionText="Switch" ObjectSize="1 Bit"'
    assert own in _XML and _REF in _XML
    return (
        _XML.replace(
            own, 'FunctionText="F" ObjectSize="1 Byte" DatapointType="DPST-5-1"'
        )
        .replace(_REF, f'{_REF} ObjectSize="{size}"{ref_type}')
        .encode()
    )


@pytest.fixture
def project(tmp_path: Path) -> Iterator[ProjectService]:
    service = ProjectService(CatalogService(tmp_path / "c.xknxcatalog"))
    service.set_logger(Logger(LogService(), "project"))
    service.new(tmp_path / "p.xknx")
    yield service
    service.close()


@pytest.fixture
def add(project: ProjectService) -> Callable[[str], ComObject]:
    def add(size: str) -> ComObject:
        app = parse_application_xml(_xml(size), "M-00FA")[0]
        assert project.add_device("P-1", "HP-1", "A", app) is not None
        co = project.devices[0].find_com_object(SWITCH)
        assert co is not None
        return co

    return add


def _mismatches(project: ProjectService) -> list[str]:
    findings = HealthService(project).findings()
    return [f.message for f in findings if f.check == CHECK_SIZE_MISMATCH]


@pytest.mark.parametrize("size", ["1 Bit", "1 Byte"])
def test_a_new_address_gets_no_type(
    project: ProjectService, add: Callable[[str], ComObject], size: str
) -> None:
    co = add(size)
    assert (co.dpt, co.object_size) == (DPT_UNKNOWN, size)
    ga = project.create_group_address("1/1/1", "New")
    assert ga is not None and co.db_id is not None
    assert project.link_com_object_to_ga(co.db_id, ga) is not None
    assert not project.group_address_dpt(ga)
    assert (project.take_notices(), _mismatches(project)) == ([], [])


@pytest.mark.parametrize(
    ("size", "dpt", "token"),
    [("1 Bit", "1.001", "DPST-1-1"), ("1 Byte", "17.001", "DPST-17-1")],
)
def test_an_address_of_the_right_type_is_no_other_type(
    project: ProjectService,
    add: Callable[[str], ComObject],
    size: str,
    dpt: str,
    token: str,
) -> None:
    co = add(size)
    ga = project.create_group_address("1/1/1", "Typed")
    assert ga is not None and co.db_id is not None
    project.set_group_address_dpt(ga, dpt)
    assert project.link_com_object_to_ga(co.db_id, ga) is not None
    assert project.group_address_dpt(ga) == token
    assert (project.take_notices(), _mismatches(project)) == ([], [])


def test_the_stored_description_of_the_program_stays_the_same() -> None:
    """The project data for Home Assistant takes the types from it, as xknxproject reads them: an
    empty type like a missing one."""
    cleared, missing = (
        digest_program(parse_application_xml(_xml("1 Byte", said), "M-00FA")[0].program)
        for said in (' DatapointType=""', "")
    )
    assert cleared == missing
    assert cleared.refs[f"{APP}_MD-1_O-1_R-1"].datapoint_types == ""
