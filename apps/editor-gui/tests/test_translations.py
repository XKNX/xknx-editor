"""Every text passed to ``_()`` in a strings module has a translation in every UI language.

Reads the compiled catalogs, so a .po that was changed but not compiled fails too.
"""

from __future__ import annotations

import ast
import re
import struct
from pathlib import Path
from typing import cast

import pytest

from xknxeditor.app.languages import TRANSLATED

_APP = Path(__file__).resolve().parents[3] / "packages/editor-app/src/xknxeditor/app"
_PACKAGES = Path(__file__).resolve().parents[3] / "packages"
# Integrations, each with the texts of its window in the plugin of the same name.
_INTEGRATIONS = (
    _PACKAGES / "home-assistant/src/xknxeditor/home_assistant",
    _PACKAGES / "config-app-host/src/xknxeditor/config_app_host",
    _PACKAGES / "gira-x1/src/xknxeditor/gira_x1",
)
_ROOT = Path(__file__).resolve().parents[1] / "src" / "editor_gui"
_LANGUAGES = TRANSLATED


def _modules() -> list[tuple[Path, str, Path]]:
    """``(module, domain, locale dir)`` of every strings module with a translator."""
    found: list[tuple[Path, str, Path]] = []
    for module in sorted(
        [
            *_ROOT.rglob("*.py"),
            *_APP.rglob("*.py"),
            *(path for root in _INTEGRATIONS for path in root.rglob("*.py")),
        ]
    ):
        if "tests" in module.parts or not (
            module.name in ("strings.py", "messages.py")
            or module.parent.name == "strings"
        ):
            continue
        match = re.search(r'create_translator\(\s*"([^"]+)"', module.read_text("utf-8"))
        if match is None:
            continue
        base = module.parent.parent if module.name == "__init__.py" else module.parent
        found.append((module, match.group(1), base / "locales"))
        if module.name == "messages.py":
            if base in _INTEGRATIONS:
                relative = Path("plugins") / base.name
            else:
                relative = base.relative_to(
                    _APP if base.is_relative_to(_APP) else _ROOT
                )
            strings = (
                _ROOT
                / relative
                / ("strings/__init__.py" if base == _APP else "strings.py")
            )
            # Texts the GUI only takes from the services have no module of their own there.
            if strings.parent.is_dir():
                found.append((strings, match.group(1), base / "locales"))
    return found


def _read_mo(data: bytes) -> dict[str, str]:
    """The ``msgid -> msgstr`` entries of a compiled catalog (little-endian GNU .mo)."""
    magic, _revision, count, ids_at, strs_at = struct.unpack_from("<5I", data)
    assert magic == 0x950412DE, "not a little-endian .mo file"
    entries: dict[str, str] = {}
    for index in range(count):
        id_len, id_at = struct.unpack_from("<2I", data, ids_at + 8 * index)
        str_len, str_at = struct.unpack_from("<2I", data, strs_at + 8 * index)
        msgid = data[id_at : id_at + id_len].decode("utf-8")
        entries[msgid] = data[str_at : str_at + str_len].decode("utf-8")
    return entries


def _texts(module: Path) -> set[str]:
    texts: set[str] = set()
    for node in ast.walk(ast.parse(module.read_text("utf-8"))):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "_"
            and node.args
            and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, str)
        ):
            texts.add(node.args[0].value)
    return texts


@pytest.mark.parametrize("language", _LANGUAGES)
@pytest.mark.parametrize(
    ("module", "domain", "locale_dir"),
    [pytest.param(*entry, id=entry[1]) for entry in _modules()],
)
def test_texts_are_translated(
    module: Path, domain: str, locale_dir: Path, language: str
) -> None:
    catalog = locale_dir / language / "LC_MESSAGES" / f"{domain}.mo"
    assert catalog.exists(), f"no {language} catalog for {domain}"
    translations = _read_mo(catalog.read_bytes())
    missing = sorted(text for text in _texts(module) if not translations.get(text))
    assert not missing, (
        f"{len(missing)} {language} texts missing in {domain}: {missing[:10]}"
    )


