"""Firmware modules of the configuration blob's service package (1).

One dataclass per module version: ``encode`` writes its bit layout (:mod:`.bitstream`),
``decode`` reads it back."""

from dataclasses import dataclass, field
from enum import IntEnum
from typing import ClassVar, Self

from .bitstream import BitReader, BitWriter, check_count, isolated_size


class ButtonBoardV0IoopInstanceType(IntEnum):
    HMI = 1
    GROUP = 2
    LOCAL = 3


class LogV0LogLevelType(IntEnum):
    DEBUG = 0
    INFO = 1
    LIVE = 2


class PlcomLinkV0ParityType(IntEnum):
    NONE = 0
    EVEN = 1
    ODD = 2


class SceneStorageSceneV0LockOnOnType(IntEnum):
    KEEP = 0
    SET = 1
    CLEAR = 2
    CLEAR_WITH_ADDITIONAL = 3


class SceneStorageSceneV0OperatorType(IntEnum):
    NONE = 0
    UP = 1
    DOWN = 2
    STOP = 3
    SHADING = 4
    HEIGHT = 5
    ANGLE = 6
    P = 7
    POSITION = 8


_OPERATOR_PARAMETERS: dict[int, int] = {
    SceneStorageSceneV0OperatorType.HEIGHT: 1,
    SceneStorageSceneV0OperatorType.ANGLE: 1,
    SceneStorageSceneV0OperatorType.P: 1,
    SceneStorageSceneV0OperatorType.POSITION: 2,
}


@dataclass(kw_only=True)
class BbspsPinStrategyShortLongDoubleV0:
    MODULE: ClassVar[str] = (
        "SERVICE.BBSPS.PinStrategy.ShortLongDouble.V0.ShortLongDouble"
    )
    ID: ClassVar[int] = 2

    short_press_timeout: int = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.short_press_timeout, 16)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        short_press_timeout = r.read(16)
        return cls(short_press_timeout=short_press_timeout)


@dataclass(kw_only=True)
class BbspsPinStrategyShortLongV0:
    MODULE: ClassVar[str] = "SERVICE.BBSPS.PinStrategy.ShortLong.V0.ShortLong"
    ID: ClassVar[int] = 1

    short_press_timeout: int = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.short_press_timeout, 16)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        short_press_timeout = r.read(16)
        return cls(short_press_timeout=short_press_timeout)


@dataclass(kw_only=True)
class BbspsPinStrategySlopeV0:
    MODULE: ClassVar[str] = "SERVICE.BBSPS.PinStrategy.Slope.V0.Slope"
    ID: ClassVar[int] = 0

    def encode(self, w: BitWriter) -> None:
        pass

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        del r
        return cls()


@dataclass(kw_only=True)
class ButtonBoardV0:
    MODULE: ClassVar[str] = "SERVICE.ButtonBoard.V0.ButtonBoard"
    VERSION: ClassVar[int] = 0

    ioop_instance_type: int = field(
        default=0, metadata={"enum": ButtonBoardV0IoopInstanceType}
    )
    ioop_instance_number: int = 0
    buttonboard_key_map: list[int] = field(default_factory=list[int])

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.ioop_instance_type, 32)
        w.write(self.ioop_instance_number, 32)
        w.write(len(self.buttonboard_key_map), 8)
        check_count(len(self.buttonboard_key_map), 1, 3)
        for item in self.buttonboard_key_map:
            w.write(item, 8)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        ioop_instance_type = r.read(32)
        ioop_instance_number = r.read(32)
        buttonboard_keymap_count = r.read(8)
        buttonboard_key_map = r.repeat(buttonboard_keymap_count, lambda: r.read(8))
        r.check_count(len(buttonboard_key_map), 1, 3)
        return cls(
            ioop_instance_type=ioop_instance_type,
            ioop_instance_number=ioop_instance_number,
            buttonboard_key_map=buttonboard_key_map,
        )


