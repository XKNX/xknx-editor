"""A Griesser JAX actuator in a project: the synthetic application, the parameters that hold a
configuration and a small configuration stored as the JAX app stores it."""

import base64

from packages.vendor.tests.griesser_jax_support import SYNTHETIC_ID, synthetic
from xknxeditor.app.plugins.project.tests.smarttouch_support import (
    current,
    project_with,
)
from xknxeditor.vendor.griesser import jax

# The parameter refs of the synthetic application by the names of their parameters.
_REFS = {
    jax.FORMAT_TYPE: f"{SYNTHETIC_ID}_P-1_R-0",
    jax.RAW_DATA: f"{SYNTHETIC_ID}_P-2_R-0",
    jax.CAPABILITIES_REQUESTED: f"{SYNTHETIC_ID}_P-3_R-0",
    **{f"Sector{i}": f"{SYNTHETIC_ID}_UP-{i + 1}_R-0" for i in range(64)},
}
# The configuration the parameters hold ("record" of the app's own format).
BLOB = bytes(range(1, 200))
_NS = (
    'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
    'xmlns:xsd="http://www.w3.org/2001/XMLSchema"'
)


def _xml(tag: str, body: str, kind: str | None = None) -> str:
    typed = f' xsi:type="{kind}"' if kind else ""
    return f'<?xml version="1.0"?>\r\n<{tag} {_NS}{typed}>{body}</{tag}>'


def _ints(tag: str, *values: int) -> str:
    if not values:
        return f"<{tag} />"
    return f"<{tag}>{''.join(f'<int>{v}</int>' for v in values)}</{tag}>"


def _ref(ref: int, priority: int, function: int) -> str:
    return _xml(
        "FunctionRef",
        f"<Id>{ref}</Id><PriorityRow>{priority}</PriorityRow>"
        f"<FunctionId>{function}</FunctionId>",
    )


def _function(function: int, kind: str, extra: str = "", **ids: tuple[int, ...]) -> str:
    return _xml(
        "Function",
        f"<Id>{function}</Id><Description>F{function}</Description>"
        "<LockReset><TriggerEvent>0</TriggerEvent><ResetTimeout>1800000</ResetTimeout>"
        "</LockReset>"
        f"{_ints('SensorIds', *ids.get('sensors', ()))}"
        f"{_ints('OutpuIds', *ids.get('outputs', ()))}"
        f"{_ints('ChildrenIds', *ids.get('children', ()))}{extra}",
        kind,
    )


def _channel(
    number: int, root: int, sensors: tuple[int, ...], outputs: tuple[int, ...]
) -> str:
    return _xml(
        "Channel",
        f"<Id>{number}</Id><Name>Kitchen {number}</Name><IsActive>true</IsActive>"
        f"<Number>{number}</Number>{_ints('OutputIds', *outputs)}"
        f"{_ints('SensorIds', *sensors)}<RootFunctionRefId>{root}</RootFunctionRefId>",
    )


def _knx(tag: str, entity: int, number: int, kind: str) -> str:
    return _xml(
        tag,
        f"<Id>{entity}</Id><ComObjectRef><Number>{number}</Number>"
        f"<GroupIdentifier>g{number}</GroupIdentifier>"
        f"<ComObjectType>{kind}</ComObjectType></ComObjectRef>",
        f"Knx{tag}",
    )


