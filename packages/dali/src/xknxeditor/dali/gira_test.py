"""``PID 213`` EVG, channel, scene, and control-device test/query helpers for Gira/Insta DALI."""

from __future__ import annotations

import asyncio
from collections.abc import Iterable

from xknxeditor.dali.connection import DaliCommissioningError
from xknxeditor.dali.gira_codecs import (
    decode_short_address_bitmap,
    encode_short_address_bitmap,
)
from xknxeditor.dali.gira_model import (
    GROUP_BITMAP_BYTES,
    MAX_ECG_PER_LINE,
    MAX_GROUPS_PER_LINE,
    PID_TEST,
    FunctionProgrammer,
    GiraBlinkState,
    GiraChannelState,
    GiraChannelType,
    GiraColourType,
    GiraDimmDirection,
    GiraEvgColour,
    GiraEvgColourTemp,
    GiraEvgLiveState,
    GiraFunctionState,
    GiraTestFunction,
    object_index_for_line,
    validate_short_address,
)


def _validate_brightness(brightness: int) -> None:
    if not 0 <= brightness <= 254:
        raise ValueError(f"Brightness must be in 0..254, got {brightness}")


def _validate_kelvin(kelvin: int) -> None:
    if not 1000 <= kelvin <= 20000:
        raise ValueError(f"Colour temperature must be in 1000..20000 K, got {kelvin}")


def _validate_rgbw(red: int, green: int, blue: int, white: int) -> None:
    for name, val in (
        ("red", red),
        ("green", green),
        ("blue", blue),
        ("white", white),
    ):
        if not 0 <= val <= 255:
            raise ValueError(f"Colour channel {name} must be in 0..255, got {val}")


def _sent_white(colour_type: GiraColourType, white: int) -> int:
    return white if colour_type == GiraColourType.RGBW else 0


def _validate_scene(scene: int) -> None:
    if not 1 <= scene <= 64:
        raise ValueError(f"KNX scene must be in 1..64, got {scene}")


def _validate_channel(
    channel_type: GiraChannelType, channel_no: int
) -> GiraChannelType:
    ct = GiraChannelType(channel_type)
    max_ch = MAX_GROUPS_PER_LINE if ct == GiraChannelType.GROUP else MAX_ECG_PER_LINE
    if not 1 <= channel_no <= max_ch:
        raise ValueError(
            f"Channel number for {ct.name} must be in 1..{max_ch}, got {channel_no}"
        )
    return ct


async def _send_test_command(
    programmer: FunctionProgrammer,
    object_index: int,
    func_id: GiraTestFunction,
    payload: bytes,
) -> bytes:
    """Send a ``PID 213`` ``A_FunctionPropertyCommand`` and validate its return code."""
    raw = await programmer.function_property_raw(
        object_index,
        PID_TEST,
        bytes((int(func_id),)) + payload,
        command=True,
    )
    if not raw:
        raise DaliCommissioningError(
            f"Gira PID 213 function {int(func_id)} returned empty response"
        )
    if raw[0] in (253, 255) or raw[0] not in (0, int(func_id)):
        raise DaliCommissioningError(
            f"Gira PID 213 function {int(func_id)} failed with return code {raw[0]}"
        )
    return raw


