"""Tests for the per-mask resource location resolver."""

from __future__ import annotations

import pytest

from xknxeditor.download.resources import MaskResources, mask_resources
from xknxeditor.namespaces.intermediate.resource_addr_space_t import ResourceAddrSpace
from xknxeditor.namespaces.intermediate.resource_location_t import ResourceLocation
from xknxeditor.namespaces.intermediate.resource_name_t import ResourceName


def _prop(obj: int, pid: int) -> ResourceLocation:
    return ResourceLocation(
        address_space=ResourceAddrSpace.SYSTEM_PROPERTY,
        interface_object_ref=obj,
        property_id=pid,
    )


def test_property_ref_resolves_object_and_pid() -> None:
    resources = MaskResources({ResourceName.APPLICATION_LOAD_CONTROL: _prop(4, 5)})
    assert resources.property_ref(ResourceName.APPLICATION_LOAD_CONTROL) == (4, 5)
    assert resources.memory_address(ResourceName.APPLICATION_LOAD_CONTROL) is None


def test_memory_address_resolves_start_address() -> None:
    resources = MaskResources(
        {
            ResourceName.GROUP_OBJECT_TABLE_PTR: ResourceLocation(
                address_space=ResourceAddrSpace.STANDARD_MEMORY, start_address=0x112
            )
        }
    )
    assert resources.memory_address(ResourceName.GROUP_OBJECT_TABLE_PTR) == 0x112
    assert not resources.is_relative(ResourceName.GROUP_OBJECT_TABLE_PTR)


def test_is_relative_for_object_relative_memory() -> None:
    resources = MaskResources(
        {
            ResourceName.GROUP_ADDRESS_TABLE_PTR: ResourceLocation(
                address_space=ResourceAddrSpace.RELATIVE_MEMORY_BY_OBJECT_TYPE
            )
        }
    )
    assert resources.is_relative(ResourceName.GROUP_ADDRESS_TABLE_PTR)
    assert resources.memory_address(ResourceName.GROUP_ADDRESS_TABLE_PTR) is None


def test_missing_resource_returns_none() -> None:
    resources = MaskResources({})
    assert resources.location(ResourceName.APPLICATION_RUN_CONTROL) is None
    assert resources.property_ref(ResourceName.APPLICATION_RUN_CONTROL) is None
    assert resources.memory_address(ResourceName.APPLICATION_RUN_CONTROL) is None
    assert not resources.is_relative(ResourceName.APPLICATION_RUN_CONTROL)


def test_image_address_prefers_the_image_location() -> None:
    application_id = _prop(3, 13)
    image = ResourceLocation(
        address_space=ResourceAddrSpace.STANDARD_MEMORY, start_address=0x0103
    )
    resources = MaskResources(
        {
            ResourceName.APPLICATION_ID: application_id,
            ResourceName.APPLICATION_PEI_TYPE: ResourceLocation(
                address_space=ResourceAddrSpace.STANDARD_MEMORY, start_address=0x0109
            ),
            ResourceName.APPLICATION_LOAD_CONTROL: _prop(3, 5),
        },
        _images={
            ResourceName.APPLICATION_ID: image,
            ResourceName.APPLICATION_LOAD_CONTROL: _prop(3, 5),
        },
    )
    # The device reports the id as a property; the image keeps it in memory.
    assert resources.memory_address(ResourceName.APPLICATION_ID) is None
    assert resources.image_address(ResourceName.APPLICATION_ID) == 0x0103
    # Without an image location the location counts; a property is not in memory.
    assert resources.image_address(ResourceName.APPLICATION_PEI_TYPE) == 0x0109
    assert resources.image_address(ResourceName.APPLICATION_LOAD_CONTROL) is None
    assert resources.image_address(ResourceName.APPLICATION_RUN_CONTROL) is None


def test_bundled_table_has_the_bcu2_image_locations() -> None:
    from xknxeditor.download.resources import bundled_mask_resources

    for mask in ("MV-0020", "MV-0021", "MV-0025"):
        resources = bundled_mask_resources(mask)
        assert resources is not None
        assert resources.property_ref(ResourceName.APPLICATION_ID) == (3, 13)
        assert resources.image_address(ResourceName.APPLICATION_ID) == 0x0103
        assert resources.image_address(ResourceName.APPLICATION_PEI_TYPE) == 0x0109
    m0025 = bundled_mask_resources("MV-0025")
    assert m0025 is not None
    # MV-0025 reports its PEI type nowhere a download reads, but the image keeps it.
    assert m0025.memory_address(ResourceName.APPLICATION_PEI_TYPE) is None
    m0701 = bundled_mask_resources("MV-0701")
    assert m0701 is not None
    assert m0701.image_address(ResourceName.APPLICATION_ID) is None


