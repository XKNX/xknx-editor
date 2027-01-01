"""Add, change and compile the translations of the UI texts in every language at once.

    uv run python scripts/translations.py missing > texts.json   # what lacks a translation
    uv run python scripts/translations.py add texts.json         # after filling it in
    uv run python scripts/translations.py compile                # after editing a .po by hand

``missing`` prints every text without a translation, with an empty place for each language that
lacks one (a list for a text with a count, one place per plural form of the language). It looks
in the strings and messages modules, not for labels from data files (ibus, lkext, powertool).
``add`` takes those too::

    [{"domain": "project", "msgid": "Open", "translations": {"cs": "", "de": ""}}]

``add`` writes the filled in texts to the .po files and compiles them. It checks all of them
first and writes nothing when one is wrong. A text that is there already gets the new
translation. For a msgid that was changed, add ``"replaces": "<the old msgid>"``: the new text
takes its place, and a language not given keeps its translation.

``missing`` and ``compile`` take domains (the names of the .po files) to look at only these. A
.mo file whose texts are the same stays as it is: ``pybabel compile`` puts the time into it, so
it changes the files of all languages every time.
"""

from __future__ import annotations

import argparse
import ast
import io
import json
import re
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any, NamedTuple

from babel.messages.catalog import Catalog
from babel.messages.mofile import read_mo, write_mo
from babel.messages.pofile import denormalize, escape, read_po

from xknxeditor.app.languages import TRANSLATED

ROOT = Path(__file__).resolve().parents[1]
# A text as a catalog knows it: the msgid, and the msgid_plural of a text with a count.
type Key = tuple[str, str | None]


class ProblemsError(Exception):
    """What is wrong with the texts given, one line each."""


class Entry(NamedTuple):
    """An entry of a .po file: its lines from ``msgid`` to the last ``msgstr``."""

    msgid: str
    start: int
    end: int


# --- Finding the catalogs and the texts ---


def locale_dirs(root: Path) -> dict[str, Path]:
    """The ``locales`` folder of every domain."""
    found: dict[str, Path] = {}
    for top in ("apps", "packages"):
        for path in sorted((root / top).glob("**/locales/*/LC_MESSAGES/*.po")):
            if ".venv" not in path.parts:
                found[path.stem] = path.parents[2]
    return found


def po_file(locales: Path, domain: str, language: str) -> Path:
    return locales / language / "LC_MESSAGES" / f"{domain}.po"


def read_catalog(path: Path) -> Catalog:
    with path.open("rb") as stream:
        return read_po(stream, locale=path.parents[1].name)


def _constants(nodes: Sequence[ast.expr]) -> list[str]:
    return [
        node.value
        for node in nodes
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    ]


def texts_in(source: str) -> list[Key]:
    """The texts passed to ``_()`` and ``_.plural()``, in the order of the file."""
    found: list[tuple[int, Key]] = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        match node.func:
            case ast.Name(id="_"):
                if texts := _constants(node.args[:1]):
                    found.append((node.lineno, (texts[0], None)))
            case ast.Attribute(value=ast.Name(id="_"), attr="plural"):
                if len(texts := _constants(node.args[:2])) == 2:
                    found.append((node.lineno, (texts[0], texts[1])))
            case _:
                pass
    return list(dict.fromkeys(key for _line, key in sorted(found, key=lambda f: f[0])))


def used_texts(root: Path) -> dict[str, list[Key]]:
    """The texts of the strings and messages modules, by domain.

    A window's strings module without a translator of its own takes the one of the service's
    messages module, so its texts belong to that domain.
    """
    found: dict[str, list[Key]] = {}
    imported: list[str] = []
    domains: dict[str, str] = {}
    for top in ("apps", "packages"):
        for path in sorted((root / top).glob("**/src/**/*.py")):
            if ".venv" in path.parts or "tests" in path.parts:
                continue
            if (
                path.name not in ("strings.py", "messages.py")
                and path.parent.name != "strings"
            ):
                continue
            source = path.read_text("utf-8")
            if match := re.search(r'create_translator\(\s*"([^"]+)"', source):
                found.setdefault(match[1], []).extend(texts_in(source))
                domains[_module_name(path)] = match[1]
            else:
                imported.append(source)
    for source in imported:
        for module in re.findall(r"^from (\S+) import [^\n]*\b_\b", source, re.M):
            if domain := domains.get(module):
                found[domain].extend(texts_in(source))
    return {domain: list(dict.fromkeys(keys)) for domain, keys in found.items()}


