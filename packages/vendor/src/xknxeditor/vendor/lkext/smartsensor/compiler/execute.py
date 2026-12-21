"""The compile run: memory layout, steps, linking and the compiler output."""

from __future__ import annotations

from collections.abc import Sequence

from xknxeditor.vendor.lkext.asm import Assembler, MemoryClass
from xknxeditor.vendor.lkext.records import Record
from xknxeditor.vendor.lkext.smartsensor.compiler.communication import (
    communication,
    read_objects,
)
from xknxeditor.vendor.lkext.smartsensor.compiler.display import display
from xknxeditor.vendor.lkext.smartsensor.compiler.framework import (
    MODULE_DRIVERS_5012,
    RBG,
    RTR,
    STEPS,
    TS,
    VK,
    CompilerError,
    Context,
    Descriptor,
    Module,
    Part,
    Source,
    Step,
)
from xknxeditor.vendor.lkext.smartsensor.compiler.push_buttons import push_buttons
from xknxeditor.vendor.lkext.smartsensor.compiler.rbg import rbg
from xknxeditor.vendor.lkext.smartsensor.compiler.rtr import rtr
from xknxeditor.vendor.lkext.smartsensor.compiler.system import (
    KONFIG,
    driver_range,
    read_drivers,
    read_modules,
    read_registers,
    read_timers,
    read_variables,
    system,
)
from xknxeditor.vendor.lkext.smartsensor.download import UNIQUE_ID_SIZE
from xknxeditor.vendor.lkext.x19 import Block, CompilerOutput

__all__ = ["PARTS", "UNIQUE_ID_SIZE", "compile_device"]

PARTS: tuple[Part, ...] = (
    communication,
    system,
    rtr,
    push_buttons,
    rbg,
    display,
)
# The BCU system area written with every configuration: option register, device type,
# run-time settings and the table pointers.
_BCU_HEADER = (
    "S1040100FFFB",
    "S10C0104F4500FF1FF00C00000EB",
    "S10C010EE063EEFCFCFEFEFE01C0",
    "S10701FBFF00CE81AE",
    "S9030000FC",
)

_BCU = "BcuSoftware"
_KONFIG = "UserKonfigTabelle"
_UPC = "UserSoftwareUPC"
_UPC_EEPROM = "UserSoftwareUPCEEPROM"
_DISPLAY = "UserSoftwareRBG"
_DISPLAY_EEPROM = "UserSoftwareRBGEEPROM"
_MAX_MODULES = 50
_TOO_MANY_MODULES = {
    RTR: "Zu viele Raumtemperaturreglermodule",
    RBG: "Zu viele Raumbediengerätmodule",
    VK: "Zu viele Verknüpfungscontrollermodule",
    TS: "Zu viele Tastsensormodule",
}
# Driver firmware of each module type: the block reserving its flash, its output section.
_FIRMWARE = {
    RTR: ("UserRTRFirmware", "UserFirmwareRTR"),
    RBG: ("UserRBGFirmware", "UserFirmwareRBG"),
    VK: ("UserVKFirmware", "UserFirmwareVK"),
    TS: ("UserTSFirmware", "UserFirmwareTS"),
}
_BIOS_START = 0x18C
# Blocks of a display unit: name, output, start (relative to the module base for the main
# controller's blocks), length.
_DISPLAY_BLOCKS: tuple[tuple[str, str, int, int], ...] = (
    ("UserParameterRBGAllgemein", _UPC, 0x000, 0x40),
    ("UserParameterRBGZeilen", _UPC, 0x040, 0x500),
    ("UserParameterRBGLichtszenen", _UPC, 0x540, 0x32),
    ("UserParameterRBGAlarm", _UPC, 0x572, 0x26),
    ("UserParameterRBGRufsystem", _UPC, 0x598, 0x12),
    ("UserParameterRBGTemperatur", _UPC, 0x5AA, 0x1A),
    ("UserParameterRBGTastenAllg", _UPC, 0x5C4, 0x0C),
    ("UserParameterRBGTastenFkt", _UPC, 0x5D0, 0x70),
    ("UserParameterRBGeDrehgeber", _DISPLAY, 0x1004B, 8),
    ("UserParameterRBGePiezoSummer", _DISPLAY, 0x10053, 0x14),
    ("UserParameterRBGeADWandler", _DISPLAY, 0x10067, 0x6F),
    ("UserParameterRBGeDisplay", _DISPLAY, 0x100D6, 0x819),
    ("UserParameterRBGeImage", _DISPLAY, 0x108EF, 0x32F),
    ("UserParameterRBGeAnzeige", _DISPLAY, 0x10C1E, 0x0B),
    ("UserParameterRBGeZeilen", _DISPLAY, 0x10C29, 0x780),
    ("UserParameterRBGeDatenpunkt", _DISPLAY, 0x113A9, 0x1248),
    ("UserParameterRBGeSzenen", _DISPLAY, 0x125F1, 1),
    ("UserParameterRBGeSzenenEEPROM", _DISPLAY_EEPROM, 0x0100, 0x198),
    ("UserParameterRBGeAlarm", _DISPLAY, 0x125F2, 0x108),
    ("UserParameterRBGeRufsystem", _DISPLAY, 0x126FA, 0x24),
    ("UserParameterRBGePasswort", _DISPLAY, 0x1271E, 1),
    ("UserParameterRBGePasswortEEPROM", _DISPLAY_EEPROM, 0x0298, 2),
    ("UserParameterRBGeHeizungsUhrEEPROM", _DISPLAY_EEPROM, 0x029A, 0x5B),
    ("UserRBGeTexteSpr1", _DISPLAY, 0x12800, 0x1900),
    ("UserRBGeTexteSpr2", _DISPLAY, 0x14200, 0x1900),
    ("UserRBGeRegisterTabelle", _DISPLAY, 0x15C00, 0x4C8),
    ("UserRBGeTexteEnum", _DISPLAY, 0x16100, 0x7D00),
)
_DISPLAY_RELATIVE = 8

