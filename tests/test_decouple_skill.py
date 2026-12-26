"""The decoupling recipe is kept as a skill, and both architecture skills point to it (issue #4783)."""

from pathlib import Path

SKILLS = Path(__file__).resolve().parents[1] / "skills"
RECIPE = SKILLS / "dev-org-decouple" / "SKILL.md"


def test_the_recipe_gives_each_step_with_its_real_example() -> None:
    text = RECIPE.read_text(encoding="utf-8")
    anchors = ("dev-org quality --edges", "#4780", "#4724", "#4733", "ADR-DEV-012", "#4060", "#4775", "#4776")
    for anchor in anchors:
        assert anchor in text, anchor


def test_both_architecture_skills_link_the_recipe_and_the_host_one_names_any_language() -> None:
    for name in ("dev-org-architecture", "dev-org-host-architecture"):
        text = (SKILLS / name / "SKILL.md").read_text(encoding="utf-8")
        assert "../dev-org-decouple/SKILL.md" in text, name
    assert "any language" in (SKILLS / "dev-org-host-architecture" / "SKILL.md").read_text(encoding="utf-8")
