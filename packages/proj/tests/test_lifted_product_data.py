"""Product data of an older schema than the project is lifted to the project's schema on export.
The generated bindings of all schemas tell which names that has to change."""

from __future__ import annotations

import enum
from collections.abc import Iterator
from itertools import pairwise
from typing import Any

import pytest
from xsdata.formats.dataclass.context import XmlContext
from xsdata.formats.dataclass.models.elements import XmlVar

from xknxeditor.namespaces import (
    RENAMED_ELEMENTS,
    SUPPORTED_VERSIONS,
    get_model_class,
)
from xknxeditor.proj.core.knxproj_export import (
    _SCHEMA_TOOLS,  # pyright: ignore[reportPrivateUsage]
    _heal_manufacturer_member,  # pyright: ignore[reportPrivateUsage]
)

_VERSIONS = sorted(SUPPORTED_VERSIONS, key=int)

# What a newer schema does not have and the export does not convert: it renames elements, but moves
# or rewrites nothing. The first schema without it; reading ignores an attribute it does not know.
_NOT_CONVERTED = {
    # The content of a file; since schema 12 only the files of the archive have it.
    "Baggage/Data": 12,
    "Baggage@InstallOnImport": 12,
    "Baggage@GroupAddresses16BitEnabled": 12,
    "CatalogItem@MediumTypes": 12,
    "ComObject@VisibleDescription": 12,
    "ComObjectRef@VisibleDescription": 12,
    # Now the value "HorizontalRuler" of UIHint.
    "ParameterSeparator@HorizontalRuler": 14,
    "ApplicationProgram@TunnelingAddressIndices": 14,
    # Now RFRxCapabilities and RFTxCapabilities, since schema 21 of each Hardware2Program.
    "Hardware@RuntimeUnidirectional": 20,
    "Hardware@RFDeviceMode": 20,
    "Hardware@RFRxCapabilities": 21,
    "Hardware@RFTxCapabilities": 21,
    "ApplicationProgram@MaxSecurityProxyIndividualAddressTableEntries": 21,
    "Hardware2Program@RFTxCapabilities=ReadyFast": 22,
}


def _local(qname: str) -> str:
    return qname.rsplit("}", 1)[-1]


def _values(var: XmlVar) -> set[str]:
    """The values the schema lists for an attribute, none when it is free."""
    return {
        str(member.value)
        for kind in var.types
        if isinstance(kind, type) and issubclass(kind, enum.Enum)
        for member in kind
    }


class _Schema:
    def __init__(self, version: str) -> None:
        self._context = XmlContext()
        self.root: type[Any] = get_model_class(version)

    def attributes(self, clazz: type[Any]) -> dict[str, XmlVar]:
        meta = self._context.fetch(clazz, None, None)
        return {_local(qname): var for qname, var in meta.attributes.items()}

    def elements(self, clazz: type[Any]) -> dict[str, XmlVar]:
        meta = self._context.fetch(clazz, None, None)
        found = {
            _local(qname): var
            for qname, vars_ in meta.elements.items()
            for var in vars_
        }
        for choice in meta.choices:
            found |= {_local(qname): var for qname, var in choice.elements.items()}
        return found


@pytest.fixture(scope="module", name="schemas")
def _schemas() -> dict[str, _Schema]:
    return {version: _Schema(version) for version in _VERSIONS}


def _lost(old: _Schema, new: _Schema, target: int) -> Iterator[str]:
    """What product data of ``old`` can have that ``new`` does not know at the same place, after
    the renames of the export."""
    pending = [
        (
            "ManufacturerData",
            *(s.elements(s.root)["ManufacturerData"].clazz for s in (old, new)),
        )
    ]
    seen: set[tuple[Any, Any]] = set()
    while pending:
        name, old_class, new_class = pending.pop()
        if (old_class, new_class) in seen:
            continue
        seen.add((old_class, new_class))
        new_attributes = new.attributes(new_class)
        for attribute, var in old.attributes(old_class).items():
            known = new_attributes.get(attribute)
            if known is None:
                yield f"{name}@{attribute}"
            elif listed := _values(known):
                for value in sorted(_values(var) - listed):
                    yield f"{name}@{attribute}={value}"
        new_elements = new.elements(new_class)
        for element, var in old.elements(old_class).items():
            renamed, since = RENAMED_ELEMENTS.get(element, (element, 0))
            known = new_elements.get(renamed if target >= since else element)
            if known is None:
                yield f"{name}/{element}"
            elif var.clazz is not None and known.clazz is not None:
                pending.append((element, var.clazz, known.clazz))


