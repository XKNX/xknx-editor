"""Tests for the Type-A DALI vendor profiles (app-id gating + object-index base)."""

from __future__ import annotations

import pytest

from xknxeditor.dali import object_index, profile_for
from xknxeditor.dali.profiles import PROFILES, is_read_only

LOAD_PROCEDURES = """<LoadProcedures>
<LdCtrlLoadImageProp ObjIdx="1" />
<LdCtrlLoadImageProp ObjIdx="2" />
<LdCtrlLoadImageProp ObjIdx="3" />
<LdCtrlLoadImageProp ObjIdx="4" />
<LdCtrlWriteProp ObjIdx="7" />
</LoadProcedures>"""


def test_profile_matches_mdt_and_theben() -> None:
    mdt = profile_for("M-0083_A-0154-40-0F69-O00EF")
    assert mdt is not None and mdt.key == "mdt" and mdt.object_index_base == 6

    theben = profile_for("M-0048_A-DA11-21-9400-O00EF")
    assert (
        theben is not None and theben.key == "theben" and theben.object_index_base == 7
    )


def test_profile_none_for_other_apps() -> None:
    assert profile_for("M-0083_A-9999-40") is None  # other MDT app
    assert profile_for("M-0001_A-0248") is None  # Siemens DALI2 (not Type-A)
    assert profile_for(None) is None


def test_object_index_uses_base_and_channel() -> None:
    assert object_index(0, base=6) == 6  # MDT channel 0
    assert object_index(1, base=6) == 7  # MDT channel 1
    assert object_index(0, base=7) == 7  # Theben channel 0
    assert object_index(1, base=7) == 8  # Theben channel 1


@pytest.mark.parametrize(
    "app_id,key,base,stride,fade,extended,gc16",
    [
        ("M-0083_A-0154-40-0F69-O00EF", "mdt", 6, 8, 212, False, True),
        ("M-0083_A-0155-11-FA68-O00EF", "mdt", 6, 8, 212, False, True),
        ("M-0083_A-0153-21-8829-O00EF", "mdt-pro64", 7, 10, 213, True, False),
        ("M-006C_A-C030-40-CD03-O00EF", "eelectron", 6, 8, 212, False, True),
        ("M-0064_A-7313-40-94C6-O00EF", "schneider", 6, 8, 212, False, True),
        ("M-0064_A-7312-40-C823-O00EF", "schneider-1ch", 6, 8, 212, False, True),
        ("M-0064_A-7312-11-E511-O00EF", "schneider-1ch-11", 6, 8, 212, False, True),
        ("M-0048_A-DA11-21-9400-O00EF", "theben", 7, 10, 213, True, False),
        ("M-0048_A-DA22-21-9D41-O00EF", "theben-s", 6, 8, 212, False, True),
        ("M-0048_A-DA23-21-174E-O00EF", "theben-s", 6, 8, 212, False, True),
        ("M-00EF_A-DA11-22-A545", "ipas", 7, 10, 213, True, False),
        ("M-00EF_A-DA22-11-9CCD", "ipas-gc16", 6, 8, 212, False, True),
        ("M-00EF_A-DA23-11-6593", "ipas-gc16", 6, 8, 212, False, True),
        ("M-00B6_A-DA22-11-489B-O00EF", "ekinex", 6, 8, 212, False, True),
        ("M-00B6_A-DA23-11-18C6-O00EF", "ekinex", 6, 8, 212, False, True),
        ("M-019C_A-C030-11-DF04-O00EF", "johnson-controls-11", 6, 8, 212, False, True),
        ("M-019C_A-C02F-40-462D-O00EF", "johnson-controls", 6, 8, 212, False, True),
        ("M-019C_A-C030-40-B402-O00EF", "johnson-controls", 6, 8, 212, False, True),
        ("M-006C_A-C02F-40-06FB-O00EF", "eelectron-1ch", 6, 8, 212, False, True),
        ("M-0064_A-7311-21-35AD-O00EF", "p64-siblings", 7, 10, 213, True, False),
        ("M-006C_A-C031-21-DA28-O00EF", "p64-siblings", 7, 10, 213, True, False),
        ("M-019C_A-C031-21-9348-O00EF", "p64-siblings", 7, 10, 213, True, False),
        ("M-0077_A-DA11-21-A287-O00EF", "p64-siblings", 7, 10, 213, True, False),
    ],
)
@pytest.mark.parametrize("xml", [LOAD_PROCEDURES, LOAD_PROCEDURES.encode()])
def test_shared_load_procedures_preserve_vendor_protocol(
    app_id, key, base, stride, fade, extended, gc16, xml
):
    profile = profile_for(app_id, application_xml=xml)
    assert profile is not None
    assert (profile.key, profile.object_index_base) == (key, base)
    assert dict(profile.element_size_overrides).get(208, 8) == stride
    assert dict(profile.property_id_overrides).get(212, 212) == fade
    assert profile.supports_extended_templates is extended
    assert profile.gc16 is gc16