async def _call_read_function(
    programmer: FunctionProgrammer,
    object_index: int,
    func_id: GiraTestFunction,
    payload: bytes,
    *,
    expected_length: int,
    expected_prefix: bytes = b"",
    timeout: float = 2.0,
) -> bytes:
    """Invoke a ``PID 213`` query function and wait for a matching non-``ACTIVE`` reply."""
    await _send_test_command(programmer, object_index, func_id, payload)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        raw = await programmer.function_property_raw(
            object_index, PID_TEST, b"\x00", command=False
        )
        if not raw:
            raise DaliCommissioningError(
                f"Gira PID 213 function {int(func_id)} returned empty response"
            )
        return_code = raw[0]
        if return_code in (253, 255) or return_code != int(func_id):
            raise DaliCommissioningError(
                f"Gira PID 213 function {int(func_id)} failed with return code {return_code}"
            )
        body = raw[1:]
        if len(body) < expected_length:
            raise DaliCommissioningError(
                f"Gira PID 213 function {int(func_id)} returned {len(body)} bytes, "
                f"expected at least {expected_length}"
            )
        if expected_prefix and not body.startswith(expected_prefix):
            if loop.time() >= deadline:
                raise DaliCommissioningError(
                    f"Gira PID 213 function {int(func_id)} reply prefix "
                    f"{body[: len(expected_prefix)].hex()} did not match expected "
                    f"{expected_prefix.hex()}"
                )
            await asyncio.sleep(0.05)
            continue
        func_state = body[expected_length - 1]
        if func_state != GiraFunctionState.ACTIVE:
            return body
        if loop.time() >= deadline:
            return body
        await asyncio.sleep(0.05)


async def _send_bitmap_state_command(
    programmer: FunctionProgrammer,
    object_index: int,
    func_id: GiraTestFunction,
    short_addresses: Iterable[int],
    active: bool,
    *,
    line: int,
) -> GiraBlinkState:
    bitmap = encode_short_address_bitmap(short_addresses)
    await _send_test_command(
        programmer,
        object_index,
        func_id,
        bitmap + bytes((int(bool(active)),)),
    )
    raw = await programmer.function_property_raw(
        object_index, PID_TEST, b"\x00", command=False
    )
    if not raw:
        raise DaliCommissioningError(
            f"Gira PID 213 function {int(func_id)} returned empty response"
        )
    return_code = raw[0]
    if return_code in (253, 255) or return_code != int(func_id):
        raise DaliCommissioningError(
            f"Gira PID 213 function {int(func_id)} failed with return code {return_code}"
        )
    body = raw[1:]
    if len(body) < GROUP_BITMAP_BYTES + 1:
        raise DaliCommissioningError(
            f"Gira PID 213 function {int(func_id)} returned {len(body)} bytes, "
            f"expected at least {GROUP_BITMAP_BYTES + 1}"
        )
    return GiraBlinkState(
        line=line,
        short_addresses=decode_short_address_bitmap(body[:GROUP_BITMAP_BYTES]),
        active=bool(body[GROUP_BITMAP_BYTES]),
    )


async def switch_selected_evgs(
    programmer: FunctionProgrammer,
    short_addresses: Iterable[int],
    on: bool,
    *,
    line: int = 0,
) -> None:
    """Switch a selected set of EVGs (``0..63``) on or off via ``PID 213`` function ``1``."""
    odx = object_index_for_line(line)
    bitmap = encode_short_address_bitmap(short_addresses)
    await _send_test_command(
        programmer,
        odx,
        GiraTestFunction.SWITCH_SELECTED_EVGS,
        bitmap + bytes((int(bool(on)),)),
    )


async def blink_selected_evgs(
    programmer: FunctionProgrammer,
    short_addresses: Iterable[int],
    active: bool,
    *,
    line: int = 0,
) -> GiraBlinkState:
    """Start or stop blinking identification on selected EVGs via ``PID 213`` function ``2``."""
    odx = object_index_for_line(line)
    return await _send_bitmap_state_command(
        programmer,
        odx,
        GiraTestFunction.BLINK_SELECTED_EVGS,
        short_addresses,
        active,
        line=line,
    )


async def emergency_ident_selected_evgs(
    programmer: FunctionProgrammer,
    short_addresses: Iterable[int],
    active: bool,
    *,
    line: int = 0,
) -> None:
    """Start or stop emergency-luminaire identification on selected EVGs (``PID 213`` function ``3``)."""
    odx = object_index_for_line(line)
    bitmap = encode_short_address_bitmap(short_addresses)
    await _send_test_command(
        programmer,
        odx,
        GiraTestFunction.EMERGENCY_IDENT_SELECTED_EVGS,
        bitmap + bytes((int(bool(active)),)),
    )