def test_master_data_image_location() -> None:
    from xknxeditor.prod.master import parse_master_xml

    master = parse_master_xml(
        b'<?xml version="1.0" encoding="utf-8"?>'
        b'<KNX xmlns="http://knx.org/xml/project/20">'
        b'<MasterData Id="M" Version="1" Signature="AA=="><MaskVersions>'
        b'<MaskVersion Id="MV-0021" MaskVersion="33" Name="2.1" ManagementModel="Bcu2"'
        b' MediumTypeRefId="MT-0"><HawkConfigurationData><Resources>'
        b'<Resource Name="ApplicationId" Access="remote local2">'
        b'<Location AddressSpace="SystemProperty" InterfaceObjectRef="3" PropertyID="13"'
        b' StartAddress="0" />'
        b'<ImgLocation AddressSpace="StandardMemory" StartAddress="259" />'
        b'<ResourceType Length="5" /><AccessRights Read="Runtime" Write="Configuration" />'
        b"</Resource></Resources></HawkConfigurationData></MaskVersion>"
        b"</MaskVersions></MasterData></KNX>"
    )
    resources = mask_resources(master, "MV-0021")
    assert resources is not None
    assert resources.property_ref(ResourceName.APPLICATION_ID) == (3, 13)
    assert resources.image_address(ResourceName.APPLICATION_ID) == 259
    assert resources.length(ResourceName.APPLICATION_ID) == 5


def test_mask_resources_unknown_mask_is_none() -> None:
    assert mask_resources(None, "MV-FFFF-unknown") is None


def test_bundled_table_covers_known_masks() -> None:
    from xknxeditor.download.resources import bundled_mask_resources

    system_b = bundled_mask_resources("MV-07B0")
    assert system_b is not None
    assert system_b.property_ref(ResourceName.APPLICATION_LOAD_CONTROL) == (4, 5)

    memory_mapped = bundled_mask_resources("MV-0705")
    assert memory_mapped is not None
    assert memory_mapped.memory_address(ResourceName.APPLICATION_LOAD_CONTROL) == 260
    assert memory_mapped.memory_mapped_lsm() == (260, 46826)

    m112 = bundled_mask_resources("MV-0701")
    assert m112 is not None
    assert m112.memory_mapped_lsm() == (260, 46826)
    assert m112.memory_mapped_lsm_status(1) == 46826
    assert m112.memory_mapped_lsm_status(2) == 46827
    assert m112.memory_mapped_lsm_status(3) == 46828
    assert m112.memory_mapped_lsm_status(5) is None
    assert system_b.memory_mapped_lsm() is None

    assert bundled_mask_resources("MV-9999-unknown") is None


def test_only_mask_0701_has_its_load_states_read_from_memory() -> None:
    from xknxeditor.download.resources import memory_load_states

    m112 = memory_load_states("MV-0701")
    assert m112 is not None
    assert [m112.memory_mapped_lsm_status(i) for i in (1, 2, 3)] == [
        0xB6EA,
        0xB6EB,
        0xB6EC,
    ]
    for mask in ("MV-0700", "MV-0705", "MV-07B0", "MV-FFFF-unknown"):
        assert memory_load_states(mask) is None


def test_property_mapped_lsms_distinguishes_m112_masks() -> None:
    from xknxeditor.download.resources import property_mapped_lsms

    assert property_mapped_lsms("MV-0705")
    assert property_mapped_lsms("MV-5705")
    assert not property_mapped_lsms("MV-0701")
    assert not property_mapped_lsms("MV-0700")
    assert not property_mapped_lsms("MV-FFFF-unknown")


@pytest.mark.parametrize("mask", ["MV-0705", "MV-5705"])
def test_the_second_program_is_a_load_state_machine_of_a_property_mapped_m112(
    mask: str,
) -> None:
    from xknxeditor.download.resources import bundled_mask_resources

    resources = bundled_mask_resources(mask)
    assert resources is not None
    # Object 4 holds the second (PEI) program, the application's objects start at 5.
    assert resources.m112_second_program() == 4
    assert [i for i in range(1, 7) if resources.omits_load_event(i)] == [5]


@pytest.mark.parametrize("mask", ["MV-0701", "MV-07B0", "MV-0912"])
def test_other_masks_name_no_second_program_of_an_m112(mask: str) -> None:
    from xknxeditor.download.resources import bundled_mask_resources

    resources = bundled_mask_resources(mask)
    assert resources is not None
    assert resources.m112_second_program() is None


