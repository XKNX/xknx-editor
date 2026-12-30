"""DALI application recognition and Type-A commissioning profiles.

MDT, Theben P64 and IPAS DaliControl e64 Pro use related DALI-object property protocols. MDT
has gateways of both kinds: the DALI Control Pro64 is built like the Theben P64 V2.
Profiles specify their object indices, property IDs and record sizes.

Devices are matched by their known application prefixes. Load procedure object indices
alone do not distinguish the different DALI property layouts.

Other DALI DCAs (GIRA parameter-centric, Siemens memory-write / protobuf) use different
protocols and are NOT Type-A, so they have no profile here. The Siemens DALI-2 application
check lives here too, so the editor can recognise a gateway without loading the protocol code.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace


@dataclass(frozen=True, slots=True)
class GiraGatewayProfile:
    """Identity and capabilities of the parameter-backed single-line gateways."""

    application_number: int
    tunable_white: bool
    help_family: str
    version: int = 0x12
    mask_version: int = 0x07B0
    object_type: int = 0xC351
    classic: bool = False
    manufacturer: int = 8

    @property
    def scene_brightness_maximum(self) -> int:
        return 254 if self.tunable_white else 173

    @property
    def channel_count(self) -> int:
        return 32 if self.classic else 96

    @property
    def app_info(self) -> bytes:
        return (
            self.manufacturer.to_bytes(2, "big")
            + self.application_number.to_bytes(2, "big")
            + bytes((self.version,))
        )

    @property
    def command_size(self) -> int:
        return 5 if self.tunable_white else 3

    @property
    def help_files(self) -> dict[str, str]:
        return {
            lang: f"KnxDaliGateway{self.help_family}_{code}.chm"
            for lang, code in (("en", "0409"), ("de", "0407"), ("fr", "040C"))
        }


GIRA_R3 = GiraGatewayProfile(0xC00D, False, "R3")
GIRA_TW = GiraGatewayProfile(0xC020, True, "TW")
GIRA_CLASSIC = GiraGatewayProfile(0xC00C, False, "", 0x13, 0x0705, classic=True)

# Insta makes these gateways, also for other brands. The product data of every application below was
# compared with Gira's: the parameters, group objects and steps of the load procedure are the same,
# only the manufacturer, names, texts and plug-in files differ (the Hager TX216 also lacks the
# parameter that hides assigned devices in the plug-in's window). That the gateways of the other
# brands take the same bus commands is assumed from this, not yet verified on a real one.
#
# The versions of an application differ only in their language, and each brand counts them its own
# way. A brand that is missing here can have the same number for another gateway.
_LANGUAGES = tuple(range(0x11, 0x1B))
_GIRA_GATEWAYS = {
    "M-0008_A-C020": (GIRA_TW, _LANGUAGES),  # Gira 2108 00
    "M-0008_A-C00D": (GIRA_R3, _LANGUAGES),  # Gira 2180 00
    "M-0008_A-C00C": (GIRA_CLASSIC, (0x13, 0x14)),  # Gira 1060 00
    "M-0004_A-C020": (GIRA_TW, _LANGUAGES[:6]),  # Jung 2099 REGHE
    "M-0004_A-C00D": (GIRA_R3, _LANGUAGES[:6]),  # Jung 2098 REGHE
    "M-0006_A-C020": (GIRA_TW, (0x11, 0x12, 0x13)),  # Berker 75710016
    "M-0006_A-C00C": (GIRA_CLASSIC, (0x13,)),  # Berker 75710003
    "M-0009_A-C020": (GIRA_TW, (0x11, 0x12, 0x13)),  # Hager TYA670W
    "M-0009_A-C00C": (GIRA_CLASSIC, (0x11, 0x12, 0x13)),  # Hager TX216
    "M-001E_A-C020": (GIRA_TW, (0x11, 0x12, 0x13)),  # Feller 36162-00.REG
    "M-001E_A-C00D": (GIRA_R3, (0x11, 0x21, 0x31)),  # Feller 36161-00.REG
    "M-006C_A-C020": (GIRA_TW, (0x11, 0x12, 0x16)),  # Eelectron IC00P02DAL
    "M-006C_A-C00D": (GIRA_R3, (0x12, 0x16)),  # Eelectron IC00P01DAL
    "M-019C_A-C020": (GIRA_TW, (0x11, 0x12)),  # Johnson Controls GRDALI-TWGW-KNX
}


def gira_gateway_profile(app_id: str | None) -> GiraGatewayProfile | None:
    """Select a qualified application, excluding other versions and brands.

    The profile carries the application's own manufacturer and version, which the device reports."""
    match = (
        re.fullmatch(
            r"(M-[0-9A-F]{4}_A-[0-9A-F]{4})-([0-9A-F]{2})-[0-9A-F]{4}(?:-.+)?",
            app_id.upper(),
        )
        if app_id
        else None
    )
    if match is None or match[1] not in _GIRA_GATEWAYS:
        return None
    profile, versions = _GIRA_GATEWAYS[match[1]]
    version = int(match[2], 16)
    if version not in versions:
        return None
    return replace(profile, version=version, manufacturer=int(match[1][2:6], 16))


