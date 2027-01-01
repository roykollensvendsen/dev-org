"""The skill for narrowing a wide contract says what a next epic needs (issue #3007).

Its worked example is real code, so the names it points to must still exist.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "skills"
SKILL = SKILLS / "dev-org-narrow-contract" / "SKILL.md"


def _sections() -> dict[str, str]:
    """Each numbered section of the skill by its heading, on one line."""
    parts = SKILL.read_text(encoding="utf-8").split("\n## ")[1:]
    split = [part.partition("\n") for part in parts]
    return {heading: " ".join(body.split()) for heading, _newline, body in split}


def test_the_skill_covers_finding_cutting_and_the_shrinking_list() -> None:
    assert len(SKILL.read_text(encoding="utf-8").splitlines()) <= 120
    sections = _sections()

    assert "Narrow it when all three hold" in sections["1. Find one worth narrowing"]
    steps = sections["3. Cut the work into steps"]
    assert "one step per file group" in steps
    assert "Look for a duplicate before filing" in steps
    guard = sections["4. Guard it with a list that shrinks"]
    assert "This list must become empty" in guard
    assert "When the list is empty, delete the list" in guard


def test_the_skill_names_its_example_and_one_style_and_is_linked() -> None:
    text = SKILL.read_text(encoding="utf-8")
    assert "The worked example is epic #2917" in text

    style = _sections()["2. Choose how to write a small contract"]
    assert style.count("**Use this: shared contracts") == 1
    assert style.count("**Not this: a contract of its own") == 1

    architecture = (SKILLS / "dev-org-architecture" / "SKILL.md").read_text(encoding="utf-8")
    assert "(../dev-org-narrow-contract/SKILL.md)" in architecture


def test_the_code_the_skill_points_to_exists() -> None:
    text = SKILL.read_text(encoding="utf-8")
    named = re.findall(r"`((?:src|core|tests|docs)/[\w./-]+\.\w+)`", text)
    assert named
    missing = [n for n in named if not ((ROOT / n).is_file() or (ROOT / "src/dev_org" / n).is_file())]
    assert not missing, f"the skill points to files that are gone: {missing}"

    handover = (ROOT / "src/dev_org/core/delivery/attempts/handover.py").read_text(encoding="utf-8")
    assert "class HandoverRecords(AttemptStore, EventStore, Protocol)" in handover