def _module_name(path: Path) -> str:
    parts = path.with_suffix("").parts
    parts = parts[len(parts) - parts[::-1].index("src") :]
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


# --- What is missing ---


def _forms(translation: str | Sequence[str] | None) -> list[str]:
    if translation is None:
        return []
    return [translation] if isinstance(translation, str) else list(translation)


def _translations(catalog: Catalog) -> dict[Key, list[str]]:
    return {
        (message.id, None)
        if isinstance(message.id, str)
        else (message.id[0], message.id[1]): _forms(message.string)
        for message in catalog
        if message.id and not message.fuzzy
    }


def missing_texts(root: Path, domains: Sequence[str] = ()) -> list[dict[str, Any]]:
    """The texts without a translation in some language, as ``add`` takes them."""
    used = used_texts(root)
    found: list[dict[str, Any]] = []
    for domain, locales in locale_dirs(root).items():
        if domain not in used or (domains and domain not in domains):
            continue
        catalogs = {
            code: read_catalog(po_file(locales, domain, code)) for code in TRANSLATED
        }
        texts = {code: _translations(catalog) for code, catalog in catalogs.items()}
        for key in used[domain]:
            lacking = [
                code
                for code in TRANSLATED
                if not (forms := texts[code].get(key)) or not all(forms)
            ]
            if not lacking:
                continue
            msgid, plural = key
            text: dict[str, Any] = {"domain": domain, "msgid": msgid}
            if plural is not None:
                text["msgid_plural"] = plural
            text["translations"] = {
                code: "" if plural is None else [""] * catalogs[code].num_plurals
                for code in lacking
            }
            found.append(text)
    return found


# --- Adding ---


def _entries(lines: Sequence[str]) -> list[Entry]:
    entries: list[Entry] = []
    start: int | None = None
    pieces: list[str] = []
    in_msgid = False
    for number, line in enumerate([*lines, "msgid "]):
        if line.startswith("msgid "):
            if start is not None:
                end = number
                # Without the blank line and the comments that belong to the next entry.
                while not lines[end - 1].startswith(("msg", '"')):
                    end -= 1
                entries.append(Entry(denormalize("\n".join(pieces)), start, end))
            start, pieces, in_msgid = number, [line[6:].strip()], True
        elif line.startswith("msg"):
            in_msgid = False
        elif in_msgid and line.startswith('"'):
            pieces.append(line.strip())
    return entries


def _block(msgid: str, plural: str | None, forms: Sequence[str]) -> list[str]:
    lines = [f"msgid {escape(msgid)}"]
    if plural is None:
        return [*lines, f"msgstr {escape(forms[0])}"]
    lines.append(f"msgid_plural {escape(plural)}")
    return [*lines, *(f"msgstr[{n}] {escape(form)}" for n, form in enumerate(forms))]


def _placeholders(text: str) -> set[str]:
    return set(re.findall(r"%\(\w+\)[sd]|\{\w+[^}]*\}", text))