def config_data(version: int = 10, blob: bytes = BLOB, shared: bool = False) -> bytes:
    """Two channels: each stack has its own container with the shared operation (a local
    input, an LED and a group object) above the channel's settings (a group object of its
    own each). With ``shared``, channel 2 has channel 1's group objects too."""
    digest = base64.b64encode(jax.config_hash(blob)).decode()
    operation = (
        "<WireSensorId>2</WireSensorId><ContactOne>Up</ContactOne>"
        '<ContactTwo xsi:nil="true" /><SendToLedType>Internal</SendToLedType>'
        "<LedOutputId>1</LedOutputId><InputType>Wire</InputType>"
        "<SensorKnxObjects>AllObjects</SensorKnxObjects>"
    )
    settings = (
        "<MotorSettings><Model>LimitSwitch2</Model><MotorId>1</MotorId>"
        "<TransitTimeUpDuration>180000</TransitTimeUpDuration></MotorSettings>"
    )
    items = {
        jax.VERSION_ITEM: _xml(
            "StorageVersion",
            f"<Id>1</Id><Version>{version}</Version>"
            "<DcaConfigVersion>2.2.0.0</DcaConfigVersion><ConfigApp>DCA</ConfigApp>"
            f"<DcaConfigHash>{digest}</DcaConfigHash>",
        ),
        "M-00EE-device1": _xml(
            "JaxDevice",
            "<Id>1</Id><Settings><Description /><DeviceLedState>AlwaysOn</DeviceLedState>"
            "<ControlPhilosophy>KnxStandard</ControlPhilosophy></Settings>"
            f"{_ints('ChannelIds', 1, 2)}{_ints('OutputIds', 1)}{_ints('SensorIds', 2)}",
        ),
        "M-00EE-channel1": _channel(1, 1, sensors=(3,), outputs=(10,)),
        "M-00EE-channel2": _channel(
            2, 4, sensors=(3,) if shared else (), outputs=(10, 11) if shared else (11,)
        ),
        "M-00EE-fref1": _ref(1, 0, 1),
        "M-00EE-fref2": _ref(2, 400, 2),
        "M-00EE-fref3": _ref(3, 0, 3),
        "M-00EE-fref4": _ref(4, 0, 4),
        "M-00EE-fref5": _ref(5, 400, 2),
        "M-00EE-fref6": _ref(6, 0, 5),
        "M-00EE-func1": _function(1, "VerticalContainerFunction", children=(3, 2)),
        "M-00EE-func4": _function(4, "VerticalContainerFunction", children=(5, 6)),
        "M-00EE-func2": _function(2, "OperationFunction", operation, sensors=(3,)),
        "M-00EE-func3": _function(
            3, "ChannelSettingsFunction", settings, outputs=(10, 11)
        ),
        "M-00EE-func5": _function(
            5, "ChannelSettingsFunction", settings, outputs=(10, 11)
        ),
        "M-00EE-sensor2": _xml(
            "Sensor",
            "<Id>2</Id><Number>1</Number><ContactMask>Up Down</ContactMask>",
            "WireSensor",
        ),
        "M-00EE-sensor3": _knx("Sensor", 3, 12, "OperationUpDown"),
        "M-00EE-output1": _xml("Output", "<Id>1</Id><Number>1</Number>", "LedOutput"),
        "M-00EE-output10": _knx("Output", 10, 13, "FeedbackPosition"),
        "M-00EE-output11": _knx("Output", 11, 14, "FeedbackPosition"),
    }
    return jax.serialize_store(
        jax.Store(
            tuple(
                jax.StoreItem(identifier=k, change_identifier=1, data=v.encode())
                for k, v in items.items()
            )
        )
    )


def jax_project(tmp_path, monkeypatch):
    """A project with a device of the synthetic JAX application."""
    return project_with(tmp_path, monkeypatch, synthetic())


def store_config(proj, node_id: int, data: bytes) -> None:
    proj._svc.upsert_device_binary_data(
        proj._pid, node_id, jax.CONFIG_STORE, data, ref_id=None, do_not_copy=False
    )
    proj._bump()


def set_values(proj, node_id: int, values: dict[str, str]) -> None:
    """Stores parameter values by the names of their parameters, as the app writes them."""
    edits = [(_REFS[name], value) for name, value in values.items()]
    proj.edit_params(current(proj, node_id), edits, mode="raw")


def app_values(
    blob: bytes = BLOB, capabilities: tuple[int, ...] = (0, 2)
) -> dict[str, str]:
    """The parameters of a device in the app's mode that hold ``blob``."""
    return {
        jax.FORMAT_TYPE: jax.DCA_FORMAT,
        **jax.sector_values(blob, jax.sector_layout(synthetic())),
        jax.CAPABILITIES_REQUESTED: jax.capabilities_value(capabilities),
    }
