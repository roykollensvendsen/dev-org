"""Skills stay small and experts stay thin (MOD-R8, issue #1461).

A skill is a recipe for one task in ``skills/<name>/SKILL.md``, at most 120
lines. A module expert is a module's ``AGENTS.md`` under ``src/``; a domain
expert is ``experts/<domain>.md``. Each expert is at most 60 lines and names
the skills it loads, every one of which must exist. That every module folder
has an agent file stating its job in one sentence (MOD-R1) is checked in
``tests/test_module_agent_sentence.py``.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from dev_org.model.board.board_files import EXPERT_LIMIT

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "skills"
EXPERTS = ROOT / "experts"
SKILL_LIMIT = 120
DOMAINS = (
    "github-and-merge",
    "ci-and-checks",
    "terminal-usability",
    "specification-and-docs",
    "testing",
)
SKILL_NAME = re.compile(r"\b(dev-org-[a-z0-9-]+)\b")
SKILLS_HEADING = "## Skills"


def _skill_files() -> list[Path]:
    return sorted(SKILLS.glob("*/SKILL.md"))


def _module_experts() -> list[Path]:
    return sorted((ROOT / "src").rglob("AGENTS.md"))


def _domain_experts() -> list[Path]:
    return sorted(EXPERTS.glob("*.md"))


def _lines(path: Path) -> int:
    return len(path.read_text(encoding="utf-8").splitlines())


def _named_skills(path: Path) -> list[str]:
    """The skills an expert loads: the names in its ``## Skills`` section."""
    text = path.read_text(encoding="utf-8")
    start = text.find(SKILLS_HEADING)
    if start < 0:
        return []
    section = text[start + len(SKILLS_HEADING) :]
    end = section.find("\n## ")
    section = section if end < 0 else section[:end]
    return sorted(set(SKILL_NAME.findall(section)))


@pytest.mark.parametrize("skill", _skill_files(), ids=lambda p: p.parent.name)
def test_a_skill_holds_at_most_120_lines(skill: Path) -> None:
    assert _lines(skill) <= SKILL_LIMIT, f"{skill.relative_to(ROOT)} is over {SKILL_LIMIT} lines"


@pytest.mark.parametrize("skill", _skill_files(), ids=lambda p: p.parent.name)
def test_a_skill_s_links_to_other_skills_resolve(skill: Path) -> None:
    text = skill.read_text(encoding="utf-8")
    for name in re.findall(r"\(\.\./([a-z0-9-]+)/SKILL\.md\)", text):
        assert (SKILLS / name / "SKILL.md").is_file(), f"{skill.parent.name} points to missing {name}"


def test_the_five_domain_experts_exist() -> None:
    assert sorted(p.stem for p in _domain_experts()) == sorted(DOMAINS)


@pytest.mark.parametrize(
    "expert", _module_experts() + _domain_experts(), ids=lambda p: str(p.relative_to(ROOT))
)
def test_an_expert_holds_at_most_60_lines(expert: Path) -> None:
    assert _lines(expert) <= EXPERT_LIMIT, f"{expert.relative_to(ROOT)} is over {EXPERT_LIMIT} lines"


@pytest.mark.parametrize("expert", _domain_experts(), ids=lambda p: p.stem)
def test_a_domain_expert_names_what_it_covers_and_only_skills_that_exist(expert: Path) -> None:
    text = expert.read_text(encoding="utf-8")
    assert "## Covers" in text, f"{expert.name} does not say what it covers"
    named = _named_skills(expert)
    assert named, f"{expert.name} names no skills"
    missing = [n for n in named if not (SKILLS / n / "SKILL.md").is_file()]
    assert not missing, f"{expert.name} names skills that do not exist: {missing}"


def test_the_terminal_view_s_agent_file_names_its_skills_the_same_way() -> None:
    agents = ROOT / "src" / "dev_org" / "entries" / "tui" / "AGENTS.md"
    named = _named_skills(agents)
    assert "dev-org-tui-responsiveness" in named
    assert "dev-org-tui-walkthrough" in named
    assert all((SKILLS / n / "SKILL.md").is_file() for n in named)


def test_the_specification_states_mod_r8_with_its_limits() -> None:
    spec = (ROOT / "dev-org-specification.md").read_text(encoding="utf-8")
    rule = spec[spec.index("**MOD-R8.") :].split("\n\n", 1)[0]
    for phrase in ("one task", "at most 120 lines", "at most 60 lines", "experts/<domain>.md"):
        assert phrase in rule


def test_named_skills_reads_only_the_skills_section(tmp_path: Path) -> None:
    path = tmp_path / "x.md"
    path.write_text(
        "# X\n\nSee dev-org-elsewhere.\n\n## Skills\n\n- dev-org-a\n- dev-org-b\n\n## Other\n\ndev-org-c\n",
        encoding="utf-8",
    )
    assert _named_skills(path) == ["dev-org-a", "dev-org-b"]