@pytest.mark.parametrize("target", sorted(_SCHEMA_TOOLS, key=int))
def test_every_name_a_newer_schema_lacks_is_renamed_or_known(
    schemas: dict[str, _Schema], target: str
) -> None:
    for version in _VERSIONS[: _VERSIONS.index(target)]:
        lost = set(_lost(schemas[version], schemas[target], int(target)))
        unknown = lost - {
            name for name, since in _NOT_CONVERTED.items() if since <= int(target)
        }
        assert not unknown, f"schema {version} to {target}"


def test_the_list_of_what_is_not_converted_is_exact(
    schemas: dict[str, _Schema],
) -> None:
    first: dict[str, int] = {}
    for older, newer in pairwise(_VERSIONS):
        for name in _lost(schemas[older], schemas[newer], int(newer)):
            first.setdefault(name, int(newer))
    assert first == _NOT_CONVERTED


def _elements(schema: _Schema) -> set[str]:
    """The names of all elements product data of ``schema`` can have."""
    names: set[str] = set()
    pending = [schema.elements(schema.root)["ManufacturerData"].clazz]
    seen: set[Any] = set()
    while pending:
        clazz = pending.pop()
        if clazz is None or clazz in seen:
            continue
        seen.add(clazz)
        elements = schema.elements(clazz)
        names |= set(elements)
        pending += [var.clazz for var in elements.values()]
    return names


def test_a_renamed_element_has_its_old_name_only_before(
    schemas: dict[str, _Schema],
) -> None:
    for old, (new, since) in RENAMED_ELEMENTS.items():
        for version, schema in schemas.items():
            names = _elements(schema)
            assert (old in names) == (int(version) < since), version
            assert (new in names) == (int(version) >= since), version


_BODY = (
    '<when test="1"><ParameterBlockRename Id="R-1" RefId="PB-1" '
    'Text="ParameterBlockRename" /></when><!-- <ParameterBlockRename /> -->'
)


def _member(schema: str, body: str = _BODY) -> bytes:
    return (
        f'<KNX xmlns="http://knx.org/xml/project/{schema}" CreatedBy="ETS6" '
        f'ToolVersion="6.3.7959.0">{body}</KNX>'
    ).encode()


@pytest.mark.parametrize("source", ["10", "11"])
def test_lifted_data_has_the_names_of_the_newer_schema(source: str) -> None:
    lifted = _heal_manufacturer_member(_member(source), "23")
    assert lifted == _member(
        "23", _BODY.replace("<ParameterBlockRename Id", "<Rename Id")
    )


@pytest.mark.parametrize("schema", ["14", "20", "22", "23"])
def test_an_old_name_left_in_data_of_the_schema_is_corrected(schema: str) -> None:
    """Exports of this editor had it: a project imported from one holds such data."""
    assert _heal_manufacturer_member(_member(schema), schema) == (
        _heal_manufacturer_member(
            _member(schema, _BODY.replace("<ParameterBlockRename Id", "<Rename Id")),
            schema,
        )
    )


def test_data_that_stays_at_its_schema_is_not_changed() -> None:
    # Of the project's schema, and of a newer one, which is kept as it is.
    current = _member("23", _BODY.replace("<ParameterBlockRename Id", "<Rename Id"))
    assert _heal_manufacturer_member(current, "23") == current
    assert _heal_manufacturer_member(_member("23"), "20") == _member("23")