@dataclass(kw_only=True)
class BbspsV0:
    MODULE: ClassVar[str] = "SERVICE.BBSPS.V0.BBSPS"

    button_board: ButtonBoardV0 = field(default_factory=ButtonBoardV0)

    def encode(self, w: BitWriter) -> None:
        self.button_board.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        button_board = ButtonBoardV0.decode(r)
        return cls(button_board=button_board)


@dataclass(kw_only=True)
class ChannelV0:
    MODULE: ClassVar[str] = "SERVICE.Channel.V0.Channel"
    CHANNEL_CFG_VERSION: ClassVar[int] = 0

    channel_id: int = 0
    blind_model_number: int = 0
    bcr_number: int = 0
    mc_number: int = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.CHANNEL_CFG_VERSION, 8)
        w.write(self.channel_id, 8)
        w.write(self.blind_model_number, 8)
        w.write(self.bcr_number, 8)
        w.write(self.mc_number, 8)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.CHANNEL_CFG_VERSION, 8)
        channel_id = r.read(8)
        blind_model_number = r.read(8)
        bcr_number = r.read(8)
        mc_number = r.read(8)
        return cls(
            channel_id=channel_id,
            blind_model_number=blind_model_number,
            bcr_number=bcr_number,
            mc_number=mc_number,
        )


@dataclass(kw_only=True)
class LogV0Flags:
    """Example of packed fields: 3 and 5 bits share one byte.

    ``pack=True`` keeps the byte open for the next value; a run of packed values ends with
    the next unpacked one. Fields that hold an enum stay plain numbers, so unknown values
    survive a round trip; ``metadata["enum"]`` names the enum for :func:`.blob.describe`.
    """

    MODULE: ClassVar[str] = "Service.LOG.V0.Flags"

    log_level: int = field(default=0, metadata={"enum": LogV0LogLevelType})
    maximum_file_size_exponent: int = 15

    def encode(self, w: BitWriter) -> None:
        w.write(self.log_level, 3, pack=True)
        w.write(self.maximum_file_size_exponent, 5, pack=True)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        log_level = r.read(3, pack=True)
        maximum_file_size_exponent = r.read(5, pack=True)
        return cls(
            log_level=log_level, maximum_file_size_exponent=maximum_file_size_exponent
        )


@dataclass(kw_only=True)
class LogV0:
    """Example of a module: a version constant, a nested module and plain fields.

    ``MODULE`` is the module's full name. Constants are class variables: ``encode``
    writes them, ``decode`` checks them with :meth:`.BitReader.expect`, which tells the
    versions of a node type apart. Defaults are the module's own defaults.
    """

    MODULE: ClassVar[str] = "Service.LOG.V0.LOG"
    VERSION: ClassVar[int] = 0

    flags: LogV0Flags = field(default_factory=LogV0Flags)
    maximum_number_of_log_files: int = 96
    state_logs_gap: int = 4096

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        self.flags.encode(w)
        w.write(self.maximum_number_of_log_files, 16)
        w.write(self.state_logs_gap, 16)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        flags = LogV0Flags.decode(r)
        maximum_number_of_log_files = r.read(16)
        state_logs_gap = r.read(16)
        return cls(
            flags=flags,
            maximum_number_of_log_files=maximum_number_of_log_files,
            state_logs_gap=state_logs_gap,
        )


