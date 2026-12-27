"""The priority set for a group object of a device is the one shown and downloaded, not the
product's."""

from __future__ import annotations

from pathlib import Path

import pytest

from xknxeditor.app.device import ComObject, Device
from xknxeditor.app.plugins.catalog.tests.delete_product_support import (
    _project_with_device,
)
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.programming import download_image
from xknxeditor.download.image import DownloadImage
from xknxeditor.proj.core.knxproj_export import export_knxproj

# The group object table of the device (System B): its relative segment, the object count in 2
# octets, then 2 octets per object from number 1 on, the flag byte first.
_OBJECT_TABLE = 2
_LOW, _HIGH, _ALERT = 3, 1, 2


def _device(proj: ProjectService) -> Device:
    (device,) = proj.devices
    return device


def _shown(proj: ProjectService, number: int) -> ComObject:
    return next(
        co for co in _device(proj).get_visible_com_objects() if co.number == number
    )


def _image(proj: ProjectService) -> DownloadImage:
    device = _device(proj)
    return download_image(device, proj.group_communication_for(device))


def _priority_bits(image: DownloadImage, number: int) -> int:
    return image.relative_segments[_OBJECT_TABLE].data[2 * number] & 0x03


@pytest.fixture
def linked(tmp_path: Path):
    """A project with a device and the number of a group object with a group address."""
    _, proj, _ = _project_with_device(tmp_path)
    co = next(c for c in _device(proj).get_visible_com_objects() if c.db_id is not None)
    assert co.priority == "Low"
    ga = proj.create_group_address("1/2/3", "Wind alarm")
    assert ga is not None and co.db_id is not None
    proj.link_com_object_to_ga(co.db_id, ga, True)
    yield proj, co.number
    proj.close()


@pytest.mark.parametrize(("priority", "bits"), [("High", _HIGH), ("Alert", _ALERT)])
def test_a_set_priority_is_shown_and_downloaded(
    linked, tmp_path: Path, priority: str, bits: int
) -> None:
    proj, number = linked
    product = _image(proj)
    assert _priority_bits(product, number) == _LOW

    proj.set_com_object_priority(_device(proj), _shown(proj, number).id, priority)
    assert _shown(proj, number).priority == priority
    changed = _image(proj)
    assert _priority_bits(changed, number) == bits

    proj.close()
    proj.open(tmp_path / "p.xknx")
    assert _shown(proj, number).priority == priority
    assert _image(proj) == changed

    proj.set_com_object_priority(_device(proj), _shown(proj, number).id, None)
    assert _shown(proj, number).priority == "Low"
    assert _image(proj) == product


def test_undo_and_redo_of_a_priority_change_the_download(linked) -> None:
    proj, number = linked
    product = _image(proj)
    proj.set_com_object_priority(_device(proj), _shown(proj, number).id, "Alert")
    changed = _image(proj)

    assert proj.undo()
    assert _shown(proj, number).priority == "Low"
    assert _image(proj) == product

    assert proj.redo()
    assert _shown(proj, number).priority == "Alert"
    assert _image(proj) == changed
    assert _priority_bits(changed, number) == _ALERT


def test_the_priority_of_an_imported_project_is_shown_and_downloaded(
    linked, tmp_path: Path
) -> None:
    proj, number = linked
    proj.set_com_object_priority(_device(proj), _shown(proj, number).id, "Alert")
    module_arguments = proj.module_arguments()
    group_object_trees = proj.group_object_trees()
    proj.close()
    export_knxproj(
        tmp_path / "p.xknx",
        tmp_path / "p.knxproj",
        module_arguments=module_arguments,
        group_object_trees=group_object_trees,
    )

    proj.import_knxproj(tmp_path / "p.knxproj", tmp_path / "imported.xknx")
    assert _shown(proj, number).priority == "Alert"
    assert _priority_bits(_image(proj), number) == _ALERT
