"""Keep the rules in the AGENTS.md files within what every coding agent loads.

Codex loads 32 KB of instructions, from the main folder down to the one it works in, and cuts off
the rest without a word. Gemini (Antigravity) takes 24,000 bytes of a file. The sources of both
limits are in https://github.com/XKNX/xknx-editor/issues/1661.
"""

import os
import re
import subprocess
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[3]

_CODEX_LIMIT = 32_768
_GEMINI_LIMIT = 24_000

# This file ends with a list of the existing features, which may be cut off: it tells its readers
# to search in the file itself.
_FILE_WITH_LIST = "apps/editor-gui/AGENTS.md"
_LIST = "Feature inventory"

_WHAT_TO_DO = f'Shorten a rule, or move details to the list of features ("{_LIST}" in {_FILE_WITH_LIST}).'


def _agents_files(root: Path) -> list[str]:
    """Every AGENTS.md, also a new one, but none that Git ignores (worktrees, environments)."""
    # A Git hook that runs the tests sets variables which point to its own repository.
    env = {key: value for key, value in os.environ.items() if key[:4] != "GIT_"}
    command = ["git", "ls-files", "-z", "--cached", "--others"]
    command += ["--exclude-per-directory=.gitignore", "--", ":(glob)**/AGENTS.md"]
    output = subprocess.run(
        command, cwd=root, env=env, check=True, capture_output=True
    ).stdout.decode()
    # A file deleted but not committed yet is still listed.
    return sorted({name for name in output.split("\0") if (root / name).is_file()})


def _read(path: Path) -> bytes:
    """The content with the line ends of the repository, also in a Windows checkout."""
    return path.read_bytes().replace(b"\r\n", b"\n")


def _headings(content: bytes) -> list[tuple[int, int, str]]:
    """Position in bytes, level and text of each heading, without the lines of code blocks."""
    headings: list[tuple[int, int, str]] = []
    position = 0
    fence = ""
    for raw in content.splitlines(keepends=True):
        line = raw.decode()
        if mark := re.match(r" {0,3}(`{3,}|~{3,})(.*)", line):
            if not fence:
                fence = mark[1]
            elif mark[1].startswith(fence) and not mark[2].strip():
                fence = ""
        elif not fence and (heading := re.match(r" {0,3}(#{1,6})\s+(.*)", line)):
            headings.append((position, len(heading[1]), heading[2].strip()))
        position += len(raw)
    return headings


def _rules(content: bytes) -> bytes:
    """What stands before the list of features; everything when there is no such list."""
    for position, _, text in _headings(content):
        if text.startswith(_LIST):
            return content[:position]
    return content


def _size_problems(root: Path) -> list[str]:
    problems: list[str] = []
    files = _agents_files(root)
    for name in files:
        content = _read(root / name)
        if name == "AGENTS.md" and len(content) > _GEMINI_LIMIT:
            problems.append(
                f"{name} has {len(content):,} bytes, but Gemini loads only {_GEMINI_LIMIT:,} of "
                f"one file. {_WHAT_TO_DO}"
            )
        folders = Path(name).parent.parents
        above = [
            file for file in files if file != name and Path(file).parent in folders
        ]
        sizes = {file: len(_read(root / file)) for file in above}
        what_to_do = _WHAT_TO_DO
        if name == _FILE_WITH_LIST:
            rules = _rules(content)
            if rules == content:
                what_to_do = (
                    f'It has no heading "{_LIST}", so all of it counts. {_WHAT_TO_DO}'
                )
                sizes[name] = len(content)
            else:
                sizes[f'{name} up to "{_LIST}"'] = len(rules)
        else:
            sizes[name] = len(content)
        if _FILE_WITH_LIST in above:
            what_to_do = (
                f"The list of features in {_FILE_WITH_LIST} is loaded before this file. "
                "Put the rules into that file, before the list."
            )
        if (total := sum(sizes.values())) > _CODEX_LIMIT:
            parts = " + ".join(f"{file} ({size:,})" for file, size in sizes.items())
            problems.append(
                f"{name}: an agent in this folder gets {total:,} bytes of rules, but Codex loads "
                f"only {_CODEX_LIMIT:,}: {parts}. {what_to_do}"
            )
    return problems