@dataclass(kw_only=True)
class PlcomLinkV0UartSettings:
    MODULE: ClassVar[str] = "Service.PLCOM.Link.V0.UartSettings"
    RESERVED: ClassVar[int] = 0

    baudrate: int = 0
    parity: int = field(default=0, metadata={"enum": PlcomLinkV0ParityType})
    use_additional_stop_bit: bool = False
    use9_data_bits: bool = False

    def encode(self, w: BitWriter) -> None:
        w.write(self.baudrate, 32, pack=True)
        w.write(self.parity, 2, pack=True)
        w.write(self.use_additional_stop_bit, 1, pack=True)
        w.write(self.use9_data_bits, 1, pack=True)
        w.write(self.RESERVED, 4, pack=True)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        baudrate = r.read(32, pack=True)
        parity = r.read(2, pack=True)
        use_additional_stop_bit = r.flag(pack=True)
        use9_data_bits = r.flag(pack=True)
        r.expect(cls.RESERVED, 4, pack=True)
        return cls(
            baudrate=baudrate,
            parity=parity,
            use_additional_stop_bit=use_additional_stop_bit,
            use9_data_bits=use9_data_bits,
        )


@dataclass(kw_only=True)
class PlcomLinkV0:
    MODULE: ClassVar[str] = "Service.PLCOM.Link.V0.Link"
    VERSION: ClassVar[int] = 0

    iouart_number: int = 0
    uart_settings: PlcomLinkV0UartSettings = field(
        default_factory=PlcomLinkV0UartSettings
    )

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.iouart_number, 8)
        self.uart_settings.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        iouart_number = r.read(8)
        uart_settings = PlcomLinkV0UartSettings.decode(r)
        return cls(iouart_number=iouart_number, uart_settings=uart_settings)


@dataclass(kw_only=True)
class PlcomSessionV0:
    MODULE: ClassVar[str] = "Service.PLCOM.Session.V0.Session"
    VERSION: ClassVar[int] = 0

    link_layer: PlcomLinkV0 = field(default_factory=PlcomLinkV0)

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        self.link_layer.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        link_layer = PlcomLinkV0.decode(r)
        return cls(link_layer=link_layer)


@dataclass(kw_only=True)
class PlcomAppV0:
    MODULE: ClassVar[str] = "Service.PLCOM.App.V0.App"
    VERSION: ClassVar[int] = 0

    session_layer: PlcomSessionV0 = field(default_factory=PlcomSessionV0)

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(isolated_size(self.session_layer), 8)
        self.session_layer.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        sess_config_size = r.read(8)
        with r.window(sess_config_size):
            session_layer = PlcomSessionV0.decode(r)
        return cls(session_layer=session_layer)


@dataclass(kw_only=True)
class SceneStorageSceneV0LockAndCmd:
    MODULE: ClassVar[str] = "SERVICE.SceneStorage.Scene.V0.LockAndCmd"
    RESERVED: ClassVar[bool] = False

    lock_on_on: int = field(
        default=0, metadata={"enum": SceneStorageSceneV0LockOnOnType}
    )
    operator: int = field(default=0, metadata={"enum": SceneStorageSceneV0OperatorType})

    def encode(self, w: BitWriter) -> None:
        w.write(self.RESERVED, 1, pack=True)
        w.write(self.lock_on_on, 3, pack=True)
        w.write(self.operator, 4, pack=True)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.RESERVED, 1, pack=True)
        lock_on_on = r.read(3, pack=True)
        operator = r.read(4, pack=True)
        return cls(lock_on_on=lock_on_on, operator=operator)


@dataclass(kw_only=True)
class SceneStorageSceneV0:
    MODULE: ClassVar[str] = "SERVICE.SceneStorage.Scene.V0.Scene"

    scene_number: int = 0
    lock_and_cmd: SceneStorageSceneV0LockAndCmd = field(
        default_factory=SceneStorageSceneV0LockAndCmd
    )
    params: list[int] = field(default_factory=list[int])

    def encode(self, w: BitWriter) -> None:
        w.write(self.scene_number, 8)
        self.lock_and_cmd.encode(w)
        check_count(len(self.params), 0, 2)
        for item in self.params:
            w.write(item, 8)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        scene_number = r.read(8)
        lock_and_cmd = SceneStorageSceneV0LockAndCmd.decode(r)
        params = r.repeat(
            _OPERATOR_PARAMETERS.get(lock_and_cmd.operator, 0), lambda: r.read(8)
        )
        r.check_count(len(params), 0, 2)
        return cls(scene_number=scene_number, lock_and_cmd=lock_and_cmd, params=params)


