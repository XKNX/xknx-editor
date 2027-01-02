"""Frequent edits do only the work they need, and no more of it in a larger project.

These tests count work instead of measuring time, so they give the same result on every computer:
SELECT statements, loaded application programs, evaluations of devices, reads of the list of group
addresses and calculations of KNX Data Secure. Each edit is made in a project and in one twice as
large, with memory for only one program that is not in use.

When one fails, the edit has started to do something for every device, group address or program of
the project, or does again what was kept before. The message names what ran most often. Look for
the change that causes it. When the edit really needs the additional work, raise the limit in the
same pull request and say why. The limits of SELECT statements are about half as much again as the
edits take now, as small additions are fine."""

from __future__ import annotations

import gc
import re
import shutil
import sys
import zipfile
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, event

from xknxeditor.app import plugin_params
from xknxeditor.app.device import Device
from xknxeditor.app.plugin_params import PluginMapping
from xknxeditor.app.plugin_providers import gira_lkext
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.catalog.tests.delete_product_support import _fixture
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.prod import application as applications
from xknxeditor.prod.parser_v2.dynamic import DynamicUI
from xknxeditor.proj.core import ga_security

_MID = "M-00FA"
_PASSWORD = "test"
# The sizes of the two projects, see _fill.
_SMALL, _LARGE = 2, 4
# So many more SELECT statements the larger project may take, for a list that is read in parts.
_SPARE = 2


# -- What is counted ------------------------------------------------------------------------------


@dataclass
class Work:
    """What ran during the last action."""

    # SELECT statements, of the project and of the catalog.
    selects: list[str] = field(default_factory=list[str])
    # Those of them that read the list of all group addresses.
    address_lists: list[str] = field(default_factory=list[str])
    # Application programs read into memory.
    programs: list[str] = field(default_factory=list[str])
    # Evaluations of a device's parameters and group objects.
    evaluations: list[str] = field(default_factory=list[str])
    # Calculations of what is secured in the whole project (``ProjectSecurity``).
    project_securities: list[str] = field(default_factory=list[str])
    # Calculations of the security tables of all devices (``device_security_tables``).
    security_tables: list[str] = field(default_factory=list[str])

    def of(self, action: Callable[[], object]) -> dict[str, int]:
        """Run ``action`` and count what it does."""
        kinds = [each.name for each in fields(self)]
        for kind in kinds:
            getattr(self, kind).clear()
        # A database row nothing uses any more is read again once the garbage collector has freed
        # it. So that this does not depend on when it runs: before the action, and not during it.
        gc.collect()
        gc.disable()
        try:
            action()
        finally:
            gc.enable()
        return {kind: len(getattr(self, kind)) for kind in kinds}

    def most_often(self, kind: str) -> str:
        ran: list[str] = getattr(self, kind)
        return "\n".join(
            f"  {n} x {re.sub(r'^SELECT .*? FROM', 'SELECT ... FROM', text)[:300]}"
            for text, n in Counter(ran).most_common(5)
        )


@pytest.fixture
def work(monkeypatch: pytest.MonkeyPatch) -> Iterator[Work]:
    result = Work()

    def statement(*args: Any) -> None:
        text = " ".join(str(args[2]).split())
        if text.startswith(("SELECT", "WITH")):
            result.selects.append(text)
            if "group_addresses.central" in text and " WHERE " not in text:
                result.address_lists.append(text)

    def count(owner: Any, name: str, ran: list[str]) -> None:
        original = getattr(owner, name)

        def counted(*args: Any, **kwargs: Any) -> Any:
            ran.append(name)
            return original(*args, **kwargs)

        monkeypatch.setattr(owner, name, counted)

    # A program of the catalog is loaded through this, from the parse cache or from its XML.
    applications_from_ir = applications.applications_from_ir

    def loaded(*args: Any) -> list[applications.Application]:
        apps = applications_from_ir(*args)
        result.programs.extend(app.id for app in apps)
        return apps

    monkeypatch.setattr(applications, "applications_from_ir", loaded)
    count(DynamicUI, "_eval_settled", result.evaluations)
    count(ga_security.ProjectSecurity, "__init__", result.project_securities)
    tables = ga_security.device_security_tables
    for module in list(sys.modules.values()):
        if getattr(module, "device_security_tables", None) is tables:
            count(module, "device_security_tables", result.security_tables)
    event.listen(Engine, "before_cursor_execute", statement)
    yield result
    event.remove(Engine, "before_cursor_execute", statement)