@pytest.mark.parametrize(
    "app_id",
    [
        None,
        "M-0083_A-9999-21-1234",
        "M-0083_A-0153-10-297A-O00EF",  # MDT Pro64 version 1: layout unknown
        "M-0048_A-DA11-10-B6C0-O00EF",  # Theben P64 version 1: layout unknown
        "M-00EF_A-DA11-10-9E77",  # IPAS e64 Pro version 1: layout unknown
        "M-0048_A-DA20-10-C573-O00EF",  # Theben S64 v1: older non-modular layout
        "M-0048_A-DA21-10-AEB3-O00EF",  # Theben S128 v1: older non-modular layout
        "M-0048_A-DA23-10-0000-O00EF",  # Theben S128 V2 v1.0: unverified
        "M-0064_A-7308-10-08B9-O00EF",  # Schneider 7308 v1.0: older non-modular layout
        "M-0064_A-7312-10-5233-O00EF",  # Schneider 7312 v1.0: unverified
        "M-0064_A-7312-41-0000-O00EF",  # Schneider 7312 future version: unverified
        "M-00EF_A-DA22-10-0000-O00EF",  # IPAS and Ekinex version 1.0: unverified
        "M-00EF_A-DA23-10-0000-O00EF",
        "M-00EF_A-DA20-10-0000-O00EF",
        "M-00EF_A-DA21-10-0000-O00EF",
        "M-00B6_A-DA22-10-0000-O00EF",
        "M-00B6_A-DA23-10-0000-O00EF",
        "M-00B6_A-DA20-10-0000-O00EF",
        "M-00B6_A-DA21-10-0000-O00EF",
        "M-019C_A-C02F-11-0000-O00EF",  # Johnson Controls, one line, version 1.1: unverified
        "M-0064_A-7311-10-0000-O00EF",  # other versions of the siblings of the Theben P64
        "M-0064_A-7311-20-0000-O00EF",
        "M-006C_A-C031-20-0000-O00EF",
        "M-006C_A-C031-22-0000-O00EF",
        "M-006C_A-C031-2B-0000-O00EF",
        "M-019C_A-C031-22-0000-O00EF",
        "M-0077_A-DA11-22-0000-O00EF",
        "M-00B6_A-DA11-21-0000-O00EF",  # Ekinex: another company makes it
        "M-006C_A-C02F-41-0000-O00EF",  # a version to come
        "M-0008_A-C030-21-AA50-O000A",
    ],
)
def test_load_procedures_alone_do_not_enable_an_unverified_protocol(app_id):
    assert profile_for(app_id, application_xml=LOAD_PROCEDURES) is None


