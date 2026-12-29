"""The individual addresses new devices share until they get one of their own."""

from __future__ import annotations

from xknx.telegram.address import IndividualAddress

# Individual address of a factory-fresh / unprogrammed device.
DEFAULT_INDIVIDUAL_ADDRESS = IndividualAddress("15.15.255")
# The one above, and that of a coupler.
SHARED_ADDRESSES = (DEFAULT_INDIVIDUAL_ADDRESS, IndividualAddress("15.15.0"))