# Texts of several words that most languages rightly keep as they are in English.
_NAMES = {
    *("ABB i-bus", "ABB i-bus Tool (.msi, .dll)", "Home Assistant", "XKNX Editor"),
    *("DALI (Gira)", "DALI (Siemens)", "KNX Secure", "KNX IP Secure"),
    "KNX Master v{version} ({date})",
    # Modbus calls them so.
    *("Discrete input", "Holding register", "Input register"),
}


@pytest.mark.parametrize(
    ("module", "domain", "locale_dir"),
    [pytest.param(*entry, id=entry[1]) for entry in _modules()],
)
def test_no_text_is_left_in_english(
    module: Path, domain: str, locale_dir: Path
) -> None:
    """A single language can have the same words as English, most of them only for a name."""
    catalogs = [
        _read_mo((locale_dir / language / "LC_MESSAGES" / f"{domain}.mo").read_bytes())
        for language in _LANGUAGES
    ]
    left = [
        text
        for text in sorted(_texts(module) - _NAMES)
        if len(re.findall(r"[A-Za-z]{3,}", re.sub(r"\{[^}]*\}", "", text))) > 1
        and 2 * sum(c.get(text) == text for c in catalogs) > len(catalogs)
    ]
    assert not left, (
        f"{len(left)} texts in {domain} are English in most languages: {left}"
    )


def test_all_strings_modules_found() -> None:
    domains = {domain for _module, domain, _dir in _modules()}
    wanted = {
        "project",
        "editor_gui",
        "widgets",
        "monitor",
        "home_assistant",
        "gira_x1",
        "config_app_host",
    }
    assert wanted <= domains


def _plurals(module: Path) -> set[tuple[str, str]]:
    """The ``(singular, plural)`` texts passed to ``_.plural`` in a strings module."""
    texts: set[tuple[str, str]] = set()
    for node in ast.walk(ast.parse(module.read_text("utf-8"))):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "plural"
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "_"
            and len(node.args) >= 2
            and all(
                isinstance(arg, ast.Constant) and isinstance(arg.value, str)
                for arg in node.args[:2]
            )
        ):
            singular, plural = (cast(ast.Constant, arg).value for arg in node.args[:2])
            texts.add((singular, plural))
    return texts


# Plural texts that are rightly the same as in English, with the languages they are in.
_SAME_AS_ENGLISH = {
    # An abbreviation without a plural of its own, in English too.
    "{count} telg.": {
        *("cs", "da", "el", "es", "fi", "fr", "it", "ja", "nb", "nl", "pl"),
        *("pt", "ru", "sk", "sq", "sv", "tr", "uk", "zh"),
    },
    # "GA" for "Gruppenadresse" gets an s in German as well.
    "{count} GAs": {"de"},
    # The languages that write the plural of the loanword "byte" with an s.
    "{count} bytes": {"el", "es", "nl", "pt"},
    "%(count)d bytes": {"el", "es", "nl", "pt"},
    "{count} bits": {"es", "fr", "nl", "pt"},
    # The Dutch words are the English ones.
    "{count} items": {"nl"},
    # The French words are the English ones.
    "{count} copies": {"fr"},
    "{count} minutes": {"fr"},
    "%(count)d parameters": {"nl"},
}


def _placeholders(text: str) -> set[str]:
    return set(re.findall(r"%\(\w+\)[sd]|\{\w+[^}]*\}", text))