_DATA_HEADER = "#Data: dwStart dwEnd dwOffset eInit bInit dwPagePerCluster dwPageSize"
# The device tree lists in output order.
_LISTS = (
    "ListeDevice",
    "Device0",
    "Device0Bcu",
    "Device0BcuEeprom",
    "Device0Firmware",
    "Device0FirmwareFlash",
    "Device0Plugin",
    "Device0PluginFlash",
    "Device0Application",
    "Device0ApplicationFlash",
    "Device0ApplicationEeprom",
    "Device1",
    "Device1Application",
    "Device1ApplicationFlash",
    "Device1ApplicationEeprom",
)
# Memories: the list, the device list the group joins (none for the group's second memory),
# the group, the address range and bInit; the other fields of the data line are constant.
_MEMORIES = (
    ("Device0BcuEeprom", "Device0", "Device0Bcu", 0x100, 0x1FF, 0xFF),
    ("Device0FirmwareFlash", "Device0", "Device0Firmware", 0x0000, 0x5FFF, 0xFF),
    ("Device0PluginFlash", "Device0", "Device0Plugin", 0x8400, 0x1DFFF, 0xFF),
    ("Device0ApplicationFlash", "Device0", "Device0Application", 0x6000, 0x871D, 0xFF),
    ("Device0ApplicationEeprom", None, "Device0Application", 0x0002, 0x0055, 0xFF),
    ("Device1ApplicationFlash", "Device1", "Device1Application", 0x10000, 0x1DDFF, 0),
    ("Device1ApplicationEeprom", None, "Device1Application", 0x0100, 0x02F4, 0),
)


def compile_device(
    records: Sequence[Record],
    *,
    physical_address: int,
    unique_ids: bytes = b"\xff" * UNIQUE_ID_SIZE,
    descriptors: Sequence[Descriptor] = MODULE_DRIVERS_5012,
    parts: Sequence[Part] = PARTS,
    charset: bytes | None = None,
    image: bytes | None = None,
) -> CompilerOutput:
    """The compiler output of a SmartSensor's records.

    ``physical_address`` is the individual address the BCU's address table starts with (the
    target system's new individual address). ``unique_ids`` are the 80 bytes of module ids
    last read from the device (all 0xFF to clear them). ``descriptors`` are the module driver
    descriptors of the plug-in profile. ``charset`` is the display's character set as
    ``smartsensor.charset.convert_charset`` returns it for the device's ``CharSet`` section;
    a device with a display unit needs it. ``image`` is the bitmap file of the background
    picture (``display.background_image``), None for none. The vendor firmware sections are
    written empty.

    Raises ``CompilerError`` or ``AssemblerError`` (both ``LkExtError``) for a configuration
    the plug-in rejects, ``NotImplementedError`` while one of ``parts`` is not ported.
    """
    if len(unique_ids) != UNIQUE_ID_SIZE:
        raise ValueError(
            f"The unique ids are {UNIQUE_ID_SIZE} bytes, not {len(unique_ids)}"
        )
    source = Source(records)
    modules = read_modules(source, descriptors)
    ctx = Context(
        source=source,
        physical_address=physical_address,
        unique_ids=bytes(unique_ids),
        descriptors=tuple(descriptors),
        drivers=read_drivers(source, descriptors),
        modules=modules,
        objects=read_objects(source),
        registers=read_registers(source, modules),
        timers=read_timers(source),
        variables=read_variables(source),
        charset=charset,
        image=image,
    )
    _create_blocks(ctx)
    steps: dict[str, Step] = {}
    for part in parts:
        for name, step in part(ctx).items():
            if name not in STEPS or name in steps:
                raise ValueError(f"Compile step {name!r} is unknown or provided twice")
            steps[name] = step
    for name in STEPS:
        if name in steps:
            steps[name]()
    return _output(ctx)