# -- The projects ---------------------------------------------------------------------------------


def _xml(body: str) -> str:
    return (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<KNX xmlns="http://knx.org/xml/project/20"><ManufacturerData>'
        f'<Manufacturer RefId="{_MID}">{body}</Manufacturer></ManufacturerData></KNX>'
    )


def _application_id(number: int) -> str:
    return f"{_MID}_A-{number:04X}-10-0000"


def _application(number: int) -> str:
    """A secure application with two group objects, two more while parameter 1 is 1, and
    parameter 2, which changes no group object."""
    app = _application_id(number)
    objects = "".join(
        f'<ComObject Id="{app}_O-{n}" Name="Object {n}" Text="Object {n}" Number="{n}"'
        ' FunctionText="Switch" ObjectSize="1 Bit" ReadFlag="Disabled" WriteFlag="Enabled"'
        ' CommunicationFlag="Enabled" TransmitFlag="Enabled" UpdateFlag="Disabled"'
        ' ReadOnInitFlag="Disabled" />'
        for n in range(1, 5)
    )
    refs = "".join(
        f'<ComObjectRef Id="{app}_O-{n}_R-{n}" RefId="{app}_O-{n}" />'
        for n in range(1, 5)
    )
    shown = [f'<ComObjectRefRef RefId="{app}_O-{n}_R-{n}" />' for n in range(1, 5)]
    parameters = "".join(
        f'<Parameter Id="{app}_P-{n}" Name="P{n}" Text="Parameter {n}"'
        f' ParameterType="{app}_PT-1" Value="0" />'
        for n in (1, 2)
    )
    parameter_refs = "".join(
        f'<ParameterRef Id="{app}_P-{n}_R-{n}" RefId="{app}_P-{n}" />' for n in (1, 2)
    )
    return _xml(
        f'<ApplicationPrograms><ApplicationProgram Id="{app}" ApplicationNumber="{number}"'
        ' ApplicationVersion="16" ProgramType="ApplicationProgram" MaskVersion="MV-07B0"'
        f' Name="Application {number}" LoadProcedureStyle="MergedProcedure" PeiType="0"'
        ' DefaultLanguage="en-US" DynamicTableManagement="false" Linkable="false"'
        ' MinEtsVersion="5.0" IsSecureEnabled="true" MaxSecurityGroupKeyTableEntries="100"'
        ' MaxSecurityIndividualAddressEntries="100" MaxSecurityP2PKeyTableEntries="10">'
        f'<Static><Code /><ParameterTypes><ParameterType Id="{app}_PT-1" Name="Number">'
        '<TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="255" />'
        f"</ParameterType></ParameterTypes><Parameters>{parameters}</Parameters>"
        f"<ParameterRefs>{parameter_refs}</ParameterRefs>"
        f"<ComObjectTable>{objects}</ComObjectTable><ComObjectRefs>{refs}</ComObjectRefs>"
        "</Static><Dynamic><ChannelIndependentBlock>"
        f'<ParameterBlock Id="{app}_PB-1" Text="General">'
        f'<ParameterRefRef RefId="{app}_P-1_R-1" /><ParameterRefRef RefId="{app}_P-2_R-2" />'
        f'{shown[0]}{shown[1]}<choose ParamRefId="{app}_P-1_R-1"><when test="1">'
        f"{shown[2]}{shown[3]}</when></choose></ParameterBlock></ChannelIndependentBlock>"
        "</Dynamic></ApplicationProgram></ApplicationPrograms>"
    )