async def switch_evg(
    programmer: FunctionProgrammer,
    short_address: int | None,
    on: bool,
    *,
    line: int = 0,
) -> None:
    """Switch one EVG (or all EVGs when ``short_address is None``) via ``PID 213`` function ``10``."""
    odx = object_index_for_line(line)
    evg_no = 255 if short_address is None else validate_short_address(short_address)
    await _send_test_command(
        programmer,
        odx,
        GiraTestFunction.SWITCH_EVG,
        bytes((evg_no, int(bool(on)))),
    )


async def set_evg_brightness(
    programmer: FunctionProgrammer,
    short_address: int,
    brightness: int,
    *,
    line: int = 0,
) -> None:
    """Set one EVG's brightness (``0..254``) via ``PID 213`` function ``12``."""
    odx = object_index_for_line(line)
    evg_no = validate_short_address(short_address)
    _validate_brightness(brightness)
    await _send_test_command(
        programmer,
        odx,
        GiraTestFunction.SET_EVG_BRIGHTNESS,
        bytes((evg_no, brightness)),
    )


async def read_evg_live_state(
    programmer: FunctionProgrammer,
    *,
    line: int = 0,
    short_address: int,
    include_brightness: bool = True,
    timeout: float = 2.0,
) -> GiraEvgLiveState:
    """Query read-only live EVG status flags (and optionally brightness) via ``PID 213``."""
    evg_no = validate_short_address(short_address)
    odx = object_index_for_line(line)

    state_body = await _call_read_function(
        programmer,
        odx,
        GiraTestFunction.READ_EVG_STATE,
        bytes((evg_no, 0, 0)),
        expected_length=3,
        expected_prefix=bytes((evg_no,)),
        timeout=timeout,
    )
    flags = state_body[1]
    state_code = state_body[2]
    state_complete = state_code == GiraFunctionState.COMPLETE
    state_error = state_code == GiraFunctionState.ERROR

    brightness: int | None = None
    brightness_complete = False
    brightness_error = False
    if include_brightness:
        bright_body = await _call_read_function(
            programmer,
            odx,
            GiraTestFunction.READ_EVG_BRIGHTNESS,
            bytes((evg_no, 0, 0)),
            expected_length=3,
            expected_prefix=bytes((evg_no,)),
            timeout=timeout,
        )
        bright_code = bright_body[2]
        brightness_complete = bright_code == GiraFunctionState.COMPLETE
        brightness_error = bright_code == GiraFunctionState.ERROR
        if brightness_complete:
            brightness = bright_body[1]

    return GiraEvgLiveState(
        line=line,
        short_address=short_address,
        status_flags=flags,
        state_complete=state_complete,
        state_error=state_error,
        brightness=brightness,
        brightness_complete=brightness_complete,
        brightness_error=brightness_error,
    )


async def read_line_evg_live_states(
    programmer: FunctionProgrammer,
    *,
    line: int = 0,
    short_addresses: Iterable[int],
    include_brightness: bool = True,
    timeout: float = 2.0,
) -> list[GiraEvgLiveState]:
    """Query read-only live status (and optionally brightness) for multiple ECGs on a line."""
    states: list[GiraEvgLiveState] = []
    for sa in sorted(set(short_addresses)):
        states.append(
            await read_evg_live_state(
                programmer,
                line=line,
                short_address=sa,
                include_brightness=include_brightness,
                timeout=timeout,
            )
        )
    return states


async def set_evg_colour_temp(
    programmer: FunctionProgrammer,
    short_address: int,
    kelvin: int,
    brightness: int,
    *,
    line: int = 0,
) -> None:
    """Set one EVG's colour temperature (``1000..20000`` K) and brightness (``0..254``)."""
    odx = object_index_for_line(line)
    evg_no = validate_short_address(short_address)
    _validate_kelvin(kelvin)
    _validate_brightness(brightness)
    await _send_test_command(
        programmer,
        odx,
        GiraTestFunction.SET_EVG_CT_BRIGHTNESS,
        bytes((evg_no, (kelvin >> 8) & 0xFF, kelvin & 0xFF, brightness)),
    )


