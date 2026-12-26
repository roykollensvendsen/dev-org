"""The grooming rules an idle lane's engine follows (issue #1315).

People groom a stuck board by the section "Grooming a stuck backlog" of the
backlog skill. The idle lane's engine gets the same section ahead of its
brief, read from the checkout on every proposal, so a change to the skill
reaches the engine without a code change. A checkout without the section
gives the brief alone; the proposal is still checked before it is posted.
"""

from __future__ import annotations

from pathlib import Path

#: The backlog skill, relative to the checkout the loop runs in.
SKILL_PATH = Path("skills/dev-org-backlog/SKILL.md")
#: The heading of the section the engine is given.
SECTION = "## Grooming a stuck backlog"


def grooming_section(skill: Path = SKILL_PATH) -> str:
    """The skill's grooming section, heading included; empty when absent."""
    try:
        text = skill.read_text(encoding="utf-8")
    except OSError:
        return ""
    lines = text.splitlines()
    try:
        start = next(i for i, line in enumerate(lines) if line.strip() == SECTION)
    except StopIteration:
        return ""
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    return "\n".join(lines[start:end]).strip()


def with_rules(brief: str, skill: Path = SKILL_PATH) -> str:
    """The brief with the skill's grooming rules ahead of it, when they exist."""
    section = grooming_section(skill)
    if not section:
        return brief
    return (
        "Follow these grooming rules, taken from the backlog skill people use. "
        "A proposal that breaks them is not posted.\n\n"
        f"{section}\n\n---\n\n{brief}"
    )


__all__ = ["SECTION", "SKILL_PATH", "grooming_section", "with_rules"]
