import pytest

from packages.vendor.tests.carel_fixtures import synthetic
from packages.vendor.tests.carel_support import PLANT_2CF, PLANT_2CT
from xknxeditor.app.plugins.project.tests.smarttouch_support import project_with


@pytest.fixture
def carel(tmp_path, monkeypatch):
    proj, node_id = project_with(tmp_path, monkeypatch, synthetic())
    yield proj, node_id
    proj.close()


def device(proj, node_id):
    found = proj.find_device_by_node_id(node_id)
    assert found is not None
    return found


def com_object(proj, node_id, number):
    return next(co for co in device(proj, node_id).com_objects if co.number == number)


def imported(proj, node_id, crosstable=1):
    assert proj.carel_import(node_id, PLANT_2CF, PLANT_2CT, crosstable) == 3