@pytest.mark.parametrize(
    "app_id,version",
    [
        ("M-0083_A-0154-40-0F69-O00EF", "3.9.2.0"),  # MDT
        ("M-006C_A-C030-40-CD03-O00EF", "4.0.0.0"),  # Eelectron: its app writes 4.0.0.0
        ("M-0064_A-7313-40-94C6-O00EF", "4.0.1.0"),  # Schneider: its app writes 4.0.1.0
        ("M-0064_A-7312-40-C823-O00EF", "4.0.1.0"),  # Schneider 1-ch v4.0
        ("M-0064_A-7312-11-E511-O00EF", "3.9.2.0"),  # Schneider 1-ch v1.1
        ("M-0048_A-DA22-21-9D41-O00EF", "3.9.2.0"),  # Theben S64 V2
        ("M-0048_A-DA23-21-174E-O00EF", "3.9.2.0"),  # Theben S128 V2
        ("M-00EF_A-DA22-11-9CCD", "3.9.2.0"),  # IPAS, one line: assumed
        ("M-00EF_A-DA23-11-6593", "3.9.2.0"),  # IPAS, two lines: assumed
        ("M-00B6_A-DA22-11-489B-O00EF", "3.9.2.0"),  # Ekinex, one line: assumed
        ("M-00B6_A-DA23-11-18C6-O00EF", "3.9.2.0"),  # Ekinex, two lines: assumed
        (
            "M-019C_A-C030-11-DF04-O00EF",
            "3.9.2.0",
        ),  # Johnson Controls, two lines, v1.1: assumed
        (
            "M-019C_A-C02F-40-462D-O00EF",
            "4.0.1.0",
        ),  # Johnson Controls, one line: assumed
        (
            "M-019C_A-C030-40-B402-O00EF",
            "4.0.1.0",
        ),  # Johnson Controls, two lines: assumed
        ("M-006C_A-C02F-40-06FB-O00EF", "4.0.0.0"),  # Eelectron, one line: assumed
    ],
)
def test_a_new_gc16_blob_takes_the_vendor_app_version(app_id, version):
    profile = profile_for(app_id)
    assert profile is not None
    assert profile.blob_version == version


def test_only_gateways_with_another_layout_in_an_older_version_are_asked_for_it():
    assert [p.key for p in PROFILES if p.check_application] == [
        "theben",
        "ipas",
        "schneider",
        "mdt-pro64",
        "theben-s",
        "schneider-1ch",
        "schneider-1ch-11",
        "ipas-gc16",
        "ekinex",
        "johnson-controls-11",
        "johnson-controls",
        "eelectron-1ch",
        "p64-siblings",
    ]


@pytest.mark.parametrize("version", ["10-4370", "11-A4B6", "20-0000", "41-0000"])
def test_the_schneider_gateway_is_written_only_with_the_verified_version(version):
    # An older one is for another firmware, and nothing is known of a version to come.
    assert [p.key for p in PROFILES if p.read_only] == [
        "schneider-old",
        "theben-s",
        "schneider-1ch",
        "schneider-1ch-11",
        "ipas-gc16",
        "ekinex",
        "johnson-controls-11",
        "johnson-controls",
        "eelectron-1ch",
        "p64-siblings",
    ]
    assert [p.key for p in PROFILES if not p.supports_recovery] == ["schneider-old"]
    assert not is_read_only("M-0064_A-7313-40-94C6-O00EF")
    old = profile_for(f"M-0064_A-7313-{version}-O00EF")
    assert old is not None and old.read_only and not old.supports_recovery
    # It is still read, with the same layout.
    new = profile_for("M-0064_A-7313-40-94C6-O00EF")
    assert new is not None
    assert old.object_index_base == new.object_index_base
    for app_id in (
        "M-0048_A-DA22-21-9D41-O00EF",
        "M-0048_A-DA23-21-174E-O00EF",
        "M-0064_A-7312-40-C823-O00EF",
        "M-0064_A-7312-11-E511-O00EF",
        "M-00EF_A-DA22-11-9CCD",
        "M-00EF_A-DA23-11-6593",
        "M-00B6_A-DA22-11-489B-O00EF",
        "M-00B6_A-DA23-11-18C6-O00EF",
        "M-019C_A-C030-11-DF04-O00EF",
        "M-019C_A-C02F-40-462D-O00EF",
        "M-019C_A-C030-40-B402-O00EF",
        "M-006C_A-C02F-40-06FB-O00EF",
        "M-0064_A-7311-21-35AD-O00EF",
        "M-006C_A-C031-21-DA28-O00EF",
        "M-019C_A-C031-21-9348-O00EF",
        "M-0077_A-DA11-21-A287-O00EF",
    ):
        assert is_read_only(app_id)
        profile = profile_for(app_id)
        assert profile is not None and profile.supports_recovery
    assert not is_read_only("M-006C_A-C030-40-CD03-O00EF")
    assert not is_read_only(None)