def _write_products(path: Path, programs: int) -> None:
    hardware = items = ""
    with (
        zipfile.ZipFile(_fixture()) as fixture,
        zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive,
    ):
        for number in range(1, programs + 1):
            device, app = f"{_MID}_H-{number}-1", _application_id(number)
            program = f"{device}_HP-{number:04X}-10-0000"
            hardware += (
                f'<Hardware Id="{device}" Name="Device {number}" SerialNumber="{number}"'
                ' VersionNumber="1" BusCurrent="10" HasIndividualAddress="true"'
                f' HasApplicationProgram="true"><Products><Product Id="{device}_P-1"'
                f' Text="Device {number}" OrderNumber="{number}" IsRailMounted="true"'
                ' DefaultLanguage="en-US" /></Products><Hardware2Programs>'
                f'<Hardware2Program Id="{program}" MediumTypes="MT-0">'
                f'<ApplicationProgramRef RefId="{app}" /></Hardware2Program>'
                "</Hardware2Programs></Hardware>"
            )
            items += (
                f'<CatalogItem Id="{program}_CI-1" Name="Device {number}" Number="{number}"'
                f' ProductRefId="{device}_P-1" Hardware2ProgramRefId="{program}"'
                ' DefaultLanguage="en-US" />'
            )
            archive.writestr(f"{_MID}/{app}.xml", _application(number))
        archive.writestr(
            f"{_MID}/Hardware.xml", _xml(f"<Hardware>{hardware}</Hardware>")
        )
        archive.writestr(
            f"{_MID}/Catalog.xml",
            _xml(
                f'<Catalog><CatalogSection Id="{_MID}_CS-1" Name="All" Number="1"'
                f' DefaultLanguage="en-US">{items}</CatalogSection></Catalog>'
            ),
        )
        archive.writestr("knx_master.xml", fixture.read("knx_master.xml"))


@dataclass
class Site:
    """An open project."""

    project: ProjectService
    path: Path
    nodes: list[int]  # the devices, in the order they were added
    room: int
    free: list[int]  # group addresses without a link

    def copy(self, path: Path, catalog: CatalogService) -> Site:
        shutil.copy(self.path, path)
        return replace(self, project=_service(catalog), path=path)

    def device(self, index: int) -> Device:
        device = self.project.find_device_by_node_id(self.nodes[index])
        assert device is not None
        return device

    def link(self, index: int, ga: int, number: int = 1) -> None:
        """Link the group object ``number`` of a device to a group address."""
        objects = {co.number: co.db_id for co in self.device(index).com_objects}
        com_object = objects[number]
        assert com_object is not None
        assert self.project.link_com_object_to_ga(com_object, ga) is not None

    def set_param(self, index: int, number: int, value: int) -> None:
        """Set a parameter and show the device again, as the editor does."""
        device = self.device(index)
        assert device.app is not None
        ref = f"{device.app.id}_P-{number}_R-{number}"
        self.project.set_param(device, ref, str(value))
        self.device(index).get_ui()
        self.device(index).get_visible_com_objects()

    def rename_device(self, name: str) -> None:
        self.project.set_device_name(self.nodes[0], self.device(0).name, name)

    def open(self) -> None:
        """Open the project again as after a start of the editor: no program is in memory."""
        self.project.close()
        applications.unload_idle_applications()
        self.project.open(self.path, _PASSWORD)
        self.project.prepare_views()

    def read_views(self) -> None:
        """What the panels of the default layout read after an edit."""
        p = self.project
        _ = p.devices, p.group_addresses, p.get_group_range_tree(), p.history()
        _ = p.get_space_tree(), p.get_trade_tree(), p.get_unassigned_devices()
        _ = p.device_links(), p.device_lines(), p.secure_device_ids(), p.bus_loads()
        _ = p.pending_downloads(), p.couplers_needing_download()


def _service(catalog: CatalogService) -> ProjectService:
    project = ProjectService(catalog)
    project.set_logger(Logger(LogService(), "project"))
    return project


