"""The configuration tool of the Carel Modbus-KNX gateway (KNX Board BMS Port): each group
object maps one Modbus variable of a Carel controller, picked from the controller's imported
variable file (``.2cf`` with the translations of a ``.2ct``).

The configuration lives in the application's parameters and on its group objects; the binary
data ``DcaCarel`` only keeps the imported variables for the next additions. Nothing of it is
written to the device beyond the application's parameters.
"""

APPLICATION_PREFIXES = ("M-018A_A-0002-11", "M-018A_A-005D-10")


def is_carel_gateway(application_id: str | None) -> bool:
    return application_id is not None and application_id.startswith(
        APPLICATION_PREFIXES
    )
