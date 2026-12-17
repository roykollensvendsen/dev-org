"""Each module names its maintainers, and dev-org finds them (issue #1458)."""

from __future__ import annotations

from pathlib import Path

from dev_org.core import maintainers

ROOT = Path(__file__).resolve().parents[1]


def _repo(tmp_path: Path) -> Path:
    """A small repository with two modules and one domain expert."""
    (tmp_path / "experts").mkdir()
    skills = "# View\n\n## Skills\n\n- skill-a: first\n- skill-b: second\n"
    (tmp_path / "experts" / "view.md").write_text(skills)
    for name, skill in (("view", "skill-a"), ("store", "skill-c")):
        folder = tmp_path / "src" / name
        folder.mkdir(parents=True)
        (folder / "AGENTS.md").write_text(f"# {name}\n\n## Skills\n\n- {skill}: own\n")
        (folder / "module.toml").write_text(
            f'[module]\nname = "app.{name}"\nuses = []\n\n[maintainers]\n'
            f'expert = "src/{name}/AGENTS.md"\nexperts = ["experts/view.md"]\n'
            f'engine = "claude"\nowner = "{name}-owner"\n'
        )
    return tmp_path


def test_the_terminal_view_names_its_maintainers():
    (view,) = [module for module in maintainers.load_modules(ROOT) if module.name == "dev_org.tui"]
    assert view.expert == "src/dev_org/tui/AGENTS.md"
    assert "experts/terminal-usability.md" in view.experts
    assert view.engine
    assert view.owner


def test_every_maintainers_table_names_files_that_exist():
    assert maintainers.missing_files(ROOT) == []


def test_a_table_naming_a_missing_file_is_refused(tmp_path):
    repo = _repo(tmp_path)
    (repo / "experts" / "view.md").unlink()
    problems = maintainers.missing_files(repo)
    assert any("experts/view.md" in line for line in problems)


def test_a_path_inside_a_module_finds_it(tmp_path):
    found = maintainers.modules_for(["src/view/app.py"], maintainers.load_modules(_repo(tmp_path)))
    assert [module.name for module in found] == ["app.view"]
    assert found[0].owner == "view-owner"


def test_paths_across_two_modules_find_both(tmp_path):
    modules = maintainers.load_modules(_repo(tmp_path))
    found = maintainers.modules_for(["src/view/a.py", "src/store/b.py"], modules)
    assert sorted(module.name for module in found) == ["app.store", "app.view"]


def test_a_path_in_no_module_finds_none(tmp_path):
    assert maintainers.modules_for(["README.md"], maintainers.load_modules(_repo(tmp_path))) == []
    assert maintainers.brief(["README.md"], tmp_path) == ""


def test_the_brief_for_one_module_names_its_experts_and_skills(tmp_path):
    text = maintainers.brief(["src/view/a.py"], _repo(tmp_path))
    assert "src/view/AGENTS.md" in text
    assert "experts/view.md" in text
    assert "skills/skill-a/SKILL.md" in text
    assert "skill-c" not in text


def test_the_brief_for_two_modules_names_each_expert_and_skill_once(tmp_path):
    text = maintainers.brief(["src/view/a.py", "src/store/b.py"], _repo(tmp_path))
    for name in ("src/view/AGENTS.md", "src/store/AGENTS.md", "experts/view.md", "skills/skill-a/SKILL.md"):
        assert text.count(name) == 1, name
    assert "skills/skill-c/SKILL.md" in text
