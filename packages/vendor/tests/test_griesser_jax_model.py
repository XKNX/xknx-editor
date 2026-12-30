import base64
from collections import Counter

import pytest

from packages.vendor.tests.griesser_jax_support import CONFIG_FILE, fixture
from xknxeditor.vendor.griesser.jax import (
    ChannelSettingsFunction,
    ContainerFunction,
    Function,
    HorizontalContainerFunction,
    KnxOutput,
    KnxSensor,
    LedOutput,
    OperationFunction,
    Output,
    StackEntry,
    Store,
    StoreItem,
    Variant,
    VerticalContainerFunction,
    WireChannelFunction,
    WireSensor,
    configuration,
    serialize_store,
)

HASH = bytes(range(16))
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


def _version(version: int = 10) -> str:
    return _xml(
        "StorageVersion",
        f"<Id>1</Id><Version>{version}</Version><DcaConfigVersion>2.2.0.0</DcaConfigVersion>"
        f"<ConfigApp>DCA</ConfigApp>"
        f"<DcaConfigHash>{base64.b64encode(HASH).decode()}</DcaConfigHash>",
    )


def _channel(number: int, root: int) -> str:
    return _xml(
        "Channel",
        f"<Id>{number}</Id><IsActive>true</IsActive><Number>{number}</Number>"
        f"{_ints('OutputIds')}{_ints('SensorIds')}"
        f"<RootFunctionRefId>{root}</RootFunctionRefId>{_ints('SceneIds')}",
    )


def _ref(ref: int, priority: int, function: int) -> str:
    return _xml(
        "FunctionRef",
        f"<Id>{ref}</Id><PriorityRow>{priority}</PriorityRow><FunctionId>{function}</FunctionId>",
    )


def _function(
    function: int,
    kind: str,
    extra: str = "",
    sensors: tuple[int, ...] = (),
    outputs: tuple[int, ...] = (),
) -> str:
    return _xml(
        "Function",
        f"<Id>{function}</Id><Description>F{function}</Description>"
        "<LockSet><TriggerEvent>2</TriggerEvent></LockSet>"
        "<LockReset><TriggerEvent>0</TriggerEvent><ResetTimeout>1800000</ResetTimeout>"
        "<Underparts>Unlock</Underparts></LockReset>"
        f"{_ints('SensorIds', *sensors)}{_ints('OutpuIds', *outputs)}{extra}",
        kind,
    )


def _operation(
    function: int,
    wire: int | None,
    led: int,
    sensors: tuple[int, ...],
    kind: str = "OperationFunction",
) -> str:
    wire_xml = (
        '<WireSensorId xsi:nil="true" />'
        if wire is None
        else f"<WireSensorId>{wire}</WireSensorId>"
    )
    return _function(
        function,
        kind,
        f'{wire_xml}<ContactOne>Up</ContactOne><ContactTwo xsi:nil="true" />'
        f"<SendToLedType>Internal</SendToLedType><LedOutputId>{led}</LedOutputId>"
        "<InputType>Wire</InputType><SensorKnxObjects>AllObjects</SensorKnxObjects>",
        sensors,
    )


def _knx(tag: str, entity: int, number: int, kind: str) -> str:
    return _xml(
        tag,
        f"<Id>{entity}</Id><ComObjectRef><Number>{number}</Number>"
        f"<GroupIdentifier>g{number}</GroupIdentifier><ComObjectType>{kind}</ComObjectType>"
        "</ComObjectRef>",
        f"Knx{tag}",
    )


