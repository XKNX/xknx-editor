"""The configuration of a Griesser JAX actuator as the project service reads it: the stored
configuration of the JAX app, whether the parameters hold it, its channels with their
function stacks, the group objects and the firmware modules."""

import pytest

from packages.vendor.tests import griesser_jax_support as vendor
from xknxeditor.app.plugins.project.griesser_jax.strings import S
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.tests.griesser_jax_support import (
    BLOB,
    app_values,
    config_data,
    jax_project,
    set_values,
    store_config,
)
from xknxeditor.app.plugins.project.tests.smarttouch_support import (
    current,
    project_with,
)
from xknxeditor.vendor.griesser import jax

# pyright: reportPrivateUsage=false


@pytest.fixture
def jax_device(tmp_path, monkeypatch):
    proj, node_id = jax_project(tmp_path, monkeypatch)
    yield proj, node_id
    proj.close()


def test_a_configuration_made_with_the_app(jax_device):
    proj, node_id = jax_device
    store_config(proj, node_id, config_data())
    set_values(proj, node_id, app_values())

    summary = proj.griesser_jax(node_id)

    assert summary.app_mode
    assert summary.stored
    assert (summary.storage_version, summary.app_version, summary.config_app) == (
        10,
        "2.2.0.0",
        "DCA",
    )
    assert summary.in_sync is True
    assert (summary.error, summary.parameters_error) == (None, None)
    assert [(s.key, s.value) for s in summary.device_settings] == [
        ("device.led", "AlwaysOn"),
        ("device.philosophy", "KnxStandard"),
        ("device.logging", "Active"),
        ("device.debug_logging", False),
    ]
    assert [(i.kind, i.number) for i in summary.local_inputs] == [("WireSensor", 1)]
    assert [(o.kind, o.number) for o in summary.leds] == [("LedOutput", 1)]
    assert [(c.bit, c.name) for c in summary.capabilities] == [
        (0, jax.capability_name(0)),
        (2, jax.capability_name(2)),
    ]


def test_each_channel_s_stack_highest_priority_first(jax_device):
    proj, node_id = jax_device
    store_config(proj, node_id, config_data())
    set_values(proj, node_id, app_values())

    one, two = proj.griesser_jax(node_id).channels

    assert (one.number, one.name, one.active) == (1, "Kitchen 1", True)
    operation, settings = one.functions
    assert (operation.kind, operation.priority) == ("OperationFunction", 400)
    assert (operation.shared, operation.channels) == (True, (1, 2))
    assert [(s.key, s.value) for s in operation.settings] == [
        ("operation.input", "Wire"),
        ("operation.contacts", "Up"),
        ("operation.led", "Internal"),
        ("operation.objects", "AllObjects"),
        ("lock.reset", 1800000),
    ]
    assert [(i.kind, i.number, i.group_object) for i in operation.inputs] == [
        ("KnxSensor", None, 12),
        ("WireSensor", 1, None),
    ]
    assert [(o.kind, o.number) for o in operation.outputs] == [("LedOutput", 1)]
    assert settings.kind == "ChannelSettingsFunction"
    assert ("motor.up", 180000, "ms") in [
        (s.key, s.value, s.unit) for s in settings.settings
    ]
    # Each channel shows its own of the outputs the function names.
    assert [o.group_object for o in settings.outputs] == [13]
    shared, own = two.functions
    assert shared.ref_id != operation.ref_id
    assert shared.function_id == operation.function_id
    # The group object is channel 1's, the local input the device's.
    assert [i.kind for i in shared.inputs] == ["WireSensor"]
    assert [o.group_object for o in own.outputs] == [14]


def test_an_input_and_an_output_of_two_channels(jax_device):
    proj, node_id = jax_device
    store_config(proj, node_id, config_data(shared=True))
    set_values(proj, node_id, app_values())

    summary = proj.griesser_jax(node_id)
    one, two = summary.channels

    # Both channels have group object 12 (input) and 13 (output); 14 is channel 2's only.
    assert [i.group_object for i in one.functions[0].inputs] == [12, None]
    assert [i.group_object for i in two.functions[0].inputs] == [12, None]
    assert [o.group_object for o in one.functions[1].outputs] == [13]
    assert [o.group_object for o in two.functions[1].outputs] == [13, 14]
    assert [(i.kind, i.number) for i in summary.local_inputs] == [("WireSensor", 1)]
    assert [(o.kind, o.number) for o in summary.leds] == [("LedOutput", 1)]


def test_parameters_that_no_longer_hold_the_stored_configuration(jax_device):
    proj, node_id = jax_device
    store_config(proj, node_id, config_data())
    set_values(proj, node_id, app_values(blob=BLOB[:-1] + b"\xff"))

    summary = proj.griesser_jax(node_id)

    assert summary.in_sync is False
    assert len(summary.channels) == 2


def test_parameters_whose_configuration_cannot_be_read(jax_device):
    proj, node_id = jax_device
    store_config(proj, node_id, config_data())
    set_values(proj, node_id, {**app_values(), jax.RAW_DATA: "not base64!"})

    summary = proj.griesser_jax(node_id)

    assert summary.parameters_error
    assert summary.in_sync is False