@pytest.mark.parametrize("language", _LANGUAGES)
@pytest.mark.parametrize(
    ("module", "domain", "locale_dir"),
    [pytest.param(*entry, id=entry[1]) for entry in _modules()],
)
def test_counts_have_every_plural_form(
    module: Path, domain: str, locale_dir: Path, language: str
) -> None:
    # A text with a count has as many forms as the language's plural rule, each with the
    # placeholders of the English text. Babel fills a form the .po lacks with the English
    # plural, so that text in a translation means a missing form.
    catalog = locale_dir / language / "LC_MESSAGES" / f"{domain}.mo"
    translations = _read_mo(catalog.read_bytes())
    rule = re.search(r"nplurals=(\d+)", translations.get("", ""))
    forms = int(rule.group(1)) if rule else 2
    english: list[str] = []
    for singular, plural in sorted(_plurals(module)):
        translated = translations.get(f"{singular}\x00{plural}", "").split("\x00")
        assert len(translated) == forms and all(translated), (
            f"{language} {domain}: {singular!r} needs {forms} forms, has {translated}"
        )
        for form in translated:
            assert _placeholders(form) == _placeholders(plural), (
                f"{language} {domain}: {form!r} lacks placeholders of {plural!r}"
            )
        if plural in translated and language not in _SAME_AS_ENGLISH.get(plural, ()):
            english.append(plural)
    assert not english, (
        f"{len(english)} {language} texts in {domain} have an English plural form: "
        f"{english[:10]}"
    )


@pytest.mark.parametrize("language", _LANGUAGES)
def test_powertool_texts_are_translated(language: str) -> None:
    import json
    from importlib.resources import files

    root = files("xknxeditor.vendor.powertool")
    mapping = json.loads(root.joinpath("text-map.json").read_text(encoding="utf-8"))
    messages = {
        text
        for nodes in mapping.values()
        for spec in nodes.values()
        for text in (
            spec["label"],
            spec.get("default_text", ""),
            *spec.get("options", []),
            *spec.get("subsystems", []),
        )
        if text
    }
    catalog = root.joinpath("locales", language, "LC_MESSAGES", "powertool.mo")
    assert catalog.is_file()
    translations = _read_mo(catalog.read_bytes())
    for text in messages:
        assert translations.get(text), f"Missing {language} PowerTool text: {text}"
        assert "\ufffd" not in translations[text]
        assert _placeholders(translations[text]) == _placeholders(text)
        for unit in ("(ms)", "(s)"):
            if unit in text:
                assert unit in translations[text]
        if "(ms)" in text:
            assert translations[text].count("(ms)") == 1
            assert not any(
                unit in translations[text]
                for unit in ("(s)", "(n)", "(min)", "(mm:ss)", "[mm:ss]")
            )
    choices = {
        tuple(spec["options"])
        for nodes in mapping.values()
        for spec in nodes.values()
        if len(spec.get("options", [])) > 1
    }
    for options in choices:
        assert len({translations[text] for text in options}) == len(set(options)), (
            f"Indistinguishable {language} PowerTool options: {options}"
        )


def test_powertool_catalog_read_ignores_locale_encoding(monkeypatch) -> None:
    read_text = Path.read_text

    def windows_read_text(path, encoding=None, errors=None, *, newline=None):
        return read_text(path, encoding or "cp1252", errors, newline=newline)

    monkeypatch.setattr(Path, "read_text", windows_read_text)
    test_powertool_texts_are_translated("de")


# Every translation catalog of the repository: the GUI's and the packages'.
_REPOSITORY = Path(__file__).resolve().parents[3]
_CATALOGS = sorted(
    path
    for top in ("apps", "packages")
    for path in (_REPOSITORY / top).rglob("*.po")
    if ".venv" not in path.parts
)