def _create_blocks(ctx: Context) -> None:
    """The memory classes and blocks, in the plug-in's order (which is the order of the
    blocks in a class and in the output)."""
    ctx.assemblers = {
        name: Assembler()
        for name in (_BCU, _KONFIG, _UPC, _UPC_EEPROM, _DISPLAY, _DISPLAY_EEPROM)
    }

    def new(
        name: str,
        output: str,
        start: int,
        length: int,
        module: Module | None = None,
        *,
        big_endian: bool = False,
    ) -> None:
        memory = MemoryClass(name, start, start + length - 1)
        block = ctx.assemblers[output].new_block(name, memory, big_endian=big_endian)
        ctx.blocks[name] = block
        if module is not None:
            module.blocks[name] = block

    def new_table(name: str, output: str = _UPC) -> None:
        start, end = KONFIG[name]
        new(name, output, start, end - start + 1)

    new("BcuGrpAddrTabelle", _BCU, 0x116, 0xE5, big_endian=True)
    new(_KONFIG, _KONFIG, 0x6000, 0x34)
    new_table("UserModulTreiberTabelle")
    new_table("UserModulTabelle")
    new(
        "UserBiosFirmware",
        _UPC,
        _BIOS_START,
        KONFIG["UserObjectTabelle"][0] - _BIOS_START,
    )
    present = {d.descriptor.module_type for d in ctx.drivers}
    for module_type, (name, _) in _FIRMWARE.items():
        if module_type in present:
            new(name, _UPC, *driver_range(ctx.drivers, module_type))
    for name in (
        "UserObjectTabelle",
        "UserRegisterTabelle",
        "UserTimerTabelle",
        "UserVariablenTabelle",
        "UserVerbindungsTabelle",
    ):
        new_table(name)
    new("UserProjektId", _UPC_EEPROM, 0x0002, 4)
    new("UserUniqueId", _UPC_EEPROM, 0x0006, UNIQUE_ID_SIZE)
    for module in _modules(ctx, RTR):
        new("UserParameterRTR", _UPC, module.base, 0xDE, module)
    for module in _modules(ctx, RBG):
        for index, (name, output, start, length) in enumerate(_DISPLAY_BLOCKS):
            base = module.base if index < _DISPLAY_RELATIVE else 0
            new(name, output, base + start, length, module)
    for module in _modules(ctx, VK):
        new("UserParameterVK", _UPC, module.base, 0x6C, module)
    for module in _modules(ctx, TS):
        new("UserParameterTSAllgemein", _UPC, module.base, 0x12, module)
        new("UserParameterTSFunktionen", _UPC, module.base + 0x12, 0x70, module)


def _modules(ctx: Context, module_type: int) -> list[Module]:
    modules = ctx.modules_of(module_type)
    if len(modules) > _MAX_MODULES:
        text = _TOO_MANY_MODULES[module_type]
        raise CompilerError(
            f"More than {_MAX_MODULES} modules of type {module_type:04X}", text
        )
    return modules


def _output(ctx: Context) -> CompilerOutput:
    """The device tree, then the sections: the vendor files (BCU firmware, the BIOS and the
    drivers of the module types present) empty, the generated ones as S19 or Intel HEX."""
    for assembler in ctx.assemblers.values():
        assembler.link()
    asm = ctx.assemblers
    present = {d.descriptor.module_type for d in ctx.drivers}
    sections: list[tuple[str, tuple[str, ...], str]] = [
        ("BcuFirmware", _BCU_HEADER, "Device0BcuEeprom"),
        (_BCU, asm[_BCU].make_s19(), "Device0BcuEeprom"),
        (_KONFIG, asm[_KONFIG].make_intel_hex(), "Device0ApplicationFlash"),
        ("UserFirmwareBios", (), "Device0FirmwareFlash"),
        *(
            (name, (), "Device0PluginFlash")
            for module_type, (_, name) in _FIRMWARE.items()
            if module_type in present
        ),
        (_UPC, asm[_UPC].make_intel_hex(), "Device0ApplicationFlash"),
        (_UPC_EEPROM, asm[_UPC_EEPROM].make_intel_hex(), "Device0ApplicationEeprom"),
        (_DISPLAY, asm[_DISPLAY].make_intel_hex(), "Device1ApplicationFlash"),
        (
            _DISPLAY_EEPROM,
            asm[_DISPLAY_EEPROM].make_intel_hex(),
            "Device1ApplicationEeprom",
        ),
    ]
    lists: dict[str, list[str]] = {tag: [] for tag in _LISTS}
    lists["ListeDevice"] += ("Device1", "Device0")
    for name, _, memory in sections:
        lists[memory].append(name)
    for memory, device, group, start, end, erased in _MEMORIES:
        if not lists[memory]:
            continue
        if device is not None:
            lists[device].append(group)
        lists[group].append(memory)
        data = f"Data: {start:04X} {end:04X} 0000 00 {erased:02X} 0001 0100"
        lists[memory][:0] = (_DATA_HEADER, data)
    tree = [Block(tag, tuple(lines), True) for tag, lines in lists.items() if lines]
    return CompilerOutput((*tree, *(Block(name, lines) for name, lines, _ in sections)))