def _fill(catalog: CatalogService, path: Path, size: int) -> Site:
    """A closed project with ``size`` times 4 devices, 2 programs, 2 rooms and 12 group
    addresses. Two devices each are linked to the same two group addresses."""
    products = sorted(catalog.get_products(), key=lambda p: p.application_id)
    products = products[: 2 * size]
    project = _service(catalog)
    project.new(path)
    project.set_project_password(_PASSWORD)
    nodes: list[int] = []
    rooms: list[int] = []
    addresses: list[int] = []
    with project.one_undo_step():
        building = project.create_space(None, "Building", "House")
        for n in range(2 * size):
            room = project.create_space(building, "Room", f"Room {n}")
            assert room is not None
            rooms.append(room)
        for n in range(4 * size):
            product = products[n % len(products)]
            node = project.add_device(
                product.product_ref_id,
                product.hardware2program_ref_id,
                f"Device {n}",
                catalog.get_application(product.application_id),
                space_id=rooms[n % len(rooms)],
                secure_commissioning=False,
            )
            assert node is not None
            nodes.append(node)
        for n in range(12 * size):
            ga = project.create_group_address(None, f"Address {n}")
            assert ga is not None
            addresses.append(ga)
    site = Site(project, path, nodes, rooms[0], addresses[4 * size :])
    with project.one_undo_step(structural=False):
        for n in range(4 * size):
            for number in (1, 2):
                site.link(n, addresses[n // 2 * 2 + number - 1], number)
    project.close()
    return site


type Sites = tuple[Site, Site]


@dataclass
class Templates:
    """The closed projects, which each test opens copies of, and their catalog."""

    catalog: CatalogService
    plain: Sites
    secured: Sites


@pytest.fixture(scope="module")
def templates(tmp_path_factory: pytest.TempPathFactory) -> Templates:
    folder = tmp_path_factory.mktemp("work")
    _write_products(folder / "products.knxprod", 2 * _LARGE)
    catalog = CatalogService(folder / "c.xknxcatalog")
    catalog.import_knxprod(folder / "products.knxprod")

    def secured(plain: Site) -> Site:
        site = plain.copy(folder / f"secured {plain.path.name}", catalog)
        site.project.open(site.path, _PASSWORD)
        with site.project.one_undo_step():
            for index in range(len(site.nodes) // 2):
                assert site.project.set_secure_commissioning(site.device(index), True)
        site.project.close()
        return site

    small = _fill(catalog, folder / "small.xknx", _SMALL)
    large = _fill(catalog, folder / "large.xknx", _LARGE)
    return Templates(catalog, (small, large), (secured(small), secured(large)))


@contextmanager
def _opened(sites: Sites, folder: Path, catalog: CatalogService) -> Iterator[Sites]:
    """Copies of the projects, open and with their views read, with memory for only one program
    that is not in use."""
    budget = applications.resident_budget()
    applications.set_resident_budget(0)
    small, large = (site.copy(folder / site.path.name, catalog) for site in sites)
    try:
        for site in (small, large):
            site.open()
            site.read_views()
        yield small, large
    finally:
        small.project.close()
        large.project.close()
        applications.set_resident_budget(budget)


@pytest.fixture
def plain(templates: Templates, tmp_path: Path) -> Iterator[Sites]:
    """The smaller and the larger project, with every device commissioned in the clear."""
    with _opened(templates.plain, tmp_path, templates.catalog) as sites:
        yield sites


@pytest.fixture
def secured(templates: Templates, tmp_path: Path) -> Iterator[Sites]:
    """The same with the first half of the devices commissioned securely."""
    with _opened(templates.secured, tmp_path, templates.catalog) as sites:
        yield sites


# -- The tests ------------------------------------------------------------------------------------


def _check(
    work: Work,
    sites: Sites,
    edit: Callable[[Site, int], object],
    **limits: int | tuple[int, int],
) -> None:
    """Make ``edit`` twice in each project, with 0 and 1 for what is to differ, each time after
    the views were read as between two edits in the editor. Of each kind of work in ``limits`` it
    does at most that much (a pair: the first and the second time), and it takes no more SELECT
    statements in the larger project than in the smaller one."""
    smaller: list[dict[str, int]] = []
    for site in sites:
        for turn in range(2):
            site.read_views()
            before = site.project.cursor
            ran = work.of(lambda site=site, turn=turn: edit(site, turn))
            assert site.project.cursor > before, "the edit changed nothing"
            for kind, limit in limits.items():
                most = limit if isinstance(limit, int) else limit[turn]
                if kind == "selects" and site is sites[1]:
                    most = min(most, smaller[turn][kind] + _SPARE)
                _check_limit(work, site, kind, most)
            smaller.append(ran)


def _check_limit(work: Work, site: Site, kind: str, limit: int) -> None:
    ran: list[str] = getattr(work, kind)
    assert len(ran) <= limit, (
        f"{len(ran)} {kind.replace('_', ' ')} in the project with {len(site.nodes)} devices,"
        f" expected at most {limit}. What to do: see the top of this file. Ran most often:\n"
        f"{work.most_often(kind)}"
    )


def test_opening_a_project(plain: Sites, work: Work) -> None:
    """The devices come from their snapshots. The list of group addresses, and with it what is
    secured, is read once."""
    for site in plain:
        work.of(site.open)
        _check_limit(work, site, "programs", 0)
        _check_limit(work, site, "evaluations", 0)
        _check_limit(work, site, "project_securities", 1)
        _check_limit(work, site, "address_lists", 1)


def test_renaming_a_device(plain: Sites, work: Work) -> None:
    _check(
        work,
        plain,
        lambda site, turn: site.rename_device(f"New {turn}"),
        selects=15,
        programs=0,
        project_securities=0,
        address_lists=0,
    )


@pytest.mark.parametrize("what", ["device", "room"])
def test_the_views_after_a_rename(secured: Sites, work: Work, what: str) -> None:
    """The list of group addresses shows no name of a device or a room, and no view reads the
    devices, rooms or programs one by one."""
    smaller = 0
    for site in secured:
        if what == "device":
            site.rename_device("New")
        else:
            site.project.rename_space(site.room, "New")
        selects = work.of(site.read_views)["selects"]
        _check_limit(work, site, "project_securities", 0)
        _check_limit(work, site, "address_lists", 0)
        _check_limit(work, site, "selects", (smaller or selects) + _SPARE)
        smaller = selects


def test_a_parameter_that_changes_no_group_object(plain: Sites, work: Work) -> None:
    """The program of the device is loaded once, and no other one."""
    _check(
        work,
        plain,
        lambda site, turn: site.set_param(0, 2, 21 + turn),
        selects=22,
        programs=(1, 0),
        evaluations=(5, 4),
    )


def test_a_parameter_that_shows_and_hides_group_objects(
    secured: Sites, work: Work
) -> None:
    """They have no links, so no device gets or loses a partner for KNX Data Secure."""

    def switch(site: Site, turn: int) -> None:
        site.set_param(0, 1, 1 - turn)
        assert len(site.device(0).com_objects) == (4, 2)[turn]

    _check(work, secured, switch, project_securities=0, security_tables=0)


def test_linking_without_secure_devices(plain: Sites, work: Work) -> None:
    """One of them reads whether the object is linked to the group address already."""
    _check(
        work,
        plain,
        lambda site, turn: site.link(0, site.free[turn]),
        selects=19,
        programs=0,
        project_securities=0,
    )


def test_linking_a_secure_device(secured: Sites, work: Work) -> None:
    """The security tables are calculated as they are before and after the edit, and what is
    secured once more, to tell which group addresses the link puts in the clear."""
    _check(
        work,
        secured,
        lambda site, turn: site.link(0, site.free[turn]),
        selects=50,
        programs=0,
        project_securities=2,
        security_tables=2,
    )


def test_removing_a_device_without_secure_devices(plain: Sites, work: Work) -> None:
    _check(
        work,
        plain,
        lambda site, turn: site.project.remove_device(site.nodes[-1 - turn]),
        selects=25,
        programs=0,
        project_securities=0,
    )


def test_a_new_individual_address_with_secure_devices(
    secured: Sites, work: Work
) -> None:
    """Which group objects can send is known without the programs, also after a structural change.
    (Of group addresses and links: test_security_program_loads.)"""

    def renumber(site: Site, turn: int) -> None:
        old = site.device(0).individual_address
        new = f"1.1.{201 + turn}"
        assert site.project.set_device_individual_address(site.nodes[0], old, new)

    _check(work, secured, renumber, programs=0)


def test_renaming_a_group_address_with_a_panel(
    plain: Sites, work: Work, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Only the device whose plug-in data holds group addresses is asked for its plug-in, which
    loads its program. (Without such a device: test_group_edit_without_loading.)"""
    provider = gira_lkext.PROVIDER
    mapping = PluginMapping((_MID,), "Panel", (), provider=provider.id)
    monkeypatch.setattr(plugin_params, "mapping_for", lambda _id: mapping)
    asked: list[int] = []
    monkeypatch.setattr(
        provider, "update_groups", lambda device, _changes: asked.append(device.node_id)
    )
    for site in plain:
        site.project.persist_device_blob(site.device(-1), provider.blob_name, b"data")
        site.open()
    _check(
        work,
        plain,
        lambda site, turn: site.project.rename_group_address(
            site.free[0], f"New {turn}"
        ),
        programs=(1, 0),
    )
    assert asked == [site.nodes[-1] for site in plain for _ in range(2)]