def _repeated_entries(text: str) -> list[str]:
    """The msgids (with their msgctxt) a .po file has more than once: compiling keeps one
    copy and drops the other without a word, so the two can disagree unnoticed."""
    keys: list[tuple[str | None, str]] = []
    context: list[str] | None = None
    msgid: list[str] | None = None
    field: list[str] | None = None
    for line in text.splitlines():
        # A text may be split over several quoted lines: the pieces joined are the text.
        if line.startswith("msgctxt "):
            context = field = [line[8:].strip()[1:-1]]
        elif line.startswith("msgid "):
            msgid = field = [line[6:].strip()[1:-1]]
        elif line.startswith('"') and field is not None:
            field.append(line.strip()[1:-1])
        elif line.startswith(("msgid_plural", "msgstr")):
            if msgid is not None:
                keys.append(
                    ("".join(context) if context is not None else None, "".join(msgid))
                )
            context, msgid, field = None, None, None
    seen: set[tuple[str | None, str]] = set()
    repeated: list[str] = []
    for key in keys:
        if key[1] and key in seen:
            repeated.append(key[1][:80])
        seen.add(key)
    return repeated


@pytest.mark.parametrize(
    "catalog",
    [
        pytest.param(path, id=path.relative_to(_REPOSITORY).as_posix())
        for path in _CATALOGS
    ],
)
def test_catalog_has_no_repeated_entries(catalog: Path) -> None:
    repeated = _repeated_entries(catalog.read_text("utf-8"))
    assert not repeated, f"{len(repeated)} entries more than once: {repeated[:10]}"


def test_all_catalogs_are_checked() -> None:
    assert len(_CATALOGS) >= 24 * 16
    assert any("powertool" in path.parts for path in _CATALOGS)


def test_a_repeated_entry_is_found() -> None:
    text = "\n".join(
        [
            'msgid ""',
            'msgstr ""',
            '"Language: de\\n"',
            "",
            'msgid "Open"',
            'msgstr "Öffnen"',
            "",
            'msgctxt "menu"',
            'msgid "Open"',
            'msgstr "Öffnen"',
            'msgid ""',
            '"A long "',
            '"text"',
            'msgstr "Ein langer Text"',
            "",
            'msgid "A long text"',
            'msgstr "Ein langer Text"',
            "",
            "#: somewhere",
            'msgid "Open"',
            'msgstr "Aufmachen"',
            "",
            'msgid "One"',
            'msgid_plural "Many"',
            'msgstr[0] "Eins"',
            'msgstr[1] "Viele"',
            "",
            'msgid "One"',
            'msgid_plural "Many"',
            'msgstr[0] "Eins"',
            'msgstr[1] "Viele"',
        ]
    )
    # Another context is no repeat; the same msgid again is, also split over several lines
    # and without a blank line before it.
    assert _repeated_entries(text) == ["A long text", "Open", "One"]


@pytest.mark.parametrize("language", _LANGUAGES)
def test_abb_ibus_device_labels_are_translated(language: str) -> None:
    """The ABB i-bus tab's page labels come from the device modules, not a strings module."""
    from xknxeditor.vendor.ibus import labels

    locales = _APP / "plugins" / "project" / "abb_ibus" / "locales"
    catalog = locales / language / "LC_MESSAGES" / "ibus.mo"
    assert catalog.exists(), f"no {language} catalog for ibus"
    translations = _read_mo(catalog.read_bytes())
    missing = sorted(text for text in labels() if not translations.get(text))
    assert not missing, (
        f"{len(missing)} {language} labels missing in ibus: {missing[:10]}"
    )


@pytest.mark.parametrize("language", _LANGUAGES)
def test_gira_smartsensor_labels_are_translated(language: str) -> None:
    """The SmartSensor's element names, fields, choices and messages come from its catalog."""
    from xknxeditor.vendor.lkext.smartsensor.catalog import labels

    locales = _APP / "plugins" / "project" / "gira_lkext" / "locales"
    catalog = locales / language / "LC_MESSAGES" / "lkext.mo"
    assert catalog.exists(), f"no {language} catalog for lkext"
    translations = _read_mo(catalog.read_bytes())
    missing = sorted(text for text in labels() if not translations.get(text))
    assert not missing, (
        f"{len(missing)} {language} labels missing in lkext: {missing[:10]}"
    )
