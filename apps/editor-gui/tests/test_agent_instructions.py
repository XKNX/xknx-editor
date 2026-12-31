"""Keep the AGENTS.md files within what every coding agent loads, and their index of the features
and skills complete.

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

_INDEX = "AGENTS.md"
_DETAILS = "docs/features"
_SKILLS = ".agents/skills"

_WHAT_TO_DO = f"Shorten a rule, or move details of a feature to a file in {_DETAILS}/."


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


def _size_problems(root: Path) -> list[str]:
    problems: list[str] = []
    files = _agents_files(root)
    for name in files:
        size = len(_read(root / name))
        if size > _GEMINI_LIMIT:
            problems.append(
                f"{name} has {size:,} bytes, but Gemini loads only {_GEMINI_LIMIT:,} of one "
                f"file. {_WHAT_TO_DO}"
            )
        folders = Path(name).parent.parents
        loaded = [
            file for file in files if file != name and Path(file).parent in folders
        ] + [name]
        sizes = {file: len(_read(root / file)) for file in loaded}
        if (total := sum(sizes.values())) > _CODEX_LIMIT:
            parts = " + ".join(f"{file} ({size:,})" for file, size in sizes.items())
            problems.append(
                f"{name}: an agent in this folder gets {total:,} bytes of instructions, but "
                f"Codex loads only {_CODEX_LIMIT:,}: {parts}. {_WHAT_TO_DO}"
            )
    return problems


def _index_problems(root: Path) -> list[str]:
    """The files of the features that the index names but do not exist, and the other way round."""
    # As a link on GitHub takes them: from the main folder, in the spelling of the file.
    text = _read(root / _INDEX).decode()
    named = set(re.findall(rf"\]\(({_DETAILS}/[^)#]+)", text))
    folder = root / _DETAILS
    files = {
        path.relative_to(root).as_posix()
        for path in folder.rglob("*")
        if path.is_file() and not path.name.startswith(".")
    }
    return [
        f"{_INDEX} names {name}, but there is no such file."
        for name in sorted(named - files)
    ] + [
        f'{name} is not in the index: add a line with a link to it to "Features" in {_INDEX}.'
        for name in sorted(files - named)
    ]


def _skill_problems(root: Path) -> list[str]:
    """The skills AGENTS.md names but do not exist, and the other way round. Claude Code does not
    look in .agents/skills, so it only finds a skill that is named there."""
    text = _read(root / _INDEX).decode()
    named = set(re.findall(rf"\]\(({re.escape(_SKILLS)}/[^)#]+)", text))
    files = {
        path.relative_to(root).as_posix()
        for path in (root / _SKILLS).glob("*/SKILL.md")
    }
    return [
        f"{_INDEX} names {name}, but there is no such file."
        for name in sorted(named - files)
    ] + [
        f'{name} is not named: add a line with a link to it to "Skills" in {_INDEX}.'
        for name in sorted(files - named)
    ]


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
    assert {"AGENTS.md", "apps/editor-gui/AGENTS.md"} <= set(_agents_files(checkout))
    assert any((checkout / _DETAILS).glob("*.md"))


def test_instructions_are_within_what_agents_load(checkout: Path) -> None:
    problems = _size_problems(checkout)
    assert not problems, "\n".join(problems)


def test_index_names_every_file_of_a_feature(checkout: Path) -> None:
    problems = _index_problems(checkout)
    assert not problems, "\n".join(problems)


def test_agents_md_names_every_skill(checkout: Path) -> None:
    problems = _skill_problems(checkout)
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


def test_folder_up_to_the_limit_passes_and_one_byte_more_fails(repo: Path) -> None:
    _write(repo, "AGENTS.md", "a" * 20_000)
    _write(repo, "apps/one/AGENTS.md", "b" * 12_768)
    assert _size_problems(repo) == []

    _write(repo, "apps/one/AGENTS.md", "b" * 12_769)
    [problem] = _size_problems(repo)
    assert problem.startswith("apps/one/AGENTS.md: ")
    assert "32,769 bytes" in problem
    assert "32,768" in problem
    assert "AGENTS.md (20,000) + apps/one/AGENTS.md (12,769)" in problem
    assert "move details of a feature to a file in docs/features/" in problem


@pytest.mark.parametrize("name", ["AGENTS.md", "apps/one/AGENTS.md"])
def test_each_file_has_a_limit_of_its_own(repo: Path, name: str) -> None:
    _write(repo, name, "a" * 24_000)
    assert _size_problems(repo) == []

    _write(repo, name, "a" * 24_001)
    [problem] = _size_problems(repo)
    assert problem.startswith(f"{name} has 24,001 bytes")
    assert "24,000" in problem
    assert "Shorten a rule" in problem


def test_file_counts_with_all_those_above_it(repo: Path) -> None:
    _write(repo, "AGENTS.md", "a" * 10_000)
    _write(repo, "packages/AGENTS.md", "b" * 10_000)
    _write(repo, "packages/one/AGENTS.md", "c" * 12_768)
    # Not above the others, so it counts for itself only.
    _write(repo, "packages/two/AGENTS.md", "d" * 12_768)
    assert _size_problems(repo) == []

    _write(repo, "packages/one/AGENTS.md", "c" * 12_769)
    [problem] = _size_problems(repo)
    assert problem.startswith("packages/one/AGENTS.md: ")
    assert "AGENTS.md (10,000) + packages/AGENTS.md (10,000)" in problem
    assert "packages/two" not in problem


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


def test_index_and_files_have_to_match(repo: Path) -> None:
    index = "- **USB**: interfaces - [usb.md](docs/features/usb.md)\r\n- **Logger**\r\n"
    _write(repo, "AGENTS.md", index)
    [problem] = _index_problems(repo)
    assert problem == "AGENTS.md names docs/features/usb.md, but there is no such file."

    # Also in a file system that takes both spellings for the same: GitHub does not.
    _write(repo, "docs/features/USB.md", "# USB\n")
    assert len(_index_problems(repo)) == 2
    (repo / "docs/features/USB.md").unlink()

    _write(repo, "docs/features/usb.md", "# USB\n")
    assert _index_problems(repo) == []

    _write(repo, "docs/features/tools/new.md", "# New\n")
    # Naming it without a link is not enough.
    _write(repo, "AGENTS.md", index + "docs/features/tools/new.md\n")
    [problem] = _index_problems(repo)
    assert problem.startswith("docs/features/tools/new.md is not in the index")


def test_skills_and_their_links_have_to_match(repo: Path) -> None:
    _write(repo, "AGENTS.md", "- Import: [import](.agents/skills/import/SKILL.md)\n")
    [problem] = _skill_problems(repo)
    assert problem.startswith("AGENTS.md names .agents/skills/import/SKILL.md, but")

    _write(repo, ".agents/skills/import/SKILL.md", "# Import\n")
    # A file that belongs to a skill needs no line of its own.
    _write(repo, ".agents/skills/import/reference.md", "# Details\n")
    assert _skill_problems(repo) == []

    _write(repo, ".agents/skills/export/SKILL.md", "# Export\n")
    [problem] = _skill_problems(repo)
    assert problem.startswith(".agents/skills/export/SKILL.md is not named")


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