class _File:
    """A .po file while texts are added to it."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.lines = path.read_text("utf-8").splitlines()
        self.catalog = read_catalog(path)

    def add(self, text: dict[str, Any], given: str | list[str] | None) -> str | None:
        """Put one text in, or tell what is wrong with it."""
        msgid: str = text["msgid"]
        plural: str | None = text.get("msgid_plural")
        replaces: str | None = text.get("replaces")
        entries = {entry.msgid: entry for entry in _entries(self.lines)}
        old = entries.get(msgid if replaces is None else replaces)
        if replaces is not None:
            if old is None:
                return f"has no {replaces!r} to replace"
            if replaces != msgid and msgid in entries:
                return "is there already, so it cannot replace another text"
        if given is None:
            if old is None:
                return "has no translation"
            if replaces is None:
                return None
            forms = _forms(self.catalog[old.msgid].string)
        else:
            forms = _forms(given)
            if isinstance(given, str) != (plural is None):
                return "needs a list with every plural form for a text with a count, else one text"
        wanted = 1 if plural is None else self.catalog.num_plurals
        if len(forms) != wanted or not all(forms):
            return f"needs {wanted} forms, none of them empty, but has {forms}"
        placeholders = _placeholders(msgid if plural is None else plural)
        for form in forms:
            if _placeholders(form) != placeholders:
                return f"{form!r} does not have the placeholders {sorted(placeholders)}"
        block = _block(msgid, plural, forms)
        if old is not None:
            self.lines[old.start : old.end] = block
        else:
            while self.lines and not self.lines[-1].strip():
                self.lines.pop()
            self.lines += ["", *block]
        self.catalog = read_po(io.BytesIO(self.text()), locale=self.catalog.locale)
        return None

    def text(self) -> bytes:
        return ("\n".join(self.lines) + "\n").encode()


def add_texts(root: Path, texts: Sequence[dict[str, Any]]) -> list[Path]:
    """Write the texts to the .po files, compile them and return the files that changed.

    Raises :class:`ProblemsError` before anything is written.
    """
    locales = locale_dirs(root)
    files: dict[Path, _File] = {}
    problems: list[str] = []
    for text in texts:
        domain, msgid = text.get("domain"), text.get("msgid")
        if domain not in locales or not msgid:
            problems.append(f"{msgid!r}: there is no domain {domain!r}")
            continue
        translations = text.get("translations", {})
        for code in sorted(set(translations) - set(TRANSLATED)):
            problems.append(f"{domain} {msgid!r}: there is no language {code!r}")
        for code in TRANSLATED:
            path = po_file(locales[domain], domain, code)
            file = files.get(path) or files.setdefault(path, _File(path))
            if problem := file.add(text, translations.get(code)):
                problems.append(f"{domain} {code} {msgid!r}: {problem}")
    if problems:
        raise ProblemsError("\n".join(problems))
    changed: list[Path] = []
    for path, file in files.items():
        if (content := file.text()) != path.read_bytes().replace(b"\r\n", b"\n"):
            path.write_bytes(content)
            changed.append(path)
        if compile_file(path):
            changed.append(path.with_suffix(".mo"))
    return changed


# --- Compiling ---


def _compiled_texts(data: bytes) -> dict[Any, Any]:
    catalog = read_mo(io.BytesIO(data))
    header = [(k, v) for k, v in catalog.mime_headers if k != "POT-Creation-Date"]
    return {"": header} | {
        tuple(_forms(m.id)): _forms(m.string) for m in catalog if m.id
    }


def _compile(path: Path) -> bytes:
    stream = io.BytesIO()
    write_mo(stream, read_catalog(path))
    return stream.getvalue()


def is_compiled(path: Path) -> bool:
    """Whether the .mo of a .po file has the same texts."""
    target = path.with_suffix(".mo")
    return target.is_file() and _compiled_texts(target.read_bytes()) == _compiled_texts(
        _compile(path)
    )


def compile_file(path: Path) -> bool:
    """Compile a .po file, unless its .mo has the same texts. Whether it was written."""
    if is_compiled(path):
        return False
    path.with_suffix(".mo").write_bytes(_compile(path))
    return True


def compile_domains(root: Path, domains: Sequence[str] = ()) -> list[Path]:
    return [
        path.with_suffix(".mo")
        for domain, locales in locale_dirs(root).items()
        if not domains or domain in domains
        for path in sorted(locales.glob(f"*/LC_MESSAGES/{domain}.po"))
        if compile_file(path)
    ]


def main(arguments: Sequence[str] | None = None, root: Path = ROOT) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("missing", "compile"):
        commands.add_parser(name).add_argument("domains", nargs="*")
    commands.add_parser("add").add_argument("file", type=Path)
    options = parser.parse_args(arguments)

    if options.command != "add" and (
        unknown := sorted(set(options.domains) - set(locale_dirs(root)))
    ):
        print(f"There is no domain {', '.join(unknown)}", file=sys.stderr)
        return 1
    if options.command == "missing":
        # The console of Windows may not know every letter.
        output = json.dumps(
            missing_texts(root, options.domains), ensure_ascii=False, indent=2
        )
        sys.stdout.buffer.write(output.encode() + b"\n")
        return 0
    if options.command == "compile":
        changed = compile_domains(root, options.domains)
    else:
        try:
            changed = add_texts(root, json.loads(options.file.read_text("utf-8-sig")))
        except ProblemsError as error:
            print(f"Nothing was written:\n{error}", file=sys.stderr)
            return 1
    print(f"{len(changed)} files changed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
