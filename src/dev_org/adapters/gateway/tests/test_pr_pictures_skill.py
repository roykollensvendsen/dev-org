"""The skill for pull request pictures says when, how, the look and where (issue #5722).

It points to dev-org's own composing code rather than a copy, so the files
and names it points to must still exist.
"""

from __future__ import annotations

import re
from pathlib import Path

from dev_org.adapters.gateway.pr_shots import compose
from dev_org.adapters.gateway.pr_shots.text import BRANCH

ROOT = Path(__file__).resolve().parents[5]
SKILL = ROOT / "skills" / "dev-org-pr-pictures" / "SKILL.md"


def _text() -> str:
    return " ".join(SKILL.read_text(encoding="utf-8").split())


def test_the_skill_covers_when_how_the_look_and_the_storage_order() -> None:
    text = _text()
    assert "## 1. When pictures are needed" in text
    assert "chromium --headless=new" in text
    assert "program's own capture command" in text
    for rule in ("Whole windows, no close-ups", "red BEFORE", "green AFTER", "space between", "red box"):
        assert rule in text, rule
    assert "in the pull request's description" in text
    order = [text.index(step) for step in ("Dev-org can write", "GitHub's own attachments", "last resort")]
    assert order == sorted(order)
    assert "refuses deletion" in text


def test_the_skill_names_no_machine_person_or_employer() -> None:
    text = _text().lower()
    for name in ("roy", "hymatek", "hy-svc1", "redmine", "~/.claude", "/home/"):
        assert name not in text, name


def test_the_skill_points_to_the_composing_code_instead_of_a_copy() -> None:
    text = _text()
    named = re.findall(r"`(src/[\w./-]+\.py)`", text)
    assert "src/dev_org/adapters/gateway/pr_shots/compose.py" in named
    assert all((ROOT / n).is_file() for n in named), named
    assert f"`{BRANCH}`" in text
    assert "compose.compose(before, after)" in text
    assert callable(compose.compose)
    assert "RED" not in text
    assert compose.RED not in text


def test_the_agent_guide_lists_the_skill() -> None:
    guide = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "(skills/dev-org-pr-pictures/SKILL.md)" in guide
