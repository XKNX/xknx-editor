from xknxeditor.dali.siemens_dali2 import Device, Instance, Scan

APP = "M-0001_A-9A1C-30-B1F5"


def inventory(sensors=False, line=0):
    return Scan(
        line,
        sensors,
        1,
        (Device(7, 0x123456, 0, 2, (6, 8), 24, (Instance(3, 4, 12),)),),
        b"\x08\x01",
    )
