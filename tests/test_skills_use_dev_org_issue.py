"""Skills and experts send an issue edit through dev-org (issue #5181).

An agent that edits an issue's body with GitHub's own tool goes past dev-org,
and the stored backlog of epic #4283 then writes over the edit. These tests
keep every guide an agent loads on ``dev-org issue edit``.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GUIDE_FOLDERS = ("skills", ".claude/skills", "experts")
GH_ISSUE_EDIT = re.compile(r"\bgh\s+issue\s+edit\b")
DEV_ORG_EDIT = "dev-org issue edit <issue> --body-file FILE"


def guide_files(root: Path) -> list[Path]:
    """Every Markdown file under the folders whose text agents load."""
    found: list[Path] = []
    for folder in GUIDE_FOLDERS:
        found.extend(sorted((root / folder).rglob("*.md")))
    return found


def gh_issue_edit_lines(root: Path) -> list[str]:
    """Each line, as path:number, that tells an agent to run ``gh issue edit``."""
    hits: list[str] = []
    for path in guide_files(root):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if GH_ISSUE_EDIT.search(line):
                hits.append(f"{path.relative_to(root)}:{number}")
    return hits


def test_no_guide_tells_an_agent_to_run_gh_issue_edit() -> None:
    hits = gh_issue_edit_lines(ROOT)
    assert not hits, f"use `{DEV_ORG_EDIT}` instead of `gh issue edit` in: {hits}"


def test_the_guard_finds_gh_issue_edit_in_a_made_up_skill(tmp_path: Path) -> None:
    skill = tmp_path / "skills" / "example" / "SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("Fix the body:\n`gh issue edit 12 --body-file b.md`\n", encoding="utf-8")
    (tmp_path / "experts").mkdir()
    (tmp_path / "experts" / "fine.md").write_text("Run `gh issue view 12`.\n", encoding="utf-8")
    assert gh_issue_edit_lines(tmp_path) == ["skills/example/SKILL.md:2"]


def test_skills_that_edit_issues_name_dev_org_issue_edit() -> None:
    for name in ("dev-org-backlog", "dev-org-narrow-contract"):
        text = (ROOT / "skills" / name / "SKILL.md").read_text(encoding="utf-8")
        assert DEV_ORG_EDIT in " ".join(text.split()), name


def test_backlog_skill_says_why_the_edit_goes_through_dev_org() -> None:
    text = " ".join((ROOT / "skills" / "dev-org-backlog" / "SKILL.md").read_text(encoding="utf-8").split())
    assert "because the stored backlog of epic #4283 must see it" in text
