"""The initial texts of a product (``InitialValue``): a device added new stores them as its values,
a reset brings them back, and any other device gets nothing added."""

# pyright: reportPrivateUsage=false

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from xknxeditor.app.device import Device
from xknxeditor.app.plugins.project.service import ProjectService
from xknxeditor.app.plugins.project.service_mixins.parameter_reset import ResetRefusal
from xknxeditor.app.plugins.project.service_mixins.views import DeviceProduct
from xknxeditor.app.plugins.project.tests.parameter_reset_support import (
    APP,
    COPIED,
    FIRST,
    HIDDEN,
    SECOND,
    SECOND_ON,
    SOURCE,
    TEXT,
    add_device,
    device_of,
    modules_of,
    open_project,
    reset_application,
    rows_of,
    set_value,
    values_of,
)
from xknxeditor.prod.parser_v2.dynamic import DynamicUI
from xknxeditor.prod.parser_v2.ui.button import UiButton

_PARAMETER = 'Text="Text" Value="Lamp" />'
_REF = f'<ParameterRef Id="{TEXT}" RefId="{APP}_P-4" />'
_MODE_REF = f'<ParameterRef Id="{APP}_MD-1_P-1_R-1" RefId="{APP}_MD-1_P-1" />'
_MODE = 'Text="Mode" Value="0" />'
_MODE_SHOWN = f'<ParameterRefRef RefId="{APP}_MD-1_P-1_R-1" />'
_SHOWN = f'<ParameterRefRef RefId="{TEXT}" />'
_MODULE_TEXT = "P-2_R-2"
_END = "</ApplicationPrograms>"
_MEMORY = f"{APP}_RS-04-00000"


def _parameter(value: str, initial: str, more: str = "") -> tuple[str, str]:
    """The text parameter with these values."""
    return (
        _PARAMETER,
        f'Text="Text" Value="{value}" InitialValue="{initial}" {more}/>',
    )


def _ref(attributes: str) -> tuple[str, str]:
    return _REF, _REF.replace(" />", f" {attributes} />")


def _german(element: str, **texts: str) -> tuple[str, str]:
    translations = "".join(
        f'<Translation AttributeName="{name}" Text="{text}" />'
        for name, text in texts.items()
    )
    return (
        _END,
        f'{_END}<Languages><Language Identifier="de-DE"><TranslationUnit RefId="{APP}">'
        f'<TranslationElement RefId="{element}">{translations}</TranslationElement>'
        "</TranslationUnit></Language></Languages>",
    )


_INITIAL = _parameter("", "Temperature")
_TRANSLATED = _german(f"{APP}_P-4", InitialValue="Temperatur")
# A text in each channel.
_IN_MODULE = (
    (
        _MODE,
        f'{_MODE}<Parameter Id="{APP}_MD-1_P-2" Name="Caption" ParameterType="{APP}_PT-T" '
        'Text="Caption" Value="" InitialValue="Channel" />',
    ),
    (
        _MODE_REF,
        f'{_MODE_REF}<ParameterRef Id="{APP}_MD-1_{_MODULE_TEXT}" RefId="{APP}_MD-1_P-2" />',
    ),
    (
        _MODE_SHOWN,
        f'{_MODE_SHOWN}<ParameterRefRef RefId="{APP}_MD-1_{_MODULE_TEXT}" />',
    ),
)


@pytest.fixture
def project(tmp_path: Path) -> Iterator[ProjectService]:
    service = open_project(tmp_path)
    yield service
    service.close()


def _stored(project: ProjectService, node_id: int) -> dict[str, str]:
    assert project.pid is not None
    row = project._svc.device_row(project.pid, node_id)
    assert row is not None
    return {parameter.ref_id: parameter.value for parameter in row.parameters}


@pytest.mark.parametrize(
    ("language", "text"), [(None, "Temperature"), ("de-DE", "Temperatur")]
)
def test_a_new_device_stores_its_initial_text(
    project: ProjectService, language: str | None, text: str
) -> None:
    app = reset_application(_INITIAL, _TRANSLATED, language=language)
    cursor = project.cursor
    node_id = add_device(project, app)
    assert _stored(project, node_id) == {TEXT: text}
    assert values_of(project, node_id)[TEXT] == text
    assert project.cursor == cursor + 1
    assert project.undo()
    assert project.find_device_by_node_id(node_id) is None
    assert project.redo()
    assert _stored(project, node_id) == {TEXT: text}


def test_each_of_several_equal_devices_has_it(project: ProjectService) -> None:
    app = reset_application(_INITIAL)
    added = project.add_same_devices(
        3,
        str,
        product_ref_id="P-1",
        hardware2program_ref_id="HP-1",
        app=app,
        product=DeviceProduct(),
    )
    assert len(added.node_ids) == 3
    for node_id in added.node_ids:
        assert _stored(project, node_id) == {TEXT: "Temperature"}