def is_gira_gateway(app_id: str | None) -> bool:
    return gira_gateway_profile(app_id) is not None


@dataclass(frozen=True, slots=True)
class DaliProfile:
    """A Type-A DALI gateway family: how to recognise it and where its DALI object sits."""

    key: str  # short vendor key, e.g. "mdt" / "theben"
    app_id_prefixes: tuple[str, ...]  # matched as a prefix of the full Application.id
    object_index_base: int  # KNX object index of DALI channel 0 (firmware object is 0)
    # Per-PID element-size overrides when the vendor deviates from MDT defaults; the
    # Theben P64 V2 chassis (shared by Theben + IPAS) encodes GROUP_STATUS as 10 bytes
    # per element instead of MDT's 8. Keys are the raw ``PropertyType`` integer, so profiles
    # stay independent of the :mod:`xknxeditor.dali.properties` import graph.
    element_size_overrides: tuple[tuple[int, int], ...] = ()
    # BinaryData entry base name the vendor's app stores its channel state in. MDT uses the
    # gc16 blob; the Theben/IPAS e64pro chassis uses the Dalie64 blob.
    backup_blob_base: str = "DaliGC16-Backup-Store"
    property_id_overrides: tuple[tuple[int, int], ...] = ()
    supports_extended_templates: bool = False
    # ``version`` of a gc16 blob the editor creates: the vendor's configuration app writes its
    # own and opens an older one.
    blob_version: str = "3.9.2.0"
    # Whether the gateway is only read: how it takes writes is assumed from a related gateway, not
    # yet verified on a real one. The connection then refuses every write and command.
    read_only: bool = False
    # Whether the gateway is asked for the application it runs before anything else: another
    # version of the application has another layout.
    check_application: bool = False
    # Whether Recover reads the gateway's DALI tables and builds its project backup from them.
    supports_recovery: bool = True
    # Whether the editor offers the automatic replacement of an ECG (``replace_ecg``). To be set for
    # each gateway it works with, so that a new profile does not offer it by accident.
    supports_replacement: bool = False

    @property
    def gc16(self) -> bool:
        """Whether the channel state is kept in MDT's gc16 blob (MDT, and Eelectron, which
        took MDT's layout), not in the Theben/IPAS e64pro one."""
        return self.backup_blob_base == "DaliGC16-Backup-Store"


def backup_blob_name(base: str, channel: int) -> str:
    """BinaryData ``Name`` for ``channel`` (0-based): ``<base>`` or ``<base>.N`` for channel N."""
    return base if channel == 0 else f"{base}.{channel}"


