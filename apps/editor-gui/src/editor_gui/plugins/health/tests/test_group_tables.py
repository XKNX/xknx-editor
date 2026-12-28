"""Health names the devices with more group addresses or links than they can hold, as the project is
now, with the limits a download refuses them by."""

from __future__ import annotations

import csv
import io
import json
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any, cast

import pytest

from editor_gui.plugins.cockpit.service import CockpitService
from xknxeditor.app import plugin_providers
from xknxeditor.app.csv_file import separator
from xknxeditor.app.device import Device, device_label
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.health.messages import S
from xknxeditor.app.plugins.health.service import (
    CHECK_GROUP_TABLES_TOO_SMALL,
    Finding,
    HealthService,
    Severity,
    check_description,
)
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.service_mixins import group_links
from xknxeditor.app.plugins.project.tests.device_resolution_support import _fixture
from xknxeditor.app.plugins.project.tests.snapshot_recheck_support import (
    _from_other_code,
    _rechecked,
)
from xknxeditor.download.errors import TooManyEntries
from xknxeditor.download.image import build_image
from xknxeditor.proj import export_knxproj

# pyright: reportPrivateUsage=false

_IMPORTED = (
    Path(__file__).parents[7]
    / "packages/proj/tests/fixtures/xknx_test_project_no_password.knxproj"
)


def _small_product(folder: Path, *, addresses: int, links: int) -> Path:
    """The System B product of the tests with room for this many group addresses and links."""
    target = folder / f"small-{addresses}-{links}.knxprod"
    with (
        zipfile.ZipFile(_fixture()) as source,
        zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as small,
    ):
        for name in source.namelist():
            data = source.read(name)
            for table, entries in (
                ("AddressTable", addresses),
                ("AssociationTable", links),
            ):
                data = data.replace(
                    f'<{table} MaxEntries="1600"'.encode(),
                    f'<{table} MaxEntries="{entries}"'.encode(),
                )
            small.writestr(name, data)
    return target


def _service(folder: Path, catalog: CatalogService | None = None) -> ProjectService:
    service = ProjectService(catalog or CatalogService(folder / "c.xknxcatalog"))
    service.set_logger(Logger(LogService(), "project"))
    return service


@pytest.fixture(autouse=True)
def _settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        "xknxeditor.app.settings.config_dir", lambda: tmp_path / "settings"
    )


@pytest.fixture
def blind(tmp_path: Path) -> Iterator[ProjectService]:
    """The project of the issue: a blind actuator of mask 0701 at 1.1.1, with 7 links."""
    project = _service(tmp_path)
    project.import_knxproj(_IMPORTED, tmp_path / "i.xknx")
    yield project
    project.close()


def _button_project(folder: Path, *, addresses: int, links: int) -> ProjectService:
    """A System B device with room for this many, without an individual address."""
    catalog = CatalogService(folder / "c.xknxcatalog")
    catalog.import_knxprod(_small_product(folder, addresses=addresses, links=links))
    (product,) = catalog.get_products()
    assert product.application_id is not None
    app = catalog.get_application(product.application_id)
    assert app is not None
    project = _service(folder, catalog)
    project.new(folder / "p.xknx")
    assert project.add_device(
        product.product_ref_id,
        product.hardware2program_ref_id,
        "Button",
        app,
        no_address=True,
    )
    return project


@pytest.fixture
def button(tmp_path: Path) -> Iterator[ProjectService]:
    project = _button_project(tmp_path, addresses=3, links=4)
    yield project
    project.close()


def _device(project: ProjectService) -> Device:
    (device,) = project.devices
    return device


def _findings(project: ProjectService) -> list[Finding]:
    return [
        f
        for f in HealthService(project).findings()
        if f.check == CHECK_GROUP_TABLES_TOO_SMALL
    ]


def _addresses(project: ProjectService, count: int) -> list[int]:
    """New group addresses, all made with one core call each and one refresh."""
    core, pid = project._svc, cast(str, project._pid)
    parent = next(iter(project.group_addresses), None)
    if parent is None:
        first = project.create_group_address("9/0/1", "First")
        assert first is not None
        return [first, *_addresses(project, count - 1)]
    taken = {ga.raw for ga in project.group_addresses}
    free = (raw for raw in range(0x4800, 0x5000) if raw not in taken)
    made: list[int] = []
    for _ in range(count):
        raw = next(free)
        ga = project.create_group_address(
            f"{raw >> 11}/{raw >> 8 & 7}/{raw & 255}", f"GA {raw}"
        )
        assert ga is not None
        made.append(ga)
    assert core.cursor(pid)
    return made


def _link(project: ProjectService, nth: int, *addresses: int) -> list[int]:
    """Link the ``nth`` visible group object to ``addresses``; the ids of the links."""
    co = _device(project).get_visible_com_objects()[nth]
    assert co.db_id is not None
    out: list[int] = []
    for address in addresses:
        link = project.link_com_object_to_ga(co.db_id, address)
        assert link is not None
        out.append(link)
    return out


