"""Each module's agent file states its job in one sentence (MOD-R1, issue #5518).

A module is a folder under ``src/dev_org`` that holds a ``module.toml``. Its
agent file, ``AGENTS.md`` beside it, opens its "What it is for" section (or a
``Responsibility:`` line) with one sentence of at most 200 characters. A
sentence that needs an "and" only warns: MOD-R1 calls such a module a
candidate to split, not a broken one.
"""

from __future__ import annotations

import re
import warnings
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "src" / "dev_org"
SENTENCE_LIMIT = 200
_PURPOSE = re.compile(r"^## What it is for[ \t]*\n+(.*)", re.DOTALL | re.MULTILINE)
_RESPONSIBILITY = re.compile(r"^Responsibility:[ \t]*(.*)", re.DOTALL | re.MULTILINE)
_HEADING = re.compile(r"^[ \t]*#{1,6}(?:[ \t]|$)")
_SENTENCE = re.compile(r"(.+?[.!?])(?=\s|$)", re.DOTALL)
_AND = re.compile(r"\band\b", re.IGNORECASE)


class TwoJobsWarning(UserWarning):
    """A module whose job sentence needs an "and": a candidate to split."""


def _module_folders(package: Path = PACKAGE) -> list[Path]:
    return sorted(toml.parent for toml in package.rglob("module.toml"))


def folders_without_agent_file(package: Path) -> list[Path]:
    """The module folders under ``package`` that hold no ``AGENTS.md``."""
    return [folder for folder in _module_folders(package) if not (folder / "AGENTS.md").is_file()]


def sentence_problem(agents: Path) -> str:
    """Why an agent file's first sentence fails MOD-R1, naming the file, or ``""``."""
    sentence = first_sentence(agents.read_text(encoding="utf-8"))
    if not sentence:
        return f"{agents} states no job in a first sentence"
    if len(sentence) > SENTENCE_LIMIT:
        return f"{agents}: first sentence is {len(sentence)} characters, over {SENTENCE_LIMIT}"
    return ""


def _agent_files() -> list[Path]:
    return [folder / "AGENTS.md" for folder in _module_folders() if (folder / "AGENTS.md").is_file()]


def _opening_paragraph(text: str) -> str:
    match = _PURPOSE.search(text) or _RESPONSIBILITY.search(text)
    return _first_paragraph(match.group(1)) if match else ""


def _first_paragraph(text: str) -> str:
    """The lines up to the first blank line or heading, joined on single spaces."""
    lines: list[str] = []
    for line in text.splitlines():
        if not line.strip() or _HEADING.match(line):
            break
        lines.append(line)
    return " ".join(" ".join(lines).split())


def first_sentence(text: str) -> str:
    """The first sentence of an agent file's statement of its job, or ``""``."""
    match = _SENTENCE.match(_opening_paragraph(text))
    return match.group(1) if match else ""


def joins_two_jobs(sentence: str) -> bool:
    return _AND.search(sentence) is not None


def _name(path: Path) -> str:
    return str(path.relative_to(ROOT))


def test_every_module_folder_has_an_agent_file() -> None:
    missing = [_name(f) for f in folders_without_agent_file(PACKAGE)]
    assert not missing, f"module folders without an AGENTS.md (MOD-R1): {missing}"


@pytest.mark.parametrize("agents", _agent_files(), ids=_name)
def test_a_module_s_agent_file_opens_with_one_short_sentence(agents: Path) -> None:
    problem = sentence_problem(agents)
    assert not problem, problem


def _module(package: Path, name: str, guide: str | None) -> Path:
    folder = package / name
    folder.mkdir(parents=True)
    (folder / "module.toml").write_text("", encoding="utf-8")
    if guide is not None:
        (folder / "AGENTS.md").write_text(guide, encoding="utf-8")
    return folder


def test_a_module_folder_without_an_agent_file_is_named(tmp_path: Path) -> None:
    _module(tmp_path, "kept", "## What it is for\n\nIt keeps things.\n")
    bare = _module(tmp_path, "bare", None)
    (tmp_path / "plain").mkdir()
    assert folders_without_agent_file(tmp_path) == [bare]


def test_a_missing_job_sentence_fails_and_names_the_file(tmp_path: Path) -> None:
    agents = _module(tmp_path, "silent", "# Silent\n\nRead this file.\n") / "AGENTS.md"
    assert sentence_problem(agents) == f"{agents} states no job in a first sentence"


def test_a_job_sentence_over_200_characters_fails_and_names_the_file(tmp_path: Path) -> None:
    long = "It " + "x" * (SENTENCE_LIMIT - 3) + "."
    agents = _module(tmp_path, "wordy", f"## What it is for\n\n{long}\n") / "AGENTS.md"
    expected = f"{agents}: first sentence is {SENTENCE_LIMIT + 1} characters, over {SENTENCE_LIMIT}"
    assert sentence_problem(agents) == expected


def test_a_job_sentence_of_200_characters_passes(tmp_path: Path) -> None:
    exact = "It " + "x" * (SENTENCE_LIMIT - 4) + "."
    agents = _module(tmp_path, "exact", f"## What it is for\n\n{exact}\n") / "AGENTS.md"
    assert sentence_problem(agents) == ""


@pytest.mark.parametrize("agents", _agent_files(), ids=_name)
def test_a_sentence_that_joins_two_jobs_only_warns(agents: Path) -> None:
    _warn_for(agents, _name(agents.parent))


def test_the_first_sentence_is_read_from_the_job_section() -> None:
    text = "# X\n\nRead this file.\n\n## What it is for\n\nIt reads\nthe board. More here.\n\n## Other\n"
    assert first_sentence(text) == "It reads the board."


def test_the_first_sentence_is_read_from_a_responsibility_line() -> None:
    assert first_sentence("# X\n\nResponsibility: one job (spec.md).\nMore.\n") == "one job (spec.md)."


def test_an_empty_job_section_followed_by_a_heading_fails_and_names_the_file(tmp_path: Path) -> None:
    guide = "## What it is for\n## Where it stands\nIt reads the board.\n"
    agents = _module(tmp_path, "hollow", guide) / "AGENTS.md"
    assert sentence_problem(agents) == f"{agents} states no job in a first sentence"


def test_a_wrapped_line_opening_on_an_issue_number_stays_in_the_sentence() -> None:
    text = "## What it is for\n\nIt watches lanes (issue\n#3613). More here.\n"
    assert first_sentence(text) == "It watches lanes (issue #3613)."


def test_a_file_without_a_job_statement_has_no_first_sentence() -> None:
    assert first_sentence("# X\n\nRead this file.\n") == ""


def test_an_and_in_the_sentence_warns_and_does_not_fail(tmp_path: Path) -> None:
    module = tmp_path / "two"
    module.mkdir()
    agents = module / "AGENTS.md"
    agents.write_text("## What it is for\n\nIt reads and writes.\n", encoding="utf-8")
    with pytest.warns(TwoJobsWarning, match="two is a candidate to split"):
        _warn_for(agents, module.name)


def _warn_for(agents: Path, module: str) -> None:
    sentence = first_sentence(agents.read_text(encoding="utf-8"))
    if joins_two_jobs(sentence):
        warnings.warn(f"{module} is a candidate to split: {sentence}", TwoJobsWarning, stacklevel=1)


def test_a_sentence_with_one_job_does_not_warn() -> None:
    assert not joins_two_jobs("This folder answers questions about a directed graph.")
    assert joins_two_jobs("It reads the board and opens pull requests.")
