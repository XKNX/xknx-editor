"""The configuration compiler of the SmartSensor plug-in: turns the device's records into the
compiler output (``x19.CompilerOutput``) the download writes into the device.

``compile_device`` reads the records, lays out the memory classes and blocks of the six
target memories, runs the parts and links. A part plugs in as described in
``framework``: a function of the ``Context`` returning its steps by name (``STEPS``), listed
in ``PARTS``: ``communication`` (group addresses, objects, connections, link controller),
``system`` (system tables), ``rtr`` (controller), ``push_buttons``, ``rbg`` (display unit
parameters in the main controller) and ``display`` (the display controller).
"""

from xknxeditor.vendor.lkext.smartsensor.compiler.communication import communication
from xknxeditor.vendor.lkext.smartsensor.compiler.display import background_image
from xknxeditor.vendor.lkext.smartsensor.compiler.execute import (
    PARTS,
    UNIQUE_ID_SIZE,
    compile_device,
)
from xknxeditor.vendor.lkext.smartsensor.compiler.framework import (
    MODULE_DRIVERS_5012,
    STEPS,
    CompilerError,
    Context,
    Descriptor,
    Part,
    Step,
)
from xknxeditor.vendor.lkext.smartsensor.compiler.system import system

__all__ = [
    "MODULE_DRIVERS_5012",
    "PARTS",
    "STEPS",
    "UNIQUE_ID_SIZE",
    "CompilerError",
    "Context",
    "Descriptor",
    "Part",
    "Step",
    "background_image",
    "communication",
    "compile_device",
    "system",
]
