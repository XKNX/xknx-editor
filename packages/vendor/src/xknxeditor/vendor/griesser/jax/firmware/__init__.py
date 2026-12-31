"""The firmware modules in the JAX configuration blob and the blob's containers.

:mod:`.bitstream` holds the bit layout, :mod:`.blob` the containers and nodes and
:func:`.blob.describe`. The modules of each package are in :mod:`.service`,
:mod:`.sensor`, :mod:`.output`, :mod:`.blind` and :mod:`.functionality`, one dataclass
per module version (examples: ``service.LogV0``, ``service.LogV0Flags``,
``blind.BlindConflictResolverTagsetV0``, ``output.OperationV1``).

Adding a module version:

1. A ``@dataclass(kw_only=True)`` with ``MODULE``, its constants as class variables and,
   when it is one of several media chosen by id, ``ID``.
2. ``encode`` writes the fields in their order and bit sizes, ``decode`` reads them back
   the same way. Lists with a count call ``check_count`` in both.
3. A module that is a node of its own goes into :data:`.blob.MODULES` for its package
   and type, newest version first. Nodes of types without modules stay raw bytes.
4. A round trip test in ``test_griesser_jax_firmware.py``.

Only the modules in the sample configuration are tested against a configuration the
manufacturer's app wrote. The others are tested by round trips and against the layout
of their writer.
"""

from .bitstream import BitReader, BitWriter, DecodeError, decode, encode
from .blob import (
    MODULES,
    TYPES,
    BiosType,
    BlindType,
    Entry,
    FunctionalityType,
    OutputType,
    Package,
    PackageContainer,
    RawNode,
    SensorType,
    ServiceType,
    TypeContainer,
    decode_node,
    describe,
    parse_blob,
    serialize_blob,
)

__all__ = [
    "MODULES",
    "TYPES",
    "BiosType",
    "BitReader",
    "BitWriter",
    "BlindType",
    "DecodeError",
    "Entry",
    "FunctionalityType",
    "OutputType",
    "Package",
    "PackageContainer",
    "RawNode",
    "SensorType",
    "ServiceType",
    "TypeContainer",
    "decode",
    "decode_node",
    "describe",
    "encode",
    "parse_blob",
    "serialize_blob",
]
