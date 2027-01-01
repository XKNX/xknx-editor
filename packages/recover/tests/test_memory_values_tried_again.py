"""The values tried for the memory in a round of the inference are taken again in the next
round where only another module instance's values differ: the result is the one each value
evaluated anew gives. The rounds here take one value each, as a round does where the values
of other instances doing as well do not fit together."""

from __future__ import annotations

from collections.abc import Iterator, Mapping

import pytest

import xknxeditor.recover.parameters as parameters
from packages.recover.tests.memory_values_tried_again_support import (
    _GENERAL,
    _MD,
    _SEGMENTS,
    _XML,
    _high,
    _kind,
    _low,
)
from xknxeditor.prod.application import Application, parse_application_xml
from xknxeditor.prod.parser_v2.dynamic import DynamicUI
from xknxeditor.recover.parameters import recover_parameters

# Channels 1 to 3 hold a value of the high member, channel 4 one of the low member; each
# channel holds its delay after it.


@pytest.fixture(scope="module")
def application() -> Application:
    return parse_application_xml(_XML.encode(), "M-00FA")[0]


@pytest.fixture
def one_by_one(monkeypatch: pytest.MonkeyPatch) -> None:
    """From now on a round of the memory inference takes its best value alone."""

    def best_alone(*args: object, **_kw: object) -> object:
        return args[6]

    monkeypatch.setattr(parameters, "_with_alike_values", best_alone)


@pytest.fixture
def alone(monkeypatch: pytest.MonkeyPatch) -> None:
    """From now on each value tried for the memory is evaluated in a UI of its own, none
    together with values of other instances (see _tried_together)."""
    monkeypatch.setattr(
        parameters,
        "_tried_together",
        lambda *_args, **_kwargs: None,  # pyright: ignore[reportUnknownLambdaType]
    )


