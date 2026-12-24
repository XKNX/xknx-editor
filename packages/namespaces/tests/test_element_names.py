"""Elements that have another name in a newer schema are renamed in tags only."""

from __future__ import annotations

import pytest

from xknxeditor.namespaces import current_element_names


@pytest.mark.parametrize(
    ("old", "new"),
    [
        (b'<ParameterBlockRename Id="a" />', b'<Rename Id="a" />'),
        (b"<ParameterBlockRename/>", b"<Rename/>"),
        (
            b'<ParameterBlockRename\n  Id="a"></ParameterBlockRename>',
            b'<Rename\n  Id="a"></Rename>',
        ),
        (b"<ParameterBlockRename></ParameterBlockRename >", b"<Rename></Rename >"),
    ],
)
def test_start_and_end_tags_are_renamed(old: bytes, new: bytes) -> None:
    for version in ("12", "14", "20", "23"):
        assert current_element_names(old, version) == new


@pytest.mark.parametrize(
    "xml",
    [
        b'<P Text="ParameterBlockRename" ParameterBlockRename="1" />',
        b"<P>ParameterBlockRename &lt;ParameterBlockRename /&gt;</P>",
        b"<P><![CDATA[<ParameterBlockRename />]]></P>",
        b"<!-- <ParameterBlockRename />\n</ParameterBlockRename> -->",
        b"<?x <ParameterBlockRename /> ?>",
        b"<ParameterBlockRenamed /><ParameterBlockRename.x /><XParameterBlockRename />",
    ],
)
def test_texts_values_and_other_names_stay(xml: bytes) -> None:
    assert current_element_names(xml, "23") == xml
    # Also beside a tag that is renamed, before and after it.
    tag = b"<ParameterBlockRename />"
    assert current_element_names(tag + xml + tag, "23") == (
        b"<Rename />" + xml + b"<Rename />"
    )


@pytest.mark.parametrize("version", ["10", "11"])
def test_a_schema_with_the_old_name_keeps_it(version: str) -> None:
    xml = b"<ParameterBlockRename />"
    assert current_element_names(xml, version) is xml


def test_nothing_to_rename_gives_the_same_object() -> None:
    xml = b"<Rename />"
    assert current_element_names(xml, "23") is xml
