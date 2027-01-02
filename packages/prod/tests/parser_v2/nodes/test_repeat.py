# pyright: reportPrivateUsage=false
from types import SimpleNamespace

import pytest

from xknxeditor.namespaces.intermediate import Module, Repeat
from xknxeditor.prod.application import parse_application_xml
from xknxeditor.prod.parser_v2.context import EvalCapture
from xknxeditor.prod.parser_v2.dynamic import DynamicUI
from xknxeditor.prod.parser_v2.encode import _placed_modules
from xknxeditor.prod.parser_v2.nodes import DynamicNode, EvalContext, GlobalState
from xknxeditor.prod.parser_v2.nodes.repeat import RepeatNode
from xknxeditor.prod.parser_v2.ui import UiNode
from xknxeditor.prod.parser_v2.ui.separator import UiSeparator

_BASE = "M-0008_A-7072-21-5CC3-O000A"
_PARAM_REF = f"{_BASE}_P-1_R-1"
_REPEAT_ID = f"{_BASE}_X-1"


def _repeat(
    count: int = 0,
    param_ref_id: str | None = None,
    children: list[DynamicNode | None] | None = None,
) -> RepeatNode:
    return RepeatNode(
        Repeat(id=_REPEAT_ID, name="", count=count, parameter_ref_id=param_ref_id),
        children or [],
    )


class UiLeaf(DynamicNode):
    """Stub leaf that returns one UiSeparator so we can count iterations."""

    def eval(self, ctx: EvalContext) -> list[UiNode]:
        return [UiSeparator(id="item", text=None)]


class IndexCapture(DynamicNode):
    """Records the repeat_idx of each eval() call."""

    def __init__(self) -> None:
        self.seen: list[int] = []

    def eval(self, ctx: EvalContext) -> list[UiNode]:
        self.seen.append(ctx._repeat_idx)
        return []


class TestCount:
    def test_static_count_returned_directly(self):
        node = _repeat(count=3)
        assert node._count(EvalContext(GlobalState())) == 3

    def test_zero_count_with_no_param_returns_zero(self):
        node = _repeat(count=0)
        assert node._count(EvalContext(GlobalState())) == 0

    def test_dynamic_count_read_from_state(self):
        node = _repeat(count=0, param_ref_id=_PARAM_REF)
        assert node._count(EvalContext(GlobalState({_PARAM_REF: "5"}))) == 5

    def test_dynamic_count_missing_param_returns_zero(self):
        node = _repeat(count=0, param_ref_id=_PARAM_REF)
        assert node._count(EvalContext(GlobalState())) == 0

    def test_dynamic_count_non_integer_value_returns_zero(self):
        node = _repeat(count=0, param_ref_id=_PARAM_REF)
        assert node._count(EvalContext(GlobalState({_PARAM_REF: "off"}))) == 0

    def test_static_count_takes_precedence_over_param(self):
        node = _repeat(count=2, param_ref_id=_PARAM_REF)
        assert node._count(EvalContext(GlobalState({_PARAM_REF: "99"}))) == 2


class TestEval:
    def test_zero_count_returns_empty(self):
        assert (
            _repeat(count=0, children=[UiLeaf()]).eval(EvalContext(GlobalState())) == []
        )

    def test_repeated_n_times(self):
        result = _repeat(count=3, children=[UiLeaf()]).eval(EvalContext(GlobalState()))
        assert len(result) == 3

    def test_none_children_filtered(self):
        result = _repeat(count=2, children=[None, UiLeaf(), None]).eval(
            EvalContext(GlobalState())
        )
        assert len(result) == 2

    def test_multiple_children_all_included_per_iteration(self):
        result = _repeat(count=2, children=[UiLeaf(), UiLeaf()]).eval(
            EvalContext(GlobalState())
        )
        assert len(result) == 4

    def test_dynamic_count_drives_iterations(self):
        state = GlobalState({_PARAM_REF: "4"})
        result = _repeat(count=0, param_ref_id=_PARAM_REF, children=[UiLeaf()]).eval(
            EvalContext(state)
        )
        assert len(result) == 4

    def test_indices_start_at_one(self):
        capture = IndexCapture()
        _repeat(count=3, children=[capture]).eval(EvalContext(GlobalState()))
        assert capture.seen == [1, 2, 3]

    def test_each_iteration_gets_own_repeat_ctx(self):
        capture = IndexCapture()
        _repeat(count=4, children=[capture]).eval(EvalContext(GlobalState()))
        assert capture.seen == [1, 2, 3, 4]


class ObjectLeaf(DynamicNode):
    """Emits one group object, as a ComObjectRefRef does."""

    def eval(self, ctx: EvalContext) -> list[UiNode]:
        if ctx.capture is not None:
            ctx.capture.record_object("O-1")
        return []