@pytest.fixture
def taken_again(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """The module instances whose evaluation of a value is taken again from now on."""
    seen: list[str] = []
    decode = DynamicUI.decode_parameters_with_instance

    def recorded(
        self: DynamicUI,
        segments: object,
        properties: object,
        instance_id: str,
        other: DynamicUI,
    ) -> object:
        seen.append(instance_id)
        return decode(self, segments, properties, instance_id, other)  # pyright: ignore[reportArgumentType]

    monkeypatch.setattr(DynamicUI, "decode_parameters_with_instance", recorded)
    yield seen


def _anew(monkeypatch: pytest.MonkeyPatch) -> None:
    """From now on every value tried for the memory is evaluated anew."""
    infer = parameters._infer_from_memory  # pyright: ignore[reportPrivateUsage]

    def without(*args: object, **kw: object) -> object:
        kw.pop("evaluated", None)
        return infer(*args[:9], **kw)  # pyright: ignore[reportArgumentType, reportCallIssue]

    monkeypatch.setattr(parameters, "_infer_from_memory", without)


def _rounds(application: Application) -> tuple[object, ...]:
    values, unknown = parameters._decode(  # pyright: ignore[reportPrivateUsage]
        application, _SEGMENTS, None, None, {}, fixed={}
    )
    return parameters._infer_rounds(  # pyright: ignore[reportPrivateUsage]
        application,
        _SEGMENTS,
        None,
        None,
        set(),
        {},
        {},
        set(),
        None,
        values,
        unknown,
        {},
    )


@pytest.mark.usefixtures("one_by_one", "alone")
def test_the_inference_takes_a_value_tried_before_again(
    application: Application, taken_again: list[str]
) -> None:
    values, _unknown, inferred = _rounds(application)  # type: ignore[misc]

    # A round takes the kind of one channel. The next takes the values of the channels left
    # tried before again, as only the values of the channel taken differ: those of channels 2
    # to 4 in the second round, that of channel 3 (which leaves nothing to do) in the third.
    assert inferred == {_kind(1): "1", _kind(2): "1", _kind(3): "1"}
    assert [values[_high(n)] for n in (1, 2, 3)] == ["42"] * 3  # type: ignore[index]
    assert values[_low(4)] == "5"  # type: ignore[index]
    assert taken_again == [f"{_MD}_M-{n}_MI-1" for n in (2, 3, 4, 3)]


@pytest.mark.usefixtures("one_by_one")
def test_the_inference_ends_as_with_every_value_evaluated_anew(
    application: Application, taken_again: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    again = _rounds(application)
    assert taken_again
    _anew(monkeypatch)
    taken_again.clear()

    assert _rounds(application) == again
    assert not taken_again


def test_a_search_ends_as_with_every_value_evaluated_anew(
    application: Application, monkeypatch: pytest.MonkeyPatch
) -> None:
    recovered = recover_parameters(application, _SEGMENTS)
    _anew(monkeypatch)

    assert recover_parameters(application, _SEGMENTS) == recovered
    assert recovered.values[_kind(1)] == "1"
    assert recovered.values[_kind(3)] == "1"
    assert recovered.values.get(_kind(4), "0") == "0"


@pytest.mark.usefixtures("one_by_one", "alone")
def test_a_value_is_evaluated_anew_once_the_application_scope_differs(
    application: Application, taken_again: list[str]
) -> None:
    values, unknown = parameters._decode(  # pyright: ignore[reportPrivateUsage]
        application, _SEGMENTS, None, None, {}, fixed={}
    )
    evaluated: dict[tuple[str, str], parameters._Evaluated] = {}  # pyright: ignore[reportPrivateUsage]
    first = parameters._infer_from_memory(  # pyright: ignore[reportPrivateUsage]
        application, _SEGMENTS, None, None, values, unknown, set(), {}, None, evaluated
    )
    assert first == {_kind(1): "1"}
    assert (_kind(2), "1") in evaluated
    # Another value of the application's own setting: what was tried is dropped, nothing
    # taken again.
    other = {**values, _GENERAL: "2"}
    again = parameters._infer_from_memory(  # pyright: ignore[reportPrivateUsage]
        application, _SEGMENTS, None, None, other, unknown, set(), {}, None, evaluated
    )
    assert again == first
    assert not taken_again
    assert all(entry.shared[_GENERAL] == "2" for entry in evaluated.values())


@pytest.mark.usefixtures("one_by_one", "alone")
def test_an_inference_takes_the_values_one_before_tried_alike(
    application: Application, taken_again: list[str]
) -> None:
    # Within a search, an inference after another (a correction tried) starts with values
    # tried before with the same values of the application's scope: each is taken again, and
    # the inference ends as the first did.
    values, unknown = parameters._decode(  # pyright: ignore[reportPrivateUsage]
        application, _SEGMENTS, None, None, {}, fixed={}
    )
    previous = getattr(parameters._SEARCH, "cache", None)  # pyright: ignore[reportPrivateUsage]
    parameters._SEARCH.cache = parameters._SearchCache(application)  # pyright: ignore[reportPrivateUsage]
    try:
        first = parameters._infer_from_memory(  # pyright: ignore[reportPrivateUsage]
            application, _SEGMENTS, None, None, values, unknown, set(), {}, None, {}
        )
        assert not taken_again
        again = parameters._infer_from_memory(  # pyright: ignore[reportPrivateUsage]
            application, _SEGMENTS, None, None, values, unknown, set(), {}, None, {}
        )
        assert again == first == {_kind(1): "1"}
        assert taken_again
        # Another value of the application's own setting: nothing is taken again.
        taken_again.clear()
        other = {**values, _GENERAL: "2"}
        parameters._infer_from_memory(  # pyright: ignore[reportPrivateUsage]
            application, _SEGMENTS, None, None, other, unknown, set(), {}, None, {}
        )
        assert not taken_again
    finally:
        parameters._SEARCH.cache = previous  # pyright: ignore[reportPrivateUsage]


def test_the_values_tried_kept_are_the_last_used(application: Application) -> None:
    cache = parameters._SearchCache(application)  # pyright: ignore[reportPrivateUsage]
    entry = parameters._Evaluated(frozenset(), {}, {}, application.dynamic_ui())  # pyright: ignore[reportPrivateUsage, reportArgumentType]
    cache.keep_memory_trial(("first",), entry)
    assert cache.memory_trial(("first",)) is entry
    for n in range(cache.MEMORY_TRIALS - 1):
        cache.keep_memory_trial((n,), entry)
    # The first one was used last but one: the next one pushes out the oldest other.
    assert cache.memory_trial(("first",)) is entry
    cache.keep_memory_trial(("last",), entry)
    assert cache.memory_trial((0,)) is None
    assert cache.memory_trial(("first",)) is entry
    assert len(cache.memory_trials) == cache.MEMORY_TRIALS


@pytest.fixture
def seeded(monkeypatch: pytest.MonkeyPatch) -> list[Mapping[str, str]]:
    """The values each UI is seeded with from now on."""
    found: list[Mapping[str, str]] = []
    seed = parameters._seeded  # pyright: ignore[reportPrivateUsage]

    def recorded(
        application: Application,
        values: Mapping[str, str],
        project_code_page: str | None,
        **kw: object,
    ) -> DynamicUI | None:
        found.append(values)
        return seed(application, values, project_code_page, **kw)  # pyright: ignore[reportArgumentType]

    monkeypatch.setattr(parameters, "_seeded", recorded)
    return found


def _first_inference(
    application: Application, evaluated: dict[tuple[str, str], object]
) -> object:
    values, unknown = parameters._decode(  # pyright: ignore[reportPrivateUsage]
        application, _SEGMENTS, None, None, {}, fixed={}
    )
    return parameters._infer_from_memory(  # pyright: ignore[reportPrivateUsage]
        application,
        _SEGMENTS,
        None,
        None,
        values,
        unknown,
        set(),
        {},
        None,
        evaluated,  # pyright: ignore[reportArgumentType]
    )


@pytest.mark.usefixtures("one_by_one")
def test_values_of_several_instances_are_tried_in_one_ui(
    application: Application,
    seeded: list[Mapping[str, str]],
    taken_again: list[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The kind of each channel is tried: in one UI with each other channel's kind.
    together: dict[tuple[str, str], object] = {}
    first = _first_inference(application, together)
    tried = [values for values in seeded if _kind(1) in values or _kind(2) in values]
    assert any(
        all(values.get(_kind(n)) == "1" for n in (1, 2, 3, 4)) for values in tried
    )
    assert taken_again
    # Each value of it is what it is tried alone.
    monkeypatch.setattr(
        parameters,
        "_tried_together",
        lambda *_args, **_kwargs: None,  # pyright: ignore[reportUnknownLambdaType]
    )
    seeded.clear()
    alone: dict[tuple[str, str], object] = {}
    assert _first_inference(application, alone) == first
    assert len([values for values in seeded if len(values) > 0]) > len(tried)
    assert together.keys() == alone.keys()


@pytest.mark.usefixtures("one_by_one")
def test_a_value_tried_with_others_is_taken_again(
    application: Application, taken_again: list[str]
) -> None:
    evaluated: dict[tuple[str, str], object] = {}
    first = _first_inference(application, evaluated)
    taken_again.clear()
    assert _first_inference(application, evaluated) == first
    # Each instance's value is taken again from the UI it was tried in.
    assert sorted(set(taken_again)) == [f"{_MD}_M-{n}_MI-1" for n in (1, 2, 3, 4)]


@pytest.mark.usefixtures("alone")
def test_the_rounds_end_as_with_each_value_tried_alone(
    application: Application, monkeypatch: pytest.MonkeyPatch
) -> None:
    alone = _rounds(application)
    monkeypatch.undo()
    assert _rounds(application) == alone