def _refusal(project: ProjectService) -> str | None:
    """Why a download of the one device is refused (at 1.1.5 when it has no address)."""
    device = _device(project)
    if not device.individual_address:
        project._svc.set_individual_address(
            cast(str, project._pid), device.node_id, "1.1.5"
        )
        project._bump()
        device = _device(project)
    assert device.app is not None
    try:
        build_image(
            device.app,
            ui=device.dynamic_ui,
            group_communication=project.group_communication_for(device),
        )
    except TooManyEntries as exc:
        return str(exc)
    return None


def _text(text: str, project: ProjectService, places: int, needed: int) -> str:
    device = _device(project)
    return text.format(device=device_label(device), places=places, needed=needed)


def test_the_steps_of_the_issue(blind: ProjectService) -> None:
    """Mask 0701 with one count octet: 253, 254 and 255 group addresses."""
    linked = {link.group_address_id for link in blind.device_links()}
    more = _addresses(blind, 255 - len(linked))
    _link(blind, 0, *more[:-2])
    assert _findings(blind) == [] and _refusal(blind) is None
    _link(blind, 0, more[-2])
    assert _findings(blind) == [] and _refusal(blind) is None
    _link(blind, 0, more[-1])
    (finding,) = _findings(blind)
    assert finding == Finding(
        Severity.ERROR,
        "com-object",
        _text(S.HEALTH_GROUP_ADDRESS_PLACES, blind, 254, 255),
        _device(blind).node_id,
        check=CHECK_GROUP_TABLES_TOO_SMALL,
    )
    assert _refusal(blind) == "address table has 255 entries; MaxEntries=254"
    assert blind.undo()
    assert _findings(blind) == [] and _refusal(blind) is None


def test_links_of_the_same_addresses(blind: ProjectService) -> None:
    """The other limit of that device: 254, 255 and 256 links on few group addresses."""
    have = len(blind.device_links())
    objects = len(_device(blind).get_visible_com_objects())
    addresses = _addresses(blind, 50)
    pairs = [(nth, address) for nth in range(objects) for address in addresses]
    pairs = pairs[: 256 - have]
    for nth, address in pairs[:-2]:
        _link(blind, nth, address)
    assert _findings(blind) == [] and _refusal(blind) is None
    _link(blind, *pairs[-2])
    assert _findings(blind) == [] and _refusal(blind) is None
    _link(blind, *pairs[-1])
    assert [f.message for f in _findings(blind)] == [
        _text(S.HEALTH_LINK_PLACES, blind, 255, 256)
    ]
    assert _refusal(blind) == "association table has too many entries: 256"


@pytest.mark.parametrize("table", ["address", "association"])
def test_a_system_b_device_says_the_same_as_the_download(
    button: ProjectService, table: str
) -> None:
    addresses = _addresses(button, 4)
    if table == "address":
        steps, places, text = (
            [(0, ga) for ga in addresses],
            3,
            S.HEALTH_GROUP_ADDRESS_PLACES,
        )
    else:
        # Two group addresses, each on several objects: they count as two.
        steps = [(nth, ga) for nth in (0, 1, 2) for ga in addresses[:2]][:5]
        places, text = 4, S.HEALTH_LINK_PLACES
    last = 0
    for count, step in enumerate(steps, start=1):
        (last,) = _link(button, *step)
        found = _findings(button)
        if count <= places:
            assert found == [], count
        else:
            assert [f.message for f in found] == [_text(text, button, places, count)]
    # Counted without an individual address; a download needs one.
    assert not _device(button).individual_address
    assert _refusal(button) == (
        f"{table} table has {places + 1} entries; MaxEntries={places}"
    )
    button.unlink_com_object_from_ga(last)
    assert _findings(button) == [] and _refusal(button) is None


def test_both_are_told_when_both_are_too_many(button: ProjectService) -> None:
    addresses = _addresses(button, 5)
    _link(button, 0, *addresses)
    assert [f.message for f in _findings(button)] == [
        _text(S.HEALTH_GROUP_ADDRESS_PLACES, button, 3, 5),
        _text(S.HEALTH_LINK_PLACES, button, 4, 5),
    ]


def test_links_of_hidden_objects_do_not_count(button: ProjectService) -> None:
    addresses = _addresses(button, 4)
    _link(button, 0, *addresses[:2])
    _link(button, 1, *addresses[2:])
    assert len(_findings(button)) == 1
    device = _device(button)
    shown = device.get_visible_com_objects()
    # As the parameters hide it: the project keeps the object and its links.
    device._cached_visible_cos = [co for co in shown if co is not shown[1]]
    button._bump(structural=False)
    assert len(button.device_links()) == 4
    assert _findings(button) == []


@pytest.mark.parametrize("name", ["blind", "button"])
def test_the_visible_objects_are_those_a_download_takes(
    request: pytest.FixtureRequest, name: str
) -> None:
    device = _device(request.getfixturevalue(name))
    visible = {co.id for co in device.get_visible_com_objects()}
    ui = device.dynamic_ui
    assert ui is not None
    taken = ui.instantiated_com_object_ref_ids()
    assert visible and visible == {co.id for co in device.com_objects if co.id in taken}


