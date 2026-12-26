"""The facade products and motors the Griesser actuators' configuration offers: for each
product the values of the channel's product parameters and the motors it can have, for
each motor the values of the motor parameters."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Product:
    id: int
    name: str
    # Kept for configurations that have it; not offered for a new choice.
    hidden: bool
    default_motor: int
    motors: tuple[int, ...]
    # By PRODUCT_PARAMETERS.
    values: tuple[int, ...]
    # The settings (indices into values) the choice sets that are not shown for
    # editing with it.
    hidden_settings: tuple[int, ...] = ()


@dataclass(frozen=True)
class Library:
    key: str
    products: tuple[Product, ...]


@dataclass(frozen=True)
class Motor:
    id: int
    name: str
    # By MOTOR_PARAMETERS.
    values: tuple[int, ...]
    hidden_settings: tuple[int, ...] = ()


PRODUCT_PARAMETERS = (
    "PID_POSITIONSKORREKTUR_WINKEL",
    "PID_PR_WIPPDAUER",
    "PID_PR_BESCHATTUNGSPOSITION_MAPPING",
    "PID_PR_POSITION_P1_TYP",
    "PID_PR_POSITION_P1_WERT",
    "PID_PR_POSITION_P2_TYP",
    "PID_PR_POSITION_P2_WERT",
    "PID_PR_POSITION_P3_TYP",
    "PID_PR_POSITION_P3_WERT",
    "PID_PR_POSITION_P4_TYP",
    "PID_PR_POSITION_P4_WERT",
    "PID_PR_RELAISUMSCHALTZEIT",
    "PID_PR_MOTORNACHLAUF_AUF",
    "PID_PR_MOTORNACHLAUF_AB",
    "PID_PR_MOTORANLAUF_VERZOEGERUNG",
    "PID_PR_ENDLAGENDETEKTION",
    "PID_PR_LAUFZEIT_AB_AUF",
    "PID_PR_LAUFZEIT_AUF_AB",
    "PID_PR_TASTEREINGANGDREHEN",
    "PID_PR_MOTORDREHRICHTUNG",
    "PID_PR_PRODUKTEART",
    "PID_PR_FAHRSTRATEGIE",
    "PID_PR_FAHRSTRATEGIE_ZUSATZ",
    "PID_PR_FAHRSTRATEGIE_ZUSATZ2",
    "PID_PR_MAX_LAMELLENWENDEZEIT",
    "PID_PR_MAX_LAMELLENWENDEZEIT2",
    "PID_PR_SCHLIESSSPIEL",
    "PID_PR_WENDESPIEL",
    "PID_PR_AUSHOLZEIT_AUF",
    "PID_PR_AUSHOLZEIT_AB",
    "PID_PR_WALZENDURCHMESSER",
    "PID_PR_PANZER_STOFF_DICKE",
)
MOTOR_PARAMETERS = (
    "PID_PR_MOTORTYP",
    "PID_PR_MOTORSPEEDNORMAL_RPM",
    "PID_PR_MOTORSPEEDSLOW_MODE",
    "PID_PR_MOTORSPEEDSLOW_T40RPM",
    "PID_PR_MOTORSPEEDSLOW_T40TIMEUP",
    "PID_PR_MOTORSPEEDSLOW_T40TIMEDOWN",
    "PID_PR_MOTORSPEEDSLOW_T10RPM",
    "PID_PR_MOTORSPEEDSLOW_T10TIME",
    "PID_PR_MOTORSPEEDSLOW_STARTRPMUP",
    "PID_PR_MOTORSPEEDSLOW_STARTTIMEUP",
    "PID_PR_MOTORSPEEDSLOW_STARTRPMDOWN",
    "PID_PR_MOTORSPEEDSLOW_STARTTIMEDOWN",
)

# fmt: off
LIBRARIES = (
    Library("GENERAL", (
        Product(2052, "Venetian blind open", hidden=False, default_motor=1, motors=(1, 2), values=(
            100, 6, 1, 0, 30, 0, 50, 0, 90, 0, 160, 20, 0, 0, 0, 1,
            18000, 18000, 0, 0, 0, 1, 0, 0, 230, 180, 0, 0, 20, 10, 0, 0,
        ), hidden_settings=(
            22, 23, 30, 31,
        )),
        Product(2054, "Venetian blind closed", hidden=False, default_motor=1, motors=(1, 2), values=(
            100, 4, 1, 0, 20, 0, 40, 0, 80, 0, 140, 20, 0, 0, 0, 1,
            18000, 18000, 0, 0, 0, 1, 0, 0, 170, 170, 0, 0, 20, 10, 0, 0,
        ), hidden_settings=(
            22, 23, 30, 31,
        )),
        Product(2055, "Roller shutter", hidden=False, default_motor=1, motors=(1,), values=(
            100, 20, 1, 0, 600, 0, 600, 0, 600, 0, 600, 20, 0, 0, 14, 1,
            18000, 18000, 0, 0, 2, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
        ), hidden_settings=(
            22, 23, 24, 25, 26, 27, 28, 29, 30, 31,
        )),
        Product(2056, "Projection awning", hidden=False, default_motor=1, motors=(1,), values=(
            100, 20, 3, 0, 500, 0, 500, 0, 500, 0, 500, 20, 0, 0, 14, 1,
            18000, 18000, 0, 0, 3, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
        ), hidden_settings=(
            22, 24, 25, 26, 27, 28, 29, 30, 31,
        )),
        Product(2057, "Patio awning", hidden=False, default_motor=1, motors=(1,), values=(
            100, 20, 1, 0, 0, 0, 0, 0, 0, 0, 0, 20, 0, 0, 14, 1,
            18000, 18000, 0, 0, 4, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
        ), hidden_settings=(
            2, 3, 4, 5, 6, 7, 8, 9, 10, 22, 24, 25, 26, 27, 28, 29,
            30, 31,
        )),
        Product(2058, "Window", hidden=False, default_motor=1, motors=(1,), values=(
            100, 20, 1, 0, 200, 0, 400, 0, 600, 0, 800, 20, 0, 0, 14, 1,
            18000, 18000, 0, 0, 5, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
        ), hidden_settings=(
            22, 23, 24, 25, 26, 27, 28, 29, 30, 31,
        )),
        Product(2112, "Vertical awning", hidden=False, default_motor=1, motors=(1,), values=(
            100, 20, 1, 0, 0, 0, 0, 0, 0, 0, 0, 20, 0, 0, 14, 1,
            18000, 18000, 0, 0, 4, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
        ), hidden_settings=(
            2, 3, 4, 5, 6, 7, 8, 9, 10, 22, 24, 25, 26, 27, 28, 29,
            30, 31,
        )),
    )),
    Library("GRIESSER", (
        Product(2066, "Lamisol", hidden=True, default_motor=1, motors=(1, 2), values=(
            100, 3, 1, 0, 25, 0, 36, 0, 65, 0, 114, 20, 0, 0, 0, 1,
            18000, 18000, 0, 0, 0, 1, 0, 0, 120, 90, 0, 1, 20, 10, 0, 0,
        ), hidden_settings=(
            22, 23, 26, 30, 31,
        )),
        Product(2001, "Lamisol open", hidden=False, default_motor=1, motors=(1, 2), values=(
            100, 3, 1, 1, 0, 1, 0, 1, 38, 1, 66, 20, 0, 0, 0, 1,
            18000, 18000, 0, 0, 0, 0, 0, 0, 94, 66, 0, 0, 20, 10, 0, 0,
        ), hidden_settings=(
            22, 23, 26, 30, 31,
        )),
        Product(2004, "Lamisol closed", hidden=False, default_motor=1, motors=(1, 2), values=(
            100, 3, 1, 0, 25, 0, 41, 0, 66, 0, 94, 20, 0, 0, 0, 1,
            18000, 18000, 0, 0, 0, 1, 0, 0, 94, 94, 0, 0, 20, 10, 0, 0,
        ), hidden_settings=(
            22, 23, 26, 30, 31,
        )),
        Product(2088, "Grinotex open", hidden=False, default_motor=1, motors=(1, 2), values=(
            100, 3, 1, 1, 0, 1, 0, 1, 36, 1, 75, 20, 0, 0, 0, 1,
            18000, 18000, 0, 0, 0, 0, 0, 0, 105, 75, 0, 0, 30, 10, 0, 0,
        ), hidden_settings=(
            22, 23, 26, 30, 31,
        )),
        Product(2121, "Grinotex closed", hidden=False, default_motor=1, motors=(1, 2), values=(
            100, 3, 1, 0, 20, 0, 35, 0, 60, 0, 92, 20, 0, 0, 0, 1,
            18000, 18000, 0, 0, 0, 1, 0, 0, 92, 92, 0, 1, 20, 10, 0, 0,
        ), hidden_settings=(
            22, 23, 26, 30, 31,
        )),
        Product(2096, "Metalunic", hidden=False, default_motor=1, motors=(1, 2), values=(
            100, 3, 1, 1, 0, 1, 0, 1, 30, 1, 50, 20, 1, 0, 0, 1,
            18000, 18000, 0, 0, 0, 0, 0, 0, 105, 65, 0, 2, 30, 10, 0, 0,
        ), hidden_settings=(
            22, 23, 26, 30, 31,
        )),
        Product(2100, "Solomatic", hidden=True, default_motor=1, motors=(1, 2), values=(
            100, 4, 1, 0, 20, 0, 34, 0, 64, 0, 100, 20, 0, 0, 0, 1,
            18000, 18000, 0, 0, 0, 1, 0, 0, 160, 160, 0, 0, 20, 10, 0, 0,
        ), hidden_settings=(
            22, 23, 26, 30, 31,
        )),
        Product(2101, "Solomatic open", hidden=True, default_motor=1, motors=(1, 2), values=(
            100, 4, 1, 1, 0, 1, 0, 1, 37, 1, 54, 20, 0, 0, 0, 1,
            18000, 18000, 0, 0, 0, 0, 0, 0, 140, 110, 0, 0, 30, 10, 0, 0,
        ), hidden_settings=(
            22, 23, 26, 30, 31,
        )),
        Product(2102, "Solomatic closed", hidden=True, default_motor=1, motors=(1, 2), values=(
            100, 4, 1, 0, 25, 0, 44, 0, 62, 0, 82, 20, 0, 0, 0, 1,
            18000, 18000, 0, 0, 0, 1, 0, 0, 140, 140, 0, 0, 30, 10, 0, 0,
        ), hidden_settings=(
            22, 23, 26, 30, 31,
        )),
        Product(2128, "Solomatic open", hidden=False, default_motor=1, motors=(1, 2), values=(
            100, 3, 1, 1, 0, 1, 10, 1, 30, 1, 50, 20, 0, 0, 0, 1,
            18000, 18000, 0, 0, 0, 0, 0, 0, 100, 70, 0, 1, 30, 10, 0, 0,
        ), hidden_settings=(
            22, 23, 26, 30, 31,
        )),
        Product(2129, "Solomatic closed", hidden=False, default_motor=1, motors=(1, 2), values=(
            100, 3, 1, 0, 18, 0, 37, 0, 52, 0, 74, 20, 0, 0, 0, 1,
            18000, 18000, 0, 0, 0, 1, 0, 0, 100, 100, 0, 1, 30, 10, 0, 0,
        ), hidden_settings=(
            22, 23, 26, 30, 31,
        )),
        Product(2104, "Lamistar", hidden=False, default_motor=1, motors=(1, 2), values=(
            100, 4, 1, 0, 54, 0, 72, 0, 98, 0, 140, 20, 0, 0, 0, 1,
            18000, 18000, 0, 0, 0, 1, 0, 0, 150, 150, 0, 0, 20, 10, 0, 0,
        ), hidden_settings=(
            22, 23, 26, 30, 31,
        )),
        Product(2106, "Solomatic R", hidden=False, default_motor=1, motors=(1, 2), values=(
            100, 3, 1, 0, 80, 0, 60, 0, 40, 0, 20, 20, 0, 0, 0, 1,
            18000, 18000, 0, 0, 1, 1, 0, 0, 100, 100, 0, 1, 20, 10, 0, 0,
        ), hidden_settings=(
            22, 23, 26, 30, 31,
        )),
        Product(2125, "Aluflex", hidden=True, default_motor=1, motors=(1, 2), values=(
            100, 3, 1, 0, 18, 0, 38, 0, 58, 0, 76, 20, 0, 0, 0, 1,
            18000, 18000, 0, 0, 0, 1, 0, 0, 100, 100, 0, 0, 20, 10, 0, 0,
        ), hidden_settings=(
            22, 23, 26, 30, 31,
        )),
        Product(2126, "Aluflex open", hidden=False, default_motor=1, motors=(1, 2), values=(
            100, 3, 1, 1, 0, 1, 0, 1, 28, 1, 45, 20, 0, 0, 0, 1,
            18000, 18000, 0, 0, 0, 0, 0, 0, 90, 65, 0, 0, 30, 10, 0, 0,
        ), hidden_settings=(
            22, 23, 26, 30, 31,
        )),
        Product(2127, "Aluflex closed", hidden=False, default_motor=1, motors=(1, 2), values=(
            100, 3, 1, 0, 18, 0, 32, 0, 55, 0, 78, 20, 0, 0, 0, 1,
            18000, 18000, 0, 0, 0, 1, 0, 0, 90, 90, 0, 0, 20, 10, 0, 0,
        ), hidden_settings=(
            22, 23, 26, 30, 31,
        )),
        Product(2108, "Roller shutter", hidden=False, default_motor=1, motors=(1,), values=(
            100, 20, 1, 0, 600, 0, 600, 0, 600, 0, 600, 20, 0, 0, 14, 1,
            18000, 18000, 0, 0, 2, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
        ), hidden_settings=(
            22, 23, 24, 25, 26, 27, 28, 29, 30, 31,
        )),
        Product(2109, "Patio awning", hidden=False, default_motor=1, motors=(1,), values=(
            100, 20, 1, 0, 0, 0, 0, 0, 0, 0, 0, 20, 0, 0, 14, 1,
            18000, 18000, 0, 0, 4, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
        ), hidden_settings=(
            2, 3, 4, 5, 6, 7, 8, 9, 10, 22, 24, 25, 26, 27, 28, 29,
            30, 31,
        )),
        Product(2111, "Projection awning", hidden=False, default_motor=1, motors=(1,), values=(
            100, 20, 3, 0, 500, 0, 500, 0, 500, 0, 500, 20, 0, 0, 14, 1,
            18000, 18000, 0, 0, 3, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
        ), hidden_settings=(
            22, 24, 25, 26, 27, 28, 29, 30, 31,
        )),
        Product(2112, "Vertical awning", hidden=False, default_motor=1, motors=(1,), values=(
            100, 20, 1, 0, 0, 0, 0, 0, 0, 0, 0, 20, 0, 0, 14, 1,
            18000, 18000, 0, 0, 4, 2, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
        ), hidden_settings=(
            2, 3, 4, 5, 6, 7, 8, 9, 10, 22, 24, 25, 26, 27, 28, 29,
            30, 31,
        )),
    )),
)

MOTORS = (
    Motor(1, "Standard", (
        1, 26, 0, 89, 328, 328, 52, 130, 89, 10, 89, 10,
    ), hidden_settings=(
        1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11,
    )),
    Motor(2, "Griesser EKxx.51-01", (
        2, 26, 168, 89, 328, 328, 52, 130, 89, 10, 89, 10,
    ), hidden_settings=(
        1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11,
    )),
)
# fmt: on