async def read_evg_colour_temp(
    programmer: FunctionProgrammer,
    short_address: int,
    *,
    line: int = 0,
    timeout: float = 2.0,
) -> GiraEvgColourTemp:
    """Read one EVG's colour temperature (Kelvin) via ``PID 213`` function ``16``."""
    odx = object_index_for_line(line)
    evg_no = validate_short_address(short_address)
    body = await _call_read_function(
        programmer,
        odx,
        GiraTestFunction.READ_EVG_COLOUR_TEMP,
        bytes((evg_no, 0, 0, 0)),
        expected_length=4,
        expected_prefix=bytes((evg_no,)),
        timeout=timeout,
    )
    func_state = body[3]
    complete = func_state == GiraFunctionState.COMPLETE
    error = func_state == GiraFunctionState.ERROR
    kelvin = ((body[1] << 8) | body[2]) if complete else None
    return GiraEvgColourTemp(
        line=line,
        short_address=short_address,
        kelvin=kelvin,
        complete=complete,
        error=error,
    )


async def set_evg_colour(
    programmer: FunctionProgrammer,
    short_address: int,
    red: int,
    green: int,
    blue: int,
    white: int,
    brightness: int,
    *,
    colour_type: GiraColourType = GiraColourType.RGBW,
    line: int = 0,
) -> None:
    """Set one EVG's RGB/RGBW colour and brightness via ``PID 213`` function ``17``.

    With ``GiraColourType.RGB``, ``white`` is not used: 0 is sent for it.
    """
    odx = object_index_for_line(line)
    evg_no = validate_short_address(short_address)
    ct = GiraColourType(colour_type)
    _validate_rgbw(red, green, blue, white)
    _validate_brightness(brightness)
    await _send_test_command(
        programmer,
        odx,
        GiraTestFunction.SET_EVG_COLOUR_BRIGHTNESS,
        bytes((evg_no, int(ct), red, green, blue, _sent_white(ct, white), brightness)),
    )


async def read_evg_colour(
    programmer: FunctionProgrammer,
    short_address: int,
    *,
    colour_type: GiraColourType = GiraColourType.RGBW,
    line: int = 0,
    timeout: float = 2.0,
) -> GiraEvgColour:
    """Read one EVG's RGB/RGBW colour via ``PID 213`` function ``18``."""
    odx = object_index_for_line(line)
    evg_no = validate_short_address(short_address)
    ct = GiraColourType(colour_type)
    body = await _call_read_function(
        programmer,
        odx,
        GiraTestFunction.READ_EVG_COLOUR,
        bytes((evg_no, int(ct), 0, 0, 0, 0, 0)),
        expected_length=7,
        expected_prefix=bytes((evg_no,)),
        timeout=timeout,
    )
    func_state = body[6]
    complete = func_state == GiraFunctionState.COMPLETE
    error = func_state == GiraFunctionState.ERROR
    parsed_ct = GiraColourType(body[1]) if body[1] in (0, 1) else ct
    return GiraEvgColour(
        line=line,
        short_address=short_address,
        colour_type=parsed_ct,
        red=body[2],
        green=body[3],
        blue=body[4],
        white=body[5],
        complete=complete,
        error=error,
    )


async def switch_channel(
    programmer: FunctionProgrammer,
    channel_type: GiraChannelType,
    channel_no: int,
    on: bool,
    *,
    line: int = 0,
) -> None:
    """Switch a DALI group (``1..32``) or single-device channel (``1..64``) on/off."""
    odx = object_index_for_line(line)
    ct = _validate_channel(channel_type, channel_no)
    await _send_test_command(
        programmer,
        odx,
        GiraTestFunction.SWITCH_CHANNEL,
        bytes((int(ct), channel_no, int(bool(on)))),
    )