SETTINGS = (
    "<ShutterSettings><ProductFamilyId>3</ProductFamilyId><ProductId>22</ProductId>"
    "<RealProductId>22</RealProductId><StepDurationTime>400</StepDurationTime></ShutterSettings>"
    "<MotorSettings><Model>LimitSwitch2</Model><MotorId>1</MotorId>"
    "<RelaySwitchDuration>1000</RelaySwitchDuration><DiagnosticSettings>"
    "<HeatupDuration>5</HeatupDuration></DiagnosticSettings></MotorSettings>"
    "<PPositionSettings><P1Duration>10000</P1Duration><P1Dependency>FromDown2</P1Dependency>"
    "</PPositionSettings>"
    "<InitialBehaviour><BusReturn><Reaction>Up</Reaction><Height>40</Height></BusReturn>"
    "</InitialBehaviour>"
    "<ChannelFeedback><InactiveRgbColor>255</InactiveRgbColor>"
    "<FinalPositionTop><Feedback>OneBit</Feedback><ActiveRgbValue>0</ActiveRgbValue>"
    "</FinalPositionTop><DestinationReached><Feedback>Rgb</Feedback>"
    "<ActiveRgbValue>65280</ActiveRgbValue></DestinationReached></ChannelFeedback>"
    "<FeedbackStatistic><OperatingHoursMotor><Feedback>OneBit</Feedback><Limit>6000</Limit>"
    "<Resend>true</Resend></OperatingHoursMotor><MotorPower>Deactivated</MotorPower>"
    "</FeedbackStatistic>"
)

ITEMS = {
    "M-00EE-version1": _version(),
    "M-00EE-device1": _xml(
        "JaxDevice",
        '<Id>1</Id><LastDownloadDate xsi:nil="true" /><ExternalId>P-1_DI-1</ExternalId>'
        "<Settings><Description /><DeviceLedState>AlwaysOn</DeviceLedState></Settings>"
        f"{_ints('ChannelIds', 1, 2)}{_ints('OutputIds', 1)}{_ints('SensorIds', 2)}",
    ),
    # Channel 2 is stored first; channels are sorted by number.
    "M-00EE-channel2": _channel(2, 2),
    "M-00EE-channel1": _channel(1, 1),
    "M-00EE-fref1": _ref(1, 0, 1),
    "M-00EE-fref2": _ref(2, 0, 2),
    "M-00EE-fref3": _ref(3, 200, 3),
    "M-00EE-fref4": _ref(4, 230, 4),
    "M-00EE-fref5": _ref(5, 400, 5),
    "M-00EE-fref6": _ref(6, 0, 6),
    "M-00EE-fref7": _ref(7, 3000, 5),
    "M-00EE-fref8": _ref(8, 1000, 6),
    "M-00EE-fref9": _ref(9, 200, 7),
    "M-00EE-fref10": _ref(10, 200, 8),
    "M-00EE-func1": _function(
        1, "VerticalContainerFunction", _ints("ChildrenIds", 3, 5, 6)
    ),
    "M-00EE-func2": _function(
        2, "VerticalContainerFunction", _ints("ChildrenIds", 7, 8, 9, 10, 99)
    ),
    "M-00EE-func3": _function(
        3, "HorizontalContainerFunction", _ints("ChildrenIds", 4)
    ),
    "M-00EE-func4": _operation(4, wire=2, led=1, sensors=(3,)),
    "M-00EE-func5": _operation(5, wire=None, led=0, sensors=(3, 77)),
    "M-00EE-func6": _function(6, "ChannelSettingsFunction", SETTINGS, outputs=(10,)),
    "M-00EE-func7": _function(
        7, "PathFunction", _ints("ChildrenIds") + "<Speed>Fast</Speed>"
    ),
    "M-00EE-func8": _function(8, "TimerFunction", "<Times><Day>Monday</Day></Times>"),
    "M-00EE-sensor2": _xml(
        "Sensor",
        "<Id>2</Id><Number>0</Number><ContactMask>Up Down1 Down</ContactMask>"
        '<Settings xsi:type="WireSensorSettings"><Mode>Toggle</Mode></Settings>'
        f"{_ints('OutputIds', 1)}",
        "WireSensor",
    ),
    "M-00EE-sensor3": _knx("Sensor", 3, 12, "OperationUpDown"),
    "M-00EE-sensor4": _xml("Sensor", "<Id>4</Id>", "RadioSensor"),
    "M-00EE-output1": _xml(
        "Output",
        '<Id>1</Id><Number>1</Number><Settings xsi:type="KnxLedOutputSettings">'
        "<AlwaysOnKnx>None</AlwaysOnKnx></Settings>" + _ints("SensorIds", 2),
        "LedOutput",
    ),
    "M-00EE-output10": _knx("Output", 10, 12, "FeedbackDestinationReachedRgb"),
    "M-00EE-output11": _xml("Output", "<Id>11</Id>", "BuzzerOutput"),
    "M-00EE-scene1": _xml(
        "Scene",
        "<Id>1</Id><Number>4</Number><Description>Evening</Description>"
        "<MoveCommand><Type>Height</Type><Height>30</Height></MoveCommand>"
        "<Lock><Active>true</Active></Lock>",
    ),
    "M-00EE-grObjSector1": _xml(
        "GrObjSector", "<Id>1</Id><SectorAddress>4660</SectorAddress>"
    ),
    "M-00EE-metadata1": _xml(
        "Metadata",
        '<Id>1</Id><PersistedSelection xsi:type="SingleFunctionSelection">'
        "<Path><int>2</int><int>7</int></Path><FunctionRefId>7</FunctionRefId>"
        "<ChannelNumber>2</ChannelNumber></PersistedSelection>",
    ),
    "M-00EE-future1": _xml("Future", "<Id>1</Id>"),
}


