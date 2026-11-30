import pytest

from xknxeditor.namespaces.intermediate import ParameterRefRef, ParameterType
from xknxeditor.namespaces.intermediate.parameter_base_t import ParameterBase
from xknxeditor.namespaces.intermediate.parameter_ref_t import ParameterRef
from xknxeditor.prod.parser_v2.dynamic import DynamicNode
from xknxeditor.prod.parser_v2.nodes import EvalContext, GlobalState
from xknxeditor.prod.parser_v2.nodes import parameter_ref_ref as parameter_node


def test_evaluation_nodes_have_no_instance_dict() -> None:
    classes = [DynamicNode]
    while classes:
        cls = classes.pop()
        classes.extend(cls.__subclasses__())
        if cls.__module__.startswith("xknxeditor.prod.parser_v2."):
            assert cls.__dictoffset__ == 0, cls


def test_parameter_memo_is_lazy_and_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(parameter_node, "_MADE", 2)
    node = parameter_node.ParameterRefRefNode(
        ParameterRefRef(ref_id="R"),
        ParameterRef(id="R", ref_id="P"),
        ParameterBase(id="P", name="P", parameter_type="T", text="Value", value="0"),
        ParameterType(id="T", name="T"),
    )
    assert node._widgets is None
    assert node._made is node._made_before is None
    node.eval(EvalContext(GlobalState()))
    assert node._widgets is not None
    assert node._made is node._made_before is None

    def evaluate(value: str):
        (parameter,) = node.eval(EvalContext(GlobalState({"R": value}), handed=set()))
        assert node._made is not None and len(node._made) <= 2
        assert node._made_before is None or len(node._made_before) <= 2
        return parameter

    first, second = evaluate("1"), evaluate("2")
    assert node._made_before is None
    evaluate("3")
    assert node._made_before is not None
    assert evaluate("1") is first
    evaluate("4")
    assert evaluate("2") is not second

    ctx = EvalContext(GlobalState({"R": "1"}), handed=set())
    assert node.eval(ctx)[0] is not node.eval(ctx)[0]
