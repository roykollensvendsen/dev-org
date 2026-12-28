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
_PURPOSE = re.compile(r"^## What it is for[ \t]*\n+(.*?)(?:\n[ \t]*\n|\Z)", re.DOTALL | re.MULTILINE)
_RESPONSIBILITY = re.compile(r"^Responsibility:[ \t]*(.*?)(?:\n[ \t]*\n|\Z)", re.DOTALL | re.MULTILINE)
_SENTENCE = re.compile(r"(.+?[.!?])(?=\s|$)", re.DOTALL)
_AND = re.compile(r"\band\b", re.IGNORECASE)


class TwoJobsWarning(UserWarning):
    """A module whose job sentence needs an "and": a candidate to split."""


def _module_folders() -> list[Path]:
    return sorted(toml.parent for toml in PACKAGE.rglob("module.toml"))


def _agent_files() -> list[Path]:
    return [folder / "AGENTS.md" for folder in _module_folders() if (folder / "AGENTS.md").is_file()]


def _opening_paragraph(text: str) -> str:
    match = _PURPOSE.search(text) or _RESPONSIBILITY.search(text)
    return " ".join(match.group(1).split()) if match else ""


def first_sentence(text: str) -> str:
    """The first sentence of an agent file's statement of its job, or ``""``."""
    match = _SENTENCE.match(_opening_paragraph(text))
    return match.group(1) if match else ""


def joins_two_jobs(sentence: str) -> bool:
    return _AND.search(sentence) is not None


def _name(path: Path) -> str:
    return str(path.relative_to(ROOT))


def test_every_module_folder_has_an_agent_file() -> None:
    missing = [_name(f) for f in _module_folders() if not (f / "AGENTS.md").is_file()]
    assert not missing, f"module folders without an AGENTS.md (MOD-R1): {missing}"


@pytest.mark.parametrize("agents", _agent_files(), ids=_name)
def test_a_module_s_agent_file_opens_with_one_short_sentence(agents: Path) -> None:
    sentence = first_sentence(agents.read_text(encoding="utf-8"))
    assert sentence, f"{_name(agents)} states no job in a first sentence"
    assert len(sentence) <= SENTENCE_LIMIT, (
        f"{_name(agents)}: first sentence is {len(sentence)} characters, over {SENTENCE_LIMIT}"
    )


@pytest.mark.parametrize("agents", _agent_files(), ids=_name)
def test_a_sentence_that_joins_two_jobs_only_warns(agents: Path) -> None:
    _warn_for(agents, _name(agents.parent))


def test_the_first_sentence_is_read_from_the_job_section() -> None:
    text = "# X\n\nRead this file.\n\n## What it is for\n\nIt reads\nthe board. More here.\n\n## Other\n"
    assert first_sentence(text) == "It reads the board."


def test_the_first_sentence_is_read_from_a_responsibility_line() -> None:
    assert first_sentence("# X\n\nResponsibility: one job (spec.md).\nMore.\n") == "one job (spec.md)."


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