def _data(items: dict[str, str]) -> bytes:
    return serialize_store(
        Store(
            tuple(
                StoreItem(identifier=k, change_identifier=1, data=v.encode())
                for k, v in items.items()
            )
        )
    )


def _ids(entries: tuple[StackEntry, ...]) -> list[tuple[int, int | None]]:
    return [(e.ref.id, e.function.id if e.function else None) for e in entries]


def test_the_entities_are_read_by_kind():
    c = configuration(_data(ITEMS))
    assert c.version.version == 10
    assert c.version.dca_config_hash == HASH
    assert c.version.config_app == "DCA"
    assert c.version.xml == ITEMS["M-00EE-version1"]
    assert c.device is not None
    assert c.device.last_download_date is None
    assert c.device.channel_ids == (1, 2)
    assert c.device.settings is not None
    assert c.device.settings.device_led_state == "AlwaysOn"
    assert c.device.settings.description == ""
    assert [ch.number for ch in c.channels] == [1, 2]
    assert isinstance(c.functions[1], VerticalContainerFunction)
    assert isinstance(c.functions[3], HorizontalContainerFunction)
    assert c.functions[3].children_ids == (4,)
    path = c.functions[7]
    assert type(path) is ContainerFunction
    assert path.kind == "PathFunction"
    assert path.fields["Speed"] == "Fast"
    timer = c.functions[8]
    assert type(timer) is Function
    assert timer.fields["Times"] == {"Day": "Monday"}
    assert timer.lock_set is not None and timer.lock_set.trigger_event == 2
    assert timer.lock_limit is None
    assert c.others[0].identifier == "M-00EE-future1"
    assert c.scenes[1].move_command is not None
    assert c.scenes[1].move_command.height == 30
    assert c.scenes[1].lock_active == "true"
    assert c.sectors[1].sector_address == 4660
    assert c.metadata is not None
    assert c.metadata.selection == Variant(
        kind="SingleFunctionSelection",
        fields={"Path": ("2", "7"), "FunctionRefId": "7", "ChannelNumber": "2"},
    )


@pytest.mark.parametrize("kind", ["NormalCommandFunction", "SecureCommandFunction"])
def test_a_command_has_its_local_input_and_led(kind: str):
    items = {
        **ITEMS,
        "M-00EE-func5": _operation(5, wire=2, led=1, sensors=(3,), kind=kind),
    }
    c = configuration(_data(items))
    command = c.functions[5]
    assert type(command) is WireChannelFunction
    assert (command.kind, command.wire_sensor_id, command.led_output_id) == (kind, 2, 1)
    (entry,) = (e for e in c.stack(c.channels[0]) if e.function is command)
    assert [s.id for s in entry.sensors] == [3, 2]
    assert [o.id for o in entry.outputs] == [1]