PROFILES: tuple[DaliProfile, ...] = (
    # MDT DALI Control (1x64 / 2x64 + presence variants); DALI object at 6 + channel. Not the
    # Pro64 (0153), see "mdt-pro64".
    DaliProfile(
        "mdt",
        tuple(f"M-0083_A-{n}" for n in ("0154", "0155", "0158")),
        6,
        supports_replacement=True,
    ),
    # Theben DALI-Gateway P64 KNX V2 (INTESIS/Dalie64); DALI object at 7 + channel.
    # Byte-count delta vs. MDT: Group_Status is 10 bytes per element (not 8).
    # Version 1.0 (DA11-10) has no profile, like that of the MDT Pro64: its application has 210
    # instead of 349 parameters, other group objects and no effects, buttons or generic inputs, and
    # nothing shows its DALI properties. So the gateway has to tell that it runs version 2.
    DaliProfile(
        "theben",
        ("M-0048_A-DA11-21", "M-0048_A-DA11-20"),
        7,
        element_size_overrides=((208, 10),),  # PropertyType.GROUP_STATUS -> 10 bytes
        backup_blob_base="Dalie64-Backup-Store",
        property_id_overrides=((212, 213),),
        supports_extended_templates=True,
        check_application=True,
        supports_replacement=True,
    ),
    # IPAS DaliControl e64 Pro — same OEM chassis as Theben P64 V2 (identical module
    # layout and ObjIdx set). A real IPAS project confirms the e64pro blob is byte-for-byte
    # the Theben Dalie64 structure, so project persistence is verified; the bus commissioning
    # protocol itself has no IPAS capture yet.
    DaliProfile(
        "ipas",
        ("M-00EF_A-DA11-22", "M-00EF_A-DA11-21", "M-00EF_A-DA11-20"),
        7,
        element_size_overrides=((208, 10),),
        backup_blob_base="Dalie64-Backup-Store",
        property_id_overrides=((212, 213),),
        supports_extended_templates=True,
        check_application=True,
        supports_replacement=True,
    ),
    # Eelectron DALI Control Gateway 2CH (IC02D01DAL). Its application names IPAS as the original
    # manufacturer and it keeps the gc16 blob, as MDT's does, and it takes MDT's layout: DALI
    # object at 6 + channel, MDT's property IDs and record sizes. Verified on real gateways: the
    # blob round-trips, a scan of twelve channels matches their blobs, and an ETS capture of the
    # app's sync and assignment download shows the same properties, sizes and PLUGIN_SYNC command.
    # Scenes: an ETS capture of a scene download writes the KNX map (228), fade times (212) and
    # values (214) and sends SCENE_SYNC, as write_scenes does; a scene written by the editor put
    # the same bytes into 214 as ETS, and read_scenes on twelve channels returns each scene the
    # blob holds (levels as the blob's percentage x 2.55), except where the gateway was changed.
    # Templates, installation and replacement have no capture yet. Its app writes version
    # 4.0.0.0 blobs; it opens MDT's 3.9.2.0 too and saves them as 4.0.0.0.
    DaliProfile("eelectron", ("M-006C_A-C030",), 6, blob_version="4.0.0.0"),
    # Schneider SpaceLogic KNX DALI Gateway Basic REG-K/2/16/64 (MTN6725-0004), application version
    # 4.0. Its product data is that of the MDT SCN-DA642.04 (0154), version 4.0: the same parameters
    # at the same memory offsets, the same group objects and the same steps of the load procedure.
    # Reading is verified on two real gateways (firmware 1.4.3): their four gc16 blobs round-trip,
    # and a scan matches them in the group, type, long address, minimum and number of all 161 ECGs.
    # Writing: a real one took the templates of a channel written back unchanged. Its app sent a
    # simulated gateway the same templates and scenes (without colours) as the editor does. Changed
    # templates, scenes, the assignment of found ECGs, installation and replacement were not tried
    # on a real one, they are assumed from MDT's. Its app writes version 4.0.1.0 blobs. The gateway
    # has to tell that it runs version 4.0, see "schneider-old".
    DaliProfile(
        "schneider",
        ("M-0064_A-7313-40",),
        6,
        blob_version="4.0.1.0",
        check_application=True,
        supports_replacement=True,
    ),
    # MDT DALI Control Pro64 (SCN-DA641P.04S), application version 2.1. Its product data is that
    # of the Theben P64 V2: the same parameters at the same memory offsets, and a load procedure
    # that writes to object 7, which that of the SCN-DA642.04 (0154) does not. That its DALI
    # properties and its saved configuration are Theben's too is assumed from this, no real
    # gateway, bus capture or project of its app was checked yet. Version 1.0 (0153-10) has no
    # profile, nothing shows its layout, so the gateway has to tell that it runs version 2.1.
    DaliProfile(
        "mdt-pro64",
        ("M-0083_A-0153-21",),
        7,
        element_size_overrides=((208, 10),),
        backup_blob_base="Dalie64-Backup-Store",
        property_id_overrides=((212, 213),),
        supports_extended_templates=True,
        check_application=True,
        supports_replacement=True,
    ),
    # Every other version of the MTN6725-0004's application. Read only, with the layout of 4.0 as an
    # assumption: 1.1 is for an older firmware, and its group objects and some parameters differ.
    DaliProfile(
        "schneider-old",
        ("M-0064_A-7313",),
        6,
        read_only=True,
        supports_recovery=False,
    ),
    # Theben DALI-Gateway S64 KNX V2 (4940301, DA22-21) and S128 KNX V2 (4940302, DA23-21).
    # Original manufacturer IPAS (M-00EF); modular ModuleGRP_CH*/ModuleECG_CH* layout matching
    # MDT SCN-DA641.04 / SCN-DA642.04 (firmware 3, v1.1) in parameter offsets, group objects and
    # load procedures. Version 1 (DA20-10, DA21-10) uses an older non-modular layout and has no
    # profile. Not yet tested on a real gateway: reading and recovery only, with application check.
    DaliProfile(
        "theben-s",
        ("M-0048_A-DA22-21", "M-0048_A-DA23-21"),
        6,
        read_only=True,
        check_application=True,
    ),
    # Schneider SpaceLogic KNX DALI Gateway Basic REG-K/1/16/64 (MTN6725-0003), application
    # version 4.0. Its product data is identical to MDT SCN-DA641.04 (0155-40) in parameters,
    # memory offsets, group objects and load procedure, and is the single-channel sibling of
    # MTN6725-0004 (7313-40). Not yet tested on a real gateway: reading and recovery only, with
    # application check.
    DaliProfile(
        "schneider-1ch",
        ("M-0064_A-7312-40",),
        6,
        blob_version="4.0.1.0",
        read_only=True,
        check_application=True,
    ),
    # Schneider SpaceLogic KNX DALI Gateway Basic REG-K/1/16/64 (MTN6725-0003), application
    # version 1.1. Its product data is identical to Theben S64 KNX V2 (DA22-21) and matches MDT
    # SCN-DA641.04 (0155-11) in parameter offsets, group objects and load procedure. Version 1.0
    # (7312-10, not downloadable) and the older non-modular 7308-10 have no profile. Not yet
    # tested on a real gateway: reading and recovery only, with application check.
    DaliProfile(
        "schneider-1ch-11",
        ("M-0064_A-7312-11",),
        6,
        read_only=True,
        check_application=True,
    ),
    # Siblings of the gateways above under other brands. Compared by their product data: the same
    # parameters at the same memory offsets and the same group objects, and a load procedure that
    # differs only in its check of the hardware type (the one-line gateways of Johnson Controls and
    # Eelectron have one parameter reference more than MDT's). None was tested on a real gateway:
    # reading and recovery only, with application check. No saved data of these brands was seen
    # either, their ``blob_version`` is assumed from the related gateway. Other versions have no
    # profile, their layout is unknown.
    #
    # IPAS DaliControl with one line (4101-145-11, DA22-11) and two (4101-145-21, DA23-11): as
    # Theben S64/S128 V2 (DA22-21, DA23-21).
    DaliProfile(
        "ipas-gc16",
        ("M-00EF_A-DA22-11", "M-00EF_A-DA23-11"),
        6,
        read_only=True,
        check_application=True,
    ),
    # Ekinex EK-BF1-TP-D1 (DA22-11) and EK-BF1-TP-D2 (DA23-11): as the IPAS ones.
    DaliProfile(
        "ekinex",
        ("M-00B6_A-DA22-11", "M-00B6_A-DA23-11"),
        6,
        read_only=True,
        check_application=True,
    ),
    # Johnson Controls GRDALI-TW02-KNX with application version 1.1: as IPAS DA23-11.
    DaliProfile(
        "johnson-controls-11",
        ("M-019C_A-C030-11",),
        6,
        read_only=True,
        check_application=True,
    ),
    # Johnson Controls GRDALI-TW01-KNX (C02F) and GRDALI-TW02-KNX (C030) with application version
    # 4.0: as MDT SCN-DA641.04 (0155-40) and SCN-DA642.04 (0154-40).
    DaliProfile(
        "johnson-controls",
        ("M-019C_A-C02F-40", "M-019C_A-C030-40"),
        6,
        blob_version="4.0.1.0",
        read_only=True,
        check_application=True,
    ),
    # Eelectron IC01D01DAL, the one-line sibling of the IC02D01DAL: as MDT SCN-DA641.04 (0155-40).
    DaliProfile(
        "eelectron-1ch",
        ("M-006C_A-C02F-40",),
        6,
        blob_version="4.0.0.0",
        read_only=True,
        check_application=True,
    ),
    # Siblings of the Theben P64 V2 (DA11-21) with one line: Schneider MTN6725-0101 (7311-21),
    # Eelectron IC01D03DAL (C031-21), Johnson Controls GRDALI-TW13-KNX (C031-21) and Intesis
    # INKNXDAL0640300 (DA11-21). Compared by their product data: the same parameters, memory
    # offsets, group objects and load procedure. That their DALI properties and their saved
    # configuration are Theben's too is assumed from this. None was tested on a real gateway:
    # reading and recovery only, with application check. Other versions have no profile, and
    # neither has Ekinex M-00B6_A-DA11: its number looks alike, but another company makes it.
    DaliProfile(
        "p64-siblings",
        (
            "M-0064_A-7311-21",
            "M-006C_A-C031-21",
            "M-019C_A-C031-21",
            "M-0077_A-DA11-21",
        ),
        7,
        element_size_overrides=((208, 10),),
        backup_blob_base="Dalie64-Backup-Store",
        property_id_overrides=((212, 213),),
        supports_extended_templates=True,
        read_only=True,
        check_application=True,
    ),
)


