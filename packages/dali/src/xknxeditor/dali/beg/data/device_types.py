"""DALI device types usable in DCA mode (DaliDeviceTypeName_16.csv rows with Dca=1), in file order."""

from xknxeditor.dali.beg.catalog import DeviceTypeEntry

# fmt: off
DEVICE_TYPES: tuple[DeviceTypeEntry, ...] = (
    DeviceTypeEntry(0, "Fluorescent Lamp", "", 0, "", "0=0;", 0),
    DeviceTypeEntry(1, "Emergency Light", "", 0, "", "0=0,1;", 0),
    DeviceTypeEntry(2, "Discharge Lamp", "", 0, "", "0=0,2;", 0),
    DeviceTypeEntry(3, "LowVoltage Lamp", "", 0, "", "0=0,3;", 0),
    DeviceTypeEntry(4, "Incandescent Lamp", "", 0, "", "0=0,4;", 0),
    DeviceTypeEntry(5, "Converter", "", 0, "", "0=0,5;", 0),
    DeviceTypeEntry(6, "LED Module", "", 0, "", "0=0,6;", 0),
    DeviceTypeEntry(7, "B.E.G. Relay", "RM-DALI-LINK-1C-DE", 92807, "", "0=0,7;10=0,77;", 0),
    DeviceTypeEntry(8, "Colour Control", "", 0, "", "0=0,8;", 0),
    DeviceTypeEntry(9, "Sequencer", "", 0, "", "0=0,9;", 0),
    DeviceTypeEntry(10, "Optical Control", "", 0, "", "0=0,10;", 0),
    DeviceTypeEntry(19, "B.E.G. PBM-4W-BLE", "PBM-DALI-LINK-4W-BLE", 92732, "", "0=19;", 4),
    DeviceTypeEntry(101, "B.E.G. PD11-FLAT", "PD11-DALI-LINK-FLAT-DE", 93068, "0=3,1=4,", "0=101,105,201;99=1101,201;", 0),
    DeviceTypeEntry(102, "B.E.G. PBM-4W", "PBM-DALI-LINK-4W", 93396, "", "0=102;", 4),
    DeviceTypeEntry(110, "B.E.G. PD4", "PD4N-DALI-LINK", 93377, "0=3,1=4,", "0=101,105,128,108,110,107,201;99=1101,1128,1108,1110,1107,201;", 0),
    DeviceTypeEntry(108, "B.E.G. PD4-GH", "PD4-DALI-LINK-GH-AP", 93845, "0=3,1=4,", "0=101,105,128,108,201;99=1101,1128,1108,201;", 0),
    DeviceTypeEntry(24, "B.E.G. PBM-4W-BLE", "PBM-DALI-LINK-4W-BLE", 92732, "", "0=102,24;", 4),
    DeviceTypeEntry(112, "B.E.G. PICO", "PICO-DALI-LINK-DE", 93908, "0=3,1=4,", "0=101,105,201;99=1101,201;", 0),
    DeviceTypeEntry(7, "B.E.G. Relay", "RM-DALI-LINK-1C-REG", 93807, "", "0=0,7;10=0,77;", 0),
    DeviceTypeEntry(7, "B.E.G. Relay", "RM1-LINK-REG DALI-2", 93083, "", "0=0,7;10=0,77;", 0),
    DeviceTypeEntry(101, "B.E.G. DALI-LINK Sensor", "", 0, "0=3,1=4,", "0=101,105,201;99=1101,201;", 0),
    DeviceTypeEntry(7, "Switching", "Generic switching", 0, "", "0=0,7;10=0,77;", 0),
)
# fmt: on
