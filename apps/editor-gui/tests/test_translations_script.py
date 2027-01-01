"""The script that adds and compiles translations (``scripts/translations.py``)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from xknxeditor.app.languages import TRANSLATED


def _script() -> ModuleType:
    path = Path(__file__).resolve().parents[3] / "scripts/translations.py"
    spec = importlib.util.spec_from_file_location("translations_script", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


script = _script()

_HEADER = """msgid ""
msgstr ""
"Language: {code}\\n"
"Content-Type: text/plain; charset=UTF-8\\n"

# A comment that stays.
msgid "Open"
msgstr "Open {code}"

msgid ""
"A long "
"text"
msgstr "Long {code}"
"""


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """A repository with one domain: its service has the translator, its window uses it."""
    service = tmp_path / "packages/app/src/app/plugins/shop"
    window = tmp_path / "apps/gui/src/gui/plugins/shop"
    service.mkdir(parents=True)
    window.mkdir(parents=True)
    (service / "messages.py").write_text(
        '_ = create_translator("shop", LOCALES)\nOPEN = _("Open")\n'
    )
    (window / "strings.py").write_text(
        'from app.plugins.shop.messages import _\nLONG = _("A long " "text")\n'
    )
    for code in TRANSLATED:
        path = script.po_file(service / "locales", "shop", code)
        path.parent.mkdir(parents=True)
        path.write_text(_HEADER.format(code=code), "utf-8")
        script.compile_file(path)
    return tmp_path


def _po(root: Path, code: str) -> Path:
    locales = root / "packages/app/src/app/plugins/shop/locales"
    return script.po_file(locales, "shop", code)


def _files(root: Path) -> dict[Path, bytes]:
    return {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}


def _text(msgid: str, translation: Any, **more: Any) -> dict[str, Any]:
    translations = dict.fromkeys(TRANSLATED, translation)
    return {"domain": "shop", "msgid": msgid, "translations": translations, **more}


def _compiled(root: Path, code: str) -> dict[Any, Any]:
    return script._compiled_texts(_po(root, code).with_suffix(".mo").read_bytes())


def test_new_texts_are_listed_and_can_be_added_as_listed(root: Path) -> None:
    assert script.missing_texts(root) == []
    window = root / "apps/gui/src/gui/plugins/shop/strings.py"
    with window.open("a") as file:
        file.write('SAY = _("Say \\"{name}\\"\\n")\n')
        file.write('def n(c): return _.plural("{count} file", "{count} files", c)\n')

    say, files = texts = script.missing_texts(root)
    assert say["msgid"] == 'Say "{name}"\n'
    assert list(say["translations"]) == list(TRANSLATED)
    # One place per plural form of the language.
    assert [len(files["translations"][code]) for code in ("ja", "de", "cs")] == [
        *(1, 2, 3)
    ]

    for code in TRANSLATED:
        say["translations"][code] = f'{code} "{{name}}" ä\\\n'
        forms = files["translations"][code]
        files["translations"][code] = [f"{{count}} {n}" for n, _ in enumerate(forms)]
    changed = script.add_texts(root, texts)
    assert len(changed) == 2 * len(TRANSLATED)
    assert script.missing_texts(root) == []
    assert _compiled(root, "cs")[('Say "{name}"\n',)] == ['cs "{name}" ä\\\n']
    assert _compiled(root, "cs")[("{count} file", "{count} files")] == [
        *("{count} 0", "{count} 1", "{count} 2")
    ]
    # What was there keeps its form.
    assert _po(root, "cs").read_text("utf-8").startswith(_HEADER.format(code="cs"))
    # A second time changes nothing.
    before = _files(root)
    assert script.add_texts(root, texts) == []
    assert _files(root) == before


def test_a_text_that_is_there_gets_the_new_translation(root: Path) -> None:
    text = {"domain": "shop", "msgid": "A long text", "translations": {"de": "Neu"}}
    po = _po(root, "de")
    assert script.add_texts(root, [text]) == [po, po.with_suffix(".mo")]
    assert _compiled(root, "de")[("A long text",)] == ["Neu"]
    assert "Long de" not in po.read_text("utf-8")


def test_a_changed_msgid_takes_the_place_of_the_old_one(root: Path) -> None:
    text = {
        "domain": "shop",
        "msgid": "Open…",
        "replaces": "Open",
        "translations": {"de": "Öffnen…"},
    }
    script.add_texts(root, [text])
    assert _compiled(root, "de")[("Open…",)] == ["Öffnen…"]
    assert _compiled(root, "fr")[("Open…",)] == ["Open fr"]
    assert ("Open",) not in _compiled(root, "fr")
    lines = _po(root, "de").read_text("utf-8").splitlines()
    at = lines.index('msgid "Open…"')
    assert lines[at - 1 : at + 3] == [
        *("# A comment that stays.", 'msgid "Open…"', 'msgstr "Öffnen…"', "")
    ]


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        (_text("New", ""), "needs 1 forms, none of them empty"),
        (_text("New {name}", "Neu {nam}"), "does not have the placeholders"),
        (_text("New", ["Neu"]), "else one text"),
        (_text("{n} a", "{n} b", msgid_plural="{n} as"), "else one text"),
        (_text("{n} a", ["{n} b"] * 2, msgid_plural="{n} as"), "cs '{n} a': needs 3"),
        (_text("New", "Neu") | {"translations": {"de": "Neu"}}, "has no translation"),
        (_text("Open", "Neu") | {"translations": {"xx": "Neu"}}, "no language 'xx'"),
        (_text("New", "Neu") | {"domain": "none"}, "no domain 'none'"),
        (_text("New", "Neu", replaces="Gone"), "has no 'Gone' to replace"),
        (_text("Open", "Neu", replaces="A long text"), "is there already"),
    ],
)
def test_nothing_is_written_when_a_text_is_wrong(
    root: Path, tmp_path_factory: pytest.TempPathFactory, capsys, text, problem
) -> None:
    file = tmp_path_factory.mktemp("texts") / "texts.json"
    file.write_text(json.dumps([_text("Right", "Richtig"), text]))
    before = _files(root)
    assert script.main(["add", str(file)], root) == 1
    assert problem in capsys.readouterr().err
    assert _files(root) == before


def test_compile_writes_only_what_changed(root: Path) -> None:
    before = _files(root)
    assert script.compile_domains(root) == []
    # Only the time of compiling differs: still nothing to write.
    mo = _po(root, "de").with_suffix(".mo")
    other_time = mo.read_bytes().replace(
        b"POT-Creation-Date: 2", b"POT-Creation-Date: 1"
    )
    assert other_time != mo.read_bytes()
    mo.write_bytes(other_time)
    assert script.compile_domains(root) == []
    mo.write_bytes(before[mo])

    po = _po(root, "de")
    po.write_text(po.read_text("utf-8").replace("Open de", "Öffnen"), "utf-8")
    assert script.compile_domains(root, ["shop"]) == [mo]
    assert _compiled(root, "de")[("Open",)] == ["Öffnen"]


def test_unknown_domain_is_told(root: Path, capsys) -> None:
    assert script.main(["compile", "none"], root) == 1
    assert "no domain none" in capsys.readouterr().err


def test_compiled_catalogs_of_the_repository_are_up_to_date() -> None:
    """Also a changed translation: the other tests only see that there is one."""
    stale = [
        path.relative_to(script.ROOT).as_posix()
        for locales in {*script.locale_dirs(script.ROOT).values()}
        for path in sorted(locales.glob("*/LC_MESSAGES/*.po"))
        if not script.is_compiled(path)
    ]
    assert not stale, (
        f"Run `uv run python scripts/translations.py compile`, not compiled: {stale}"
    )
