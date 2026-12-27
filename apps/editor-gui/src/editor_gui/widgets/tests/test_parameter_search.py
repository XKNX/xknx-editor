"""A parameter edited while searching stays shown."""

from editor_gui.widgets.parameter_search import SearchHits
from xknxeditor.app.device import Device
from xknxeditor.prod.parser_v2.ui.parameter import NumberWidget, UiParameter


def test_an_edited_parameter_stays_until_the_search_or_the_device_changes() -> None:
    hits = SearchHits()
    device = Device(1, "Device", None, "1.1.1")
    edits: list[str] = []
    changed = UiParameter(
        ref_id="P-1", label="Delay", value="6", widget=NumberWidget(min=0, max=9)
    )
    assert hits.start(1, ("5",))
    assert not hits.matches(changed, ("5",))
    hits.keep_edited(lambda _device, _ref, value: edits.append(value))(
        device, "P-1", "6"
    )
    assert edits == ["6"]
    assert not hits.start(1, ("5",))
    assert hits.matches(changed, ("5",))
    assert hits.start(2, ("5",))
    assert hits.start(1, ("5",))
    assert not hits.matches(changed, ("5",))