def test_nothing_where_the_limit_is_not_clear(
    button: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _link(button, 0, *_addresses(button, 4))
    assert len(_findings(button)) == 1
    device = _device(button)

    def nothing() -> None:
        button._bump(structural=False)
        assert _findings(button) == []

    # The manufacturer's plug-in writes the tables.
    device.download_plugin_required = True
    nothing()
    device.download_plugin_required = False
    with monkeypatch.context() as patch:
        patch.setattr(group_links, "provider_for", lambda _device: object())
        nothing()

        def unknown(_device: Device) -> None:
            raise ValueError("no provider")

        patch.setattr(group_links, "provider_for", unknown)
        nothing()
    assert plugin_providers.provider_for(device) is None
    limits, device.table_limits = device.table_limits, None
    nothing()
    device.table_limits = limits
    button._bump(structural=False)
    assert len(_findings(button)) == 1


def test_nothing_for_a_device_whose_product_data_is_missing(
    button: ProjectService,
) -> None:
    _link(button, 0, *_addresses(button, 4))
    assert len(_findings(button)) == 1
    (product,) = button._catalog.get_products()
    deletion = button._catalog.delete_product(product.product_ref_id)
    assert deletion is not None
    button.forget_deleted_product(deletion, rebuild=True)
    assert button.unloaded_devices
    assert _findings(button) == []


def test_it_is_there_after_an_import_and_without_loading_the_application(
    button: ProjectService, tmp_path: Path
) -> None:
    _link(button, 0, *_addresses(button, 4))
    trees, arguments = button.group_object_trees(), button.module_arguments()
    path = button.path
    assert path is not None
    button.close()
    archive = tmp_path / "p.knxproj"
    export_knxproj(path, archive, module_arguments=arguments, group_object_trees=trees)
    other = _service(tmp_path, button._catalog)
    imported = tmp_path / "imported.xknx"
    other.import_knxproj(archive, imported)
    assert len(_findings(other)) == 1
    other.close()

    reopened = _service(tmp_path, CatalogService(tmp_path / "c.xknxcatalog"))
    reopened.open(imported)
    assert len(_findings(reopened)) == 1
    app = _device(reopened).app
    assert app is not None and not app.loaded
    reopened.close()


@pytest.mark.parametrize("too_many", [True, False])
def test_a_project_of_an_older_editor_tells_it_once_evaluated_again(
    button: ProjectService, tmp_path: Path, too_many: bool
) -> None:
    """Its snapshots have no limits: the background evaluation brings them. The device shown stays,
    and the lists are worked out anew only when that changes something."""
    _link(button, 0, *_addresses(button, 4 if too_many else 3))
    path = button.path
    assert path is not None

    def older(data: str) -> str:
        value = json.loads(data)
        assert value.pop("table_limits")
        return json.dumps(value, separators=(",", ":"))

    button.close()
    button.open(path)
    _from_other_code(button, older)
    button.close()
    button.open(path)
    device = _device(button)
    assert device.table_limits is None and _findings(button) == []
    revision = button.revision
    _rechecked(button)
    assert _device(button) is device and device.table_limits is not None
    assert len(_findings(button)) == too_many
    assert (button.revision > revision) is too_many


@pytest.mark.parametrize("stored", ["many", ["a", None, None, None], [1, 2, 3, 4, 5]])
def test_damaged_limits_in_the_file_only_cost_the_snapshot(
    button: ProjectService, stored: object
) -> None:
    path = button.path
    assert path is not None

    def damaged(data: str) -> str:
        return json.dumps({**json.loads(data), "table_limits": stored})

    button.close()
    button.open(path)
    _from_other_code(button, damaged)
    button.close()
    button.open(path)
    limits = _device(button).table_limits
    assert limits is not None and (limits.addresses, limits.links) == (3, 4)


def test_it_shows_in_the_overview_and_the_export_and_can_be_hidden(
    button: ProjectService,
) -> None:
    overview = CockpitService(button)
    _link(button, 0, *_addresses(button, 4))
    (finding,) = _findings(button)
    (row,) = overview.rows()
    assert finding.message in [message for _, message in row.issues]
    health = HealthService(button)
    _header, cells = csv.reader(
        io.StringIO(health.export_csv([finding])), delimiter=separator()
    )
    assert cells[:4] == [
        S.HEALTH_SEVERITY_ERROR,
        S.CHECK_GROUP_TABLES_TOO_SMALL,
        "com-object",
        finding.message,
    ]
    health.set_checks_hidden([CHECK_GROUP_TABLES_TOO_SMALL], True)
    assert health.hidden_checks() == {CHECK_GROUP_TABLES_TOO_SMALL}
    text = check_description(CHECK_GROUP_TABLES_TOO_SMALL)
    assert text == S.CHECK_GROUP_TABLES_TOO_SMALL_HINT


def test_devices_with_room_are_not_looked_at(
    button: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    _link(button, 0, *_addresses(button, 2))
    read: list[Any] = []
    told: Callable[[Device], bool] = group_links._tables_told
    monkeypatch.setattr(
        group_links, "_tables_told", lambda d: read.append(d) or told(d)
    )
    assert button.outgrown_group_tables() == [] and read == []