def test_operations_settings_sensors_and_outputs():
    c = configuration(_data(ITEMS))
    local = c.functions[4]
    assert isinstance(local, OperationFunction)
    assert local.wire_sensor_id == 2
    assert local.led_output_id == 1
    assert local.contact_one == "Up"
    assert local.contact_two is None
    bus = c.functions[5]
    assert isinstance(bus, OperationFunction)
    assert bus.wire_sensor_id is None
    settings = c.functions[6]
    assert isinstance(settings, ChannelSettingsFunction)
    assert settings.output_ids == (10,)
    assert settings.shutter_settings is not None
    assert settings.shutter_settings.product_id == 22
    assert settings.motor_settings is not None
    assert settings.motor_settings.model == "LimitSwitch2"
    assert settings.motor_settings.diagnostic_settings is not None
    assert settings.motor_settings.diagnostic_settings.heatup_duration == 5
    assert settings.p_position_settings is not None
    assert settings.p_position_settings.p1_dependency == "FromDown2"
    assert settings.p_position_settings.position_correction == 100
    assert settings.initial_behaviour is not None
    assert settings.initial_behaviour.bus_interrupt is None
    assert settings.initial_behaviour.bus_return is not None
    assert settings.initial_behaviour.bus_return.height == 40
    assert settings.channel_feedback is not None
    assert settings.channel_feedback.inactive_rgb_color == 255
    assert list(settings.channel_feedback.statuses) == [
        "FinalPositionTop",
        "DestinationReached",
    ]
    assert (
        settings.channel_feedback.statuses["DestinationReached"].active_rgb_value
        == 65280
    )
    assert settings.feedback is None
    assert settings.feedback_statistic is not None
    assert settings.feedback_statistic.operating_hours_motor is not None
    assert settings.feedback_statistic.operating_hours_motor.resend
    assert settings.feedback_statistic.operating_hours_shutter is None
    wire = c.sensors[2]
    assert isinstance(wire, WireSensor)
    assert wire.contact_mask == "Up Down1 Down"
    assert wire.settings == Variant(
        kind="WireSensorSettings", fields={"Mode": "Toggle"}
    )
    assert type(c.sensors[4]).__name__ == "Sensor"
    assert c.sensors[4].kind == "RadioSensor"
    assert type(c.outputs[11]) is Output
    assert c.outputs[11].kind == "BuzzerOutput"
    led = c.outputs[1]
    assert isinstance(led, LedOutput)
    assert led.sensor_ids == (2,)
    assert led.settings is not None and led.settings.kind == "KnxLedOutputSettings"
    groups = c.group_objects()
    assert list(groups) == [12]
    assert [type(e) for e in groups[12]] == [KnxSensor, KnxOutput]


def test_a_channel_s_stack_is_ordered_by_priority_and_marks_shared_functions():
    c = configuration(_data(ITEMS))
    one, two = c.channels
    root = c.root(one)
    assert root is not None
    assert root.function is c.functions[1]
    stack = c.stack(one)
    assert _ids(stack) == [(5, 5), (3, 3), (6, 6)]
    assert _ids(stack[1].children) == [(4, 4)]
    local = stack[1].children[0]
    assert [s.id for s in local.sensors] == [3, 2]
    assert [o.id for o in local.outputs] == [1]
    shared = stack[0]
    assert shared.shared
    assert shared.channels == (1, 2)
    # Missing ids (sensor 77, LED 0) are left out.
    assert [s.id for s in shared.sensors] == [3]
    assert shared.outputs == ()
    assert not stack[1].shared
    assert stack[1].channels == (1,)
    assert [r.id for r in c.references(5)] == [5, 7]
    # Equal priorities keep the stored order; a missing reference is left out.
    assert _ids(c.stack(two)) == [(7, 5), (8, 6), (9, 7), (10, 8)]
    assert c.stack(two)[3].channels == (2,)


def test_a_reference_cycle_ends_the_stack():
    items = dict(ITEMS)
    items["M-00EE-func3"] = _function(
        3, "HorizontalContainerFunction", _ints("ChildrenIds", 4, 3, 1)
    )
    c = configuration(_data(items))
    container = c.stack(c.channels[0])[1]
    assert _ids(container.children) == [(4, 4)]


def test_a_channel_without_a_root_has_no_stack():
    items = dict(ITEMS)
    items["M-00EE-channel1"] = _xml(
        "Channel",
        "<Id>1</Id><Number>1</Number><RootFunctionRefId>50</RootFunctionRefId>",
    )
    c = configuration(_data(items))
    assert c.channels[0].is_active
    assert c.channels[0].scene_ids == ()
    assert c.root(c.channels[0]) is None
    assert c.stack(c.channels[0]) == ()