@pytest.mark.parametrize(
    ("changes", "text"),
    [
        ((_INITIAL, _ref('InitialValue="Humidity"')), "Humidity"),
        # The initial text of the parameter goes before the value of the reference too.
        ((_INITIAL, _ref('Value="Time"')), "Temperature"),
        ((_ref('Value="Time" InitialValue="Humidity"'),), "Humidity"),
        # An empty one says nothing.
        ((_INITIAL, _ref('InitialValue=""')), "Temperature"),
    ],
)
def test_which_text_goes_first(
    project: ProjectService, changes: tuple[tuple[str, str], ...], text: str
) -> None:
    node_id = add_device(project, reset_application(*changes))
    assert _stored(project, node_id) == {TEXT: text}


def test_the_default_is_compared_after_translation(project: ProjectService) -> None:
    changes = (_parameter("Temperature", "Temperature"), _TRANSLATED)
    plain = add_device(project, reset_application(*changes))
    assert _stored(project, plain) == {}
    german = add_device(project, reset_application(*changes, language="de-DE"))
    assert _stored(project, german) == {TEXT: "Temperatur"}


@pytest.mark.parametrize(
    "change",
    [
        _parameter("Lamp", "Lamp"),
        _parameter("", "{{Name}}"),
        _parameter("", "Lamp {{0:one}}"),
        _parameter("Lamp", ""),
    ],
)
def test_texts_that_are_not_stored(
    project: ProjectService, change: tuple[str, str]
) -> None:
    node_id = add_device(project, reset_application(change))
    assert _stored(project, node_id) == {}


def test_only_texts_are_taken(project: ProjectService) -> None:
    number = 'Text="Hidden" Value="6" />'
    app = reset_application((number, 'Text="Hidden" Value="6" InitialValue="7" />'))
    node_id = add_device(project, app)
    assert _stored(project, node_id) == {}
    assert values_of(project, node_id)[HIDDEN] == "6"


def test_a_hidden_text_has_it_too(project: ProjectService) -> None:
    node_id = add_device(project, reset_application(_INITIAL, (_SHOWN, "")))
    assert _stored(project, node_id) == {TEXT: "Temperature"}


def test_the_modules_of_a_new_device_have_theirs(project: ProjectService) -> None:
    app = reset_application(*_IN_MODULE)
    node_id = add_device(project, app)
    assert modules_of(project, node_id) == [(FIRST, f"{APP}_MD-1")]
    assert _stored(project, node_id) == {f"{FIRST}_{_MODULE_TEXT}": "Channel"}
    assert values_of(project, node_id)[f"{FIRST}_{_MODULE_TEXT}"] == "Channel"
    assert project.parameter_reset(node_id).refusal is ResetRefusal.UNCHANGED

    # One that appears later has none, and a reset takes it away with the module.
    set_value(project, node_id, SECOND_ON, "1")
    assert values_of(project, node_id)[f"{SECOND}_{_MODULE_TEXT}"] == ""
    set_value(project, node_id, f"{FIRST}_{_MODULE_TEXT}", "Kitchen")
    assert project.reset_parameters(node_id) is not None
    assert _stored(project, node_id) == {f"{FIRST}_{_MODULE_TEXT}": "Channel"}


def _buttons(device: Device) -> list[str]:
    found: list[str] = []

    def walk(nodes: object) -> None:
        if isinstance(nodes, UiButton):
            found.append(nodes.text)
        elif isinstance(nodes, list | tuple):
            for node in nodes:  # pyright: ignore[reportUnknownVariableType]
                walk(node)
        else:
            walk(getattr(nodes, "children", ()))

    walk(device.get_ui())
    return found


def test_a_button_takes_its_caption_from_a_read_only_text(
    project: ProjectService,
) -> None:
    app = reset_application(
        _parameter("", "Start", 'Access="Read" '),
        (
            _SHOWN,
            f'{_SHOWN}<Button Id="{APP}_B-1" Text="{{{{0:None}}}}" '
            f'TextParameterRefId="{TEXT}" EventHandler="nothing" />',
        ),
    )
    node_id = add_device(project, app)
    assert _stored(project, node_id) == {TEXT: "Start"}
    assert _buttons(device_of(project, node_id)) == ["Start"]


def test_another_product_language_keeps_the_text(project: ProjectService) -> None:
    changes = (_INITIAL, _TRANSLATED)
    node_id = add_device(project, reset_application(*changes, language="de-DE"))
    project._app_cache["HP-1"] = reset_application(*changes)
    project._refresh_device(node_id)
    assert values_of(project, node_id)[TEXT] == "Temperatur"


