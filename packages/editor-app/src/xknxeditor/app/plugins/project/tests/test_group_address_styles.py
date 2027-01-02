"""Group addresses are looked up by their number and shown in the project's style."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from xknxeditor.app.plugins.base import Logger
from xknxeditor.app.plugins.catalog.service import CatalogService
from xknxeditor.app.plugins.logger.service import LogService
from xknxeditor.app.plugins.project.service import MissingGroupAddresses, ProjectService
from xknxeditor.proj.core.addressing import GroupAddressStyle

_STYLES = [
    (GroupAddressStyle.THREE_LEVEL, "1/2/3"),
    (GroupAddressStyle.TWO_LEVEL, "1/515"),
    (GroupAddressStyle.FREE, "2563"),
]


def _project(tmp_path: Path, style: GroupAddressStyle) -> ProjectService:
    project = ProjectService(CatalogService(tmp_path / "catalog.db"))
    project.set_logger(Logger(LogService(), "project"))
    project.new(tmp_path / "p.xknx", group_address_style=style)
    return project


@pytest.mark.parametrize(("style", "address"), _STYLES)
def test_a_group_address_typed_with_spaces_around_it_is_found(
    tmp_path: Path, style: GroupAddressStyle, address: str
) -> None:
    project = _project(tmp_path, style)
    try:
        ga_id = project.create_group_address(f" {address} ", "Light")
        assert ga_id is not None
        assert project.group_address_ids(address) == [ga_id]
        assert project.group_address_ids(f" {address} ") == [ga_id]
    finally:
        project.close()


@pytest.mark.parametrize(("style", "address"), _STYLES)
def test_missing_group_addresses_are_named_in_the_style_of_the_project(
    tmp_path: Path, style: GroupAddressStyle, address: str
) -> None:
    project = _project(tmp_path, style)
    objects = cast(Any, [SimpleNamespace(links=((0x0A03, True),))])
    try:
        with pytest.raises(MissingGroupAddresses) as missing:
            project._link_address_ids(objects)
        assert missing.value.addresses == (0x0A03,)
        assert address in str(missing.value).replace(",", " ").split()
    finally:
        project.close()
