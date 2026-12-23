"""Reading a Carel Modbus-KNX gateway back: which objects are in use, which send cyclically and
the size of their variables are kept on the device only through other settings (the number of
the last object in use, the interval and the number of registers), so the search starts from
what these tell; every other setting is read where it lies. The device keeps no texts and not
the crosstable chosen."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING

from editor_gui.plugins.project.service_mixins.carel import parameter_keys
from xknxeditor.vendor.carel import gateway, is_carel_gateway, rules

if TYPE_CHECKING:
    from xknxeditor.prod import Application
    from xknxeditor.recover.recover import KnownValues

_INTERVAL = "intervalCyclicSendDis"
_READ = (_INTERVAL, "modBusType", "numOfRegs")


def _keys(application: Application) -> dict[str, str] | None:
    if not is_carel_gateway(application.id):
        return None
    ui = application.dynamic_ui()
    if ui is None:
        return None
    keys = parameter_keys(ui.indexer)
    return keys if gateway.object_count(keys) else None


def editable_parameter_refs(application: Application) -> frozenset[str]:
    """The gateway's parameters: the configuration tool writes its hidden ones too."""
    keys = _keys(application)
    return frozenset(keys.values()) if keys is not None else frozenset()


def known_values(application: Application) -> KnownValues | None:
    """What gives the settings the gateway keeps no copy of from the code segments read off
    it: the objects up to the last one in use are, those with an interval send cyclically, and
    a variable in registers has 16 bits per register (the sizes the configuration tool
    knows)."""
    keys = _keys(application)
    ui = application.dynamic_ui() if keys is not None else None
    if keys is None or ui is None:
        return None
    indexer = ui.indexer
    count = gateway.object_count(keys)

    def parameter(key: str) -> str:
        return indexer.parameter_refs[keys[key]].ref_id

    last = parameter(gateway.LAST_OBJECT)
    fields = {
        (field, n): parameter(gateway.key(field, n))
        for n in range(1, count + 1)
        for field in _READ
    }

    def values(segments: Mapping[str, bytes]) -> Mapping[str, str]:
        read = ui.decode_memory_fields(segments, [last, *fields.values()])

        def number(parameter_id: str, default: int) -> int:
            try:
                return int(read.get(parameter_id) or default)
            except ValueError:
                return default

        in_use = number(last, -1) + 1
        found = {keys[gateway.NOTE]: "0", keys[gateway.TIMESTAMP]: "0"}
        for n in range(1, count + 1):
            used = n <= in_use
            cyclic = used and number(fields[_INTERVAL, n], 0) != 0
            found[keys[gateway.key("enable", n)]] = "1" if used else "0"
            found[keys[gateway.key("enableCyclicSend", n)]] = "1" if cyclic else "0"
            if used and rules.is_register(number(fields["modBusType", n], 0)):
                registers = number(fields["numOfRegs", n], 1)
                found[keys[gateway.key("dimension", n)]] = str(16 * registers)
        return found

    return values