def _list_problems(root: Path) -> list[str]:
    """The sections behind the list of features."""
    path = root / _FILE_WITH_LIST
    list_level = 0
    problems: list[str] = []
    for _, level, text in _headings(_read(path)) if path.is_file() else []:
        if list_level and level <= list_level:
            problems.append(
                f'{_FILE_WITH_LIST}: the section "{text}" is behind "{_LIST}", where agents may '
                f"not see it: Codex loads only {_CODEX_LIMIT:,} bytes. Move it before the list."
            )
        elif not list_level and text.startswith(_LIST):
            list_level = level
    return problems


def _claude_problems(root: Path) -> list[str]:
    """Claude Code reads CLAUDE.md, so each AGENTS.md needs one that loads it."""
    problems: list[str] = []
    for name in _agents_files(root):
        claude = Path(name).with_name("CLAUDE.md")
        if not (root / claude).is_file():
            problems.append(
                f"{name}: there is no CLAUDE.md beside it, so Claude Code does not load it. "
                'Add one with the line "@AGENTS.md".'
            )
        elif b"@AGENTS.md" not in map(bytes.strip, _read(root / claude).splitlines()):
            problems.append(
                f"{claude.as_posix()} does not refer to the AGENTS.md beside it, so Claude Code "
                'does not load that. Add the line "@AGENTS.md".'
            )
    return problems


# --- The files of this repository ---


@pytest.fixture
def checkout() -> Path:
    if not (_ROOT / ".git").exists():
        pytest.skip("not a Git checkout")
    return _ROOT


def test_the_files_of_the_repository_are_found(checkout: Path) -> None:
    assert {"AGENTS.md", _FILE_WITH_LIST} <= set(_agents_files(checkout))


def test_rules_are_within_what_agents_load(checkout: Path) -> None:
    problems = _size_problems(checkout)
    assert not problems, "\n".join(problems)


def test_list_of_features_is_the_last_section(checkout: Path) -> None:
    problems = _list_problems(checkout)
    assert not problems, "\n".join(problems)


def test_claude_md_refers_to_agents_md(checkout: Path) -> None:
    problems = _claude_problems(checkout)
    assert not problems, "\n".join(problems)


# --- Made-up files: each check fails when it should ---


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    env = {key: value for key, value in os.environ.items() if key[:4] != "GIT_"}
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, env=env, check=True)
    return tmp_path


def _write(root: Path, name: str, content: str | bytes) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content if isinstance(content, bytes) else content.encode())


_HEADING = "## Feature inventory (what exists)\n"


def test_rules_up_to_the_limit_pass_and_one_byte_more_fails(repo: Path) -> None:
    _write(repo, "AGENTS.md", "a" * 20_000)
    # The list itself has no limit.
    features = _HEADING + "- a feature\n" * 10_000
    _write(repo, _FILE_WITH_LIST, "b" * 12_767 + "\n" + features)
    assert _size_problems(repo) == []

    _write(repo, _FILE_WITH_LIST, "b" * 12_768 + "\n" + features)
    [problem] = _size_problems(repo)
    assert problem.startswith(f"{_FILE_WITH_LIST}: ")
    assert "32,769 bytes" in problem
    assert "32,768" in problem
    assert "AGENTS.md (20,000)" in problem
    assert f'{_FILE_WITH_LIST} up to "Feature inventory" (12,769)' in problem
    assert "Shorten a rule, or move details to the list of features" in problem


def test_file_without_the_list_counts_completely(repo: Path) -> None:
    _write(repo, _FILE_WITH_LIST, "## Existing features\n" + "a" * 32_768)
    [problem] = _size_problems(repo)
    assert 'no heading "Feature inventory"' in problem


def test_main_file_has_a_limit_of_its_own(repo: Path) -> None:
    _write(repo, "AGENTS.md", "a" * 24_000)
    assert _size_problems(repo) == []

    _write(repo, "AGENTS.md", "a" * 24_001)
    [problem] = _size_problems(repo)
    assert problem.startswith("AGENTS.md has 24,001 bytes")
    assert "24,000" in problem
    assert "Shorten a rule, or move details to the list of features" in problem