def test_firmware_modules_that_cannot_be_read(jax_device):
    proj, node_id = jax_device
    store_config(proj, node_id, config_data())
    bad = {**app_values(), jax.CAPABILITIES_REQUESTED: "not base64!"}
    set_values(proj, node_id, bad)

    summary = proj.griesser_jax(node_id)

    assert summary.parameters_error is not None
    assert jax.CAPABILITIES_REQUESTED in summary.parameters_error
    assert summary.capabilities == ()
    # The configuration in the parameters is still checked.
    assert summary.in_sync is True


def test_classic_mode_is_not_checked(jax_device):
    proj, node_id = jax_device
    store_config(proj, node_id, config_data())

    summary = proj.griesser_jax(node_id)

    assert not summary.app_mode
    assert summary.in_sync is None
    assert len(summary.channels) == 2
    assert summary.capabilities == ()


def test_nothing_stored(jax_device):
    proj, node_id = jax_device
    set_values(proj, node_id, app_values())

    summary = proj.griesser_jax(node_id)

    assert summary.app_mode
    assert not summary.stored
    assert (summary.storage_version, summary.in_sync, summary.error) == (
        None,
        None,
        None,
    )
    assert summary.channels == ()


# A store whose version item names an encoding nobody knows.
_UNKNOWN_ENCODING_ITEM = jax.serialize_store(
    jax.Store(
        (
            jax.StoreItem(
                identifier=jax.VERSION_ITEM,
                change_identifier=1,
                data=b'<?xml version="1.0" encoding="x-unknown"?><A />',
            ),
        )
    )
)


@pytest.mark.parametrize(
    ("data", "version"),
    [
        (config_data(version=11), 11),
        (config_data(version=9), 9),
        (b"not a store", None),
        (b'<?xml version="1.0" encoding="x-unknown"?><A />', None),
        (_UNKNOWN_ENCODING_ITEM, None),
    ],
)
def test_a_stored_configuration_that_cannot_be_read(jax_device, data, version):
    proj, node_id = jax_device
    store_config(proj, node_id, data)
    set_values(proj, node_id, app_values())

    summary = proj.griesser_jax(node_id)

    assert summary.stored
    assert summary.error
    assert summary.storage_version == version
    assert (summary.channels, summary.in_sync) == ((), None)


def test_the_summary_is_kept_until_the_next_change(jax_device):
    proj, node_id = jax_device
    store_config(proj, node_id, config_data())

    first = proj.griesser_jax(node_id)
    assert proj.griesser_jax(node_id) is first
    set_values(proj, node_id, app_values())
    assert proj.griesser_jax(node_id) is not first


def test_another_device_is_refused(tmp_path, monkeypatch):
    from packages.vendor.tests.griesser_fixtures import synthetic

    proj, node_id = project_with(tmp_path, monkeypatch, synthetic())
    try:
        assert not ProjectService.is_griesser_jax(current(proj, node_id))
        with pytest.raises(ValueError, match=S.NOT_A_JAX):
            proj.griesser_jax(node_id)
    finally:
        proj.close()


def test_the_project_s_device(tmp_path, monkeypatch):
    """The local files of a project's device configured with the app (skips without them)."""
    proj, node_id = project_with(tmp_path, monkeypatch, vendor.application())
    try:
        device = current(proj, node_id)
        proj.edit_params(
            device, list(vendor.device_values(vendor.DCA_DEVICE).items()), mode="raw"
        )
        store_config(proj, node_id, vendor.fixture(vendor.CONFIG_FILE))

        summary = proj.griesser_jax(node_id)

        assert summary.in_sync is True
        assert len(summary.channels) == 9
        assert len(summary.group_objects) == 96
        operation = summary.channels[0].functions[0]
        assert (operation.shared, operation.channels) == (True, tuple(range(1, 10)))
        numbers = {o.number for o in summary.group_objects}
        assert {i.group_object for i in operation.inputs} <= numbers
    finally:
        proj.close()


def test_a_copy_has_the_configuration_but_not_the_app_s_device_data(jax_device):
    """The app marks its undo data, what it read from the device and its diagnostics as not
    to be copied (a project import keeps the mark); the configuration is copied."""
    proj, node_id = jax_device
    store_config(proj, node_id, config_data())
    set_values(proj, node_id, app_values())
    own = (jax.CHANGE_STORE, "device_online_data", "diagnose_log_data")
    for name in own:
        proj._svc.upsert_device_binary_data(
            proj._pid, node_id, name, b"data", ref_id=None, do_not_copy=True
        )
    proj._bump()
    lost: list[str] = []

    (copy,) = proj.clone_device(
        node_id, on_lost=lambda _device, what: lost.append(what)
    )

    assert (
        proj.device_binary_data(current(proj, copy), jax.CONFIG_STORE) == config_data()
    )
    for name in own:
        assert proj.device_binary_data(current(proj, copy), name) is None
    assert len(lost) == len(own)
    summary = proj.griesser_jax(copy)
    assert summary.in_sync is True
    assert summary.channels == proj.griesser_jax(node_id).channels