class TestGate:
    def _chains(self, node: RepeatNode) -> list[tuple[str, ...]]:
        capture = EvalCapture()
        node.eval(EvalContext(GlobalState({_PARAM_REF: "1"}), capture=capture))
        return capture.chains["O-1"]

    def test_a_fixed_count_has_no_gate(self) -> None:
        node = _repeat(count=2, param_ref_id=_PARAM_REF, children=[ObjectLeaf()])
        assert self._chains(node) == [(), ()]

    def test_the_parameter_of_the_count_is_the_gate(self) -> None:
        node = _repeat(count=0, param_ref_id=_PARAM_REF, children=[ObjectLeaf()])
        assert self._chains(node) == [(_PARAM_REF,)]


_APP = "M-00FA_A-0013-01-0000"
_NUMBER = f"{_APP}_P-1_R-1"
_SHOW = f"{_APP}_P-2_R-2"
_OBJECT = f"{_APP}_O-1_R-1"


def _device(count: str) -> DynamicUI:
    """A Repeat with ``P-1``, which is only shown while ``P-2`` is 1, around a group object."""
    xml = f"""<KNX xmlns="http://knx.org/xml/project/20" CreatedBy="test" ToolVersion="1">
<ManufacturerData><Manufacturer RefId="M-00FA"><ApplicationPrograms>
<ApplicationProgram Id="{_APP}" ApplicationNumber="19" ApplicationVersion="1"
    ProgramType="ApplicationProgram" MaskVersion="MV-07B0" Name="Repeat"
    LoadProcedureStyle="MergedProcedure" PeiType="0" DefaultLanguage="en-US"
    DynamicTableManagement="false" Linkable="false" MinEtsVersion="5.0">
<Static>
<ParameterTypes><ParameterType Id="{_APP}_PT-N" Name="N">
<TypeNumber SizeInBit="8" Type="unsignedInt" minInclusive="0" maxInclusive="9" /></ParameterType></ParameterTypes>
<Parameters>
<Parameter Id="{_APP}_P-1" Name="Number" ParameterType="{_APP}_PT-N" Text="Number" Value="1" />
<Parameter Id="{_APP}_P-2" Name="Show" ParameterType="{_APP}_PT-N" Text="Show" Value="0" />
</Parameters>
<ParameterRefs>
<ParameterRef Id="{_NUMBER}" RefId="{_APP}_P-1" />
<ParameterRef Id="{_SHOW}" RefId="{_APP}_P-2" />
</ParameterRefs>
<ComObjectTable><ComObject Id="{_APP}_O-1" Name="Lamp" Text="Lamp" Number="1" FunctionText="Switch"
    ObjectSize="1 Bit" ReadFlag="Disabled" WriteFlag="Enabled" CommunicationFlag="Enabled"
    TransmitFlag="Disabled" UpdateFlag="Disabled" ReadOnInitFlag="Disabled" /></ComObjectTable>
<ComObjectRefs><ComObjectRef Id="{_OBJECT}" RefId="{_APP}_O-1" /></ComObjectRefs>
</Static>
<Dynamic><ChannelIndependentBlock><ParameterBlock Id="{_APP}_PB-1" Text="General">
<ParameterRefRef RefId="{_SHOW}" />
<choose ParamRefId="{_SHOW}"><when test="1"><ParameterRefRef RefId="{_NUMBER}" /></when></choose>
<Repeat Id="{_APP}_X-1" Name="Lamps" {count} ParameterRefId="{_NUMBER}">
<choose ParamRefId="{_SHOW}"><when test="&gt;=0"><ComObjectRefRef RefId="{_OBJECT}" /></when></choose></Repeat>
</ParameterBlock></ChannelIndependentBlock></Dynamic>
</ApplicationProgram></ApplicationPrograms></Manufacturer></ManufacturerData></KNX>"""
    return DynamicUI(parse_application_xml(xml.encode(), "M-00FA")[0].program)


def test_the_objects_of_a_fixed_count_do_not_depend_on_its_parameter() -> None:
    ui = _device('Count="1"')
    assert ui.active_parameter_driven_com_object_ref_ids() == {_OBJECT}
    assert ui.parameters_controlling(_OBJECT) == [_SHOW]


def test_the_objects_of_a_counted_repeat_need_its_parameter() -> None:
    ui = _device("")
    assert ui.active_parameter_driven_com_object_ref_ids() == set()
    ui.edit_parameter(_SHOW, "1")
    assert ui.active_parameter_driven_com_object_ref_ids() == {_OBJECT}
    assert ui.parameters_controlling(_OBJECT) == [_NUMBER, _SHOW]


@pytest.mark.parametrize(
    ("count", "parameter", "depends"),
    [(2, _PARAM_REF, False), (2, None, False), (0, _PARAM_REF, True)],
)
def test_modules_of_a_fixed_count_are_always_placed(
    count: int, parameter: str | None, depends: bool
) -> None:
    module = Module(id="MD-1_M-1", ref_id="MD-1")
    repeat = Repeat(
        id=_REPEAT_ID,
        name="",
        count=count,
        parameter_ref_id=parameter,
        choice=[module],
    )
    assert list(_placed_modules(SimpleNamespace(choice=[repeat]))) == [
        (module, depends)
    ]
