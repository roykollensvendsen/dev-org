"""Each module names its maintainers, and dev-org finds them (issue #1458)."""

from __future__ import annotations

import argparse
import subprocess
from pathlib import Path
from typing import Any, cast

import pytest

from dev_org import service
from dev_org.commands import who
from dev_org.core import maintainers
from dev_org.core.board import BoardIssue
from dev_org.core.delivery import DeliveryRunner
from dev_org.state.models import Attempt, Task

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


def _run_who(target: str, root: Path, capsys) -> str:
    who.who(argparse.Namespace(target=target, root=str(root), repo="local", json=False))
    return capsys.readouterr().out


def test_who_names_the_module_of_a_path_inside_it(tmp_path, capsys):
    out = _run_who("src/view/app.py", _repo(tmp_path), capsys)
    assert "app.view" in out
    assert "src/view/AGENTS.md" in out
    assert "view-owner" in out


def test_who_names_both_modules_of_an_issue_across_two(tmp_path, capsys, monkeypatch):
    body = "## Expected files\n\n- src/view/a.py\n- src/store/b.py\n"
    issue = BoardIssue(external_id="7", title="t", body=body, labels=frozenset())
    monkeypatch.setattr(service, "_fetch_open_issues", lambda _repo: [issue])
    out = _run_who("#7", _repo(tmp_path), capsys)
    assert "app.view" in out
    assert "app.store" in out
    assert "experts/view.md" in out


def test_who_says_when_a_path_is_in_no_module(tmp_path, capsys):
    out = _run_who("README.md", _repo(tmp_path), capsys)
    assert "in no module" in out


class _StopError(Exception):
    """Raised by the fake engine once it has read its brief."""


class _Engine:
    """An engine double that records the brief it was started with and stops."""

    def __init__(self) -> None:
        self.mandate = ""

    def deliver_issue(self, *, mandate: str, **_: object) -> str:
        self.mandate = mandate
        raise _StopError


def _delivered_brief(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, files: list[str]) -> str:
    repo = _repo(tmp_path)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True)
    engine = _Engine()
    runner = DeliveryRunner(
        workspace=repo, gateway=cast("Any", None), engine=cast("Any", engine), engine_budget_s=30
    )
    monkeypatch.setattr(runner, "_engine_work_budget_s", lambda: 30)
    monkeypatch.setattr(runner, "_record_checks_time_reserve", lambda **_: None)
    body = "## Expected files\n\n" + "".join(f"- {name}\n" for name in files)
    task = Task(id="t-GH-7", organization_id="o", project_id="p", external_id="GH-7", title="t")
    with pytest.raises(_StopError):
        runner._run_attempt(  # noqa: SLF001 - the test reads the brief one attempt gives its engine
            external_id="GH-7", title="t", issue={"body": body}, task=task,
            attempt=Attempt(id="a-1", task_id=task.id), branch="devorg-t-GH-7",
        )  # fmt: skip
    return engine.mandate


def test_a_delivery_on_one_module_starts_with_its_experts(tmp_path, monkeypatch):
    mandate = _delivered_brief(tmp_path, monkeypatch, ["src/view/a.py"])
    assert "src/view/AGENTS.md" in mandate
    assert "experts/view.md" in mandate
    assert "skills/skill-a/SKILL.md" in mandate
    assert "src/store/AGENTS.md" not in mandate


def test_a_delivery_on_two_modules_names_each_skill_once(tmp_path, monkeypatch):
    mandate = _delivered_brief(tmp_path, monkeypatch, ["src/view/a.py", "src/store/b.py"])
    assert "src/store/AGENTS.md" in mandate
    assert mandate.count("skills/skill-a/SKILL.md") == 1
    assert mandate.count("experts/view.md") == 1


def test_the_pick_names_the_experts(tmp_path):
    body = "## Expected files\n\n- src/view/a.py\n"
    assert maintainers.experts_for(body, _repo(tmp_path)) == ["src/view/AGENTS.md", "experts/view.md"]