async def set_channel_brightness(
    programmer: FunctionProgrammer,
    channel_type: GiraChannelType,
    channel_no: int,
    brightness: int,
    *,
    line: int = 0,
) -> None:
    """Set brightness (``0..254``) of a DALI group or single-device channel."""
    odx = object_index_for_line(line)
    ct = _validate_channel(channel_type, channel_no)
    _validate_brightness(brightness)
    await _send_test_command(
        programmer,
        odx,
        GiraTestFunction.SET_CHANNEL_BRIGHTNESS,
        bytes((int(ct), channel_no, brightness)),
    )


async def read_channel_brightness(
    programmer: FunctionProgrammer,
    channel_type: GiraChannelType,
    channel_no: int,
    *,
    line: int = 0,
    timeout: float = 2.0,
) -> GiraChannelState:
    """Read brightness of a DALI group or single-device channel via ``PID 213`` function ``23``."""
    odx = object_index_for_line(line)
    ct = _validate_channel(channel_type, channel_no)
    body = await _call_read_function(
        programmer,
        odx,
        GiraTestFunction.READ_CHANNEL_BRIGHTNESS,
        bytes((int(ct), channel_no, 0, 0)),
        expected_length=4,
        expected_prefix=bytes((int(ct), channel_no)),
        timeout=timeout,
    )
    func_state = body[3]
    complete = func_state == GiraFunctionState.COMPLETE
    error = func_state == GiraFunctionState.ERROR
    brightness = body[2] if complete else None
    return GiraChannelState(
        line=line,
        channel_type=ct,
        channel_no=channel_no,
        brightness=brightness,
        complete=complete,
        error=error,
    )


async def dimm_channel(
    programmer: FunctionProgrammer,
    channel_type: GiraChannelType,
    channel_no: int,
    direction: GiraDimmDirection,
    start: bool,
    *,
    line: int = 0,
) -> None:
    """Start or stop relative dimming on a DALI group or single-device channel."""
    odx = object_index_for_line(line)
    ct = _validate_channel(channel_type, channel_no)
    dim_dir = GiraDimmDirection(direction)
    await _send_test_command(
        programmer,
        odx,
        GiraTestFunction.DIMM_CHANNEL,
        bytes((int(ct), channel_no, int(dim_dir) | (1 if start else 0))),
    )


async def set_channel_colour_temp(
    programmer: FunctionProgrammer,
    channel_type: GiraChannelType,
    channel_no: int,
    kelvin: int,
    *,
    line: int = 0,
) -> None:
    """Set colour temperature (``1000..20000`` K) on a DALI group or single-device channel."""
    odx = object_index_for_line(line)
    ct = _validate_channel(channel_type, channel_no)
    _validate_kelvin(kelvin)
    await _send_test_command(
        programmer,
        odx,
        GiraTestFunction.SET_CHANNEL_CT,
        bytes((int(ct), channel_no, (kelvin >> 8) & 0xFF, kelvin & 0xFF)),
    )


async def read_channel_colour_temp(
    programmer: FunctionProgrammer,
    channel_type: GiraChannelType,
    channel_no: int,
    *,
    line: int = 0,
    timeout: float = 2.0,
) -> GiraChannelState:
    """Read colour temperature of a DALI group or single-device channel via ``PID 213`` function ``26``."""
    odx = object_index_for_line(line)
    ct = _validate_channel(channel_type, channel_no)
    body = await _call_read_function(
        programmer,
        odx,
        GiraTestFunction.READ_CHANNEL_COLOUR_TEMP,
        bytes((int(ct), channel_no, 0, 0, 0)),
        expected_length=5,
        expected_prefix=bytes((int(ct), channel_no)),
        timeout=timeout,
    )
    func_state = body[4]
    complete = func_state == GiraFunctionState.COMPLETE
    error = func_state == GiraFunctionState.ERROR
    kelvin = ((body[2] << 8) | body[3]) if complete else None
    return GiraChannelState(
        line=line,
        channel_type=ct,
        channel_no=channel_no,
        kelvin=kelvin,
        complete=complete,
        error=error,
    )