@dataclass(kw_only=True)
class SceneStorageV0:
    MODULE: ClassVar[str] = "SERVICE.SceneStorage.V0.SceneStorage"
    VERSION: ClassVar[int] = 0

    knxs_instance_number: int = 0
    channel_number: int = 0
    scene_array: list[SceneStorageSceneV0] = field(
        default_factory=list[SceneStorageSceneV0]
    )

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.knxs_instance_number, 8)
        w.write(self.channel_number, 8)
        w.write(len(self.scene_array), 8)
        check_count(len(self.scene_array), 1, 64)
        for item in self.scene_array:
            item.encode(w)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        knxs_instance_number = r.read(8)
        channel_number = r.read(8)
        number_of_scenes = r.read(8)
        scene_array = r.repeat(number_of_scenes, lambda: SceneStorageSceneV0.decode(r))
        r.check_count(len(scene_array), 1, 64)
        return cls(
            knxs_instance_number=knxs_instance_number,
            channel_number=channel_number,
            scene_array=scene_array,
        )


@dataclass(kw_only=True)
class SystemEventV0:
    MODULE: ClassVar[str] = "SERVICE.SystemEvent.V0.SystemEvent"
    VERSION: ClassVar[int] = 0

    initialization_timeout: int = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.initialization_timeout, 32)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        initialization_timeout = r.read(32)
        return cls(initialization_timeout=initialization_timeout)


@dataclass(kw_only=True)
class UpdateServiceV1:
    MODULE: ClassVar[str] = "SERVICE.UpdateService.V1.UpdateService"
    VERSION: ClassVar[int] = 1

    fldr_instance_num: int = 0
    knx_instance_num: int = 0
    interface_object_type: int = 0
    number_of_mini_chunks: int = 0
    pid_fw_compatibitility: int = 0
    pid_update_cancel: int = 0
    pid_shipping_details: int = 0
    pid_readiness: int = 0
    pid_missing_chunks: int = 0
    pid_verification_state: int = 0

    def encode(self, w: BitWriter) -> None:
        w.write(self.VERSION, 8)
        w.write(self.fldr_instance_num, 32)
        w.write(self.knx_instance_num, 32)
        w.write(self.interface_object_type, 16)
        w.write(self.number_of_mini_chunks, 8)
        w.write(self.pid_fw_compatibitility, 8)
        w.write(self.pid_update_cancel, 8)
        w.write(self.pid_shipping_details, 8)
        w.write(self.pid_readiness, 8)
        w.write(self.pid_missing_chunks, 8)
        w.write(self.pid_verification_state, 8)

    @classmethod
    def decode(cls, r: BitReader) -> Self:
        r.expect(cls.VERSION, 8)
        fldr_instance_num = r.read(32)
        knx_instance_num = r.read(32)
        interface_object_type = r.read(16)
        number_of_mini_chunks = r.read(8)
        pid_fw_compatibitility = r.read(8)
        pid_update_cancel = r.read(8)
        pid_shipping_details = r.read(8)
        pid_readiness = r.read(8)
        pid_missing_chunks = r.read(8)
        pid_verification_state = r.read(8)
        return cls(
            fldr_instance_num=fldr_instance_num,
            knx_instance_num=knx_instance_num,
            interface_object_type=interface_object_type,
            number_of_mini_chunks=number_of_mini_chunks,
            pid_fw_compatibitility=pid_fw_compatibitility,
            pid_update_cancel=pid_update_cancel,
            pid_shipping_details=pid_shipping_details,
            pid_readiness=pid_readiness,
            pid_missing_chunks=pid_missing_chunks,
            pid_verification_state=pid_verification_state,
        )