def test_flavours_select_the_table_and_load_control_realisation() -> None:
    from xknxeditor.download.resources import (
        bcu1_association_table,
        bcu1_group_object_table,
        bundled_mask_resources,
        reserved_memory,
    )
    from xknxeditor.namespaces.intermediate.hawk_configuration_data_t_features_feature_name import (
        HawkConfigurationDataFeaturesFeatureName as MaskFeature,
    )
    from xknxeditor.namespaces.intermediate.hawk_configuration_data_t_resources_resource_resource_type_flavour import (
        HawkConfigurationDataResourcesResourceResourceTypeFlavour as Flavour,
    )

    m0705 = bundled_mask_resources("MV-0705")
    assert m0705 is not None
    assert m0705.feature(MaskFeature.PROPERTY_MAPPED_LSMS) == 1
    assert m0705.flavour(ResourceName.GROUP_ADDRESS_TABLE) is Flavour.ADDRESS_TABLE_BCU1
    assert (
        m0705.flavour(ResourceName.GROUP_ASSOCIATION_TABLE)
        is Flavour.ASSOCIATION_TABLE_M112
    )
    assert (
        m0705.flavour(ResourceName.GROUP_OBJECT_TABLE)
        is Flavour.GROUP_OBJECT_TABLE_M112
    )
    assert (
        m0705.flavour(ResourceName.APPLICATION_LOAD_CONTROL)
        is Flavour.LOAD_CONTROL_M112
    )
    assert reserved_memory("MV-0705") == frozenset({0x4001, 0x4002})

    m0701 = bundled_mask_resources("MV-0701")
    assert m0701 is not None
    assert m0701.feature(MaskFeature.PROPERTY_MAPPED_LSMS) == 0
    assert not bcu1_group_object_table("MV-0701")
    assert not bcu1_association_table("MV-0701")

    m0011 = bundled_mask_resources("MV-0011")
    assert m0011 is not None
    assert (
        m0011.flavour(ResourceName.GROUP_OBJECT_TABLE)
        is Flavour.GROUP_OBJECT_TABLE_BCU11
    )
    assert (
        m0011.flavour(ResourceName.GROUP_ASSOCIATION_TABLE)
        is Flavour.ASSOCIATION_TABLE_BCU1
    )
    assert bcu1_group_object_table("MV-0011")
    assert bcu1_association_table("MV-0011")
    assert reserved_memory("MV-0012") == frozenset({0x0117, 0x0118})

    # BCU2 is property-mapped and keeps the load-state-machine pointer, not the
    # 3-octet BCU1 overlay. The individual address is still 0x0117.
    m0021 = bundled_mask_resources("MV-0021")
    assert m0021 is not None
    assert m0021.feature(MaskFeature.PROPERTY_MAPPED_LSMS) == 1
    assert (
        m0021.flavour(ResourceName.GROUP_OBJECT_TABLE)
        is Flavour.GROUP_OBJECT_TABLE_BCU2
    )
    assert m0021.property_ref(ResourceName.GROUP_ADDRESS_TABLE_PTR) == (1, 7)
    assert not bcu1_group_object_table("MV-0021")
    assert not bcu1_association_table("MV-0021")
    assert reserved_memory("MV-0021") == frozenset({0x0117, 0x0118})

    # Powerline uses the BCU1 record flavours. System B does not reserve the
    # M112 individual-address octets. MV-2705 is property-mapped with BCU2 load
    # control, and its address table is still the M112 head at 0x4000.
    assert bcu1_group_object_table("MV-1011")
    assert bcu1_association_table("MV-1011")
    assert reserved_memory("MV-1011") == frozenset({0x0117, 0x0118})
    assert reserved_memory("MV-07B0") == frozenset()
    assert reserved_memory("MV-0910") == frozenset()
    m2705 = bundled_mask_resources("MV-2705")
    assert m2705 is not None
    assert m2705.feature(MaskFeature.PROPERTY_MAPPED_LSMS) == 1
    assert (
        m2705.flavour(ResourceName.APPLICATION_LOAD_CONTROL)
        is Flavour.LOAD_CONTROL_BCU2
    )
    assert reserved_memory("MV-2705") == frozenset({0x4001, 0x4002})

    # The current coupler block is the property. The legacy block's memory octet
    # at 0x60 is not the programming mode of MV-0912.
    m0912 = bundled_mask_resources("MV-0912")
    assert m0912 is not None
    assert m0912.property_ref(ResourceName.PROGRAMMING_MODE) == (0, 54)
    system_b = bundled_mask_resources("MV-07B0")
    assert system_b is not None
    assert (
        system_b.flavour(ResourceName.GROUP_ADDRESS_TABLE)
        is Flavour.ADDRESS_TABLE_SYSTEM_B
    )


def test_mask_resources_falls_back_to_bundled_without_master() -> None:
    resolved = mask_resources(None, "MV-07B0")
    assert resolved is not None
    assert resolved.property_ref(ResourceName.APPLICATION_RUN_CONTROL) == (4, 6)


def test_mask_number_ignores_the_management_descriptor() -> None:
    from xknxeditor.download.resources import mask_number

    assert mask_number("MV-0705") == 0x0705
    assert mask_number("MV-07B0") == 0x07B0
    assert mask_number("MV-0300-01000001000000000000") == 0x0300
    assert [mask_number(text) for text in ("", "MV-", "MV-07", "MV-XY12")] == [
        None,
        None,
        None,
        None,
    ]
