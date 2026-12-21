"""The texts of the reconstruction's closing message that are no row or choice of an element:
the object flags, the values the plug-in keeps without offering them and the parameter names
it puts together."""

from __future__ import annotations

from xknxeditor.vendor.lkext.smartsensor.model import Text

__all__ = [
    "COMMUNICATION",
    "INVISIBLE",
    "MESSAGES",
    "OBJECT_TYPE",
    "READ",
    "STATUS_REQUEST",
    "TRANSMIT",
    "WRITE",
]

COMMUNICATION = Text("Communication", "Kommunikation")
READ = Text("Read", "Lesen")
WRITE = Text("Write", "Schreiben")
TRANSMIT = Text("Transmit", "Übertragen")
STATUS_REQUEST = Text("State", "Statusabfrage")
OBJECT_TYPE = Text("Object type", "Objekttyp")
INVISIBLE = Text("invisible", "unsichtbar")

MESSAGES = (
    COMMUNICATION,
    READ,
    WRITE,
    TRANSMIT,
    STATUS_REQUEST,
    OBJECT_TYPE,
    INVISIBLE,
    Text("Filter", "Filtern"),
    Text("Operation controller blockable", "Bedienung Regler sperrbar"),
    Text("Frost protection automatic", "Frostschutz Automatik"),
    Text(
        "Frost protection automatic mode (0..255)*1 min, 0 = inactive",
        "Frostschutzdauer Automatik Betrieb (0..255) * 1 min; 0 = inaktiv",
    ),
    Text("Type of additional level heating", "Art der Zusatzstufe Heizen"),
    Text("Type of additional level cooling", "Art der Zusatzstufe Kühlen"),
    Text(
        "Proportional band additional heating (10..127) * 0.1 K",
        "Proportionalbereich Zusatzheizen (10..127) * 0.1 K",
    ),
    Text(
        "Proportional band additional cooling (10..127) * 0.1 K",
        "Proportionalbereich Zusatzkühlen (10..127) * 0.1 K",
    ),
    Text(
        "Upper hysterese limit of the 2-point-controller additional heating"
        " (5..127) * 0.1 K",
        "Obere Hysteresegrenze des 2-Punkt-Reglers Zusatzheizen (5..127) * 0.1 K",
    ),
    Text(
        "Lower hysterese limit of the 2-point-controller additional heating"
        " (-128..-5) * 0.1 K",
        "Untere Hysteresegrenze des 2-Punkt-Reglers Zusatzheizen (-128..-5) * 0.1 K",
    ),
    Text(
        "Upper hysterese limit of the 2-point-controller additional cooling"
        " (5..127) * 0.1 K",
        "Obere Hysteresegrenze des 2-Punkt-Reglers Zusatzkühlen (5..127) * 0.1 K",
    ),
    Text(
        "Lower hysterese limit of the 2-point-controller additional cooling"
        " (-128..-5) * 0.1 K",
        "Untere Hysteresegrenze des 2-Punkt-Reglers Zusatzkühlen (-128..-5) * 0.1 K",
    ),
    Text(
        "Level distance from basic- to additional level (0..127) * 0.1 K",
        "Stufenabstand von der Grund- zur Zusatzstufe (0..127) * 0.1 K",
    ),
    Text(
        "Basic temperature 2nd circuit after reset (7,0..40,0) * 1 °C",
        "Basistemperatur 2. Regelkreis nach Reset (7,0..40,0) * 1 °C",
    ),
    Text(
        "Upward adjustment of basic setpoint temperature (0..10) * 1 K",
        "Verstellung der Basis-Solltemperatur nach oben (0..10) * 1 K",
    ),
    Text(
        "Downward adjustment of basic setpoint temperature (-10..0) * 1 K",
        "Verstellung der Basis-Solltemperatur nach unten (-10..0) * 1 K",
    ),
    Text(
        "Lowering of setpoint temperature at standby mode (heating, 2nd circuit)"
        " (-128..0) * 0.1 K",
        "Absenken der Solltemperatur im Standby-Betrieb (Heizen - 2. Rk) (-128..0) * 0.1 K",
    ),
    Text(
        "Lowering of setpoint temperature at night mode (heating, 2nd circuit)"
        " (-128..0) * 0.1 K",
        "Absenken der Solltemperatur im Nacht-Betrieb (Heizen - 2. Rk) (-128..0) * 0.1 K",
    ),
    Text(
        "Boost of setpoint value in standby mode (cooling 2nd circuit) (0..127) * 0.1 K",
        "Anheben der Solltemperatur im Standby-Betrieb (Kühlen - 2. Rk) (0..127) * 0.1 K",
    ),
    Text(
        "Boost of setpoint value in night mode (cooling 2nd circuit) (0..127) * 0.1 K",
        "Anheben der Solltemperatur im Nacht-Betrieb (Kühlen - 2. Rk) (0..127) * 0.1 K",
    ),
    Text("O.K.-Language {n}", "Ok-Sprache {n}"),
    Text("Output {n} - Value", "Ausgang {n} - Wert"),
)