def test_file_in_another_folder_counts_with_those_above_it(repo: Path) -> None:
    _write(repo, "AGENTS.md", "a" * 10_000)
    _write(repo, "packages/AGENTS.md", "b" * 10_000)
    _write(repo, "packages/one/AGENTS.md", _HEADING + "c" * 12_000)
    # Not above the others, so it counts for itself only.
    _write(repo, "packages/two/AGENTS.md", "d" * 12_768)
    assert _size_problems(repo) == []

    # A list of features is left out only in the file of the GUI.
    _write(repo, "packages/one/AGENTS.md", _HEADING + "c" * 12_768)
    [problem] = _size_problems(repo)
    assert problem.startswith("packages/one/AGENTS.md: ")
    assert "AGENTS.md (10,000) + packages/AGENTS.md (10,000)" in problem
    assert "packages/two" not in problem


def test_file_below_the_list_of_features_is_told_where_to_put_its_rules(
    repo: Path,
) -> None:
    """Codex loads the list before such a file, so its rules would be cut off."""
    _write(repo, _FILE_WITH_LIST, "# Rules\n" + _HEADING + "a" * 32_768)
    _write(repo, "apps/editor-gui/src/AGENTS.md", "# More rules\n")
    [problem] = _size_problems(repo)
    assert problem.startswith("apps/editor-gui/src/AGENTS.md: ")
    assert "Put the rules into that file, before the list" in problem


def test_bytes_are_counted_with_the_line_ends_of_the_repository(repo: Path) -> None:
    _write(repo, "AGENTS.md", "ä" * 12_000)
    assert _size_problems(repo) == []
    _write(repo, "AGENTS.md", "ä" * 12_001)
    assert "24,002 bytes" in _size_problems(repo)[0]

    _write(repo, "AGENTS.md", b"a\r\n" * 12_000)
    assert _size_problems(repo) == []
    _write(repo, "AGENTS.md", b"a\r\n" * 12_001)
    assert "24,002 bytes" in _size_problems(repo)[0]


def test_ignored_files_do_not_count(repo: Path) -> None:
    _write(repo, ".gitignore", ".claude/\n")
    _write(repo, ".claude/worktrees/one/AGENTS.md", "a" * 40_000)
    _write(repo, ".github/AGENTS.md", "a")
    assert _agents_files(repo) == [".github/AGENTS.md"]


@pytest.mark.parametrize("line_end", ["\n", "\r\n"])
def test_section_behind_the_list_fails(repo: Path, line_end: str) -> None:
    text = (
        f"# App\n\n## Rules\n\n{_HEADING}\n- a feature\n\n### Part of the list\n\n"
        "```bash\n# a comment\n```\n"
    )
    _write(repo, _FILE_WITH_LIST, text.replace("\n", line_end))
    assert _list_problems(repo) == []

    _write(repo, _FILE_WITH_LIST, (text + "\n## New Rules\n").replace("\n", line_end))
    [problem] = _list_problems(repo)
    assert problem.startswith(f'{_FILE_WITH_LIST}: the section "New Rules" is behind')
    assert "agents may not see it" in problem


def test_list_named_in_a_code_block_does_not_end_the_rules(repo: Path) -> None:
    rules = f"````\n```\n{_HEADING}````\n" + "a" * 32_768 + "\n"
    _write(repo, _FILE_WITH_LIST, rules + _HEADING)
    [problem] = _size_problems(repo)
    assert f"({len(rules):,})" in problem


def test_claude_md_is_needed_beside_each_agents_md(repo: Path) -> None:
    _write(repo, "AGENTS.md", "# Rules\n")
    _write(repo, "CLAUDE.md", b"# CLAUDE.md\r\n\r\n@AGENTS.md\r\n")
    _write(repo, "packages/one/AGENTS.md", "# Rules\n")
    [problem] = _claude_problems(repo)
    assert problem.startswith("packages/one/AGENTS.md: there is no CLAUDE.md beside it")

    _write(repo, "packages/one/CLAUDE.md", "The rules are in AGENTS.md.\n")
    [problem] = _claude_problems(repo)
    assert problem.startswith("packages/one/CLAUDE.md does not refer to")

    _write(repo, "packages/one/CLAUDE.md", "@AGENTS.md\n")
    assert _claude_problems(repo) == []