@pytest.mark.parametrize(
    ("items", "message"),
    [
        ({}, r"older version .*storage version 0.*open the device once"),
        ({"M-00EE-version1": _version(9)}, r"older version .*storage version 9"),
        ({"M-00EE-version1": _version(11)}, r"newer version .*storage version 11"),
        (
            {
                "M-00EE-version1": "<StorageVersion><Version>10</Version><DcaConfigHash>!</DcaConfigHash></StorageVersion>"
            },
            "not base64",
        ),
        (
            {"M-00EE-version1": _version(), "M-00EE-fref1": "<FunctionRef>"},
            "not readable",
        ),
        (
            {
                "M-00EE-version1": _version(),
                "M-00EE-fref1": '<?xml version="1.0" encoding="x-unknown"?><A />',
            },
            "not readable: unknown encoding",
        ),
        (
            {
                "M-00EE-version1": _version(),
                "M-00EE-fref1": _ref(1, 0, 1).replace(">0<", ">x<"),
            },
            "not a number",
        ),
    ],
)
def test_unsupported_or_broken_configurations_are_refused(
    items: dict[str, str], message: str
):
    with pytest.raises(ValueError, match=message):
        configuration(_data(items))


def test_the_project_s_configuration():
    c = configuration(fixture(CONFIG_FILE))
    assert c.version.version == 10
    assert c.version.dca_config_version == "2.2.0.0"
    assert c.version.config_app == "DCA"
    assert base64.b64encode(c.version.dca_config_hash) == b"AEJiPR8HGxGpPzG1rZMV6w=="
    assert c.store.get("M-00EE-version1") is not None
    assert len(c.store.items) == 220
    assert c.device is not None
    assert c.device.external_id == "P-03A7-0_DI-1"
    assert [ch.number for ch in c.channels] == list(range(1, 10))
    assert len(c.function_refs) == 54
    assert Counter(f.kind for f in c.functions.values()) == {
        "VerticalContainerFunction": 9,
        "HorizontalContainerFunction": 9,
        "OperationFunction": 19,
        "ChannelSettingsFunction": 1,
    }
    assert Counter(s.kind for s in c.sensors.values()) == {
        "KnxSensor": 34,
        "WireSensor": 10,
    }
    assert Counter(o.kind for o in c.outputs.values()) == {
        "KnxOutput": 63,
        "LedOutput": 9,
    }
    assert not c.scenes and not c.sectors and not c.others
    assert c.metadata is not None and c.metadata.selection is not None

    one = c.root(c.channels[0])
    assert one is not None and one.function is not None
    assert one.function.description == "M1"
    stack = one.children
    assert [(e.ref.id, e.ref.priority_row) for e in stack] == [
        (13, 400),
        (10, 200),
        (14, 0),
    ]
    assert [(e.ref.id, e.ref.priority_row) for e in stack[1].children] == [
        (11, 230),
        (12, 220),
    ]
    group, local = stack[0], stack[1].children[0]
    assert group.shared and group.channels == tuple(range(1, 10))
    assert [s.id for s in group.sensors] == [39, 40, 41, 42, 43, 44]
    assert isinstance(local.function, OperationFunction)
    assert local.function.input_type == "Wire"
    assert [s.id for s in local.sensors] == [3]
    assert [o.id for o in local.outputs] == [1]
    settings = stack[2].function
    assert isinstance(settings, ChannelSettingsFunction)
    assert stack[2].shared
    assert settings.motor_settings is not None
    assert (settings.motor_settings.model, settings.motor_settings.motor_id) == (
        "LimitSwitch2",
        1,
    )
    assert settings.motor_settings.transit_time_up_duration == 180000
    assert settings.shutter_settings is not None
    assert settings.shutter_settings.real_product_id == 22
    assert settings.channel_feedback is not None
    assert settings.channel_feedback.statuses["DestinationReached"].feedback == "Rgb"
    two = c.stack(c.channels[1])
    assert [e.ref.priority_row for e in two] == [3000, 2000, 1000]
    assert two[0].function is group.function
    # The group objects of the sensors and outputs, the manufacturer's object 1 included.
    groups = c.group_objects()
    assert len(groups) == 97
    assert next(iter(groups)) == 1