def test_a_reset_brings_the_text_back(project: ProjectService) -> None:
    node_id = add_device(project, reset_application(_INITIAL))
    assert project.parameter_reset(node_id).refusal is ResetRefusal.UNCHANGED
    set_value(project, node_id, TEXT, "Kitchen")
    before = rows_of(project, node_id)

    reset = project.reset_parameters(node_id)

    assert reset is not None
    assert (reset.parameters, reset.texts) == (1, 1)
    assert _stored(project, node_id) == {TEXT: "Temperature"}
    assert project.parameter_reset(node_id).refusal is ResetRefusal.UNCHANGED
    assert project.undo()
    assert rows_of(project, node_id) == before


def test_a_text_the_application_writes_is_left_to_it(project: ProjectService) -> None:
    """The Assign copies the source, here a text as well, into a text with an initial one."""

    def text(number: int, name: str, value: str, initial: str) -> tuple[str, str]:
        head = f'Id="{APP}_P-{number}" Name="{name}" ParameterType="{APP}_PT-'
        rest = f'Text="{name}" Value="{value}"'
        return (
            f'{head}N" {rest} />',
            f'{head}T" {rest} InitialValue="{initial}" />',
        )

    app = reset_application(
        text(2, "Source", "1", "Hall"), text(10, "Copied", "0", "Unused")
    )
    node_id = add_device(project, app)
    assert _stored(project, node_id) == {SOURCE: "Hall"}
    assert values_of(project, node_id)[COPIED] == "Hall"
    assert project.parameter_reset(node_id).refusal is ResetRefusal.UNCHANGED


@pytest.mark.parametrize("stored", [[], [(SOURCE, "5")]])
def test_a_device_with_its_own_parameters_gets_nothing_added(
    project: ProjectService, stored: list[tuple[str, str]]
) -> None:
    app = reset_application(_INITIAL)
    node_id = project.add_device("P-1", "HP-1", "Read", app, parameters=stored)
    assert node_id is not None
    assert _stored(project, node_id) == dict(stored)
    assert values_of(project, node_id)[TEXT] == ""

    # Copied with its parameters it stays so, without them the copy is a new device.
    (copy,) = project.clone_device(node_id)
    assert _stored(project, copy) == dict(stored)
    (new,) = project.clone_device(node_id, include_params=False)
    assert _stored(project, new) == {TEXT: "Temperature"}


@pytest.mark.parametrize("changes", [(), (_parameter("Lamp", "Lamp"),)])
def test_without_initial_texts_it_is_evaluated_once(
    project: ProjectService,
    monkeypatch: pytest.MonkeyPatch,
    changes: tuple[tuple[str, str], ...],
) -> None:
    app = reset_application(*changes)
    built: list[object] = []
    build = DynamicUI._build_ui

    def counted(self: DynamicUI, *, capture_active: bool) -> None:
        built.append(self)
        build(self, capture_active=capture_active)

    monkeypatch.setattr(DynamicUI, "_build_ui", counted)
    add_device(project, app)
    assert len(built) == 1


def _union(number_shown: bool) -> tuple[tuple[str, str], ...]:
    """A number of two octets and a text over the same memory, one of them shown."""
    number, text = f"{APP}_UP-21", f"{APP}_UP-22"
    shown = f"{number}_R-21" if number_shown else f"{text}_R-22"
    return (
        (
            "<ParameterTypes>",
            f'<Code><RelativeSegment Id="{_MEMORY}" Name="M" Offset="0" Size="20" '
            'LoadStateMachine="4" /></Code><ParameterTypes>',
        ),
        (
            "</Parameters>\n            <ParameterRefs>",
            f'<Union SizeInBit="160"><Memory CodeSegment="{_MEMORY}" Offset="0" BitOffset="0" />'
            f'<Parameter Id="{number}" Name="Number" ParameterType="{APP}_PT-N" Text="Number" '
            'Value="513" Offset="0" BitOffset="0" DefaultUnionParameter="true" />'
            f'<Parameter Id="{text}" Name="Caption" ParameterType="{APP}_PT-T" Text="Caption" '
            'Value="" InitialValue="Temperature" Offset="0" BitOffset="0" /></Union>'
            f'</Parameters><ParameterRefs><ParameterRef Id="{number}_R-21" RefId="{number}" />'
            f'<ParameterRef Id="{text}_R-22" RefId="{text}" />',
        ),
        (_SHOWN, f'{_SHOWN}<ParameterRefRef RefId="{shown}" />'),
    )


@pytest.mark.parametrize("number_shown", [True, False])
def test_a_hidden_text_leaves_the_memory_it_shares_alone(
    project: ProjectService, number_shown: bool
) -> None:
    node_id = add_device(project, reset_application(*_union(number_shown)))
    memory = device_of(project, node_id).encode_to_memory()[_MEMORY]
    expected = bytes([2, 1]) if number_shown else b"Temperature"
    assert memory == expected.ljust(20, b"\0")
