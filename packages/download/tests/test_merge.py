"""Tests for Load Procedure resolution (default / product / merged styles)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

from xknx.telegram.address import IndividualAddress

from xknxeditor.download.merge import (
    mask_authorize_levels,
    mask_has_property_services,
    resolve_download_controls,
)
from xknxeditor.namespaces.intermediate.ld_ctrl_connect_t import LdCtrlConnect
from xknxeditor.namespaces.intermediate.ld_ctrl_merge_t import LdCtrlMerge
from xknxeditor.namespaces.intermediate.ld_ctrl_proc_type_t import LdCtrlProcType
from xknxeditor.namespaces.intermediate.ld_ctrl_restart_t import LdCtrlRestart
from xknxeditor.namespaces.intermediate.ld_ctrl_write_mem_t import LdCtrlWriteMem
from xknxeditor.namespaces.intermediate.load_procedure_style_t import LoadProcedureStyle
from xknxeditor.namespaces.intermediate.load_procedures_t import LoadProcedures
from xknxeditor.namespaces.intermediate.load_procedures_t_load_procedure import (
    LoadProceduresLoadProcedure,
)
from xknxeditor.namespaces.intermediate.master_data_t import MasterData
from xknxeditor.namespaces.intermediate.procedure_type_t import ProcedureType
from xknxeditor.namespaces.intermediate.resource_access_t import ResourceAccess

_MASK = "MV-0705"


def _application(style: LoadProcedureStyle, *fragments: object) -> object:
    return SimpleNamespace(
        load_procedure_style=style,
        load_procedures=LoadProcedures(load_procedure=list(fragments)),  # type: ignore[arg-type]
        program=SimpleNamespace(mask_version=_MASK),
    )


def _master_with_default(*controls: object) -> MasterData:
    default = SimpleNamespace(
        procedure_type=ProcedureType.LOAD,
        procedure_sub_type=LdCtrlProcType.ALL,
        access=[ResourceAccess.REMOTE],
        choice=list(controls),
    )
    mask = SimpleNamespace(
        id=_MASK,
        hawk_configuration_data=[
            SimpleNamespace(
                interface_objects=None,
                legacy_version=None,
                procedures=SimpleNamespace(procedure=[default]),
            )
        ],
    )
    return cast(
        "MasterData",
        SimpleNamespace(mask_versions=SimpleNamespace(mask_version=[mask])),
    )


def _fragment(merge_id: int, *controls: object) -> LoadProceduresLoadProcedure:
    return LoadProceduresLoadProcedure(merge_id=merge_id, choice=list(controls))  # type: ignore[arg-type]


def test_product_procedure_uses_application_controls() -> None:
    application = _application(
        LoadProcedureStyle.PRODUCT_PROCEDURE,
        _fragment(0, LdCtrlConnect(), LdCtrlRestart()),
    )
    controls = resolve_download_controls(cast("object", application))  # type: ignore[arg-type]
    assert [type(c).__name__ for c in controls] == ["LdCtrlConnect", "LdCtrlRestart"]


def test_merged_procedure_splices_fragments_into_default() -> None:
    master = _master_with_default(
        LdCtrlConnect(),
        LdCtrlMerge(merge_id=2),
        LdCtrlMerge(merge_id=4),
        LdCtrlRestart(),
    )
    write = LdCtrlWriteMem(address=0x10, size=1, verify=False, inline_data=b"\x01")
    application = _application(
        LoadProcedureStyle.MERGED_PROCEDURE,
        _fragment(2, LdCtrlConnect()),
        _fragment(4, write),
    )

    controls = resolve_download_controls(cast("object", application), master)  # type: ignore[arg-type]

    # Connect, <frag 2: Connect, dropped while connected>, <frag 4: WriteMem>, Restart
    assert [type(c).__name__ for c in controls] == [
        "LdCtrlConnect",
        "LdCtrlWriteMem",
        "LdCtrlRestart",
    ]


def test_fragments_are_merged_one_level_deep() -> None:
    # A Hager TXC515: fragment 4 ends with a merge point of its own id. It is not merged
    # again; the point is left in the procedure, where it does nothing.
    master = _master_with_default(LdCtrlConnect(), LdCtrlMerge(merge_id=4))
    write = LdCtrlWriteMem(address=0x10, size=1, verify=False, inline_data=b"\x01")
    application = _application(
        LoadProcedureStyle.MERGED_PROCEDURE,
        _fragment(4, write, LdCtrlMerge(merge_id=4), LdCtrlMerge(merge_id=100)),
    )

    controls = resolve_download_controls(cast("object", application), master)  # type: ignore[arg-type]

    assert [type(c).__name__ for c in controls] == [
        "LdCtrlConnect",
        "LdCtrlWriteMem",
        "LdCtrlMerge",
        "LdCtrlMerge",
    ]


def test_default_procedure_drops_unmatched_merge_placeholders() -> None:
    master = _master_with_default(
        LdCtrlConnect(), LdCtrlMerge(merge_id=9), LdCtrlRestart()
    )
    application = _application(LoadProcedureStyle.DEFAULT_PROCEDURE)

    controls = resolve_download_controls(cast("object", application), master)  # type: ignore[arg-type]

    # no fragment for merge id 9 -> placeholder dropped
    assert [type(c).__name__ for c in controls] == ["LdCtrlConnect", "LdCtrlRestart"]


def test_merged_without_master_rejected() -> None:
    application = _application(
        LoadProcedureStyle.MERGED_PROCEDURE,
        _fragment(0, LdCtrlConnect()),
    )
    import pytest

    from xknxeditor.download.errors import MasterDataRequired

    with pytest.raises(MasterDataRequired, match="master data is required"):
        resolve_download_controls(application)  # type: ignore[arg-type]
    with pytest.raises(MasterDataRequired, match="master data is required"):
        resolve_download_controls(
            application,  # type: ignore[arg-type]
            procedure_type=ProcedureType.UNLOAD,
        )


def test_a_mask_without_a_procedure_in_the_master_data_is_named() -> None:
    import pytest

    from xknxeditor.download.errors import UnsupportedProcedureError

    # The "Dummy" mask MV-0001 of products that are not programmed has no procedure.
    application = SimpleNamespace(
        load_procedure_style=LoadProcedureStyle.DEFAULT_PROCEDURE,
        load_procedures=None,
        program=SimpleNamespace(mask_version="MV-0001"),
    )
    master = _master_with_default(LdCtrlConnect())
    with pytest.raises(
        UnsupportedProcedureError,
        match="no load procedure for mask MV-0001: a device with it cannot be programmed",
    ):
        resolve_download_controls(cast("object", application), master)  # type: ignore[arg-type]


def _master_with_unload(*controls: object) -> MasterData:
    unload = SimpleNamespace(
        procedure_type=ProcedureType.UNLOAD,
        procedure_sub_type=LdCtrlProcType.ALL,
        access=[ResourceAccess.REMOTE],
        choice=list(controls),
    )
    mask = SimpleNamespace(
        id=_MASK,
        hawk_configuration_data=[
            SimpleNamespace(
                interface_objects=None,
                legacy_version=None,
                procedures=SimpleNamespace(procedure=[unload]),
            )
        ],
    )
    return cast(
        "MasterData",
        SimpleNamespace(mask_versions=SimpleNamespace(mask_version=[mask])),
    )


def test_a_mask_with_an_unload_procedure_only_is_named() -> None:
    import pytest

    from xknxeditor.download.errors import UnsupportedProcedureError

    # A BIM M112 MV-0701 has an Unload procedure only; a converted application of it
    # (DefaultProcedure, no procedure of its own) cannot be loaded without its plug-in.
    application = SimpleNamespace(
        load_procedure_style=LoadProcedureStyle.DEFAULT_PROCEDURE,
        load_procedures=None,
        program=SimpleNamespace(mask_version=_MASK),
    )
    master = _master_with_unload(LdCtrlConnect(), LdCtrlRestart())
    with pytest.raises(
        UnsupportedProcedureError,
        match=f"no load procedure for mask {_MASK}: a device with it cannot be programmed",
    ):
        resolve_download_controls(cast("object", application), master)  # type: ignore[arg-type]


def test_a_load_procedure_for_another_access_is_no_compatible_one() -> None:
    import pytest

    from xknxeditor.download.errors import UnsupportedProcedureError

    application = _application(LoadProcedureStyle.DEFAULT_PROCEDURE)
    master = _master_with_default(LdCtrlConnect())
    with pytest.raises(
        UnsupportedProcedureError,
        match=f"no compatible Load procedure for mask {_MASK}, scope=full, access=local1",
    ):
        resolve_download_controls(
            cast("object", application),  # type: ignore[arg-type]
            master,
            access=ResourceAccess.LOCAL1,
        )


def test_unload_of_a_mask_with_load_procedures_only_sends_nothing() -> None:
    application = _application(LoadProcedureStyle.DEFAULT_PROCEDURE)
    master = _master_with_default(LdCtrlConnect())
    controls = resolve_download_controls(
        cast("object", application),  # type: ignore[arg-type]
        master,
        procedure_type=ProcedureType.UNLOAD,
    )
    assert controls == []


def test_unload_uses_master_default_not_application_load_procedure() -> None:
    # A ProductProcedure app ships only its Load procedure; UNLOAD must come from
    # the master default, never the application's (Load) controls.
    application = _application(
        LoadProcedureStyle.PRODUCT_PROCEDURE,
        _fragment(
            0, LdCtrlWriteMem(address=0x10, size=1, verify=False, inline_data=b"\x01")
        ),
    )
    master = _master_with_unload(LdCtrlConnect(), LdCtrlRestart())
    controls = resolve_download_controls(
        cast("object", application), master, procedure_type=ProcedureType.UNLOAD
    )  # type: ignore[arg-type]
    assert [type(c).__name__ for c in controls] == ["LdCtrlConnect", "LdCtrlRestart"]


def test_unload_without_master_raises() -> None:
    import pytest

    from xknxeditor.download.errors import UnsupportedProcedureError

    application = _application(
        LoadProcedureStyle.PRODUCT_PROCEDURE,
        _fragment(0, LdCtrlConnect()),
    )
    with pytest.raises(UnsupportedProcedureError, match=r"[Uu]nload procedure"):
        resolve_download_controls(
            cast("object", application), None, procedure_type=ProcedureType.UNLOAD
        )  # type: ignore[arg-type]


def test_an_unload_on_a_mask_with_load_procedures_only_sends_nothing() -> None:
    # The TP couplers' mask MV-0911 has Load procedures only: the unload has no controls for
    # the application, and no Load procedure stands in for one.
    application = _application(
        LoadProcedureStyle.DEFAULT_PROCEDURE, _fragment(0, LdCtrlConnect())
    )
    master = _master_with_default(LdCtrlConnect(), LdCtrlRestart())
    assert (
        resolve_download_controls(
            cast("object", application), master, procedure_type=ProcedureType.UNLOAD
        )  # type: ignore[arg-type]
        == []
    )
    # A load still needs its procedure.
    assert resolve_download_controls(cast("object", application), master)  # type: ignore[arg-type]


def test_an_unload_on_a_mask_without_procedures_sends_nothing() -> None:
    application = SimpleNamespace(
        load_procedure_style=LoadProcedureStyle.DEFAULT_PROCEDURE,
        load_procedures=None,
        program=SimpleNamespace(mask_version="MV-0001"),
    )
    master = _master_with_default(LdCtrlConnect())
    assert (
        resolve_download_controls(
            cast("object", application), master, procedure_type=ProcedureType.UNLOAD
        )  # type: ignore[arg-type]
        == []
    )


def _master_with_features(*features: object) -> MasterData:
    mask = SimpleNamespace(
        id=_MASK,
        hawk_configuration_data=[
            SimpleNamespace(
                legacy_version=None, features=SimpleNamespace(feature=list(features))
            )
        ],
    )
    return cast(
        "MasterData",
        SimpleNamespace(mask_versions=SimpleNamespace(mask_version=[mask])),
    )


def _feature(name: str, value: int) -> object:
    # The parsed model wraps the name in an enum with a ``value`` attribute; mimic it.
    return SimpleNamespace(name=SimpleNamespace(value=name), value=value)


def test_bcu1_mask_has_no_property_services() -> None:
    from xknxeditor.namespaces.intermediate.mask_version_t_management_model import (
        MaskVersionManagementModel,
    )

    master = cast(
        "MasterData",
        SimpleNamespace(
            mask_versions=SimpleNamespace(
                mask_version=[
                    SimpleNamespace(
                        id="MV-0011",
                        management_model=MaskVersionManagementModel.BCU1,
                    ),
                    SimpleNamespace(
                        id="MV-0701",
                        management_model=MaskVersionManagementModel.BIM_M112,
                    ),
                ]
            )
        ),
    )
    assert mask_has_property_services(master, "MV-0011") is False
    assert mask_has_property_services(master, "MV-0701") is True
    assert mask_has_property_services(None, "MV-0011") is True
    assert mask_has_property_services(master, "MV-9999") is True


def test_a_secured_line_coupler_has_property_services() -> None:
    """Its mask counts as a BCU 1 in the master data. Without them its APDU length is not read,
    and no Tool Key fits the 15 octets of a BCU 1."""
    from xknxeditor.download.data_secure import DeviceSecurity
    from xknxeditor.download.download import (
        _property_services,  # pyright: ignore[reportPrivateUsage]
    )
    from xknxeditor.namespaces.intermediate.mask_version_t_management_model import (
        MaskVersionManagementModel,
    )
    from xknxeditor.prod import Application

    mask = SimpleNamespace(
        id="MV-0912", management_model=MaskVersionManagementModel.BCU1
    )
    raw = SimpleNamespace(mask_versions=SimpleNamespace(mask_version=[mask]))
    master = cast(Any, SimpleNamespace(raw=raw))
    coupler = cast(
        Application, SimpleNamespace(program=SimpleNamespace(mask_version="MV-0912"))
    )
    security = DeviceSecurity(IndividualAddress("1.1.0"), bytes(16))
    assert _property_services(coupler, master, security)
    assert not _property_services(coupler, master, None)


def test_mask_authorize_levels_returns_feature_value() -> None:
    master = _master_with_features(
        _feature("MaxApduLength", 254), _feature("AuthorizeLevels", 4)
    )
    assert mask_authorize_levels(master, _MASK) == 4


def test_mask_authorize_levels_absent_feature_is_zero() -> None:
    master = _master_with_features(_feature("MaxApduLength", 254))
    assert mask_authorize_levels(master, _MASK) == 0


def test_mask_authorize_levels_without_master_is_zero() -> None:
    assert mask_authorize_levels(None, _MASK) == 0


def test_mask_authorize_levels_unknown_mask_is_zero() -> None:
    master = _master_with_features(_feature("AuthorizeLevels", 16))
    assert mask_authorize_levels(master, "MV-9999") == 0


def test_system_b_selection_uses_scope_and_second_application() -> None:
    from xknxeditor.download.scope import DownloadScope
    from xknxeditor.namespaces.intermediate.ld_ctrl_load_t import LdCtrlLoad

    from .test_group_communication import mask_fixture

    app, master = mask_fixture()
    # Put "all" first to ensure selection does not depend on template order.
    procedures = (
        master.mask_versions.mask_version[0]
        .hawk_configuration_data[0]
        .procedures.procedure
    )
    procedures[0], procedures[1] = procedures[1], procedures[0]
    full = resolve_download_controls(app, master)
    both = resolve_download_controls(app, master, has_application_program2=True)
    group = resolve_download_controls(
        app, master, scope=DownloadScope.GROUP_COMMUNICATION
    )
    parameters = resolve_download_controls(app, master, scope=DownloadScope.PARAMETERS)
    assert [c.lsm_idx for c in full if isinstance(c, LdCtrlLoad)] == [4, 3, 1, 2]
    assert [c.lsm_idx for c in both if isinstance(c, LdCtrlLoad)] == [5, 4, 3, 1, 2]
    assert [c.lsm_idx for c in group if isinstance(c, LdCtrlLoad)] == [3, 1, 2]
    assert [c.lsm_idx for c in parameters if isinstance(c, LdCtrlLoad)] == [4]


def test_procedure_selection_enforces_access() -> None:
    import pytest

    from xknxeditor.download.errors import UnsupportedProcedureError
    from xknxeditor.download.scope import DownloadScope

    from .test_group_communication import mask_fixture

    app, master = mask_fixture()
    with pytest.raises(UnsupportedProcedureError, match="access=local1"):
        resolve_download_controls(
            app,
            master,
            scope=DownloadScope.GROUP_COMMUNICATION,
            access=ResourceAccess.LOCAL1,
        )
    assert resolve_download_controls(app, master, access=ResourceAccess.LOCAL2)


def test_partial_selection_prefers_combined_over_full_fallback() -> None:
    from xknxeditor.download.scope import DownloadScope

    from .test_group_communication import mask_fixture

    app, master = mask_fixture()
    procedures = (
        master.mask_versions.mask_version[0]
        .hawk_configuration_data[0]
        .procedures.procedure
    )
    combined = next(p for p in procedures if p.procedure_sub_type.value == "par,grp")
    procedures[:] = [p for p in procedures if p.procedure_sub_type.value != "grp"]
    combined.choice = [LdCtrlConnect()]
    assert resolve_download_controls(
        app, master, scope=DownloadScope.GROUP_COMMUNICATION
    ) == [LdCtrlConnect(applies_to=LdCtrlProcType.ALL)]


def test_legacy_configuration_is_not_mixed_with_current_metadata() -> None:
    from copy import deepcopy

    from xknxeditor.download.scope import mask_object_types

    from .test_group_communication import MAPPING, mask_fixture

    app, master = mask_fixture()
    configurations = master.mask_versions.mask_version[0].hawk_configuration_data
    legacy = deepcopy(configurations[0])
    legacy.legacy_version = 1
    legacy.interface_objects.interface_object[3].object_type = 99
    legacy.procedures.procedure[0].choice = [LdCtrlConnect()]
    configurations.insert(0, legacy)
    assert mask_object_types(master, "MV-07B0") == MAPPING
    assert resolve_download_controls(app, master) != [LdCtrlConnect()]


def _coupler_master(mask: str = "MV-0912") -> MasterData:
    """A line coupler mask with the current configuration (the Router object's properties,
    access protection, an Unload procedure) and a legacy one (memory writes only)."""
    from xknxeditor.namespaces.intermediate.ld_ctrl_unload_t import LdCtrlUnload
    from xknxeditor.namespaces.intermediate.ld_ctrl_write_prop_t import LdCtrlWriteProp

    def procedure(kind: ProcedureType, *controls: object) -> object:
        return SimpleNamespace(
            procedure_type=kind,
            procedure_sub_type=LdCtrlProcType.ALL,
            access=[ResourceAccess.REMOTE],
            choice=list(controls),
        )

    current = SimpleNamespace(
        legacy_version=None,
        interface_objects=None,
        features=SimpleNamespace(feature=[_feature("AuthorizeLevels", 4)]),
        procedures=SimpleNamespace(
            procedure=[
                procedure(
                    ProcedureType.LOAD,
                    LdCtrlConnect(),
                    LdCtrlWriteProp(
                        obj_type=6, prop_id=52, verify=True, inline_data=b"\x77"
                    ),
                ),
                procedure(
                    ProcedureType.UNLOAD, LdCtrlConnect(), LdCtrlUnload(obj_type=6)
                ),
            ]
        ),
    )
    legacy = SimpleNamespace(
        legacy_version=1,
        interface_objects=None,
        features=SimpleNamespace(feature=[]),
        procedures=SimpleNamespace(
            procedure=[
                procedure(
                    ProcedureType.LOAD,
                    LdCtrlConnect(),
                    LdCtrlWriteMem(address=270, size=8, verify=True),
                )
            ]
        ),
    )
    return cast(
        "MasterData",
        SimpleNamespace(
            mask_versions=SimpleNamespace(
                mask_version=[
                    SimpleNamespace(id=mask, hawk_configuration_data=[current, legacy])
                ]
            )
        ),
    )


def _coupler_application(
    mask: str = "MV-0912", new_style: bool | None = None
) -> object:
    from xknxeditor.namespaces.intermediate.application_program_static_t_options import (
        ApplicationProgramStaticOptions,
    )

    options = (
        None
        if new_style is None
        else ApplicationProgramStaticOptions(
            line_coupler0912_new_programming_style=new_style
        )
    )
    return SimpleNamespace(
        load_procedure_style=LoadProcedureStyle.DEFAULT_PROCEDURE,
        load_procedures=LoadProcedures(load_procedure=[]),
        program=SimpleNamespace(
            mask_version=mask, static=SimpleNamespace(options=options)
        ),
    )


def _writes(controls: list[object]) -> list[str]:
    return [type(c).__name__ for c in controls if not isinstance(c, LdCtrlConnect)]


def test_a_coupler_program_of_the_older_style_takes_the_legacy_configuration() -> None:
    """A line coupler program on MV-0912 or MV-091A without
    LineCoupler0912NewProgrammingStyle is written into the coupler's memory by the mask's
    legacy configuration: the current one writes fixed octets to the Router object's
    properties and none of its parameters. A program of the newer style, and any other
    mask, keep the current configuration."""
    from xknxeditor.download.merge import legacy_configuration

    for mask in ("MV-0912", "MV-091A"):
        master = _coupler_master(mask)
        for new_style in (None, False):
            app = _coupler_application(mask, new_style)
            assert legacy_configuration(app)  # type: ignore[arg-type]
            controls = resolve_download_controls(app, master)  # type: ignore[arg-type]
            assert _writes(controls) == ["LdCtrlWriteMem"]
            # The legacy configuration has no Unload procedure: nothing to unload.
            assert (
                resolve_download_controls(
                    app,  # type: ignore[arg-type]
                    master,
                    procedure_type=ProcedureType.UNLOAD,
                )
                == []
            )
        app = _coupler_application(mask, new_style=True)
        assert not legacy_configuration(app)  # type: ignore[arg-type]
        controls = resolve_download_controls(app, master)  # type: ignore[arg-type]
        assert _writes(controls) == ["LdCtrlWriteProp"]
    other = _coupler_application("MV-0911")
    assert not legacy_configuration(other)  # type: ignore[arg-type]
    controls = resolve_download_controls(other, _coupler_master("MV-0911"))  # type: ignore[arg-type]
    assert _writes(controls) == ["LdCtrlWriteProp"]


def test_access_protection_comes_from_the_configuration_the_device_takes() -> None:
    """The current MV-0912 configuration authorizes, the legacy one (older couplers) does
    not; so does a download of a program of the older style."""
    from xknxeditor.download.download import (
        _authorize_levels,  # pyright: ignore[reportPrivateUsage]
    )

    master = _coupler_master()
    assert mask_authorize_levels(master, "MV-0912") == 4
    assert mask_authorize_levels(master, "MV-0912", legacy=True) == 0
    wrapper = cast("object", SimpleNamespace(raw=master))
    older = _coupler_application(new_style=False)
    newer = _coupler_application(new_style=True)
    assert _authorize_levels(older, wrapper, None) == 0  # type: ignore[arg-type]
    assert _authorize_levels(newer, wrapper, None) == 4  # type: ignore[arg-type]


def test_a_mask_without_a_legacy_configuration_keeps_its_current_one() -> None:
    from xknxeditor.download.scope import mask_configuration

    master = _master_with_features(_feature("AuthorizeLevels", 2))
    assert mask_authorize_levels(master, _MASK, legacy=True) == 2
    assert mask_configuration(master, _MASK, legacy=True) is mask_configuration(
        master, _MASK
    )
    assert mask_configuration(master, "MV-9999", legacy=True) is None


def test_the_bim_m112_mv_0700_objects_have_the_type_of_their_index() -> None:
    """The MV-0700 master data lists no interface objects: the indices up to 4 are their
    own type, so a partial download knows LSM 1 and 2 as the group tables. Other masks
    without interface objects have no types."""
    from xknxeditor.download.scope import (
        DownloadScope,
        control_in_scope,
        mask_object_types,
    )
    from xknxeditor.namespaces.intermediate.ld_ctrl_abs_segment_t import (
        LdCtrlAbsSegment,
    )

    types = mask_object_types(None, "MV-0700")
    assert types == {0: 0, 1: 1, 2: 2, 3: 3, 4: 4}
    assert mask_object_types(None, "MV-0701") == {}
    address_table = LdCtrlAbsSegment(
        lsm_idx=1,
        occurrence=0,
        seg_type=0,
        address=0x4000,
        size=183,
        access=0xFF,
        mem_type=3,
        seg_flags=0x80,
    )
    assert not control_in_scope(address_table, DownloadScope.PARAMETERS, types)
    assert control_in_scope(address_table, DownloadScope.GROUP_COMMUNICATION, types)


def test_a_mask_id_with_a_management_descriptor_resolves() -> None:
    from xknxeditor.download.scope import DownloadScope

    procedure = LoadProceduresLoadProcedure(choice=[LdCtrlRestart()])  # type: ignore[arg-type]
    app = SimpleNamespace(
        load_procedure_style=LoadProcedureStyle.PRODUCT_PROCEDURE,
        load_procedures=LoadProcedures(load_procedure=[procedure]),
        program=SimpleNamespace(mask_version="MV-0300-01000001000000000000"),
    )
    for scope in (DownloadScope.FULL, DownloadScope.PARAMETERS):
        controls = resolve_download_controls(app, None, scope=scope)  # type: ignore[arg-type]
        assert [type(c) for c in controls] == [LdCtrlRestart]


def test_the_object_table_lsm_is_only_loaded_where_the_mask_has_its_load_control() -> (
    None
):
    from xknxeditor.namespaces.intermediate.ld_ctrl_load_t import LdCtrlLoad
    from xknxeditor.namespaces.intermediate.ld_ctrl_task_segment_t import (
        LdCtrlTaskSegment,
    )

    def controls(mask: str) -> list[object]:
        procedure = LoadProceduresLoadProcedure(
            choice=[  # type: ignore[arg-type]
                LdCtrlLoad(lsm_idx=5),
                LdCtrlTaskSegment(lsm_idx=5, address=0x4324),
                LdCtrlLoad(lsm_idx=3),
                LdCtrlRestart(),
            ]
        )
        app = SimpleNamespace(
            load_procedure_style=LoadProcedureStyle.PRODUCT_PROCEDURE,
            load_procedures=LoadProcedures(load_procedure=[procedure]),
            program=SimpleNamespace(mask_version=mask),
        )
        return resolve_download_controls(app, None)  # type: ignore[arg-type]

    # A mask without a group object table load control is not told the table's address.
    assert [
        (type(c).__name__, getattr(c, "lsm_idx", None)) for c in controls("MV-0701")
    ] == [
        ("LdCtrlLoad", 3),
        ("LdCtrlRestart", None),
    ]
    assert len(controls("MV-07B0")) == 4


def test_a_download_plugin_without_load_procedure_is_named() -> None:
    import pytest

    from xknxeditor.download.errors import UnsupportedProcedureError

    def app(plugin: str | None) -> object:
        return SimpleNamespace(
            load_procedure_style=LoadProcedureStyle.DEFAULT_PROCEDURE,
            load_procedures=None,
            program=SimpleNamespace(
                mask_version="MV-0701",
                static=SimpleNamespace(
                    extension=SimpleNamespace(ets_download_plugin=plugin)
                ),
            ),
        )

    with pytest.raises(UnsupportedProcedureError, match="download plug-in"):
        resolve_download_controls(app("{CC18BBDF}"), None)  # type: ignore[arg-type]
    with pytest.raises(UnsupportedProcedureError, match="master data is required"):
        resolve_download_controls(app(None), None)  # type: ignore[arg-type]


def test_a_product_procedure_without_a_procedure_is_named() -> None:
    import pytest

    from xknxeditor.download.errors import UnsupportedProcedureError

    # Converted product data of M-0001 9086-01 (MV-0021): ProductProcedure, but no load
    # procedure in the product; the mask's own procedure is not taken for it.
    application = SimpleNamespace(
        load_procedure_style=LoadProcedureStyle.PRODUCT_PROCEDURE,
        load_procedures=None,
        program=SimpleNamespace(mask_version=_MASK, static=None),
    )
    master = _master_with_default(LdCtrlConnect(), LdCtrlRestart())
    with pytest.raises(
        UnsupportedProcedureError,
        match=r"^the product data has no load procedure for this application: "
        r"a device with it cannot be programmed$",
    ):
        resolve_download_controls(cast("object", application), master)  # type: ignore[arg-type]
    # An unload takes the mask's procedure, as for any application.
    unload = _master_with_unload(LdCtrlConnect(), LdCtrlRestart())
    controls = resolve_download_controls(
        cast("object", application),  # type: ignore[arg-type]
        unload,
        procedure_type=ProcedureType.UNLOAD,
    )
    assert [type(c).__name__ for c in controls] == ["LdCtrlConnect", "LdCtrlRestart"]


def test_unload_takes_the_procedure_for_both_programs_as_it_is() -> None:
    from xknxeditor.namespaces.intermediate.ld_ctrl_unload_t import LdCtrlUnload

    def procedure(sub_type: str, *controls: object) -> object:
        return SimpleNamespace(
            procedure_type=ProcedureType.UNLOAD,
            procedure_sub_type=SimpleNamespace(value=sub_type),
            access=[ResourceAccess.REMOTE],
            choice=list(controls),
        )

    master = _master_with_unload()
    configuration = master.mask_versions.mask_version[0].hawk_configuration_data[0]  # type: ignore[union-attr]
    configuration.procedures.procedure = [  # type: ignore[union-attr]
        procedure("ap1", LdCtrlConnect(), LdCtrlUnload(lsm_idx=4)),
        procedure(
            "all",
            LdCtrlConnect(),
            LdCtrlUnload(lsm_idx=5, applies_to=LdCtrlProcType.PAR),
            LdCtrlUnload(lsm_idx=4),
            LdCtrlMerge(merge_id=1),
        ),
    ]
    write = LdCtrlWriteMem(address=0x10, size=1, verify=False, inline_data=b"\x01")
    application = _application(LoadProcedureStyle.MERGED_PROCEDURE, _fragment(1, write))
    controls = resolve_download_controls(
        cast("object", application), master, procedure_type=ProcedureType.UNLOAD
    )  # type: ignore[arg-type]
    # The second program is unloaded too, whatever the controls' AppliesTo.
    assert [type(c).__name__ for c in controls] == [
        "LdCtrlConnect",
        "LdCtrlUnload",
        "LdCtrlUnload",
        "LdCtrlWriteMem",
    ]
    assert [getattr(c, "lsm_idx", None) for c in controls[1:3]] == [5, 4]


def test_a_merge_point_takes_its_fragment_whatever_it_applies_to() -> None:
    master = _master_with_default(
        LdCtrlConnect(), LdCtrlMerge(merge_id=2, applies_to=LdCtrlProcType.PAR)
    )
    write = LdCtrlWriteMem(address=0x10, size=1, verify=False, inline_data=b"\x01")
    application = _application(LoadProcedureStyle.MERGED_PROCEDURE, _fragment(2, write))
    controls = resolve_download_controls(cast("object", application), master)  # type: ignore[arg-type]
    assert [type(c).__name__ for c in controls] == ["LdCtrlConnect", "LdCtrlWriteMem"]