async def set_channel_colour(
    programmer: FunctionProgrammer,
    channel_type: GiraChannelType,
    channel_no: int,
    red: int,
    green: int,
    blue: int,
    white: int,
    *,
    colour_type: GiraColourType = GiraColourType.RGBW,
    line: int = 0,
) -> None:
    """Set RGB/RGBW colour on a DALI group or single-device channel.

    With ``GiraColourType.RGB``, ``white`` is not used: 0 is sent for it.
    """
    odx = object_index_for_line(line)
    ct = _validate_channel(channel_type, channel_no)
    col_t = GiraColourType(colour_type)
    _validate_rgbw(red, green, blue, white)
    await _send_test_command(
        programmer,
        odx,
        GiraTestFunction.SET_CHANNEL_COLOUR,
        bytes(
            (
                int(ct),
                channel_no,
                int(col_t),
                red,
                green,
                blue,
                _sent_white(col_t, white),
            )
        ),
    )


async def read_channel_colour(
    programmer: FunctionProgrammer,
    channel_type: GiraChannelType,
    channel_no: int,
    *,
    colour_type: GiraColourType = GiraColourType.RGBW,
    line: int = 0,
    timeout: float = 2.0,
) -> GiraChannelState:
    """Read RGB/RGBW colour of a DALI group or single-device channel via ``PID 213`` function ``28``."""
    odx = object_index_for_line(line)
    ct = _validate_channel(channel_type, channel_no)
    col_t = GiraColourType(colour_type)
    body = await _call_read_function(
        programmer,
        odx,
        GiraTestFunction.READ_CHANNEL_COLOUR,
        bytes((int(ct), channel_no, int(col_t), 0, 0, 0, 0, 0)),
        expected_length=8,
        expected_prefix=bytes((int(ct), channel_no)),
        timeout=timeout,
    )
    func_state = body[7]
    complete = func_state == GiraFunctionState.COMPLETE
    error = func_state == GiraFunctionState.ERROR
    parsed_col_t = GiraColourType(body[2]) if body[2] in (0, 1) else col_t
    colour = (body[3], body[4], body[5], body[6]) if complete else None
    return GiraChannelState(
        line=line,
        channel_type=ct,
        channel_no=channel_no,
        colour=colour,
        colour_type=parsed_col_t,
        complete=complete,
        error=error,
    )


async def activate_scene(
    programmer: FunctionProgrammer,
    scene: int,
    *,
    line: int = 0,
) -> None:
    """Activate KNX scene (``1..64``) via ``PID 213`` function ``40``."""
    odx = object_index_for_line(line)
    _validate_scene(scene)
    await _send_test_command(
        programmer,
        odx,
        GiraTestFunction.ACTIVATE_SCENE,
        bytes((scene,)),
    )


async def learn_scene(
    programmer: FunctionProgrammer,
    scene: int,
    *,
    line: int = 0,
) -> None:
    """Learn KNX scene (``1..64``) via ``PID 213`` function ``41``."""
    odx = object_index_for_line(line)
    _validate_scene(scene)
    await _send_test_command(
        programmer,
        odx,
        GiraTestFunction.LEARN_SCENE,
        bytes((scene,)),
    )


async def identify_control_devices(
    programmer: FunctionProgrammer,
    short_addresses: Iterable[int],
    active: bool,
    *,
    line: int = 0,
) -> GiraBlinkState:
    """Start or stop identification on selected DALI-2 control devices via ``PID 213`` function ``80``."""
    odx = object_index_for_line(line)
    return await _send_bitmap_state_command(
        programmer,
        odx,
        GiraTestFunction.IDENTIFY_SELECTED_CONTROL_DEVICES,
        short_addresses,
        active,
        line=line,
    )
