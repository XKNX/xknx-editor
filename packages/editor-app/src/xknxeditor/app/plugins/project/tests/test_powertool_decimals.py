"""Decimal numbers of the PowerTool devices, as Plugin Config shows and takes them."""

import pytest

from xknxeditor.app.plugin_blob_readers.powertool import read_configuration, read_family
from xknxeditor.app.plugins.project.tests.powertool_support import (
    assert_current_blob,
    current,
    native_project,
)
from xknxeditor.vendor.powertool.family import FamilyConfig, edit
from xknxeditor.vendor.powertool.native import load

_OFFSET = "devices/0/attached/devices/0/channels/0/application/1/7"


def _rows(sections):
    return {p.name: p for s in sections for p in s.parameters}


@pytest.mark.parametrize(
    ("text", "shown"), [("0,1", "0.1"), ("-12.8", "-12.8"), ("5", "5")]
)
def test_a_family_device_shows_a_decimal_number_as_entered(text, shown):
    config = edit(FamilyConfig("ObjektRTR"), _OFFSET, text)
    row = _rows(read_family(config))[_OFFSET]
    assert (row.value, row.raw_value, row.default_value) == (shown, shown, "0")
    assert edit(config, _OFFSET, row.value) is config


def test_a_push_button_shows_a_decimal_number_as_entered(tmp_path, monkeypatch):
    project, node_id = native_project(tmp_path, monkeypatch, variant="02")
    project.setup_plugin(current(project, node_id))

    def change(field, value):
        project.edit_plugin_parameter(
            current(project, node_id), f"powertool:0:{field}", value
        )

    def rows():
        config = load(project.export_plugin_config(current(project, node_id)))
        return _rows(read_configuration(config)[:1])

    change("function", "value_rocker")
    change(next(name for name in rows() if name != "function"), "3")
    change("value_1_8", "0,1")
    assert rows()["value_1_8"].value == "0.1"
    assert_current_blob(project, node_id)
    before = project.cursor
    change("value_1_8", "0.1")
    assert project.cursor == before
    with pytest.raises(ValueError, match="is not a number"):
        change("value_1_8", "1.000,5")
    assert project.cursor == before
    project.close()
