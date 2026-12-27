"""Health names the devices whose KNX Secure tables have too few places for the project as it is
now, with what the message after the edit says and what the download refuses."""

from __future__ import annotations

import csv
import io
import re
import zipfile
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from editor_gui.plugins.cockpit.service import CockpitService
from xknxeditor.app.csv_file import separator
from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _fixture,
    _project_with_device,
)
from xknxeditor.app.plugins.health.messages import S
from xknxeditor.app.plugins.health.service import (
    CHECK_SECURE_TABLES_TOO_SMALL,
    Finding,
    HealthService,
    Severity,
    check_description,
)
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.messages import S as PROJECT_S
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.outgrown_tables_support import Site, make_site
from xknxeditor.app.plugins.project.tests.sending_address_support import _addresses
from xknxeditor.download.errors import TooManyEntries
from xknxeditor.download.image import build_image
from xknxeditor.proj import export_knxproj

# pyright: reportPrivateUsage=false


@pytest.fixture
def proj(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[ProjectService]:
    monkeypatch.setattr(
        "xknxeditor.app.settings.config_dir", lambda: tmp_path / "settings"
    )
    _, service, _ = _project_with_device(tmp_path)
    yield service
    service.close()


@pytest.fixture
def site(proj: ProjectService, monkeypatch: pytest.MonkeyPatch) -> Site:
    """A device with room for the one sender it has; without ``plain`` it has two, and two group
    keys."""
    return make_site(proj, monkeypatch)


def _findings(proj: ProjectService) -> list[Finding]:
    return [
        f
        for f in HealthService(proj).findings()
        if f.check == CHECK_SECURE_TABLES_TOO_SMALL
    ]


def _limit(site: Site, *, keys: int, senders: int) -> None:
    """The places of the receiver's tables, for the editor and for the download, which reads them
    from the program itself."""
    site.limits.max_security_group_key_table_entries = keys
    site.limits.max_security_individual_address_entries = senders
    program = site.limits.app.program
    program.max_security_group_key_table_entries = keys
    program.max_security_individual_address_entries = senders


def _keys_line(site: Site, places: int, needed: int) -> str:
    device = site.device(site.receiver)
    return PROJECT_S.SECURE_TABLES_KEYS_NEEDED.format(
        device=f"{device.individual_address} {device.display_name}",
        places=places,
        needed=needed,
    )


def _refusal(proj: ProjectService, node_id: int) -> tuple[str, int, int] | None:
    """The table a download refuses, how many entries it has and how many the device holds."""
    device = proj.find_device_by_node_id(node_id)
    assert device is not None and device.app is not None
    try:
        build_image(
            device.app,
            ui=device.dynamic_ui,
            group_communication=proj.group_communication_for(device),
        )
    except TooManyEntries as exc:
        found = re.fullmatch(
            r"(.+) has (\d+) entries; the device holds (\d+)", str(exc)
        )
        assert found is not None, exc
        return found[1], int(found[2]), int(found[3])
    return None


@pytest.mark.parametrize("table", ["group keys", "senders"])
def test_health_the_message_and_the_download_say_the_same(
    site: Site, table: str
) -> None:
    proj = site.proj
    if table == "group keys":
        _limit(site, keys=1, senders=0)
        line, name = _keys_line(site, 1, 2), "Group Key Table"
    else:
        _limit(site, keys=0, senders=1)
        line, name = site.line(needed=2, places=1), "Security Individual Address Table"
    assert _findings(proj) == []
    assert _refusal(proj, site.receiver) is None

    proj.remove_device(site.plain)
    (finding,) = _findings(proj)
    assert finding.message == line
    # Either table stops the download, so each is an error.
    assert finding.severity is Severity.ERROR
    assert finding.device_node_id == site.receiver
    assert proj.take_notices() == [
        ("warning", f"{PROJECT_S.SECURE_TABLES_TOO_SMALL}\n{line}")
    ]
    assert _refusal(proj, site.receiver) == (name, 2, 1)
    # The message is gone, the finding stays.
    assert proj.take_notices() == []
    assert _findings(proj) == [finding]


def test_a_finding_for_each_table(site: Site) -> None:
    site.proj.remove_device(site.plain)
    _limit(site, keys=1, senders=1)
    site.proj._bump()
    assert [f.message for f in _findings(site.proj)] == [
        _keys_line(site, 1, 2),
        site.line(needed=2, places=1),
    ]


@pytest.mark.parametrize("places", [2, 0])
def test_nothing_for_a_device_with_room_or_without_a_limit(
    site: Site, places: int
) -> None:
    _limit(site, keys=places, senders=places)
    site.proj.remove_device(site.plain)
    assert _findings(site.proj) == []


def _record_counts(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> list[list[int]]:
    """The devices whose tables are counted from now on, per count."""
    counted: list[list[int]] = []
    sizes = proj._svc.security_table_sizes

    def count(*args: Any, **kwargs: Any) -> dict[int, tuple[int, int]]:
        counted.append(args[1])
        return sizes(*args, **kwargs)

    monkeypatch.setattr(proj._svc, "security_table_sizes", count)
    return counted


def test_nothing_for_a_device_commissioned_in_the_clear(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj = site.proj
    proj.remove_device(site.plain)
    assert len(_findings(proj)) == 1
    assert proj.set_secure_commissioning(site.device(site.receiver), False)
    counted = _record_counts(proj, monkeypatch)
    assert _findings(proj) == []
    # Its tables are not even counted, those of the two secure devices are.
    (devices,) = counted
    assert len(devices) == 2 and site.receiver not in devices


def test_nothing_for_an_application_without_data_secure(site: Site) -> None:
    """Its download writes no security tables, whatever the project says of the device."""
    proj = site.proj
    proj.remove_device(site.plain)
    assert len(_findings(proj)) == 1
    app = site.limits.app
    app._facts = replace(app.facts, is_secure_enabled=False)
    proj._bump()
    assert site.receiver in proj.secure_device_ids()
    assert _refusal(proj, site.receiver) is None
    assert _findings(proj) == []


def test_nothing_for_a_device_whose_product_data_is_missing(site: Site) -> None:
    proj = site.proj
    proj.remove_device(site.plain)
    assert len(_findings(proj)) == 1
    (product,) = proj._catalog.get_products()
    deletion = proj._catalog.delete_product(product.product_ref_id)
    assert deletion is not None
    proj.forget_deleted_product(deletion, rebuild=True)
    assert site.receiver in {d.node_id for d in proj.unloaded_devices}
    assert site.receiver in proj.secure_device_ids()
    assert _findings(proj) == []


def _small_product(folder: Path) -> Path:
    """The product with room for one sender."""
    target = folder / "small.knxprod"
    with (
        zipfile.ZipFile(_fixture()) as source,
        zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as small,
    ):
        for name in source.namelist():
            small.writestr(
                name,
                source.read(name).replace(
                    b'MaxSecurityIndividualAddressEntries="5000"',
                    b'MaxSecurityIndividualAddressEntries="1"',
                ),
            )
    return target


def test_a_project_shows_it_right_after_it_was_imported_or_opened(
    site: Site, tmp_path: Path
) -> None:
    proj = site.proj
    proj.remove_device(site.plain)
    (finding,) = _findings(proj)
    trees, arguments = proj.group_object_trees(), proj.module_arguments()
    path = proj.path
    assert path is not None
    proj.close()
    archive = tmp_path / "p.knxproj"
    export_knxproj(
        path,
        archive,
        password="test",
        module_arguments=arguments,
        group_object_trees=trees,
    )

    # Another computer, where nothing was edited and no message shown.
    catalog = CatalogService(tmp_path / "other.xknxcatalog")
    catalog.import_knxprod(_small_product(tmp_path))
    other = ProjectService(catalog)
    other.set_logger(Logger(LogService(), "project"))
    try:
        imported = tmp_path / "imported.xknx"
        other.import_knxproj(archive, imported, password="test")
        for _ in range(2):
            assert other.take_notices() == []
            (found,) = _findings(other)
            assert found.message == finding.message
            assert found.device_node_id is not None
            assert _refusal(other, found.device_node_id) is not None
            other.close()
            other.open(imported, "test")
    finally:
        other.close()


def test_a_project_without_secure_devices_reads_nothing_for_it(
    proj: ProjectService, monkeypatch: pytest.MonkeyPatch
) -> None:
    for read in ("security_table_sizes", "security_table_bounds"):
        monkeypatch.setattr(proj._svc, read, lambda *_a, **_k: pytest.fail("counted"))
    monkeypatch.setattr(
        "xknxeditor.app.plugins.project.service_mixins.security._limits",
        lambda _device: pytest.fail("limits read"),
    )
    assert HealthService(proj).findings()


def test_tables_that_cannot_reach_their_limit_are_not_counted(
    site: Site, monkeypatch: pytest.MonkeyPatch
) -> None:
    counted = _record_counts(site.proj, monkeypatch)
    # Three secure devices, two group addresses.
    _limit(site, keys=2, senders=3)
    site.proj._bump()
    assert _findings(site.proj) == []
    assert counted == []
    _limit(site, keys=1, senders=3)
    site.proj._bump()
    assert _findings(site.proj) == []
    # Only the receiver has more group addresses than places.
    assert counted == [[site.receiver]]


def test_it_shows_in_the_overview_and_the_export_and_can_be_hidden(site: Site) -> None:
    proj = site.proj
    overview = CockpitService(proj)

    def issues() -> dict[int, list[str]]:
        return {
            row.node_id: [message for _, message in row.issues]
            for row in overview.rows()
        }

    line = site.line(needed=2, places=1)
    assert line not in issues()[site.receiver]
    proj.remove_device(site.plain)
    assert [node for node, told in issues().items() if line in told] == [site.receiver]

    health = HealthService(proj)
    (finding,) = _findings(proj)
    _header, row = csv.reader(
        io.StringIO(health.export_csv([finding])), delimiter=separator()
    )
    device = site.device(site.receiver)
    assert row == [
        S.HEALTH_SEVERITY_ERROR,
        S.CHECK_SECURE_TABLES_TOO_SMALL,
        "security",
        line,
        f"{device.individual_address} {device.display_name}",
        "",
    ]
    health.set_checks_hidden([CHECK_SECURE_TABLES_TOO_SMALL], True)
    assert health.hidden_checks() == {CHECK_SECURE_TABLES_TOO_SMALL}


def test_fewer_secured_group_addresses_or_fewer_senders_solve_it(site: Site) -> None:
    """What the description of the check says helps."""
    text = check_description(CHECK_SECURE_TABLES_TOO_SMALL)
    assert "fewer secured group addresses" in text and "fewer devices that send" in text
    proj = site.proj
    proj.remove_device(site.plain)
    for link in (site.link(site.sender), site.link(site.receiver)):
        assert len(_findings(proj)) == 1
        proj.unlink_com_object_from_ga(link)
        assert _findings(proj) == []
        assert proj.undo()
    # Another group address of the project changes nothing.
    _addresses(proj, "More")
    assert len(_findings(proj)) == 1
