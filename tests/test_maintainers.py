"""Each module names its maintainers, and dev-org finds them (issue #1458)."""

from __future__ import annotations

from typing import TYPE_CHECKING

from dev_org.core import maintainers

if TYPE_CHECKING:
    from pathlib import Path


def _repo(tmp_path: Path) -> Path:
    """A small repository with two modules that name their maintainers."""
    (tmp_path / "experts").mkdir()
    (tmp_path / "experts" / "view.md").write_text(
        "# View\n\n## Skills\n\n- tui-keys: fast keys\n- arch: rules\n"
    )
    (tmp_path / "experts" / "tests.md").write_text(
        "# Tests\n\n## Skills\n\n- verify: checks\n- arch: rules\n"
    )
    for name, experts in (
        ("tui", '["experts/view.md", "experts/tests.md"]'),
        ("agents", '["experts/tests.md"]'),
    ):
        folder = tmp_path / "src" / "pkg" / name
        folder.mkdir(parents=True)
        (folder / "AGENTS.md").write_text(f"# {name}\n")
        (folder / "module.toml").write_text(
            f'[module]\nname = "pkg.{name}"\n\n[maintainers]\nmodule_expert = "AGENTS.md"\n'
            f'experts = {experts}\nengine = "claude"\nowner = "someone"\n'
        )
    return tmp_path


def test_the_terminal_views_table_is_filled_in_and_names_files_that_exist() -> None:
    root = maintainers.default_root()
    tables = {table.module: table for table in maintainers.read_all(root)}
    view = tables["dev_org.tui"]
    assert view.module_expert == "src/dev_org/tui/AGENTS.md"
    assert view.experts
    assert view.engine
    assert view.owner
    assert maintainers.problems(tables.values(), root) == []


def test_a_table_that_names_a_missing_file_is_refused(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    (root / "experts" / "view.md").unlink()
    found = maintainers.problems(maintainers.read_all(root), root)
    assert found == ["pkg.tui names experts/view.md as a maintainer, but that file does not exist"]


def test_a_path_inside_a_module_names_that_module(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    found = maintainers.modules_for(["src/pkg/tui/app.py"], maintainers.read_all(root))
    assert [table.module for table in found] == ["pkg.tui"]
    assert found[0].owner == "someone"


def test_a_path_in_no_module_names_none(tmp_path: Path) -> None:
    root = _repo(tmp_path)
    tables = maintainers.read_all(root)
    assert maintainers.modules_for(["README.md"], tables) == []
    assert maintainers.unowned(["README.md"], tables) == ["README.md"]


def test_one_module_gives_its_experts_and_skills(tmp_path: Path) -> None:
    picked = maintainers.pick(["src/pkg/agents/x.py"], _repo(tmp_path))
    assert picked.module_experts == ("src/pkg/agents/AGENTS.md",)
    assert picked.domain_experts == ("experts/tests.md",)
    assert picked.skills == ("verify", "arch")


def test_two_modules_give_each_expert_and_skill_once(tmp_path: Path) -> None:
    picked = maintainers.pick(["src/pkg/tui/a.py", "src/pkg/agents/b.py"], _repo(tmp_path))
    assert picked.modules == ("pkg.agents", "pkg.tui")
    assert picked.domain_experts == ("experts/tests.md", "experts/view.md")
    assert picked.skills == ("verify", "arch", "tui-keys")
    text = maintainers.brief(picked)
    assert text.count("arch") == 1
    assert "src/pkg/tui/AGENTS.md" in text
    assert "src/pkg/agents/AGENTS.md" in text


def test_no_module_leaves_the_brief_empty(tmp_path: Path) -> None:
    assert maintainers.brief(maintainers.pick(["README.md"], _repo(tmp_path))) == ""