def profile_for(
    app_id: str | None, *, application_xml: str | bytes | None = None
) -> DaliProfile | None:
    """The Type-A profile for ``app_id``, or ``None`` if it is not a Type-A DALI app.

    ``application_xml`` is accepted for compatibility but does not select a profile: the object
    indices of a load procedure are no proof of a DALI property layout, other devices use the
    same ones.
    """
    if not app_id:
        return None
    upper = app_id.upper()
    for profile in PROFILES:
        if any(upper.startswith(prefix.upper()) for prefix in profile.app_id_prefixes):
            return profile
    return None


def is_dali_dca_app(app_id: str | None) -> bool:
    """Whether ``app_id`` is a Type-A DALI gateway (MDT / Theben) — gates the commissioning tab."""
    return profile_for(app_id) is not None


def is_read_only(app_id: str | None) -> bool:
    """Whether ``app_id`` is a Type-A DALI gateway the editor only reads so far."""
    profile = profile_for(app_id)
    return profile is not None and profile.read_only


_SIEMENS_DALI2_APP = re.compile(
    r"M-0001_A-9A1([BC])-(01|02|03|30)-[0-9A-F]{4}(?:-.*)?$"
)


def siemens_dali2_line_count(app_id: str | None) -> int:
    """Number of DALI lines for supported application versions, zero for others."""
    match = _SIEMENS_DALI2_APP.fullmatch(app_id.upper()) if app_id else None
    return (2 if match[1] == "C" else 1) if match else 0


def uses_legacy_identification(app_id: str | None) -> bool:
    """Whether identification is driven by direct frames and a client timer."""
    match = _SIEMENS_DALI2_APP.fullmatch(app_id.upper()) if app_id else None
    return bool(match and match[2] == "01")


def supports_color_commands(app_id: str | None) -> bool:
    """Whether the application supports the gateway's color command service."""
    return bool(
        siemens_dali2_line_count(app_id) and not uses_legacy_identification(app_id)
    )
