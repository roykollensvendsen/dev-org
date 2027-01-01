"""Each module names its maintainers, and dev-org finds them (issue #1458)."""

from __future__ import annotations

import argparse
import json
import subprocess
from typing import TYPE_CHECKING, Any, cast

import pytest

from dev_org.core.delivery.steps.delivery import DeliveryRunner
from dev_org.core.delivery.steps.delivery.attempt import AttemptMixin
from dev_org.core.delivery.workspace.workspace import rebase
from dev_org.core.plan.modules import maintainers
from dev_org.entries.commands import who
from dev_org.foundation.state.models import Attempt, Task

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
    view = tables["dev_org.entries.tui"]
    assert view.module_expert == "src/dev_org/entries/tui/AGENTS.md"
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


def _who(capsys: pytest.CaptureFixture[str], target: str, root: Path, body: str = "") -> dict[str, Any]:
    """Run ``dev-org who --json`` against the small repository and read its document."""
    args = argparse.Namespace(target=target, repo="owner/repo", json=True)
    assert who.who(args, read_body=lambda _repo, _number: body, root=root) == 0
    return json.loads(capsys.readouterr().out)


def test_who_names_the_module_of_a_path_inside_it(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    found = _who(capsys, "src/pkg/tui/app.py", _repo(tmp_path))
    assert [module["module"] for module in found["modules"]] == ["pkg.tui"]
    assert found["modules"][0]["module_expert"] == "src/pkg/tui/AGENTS.md"
    assert found["modules"][0]["domain_experts"] == ["experts/view.md", "experts/tests.md"]
    assert found["modules"][0]["owner"] == "someone"
    assert found["unowned"] == []


def test_who_names_both_modules_of_an_issue_across_two(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    body = "## Why\n\nx\n\n## Expected files\n\n- src/pkg/tui/a.py\n- src/pkg/agents/b.py\n- README.md\n"
    found = _who(capsys, "#12", _repo(tmp_path), body)
    assert [module["module"] for module in found["modules"]] == ["pkg.agents", "pkg.tui"]
    assert found["unowned"] == ["README.md"]


def test_who_says_a_path_in_no_module_belongs_to_none(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    found = _who(capsys, "docs/x.md", _repo(tmp_path))
    assert found["modules"] == []
    assert found["unowned"] == ["docs/x.md"]


@pytest.mark.parametrize(
    ("path", "expert"),
    [
        ("src/dev_org/core/observe/views/views/needs.py", "experts/terminal-usability.md"),
        ("src/dev_org/adapters/gateway/github/pulls.py", "experts/github-and-merge.md"),
    ],
)
def test_who_names_the_guide_and_an_expert_of_the_views_and_github_modules(
    path: str, expert: str, capsys: pytest.CaptureFixture[str]
) -> None:
    root = maintainers.default_root()
    found = _who(capsys, path, root)
    folder = path.rpartition("/")[0]
    assert [module["module_expert"] for module in found["modules"]] == [f"{folder}/AGENTS.md"]
    assert expert in found["modules"][0]["domain_experts"]
    assert maintainers.problems(maintainers.read_all(root), root) == []


# -- a module's guide is always named --------------------------------------------


def _unnamed_guides(root: Path) -> list[str]:
    """Each module folder whose ``AGENTS.md`` its ``[maintainers]`` table does not name."""
    named = {table.module_expert for table in maintainers.read_all(root)}
    folders = (path.parent for path in sorted((root / "src").rglob(maintainers.MODULE_FILE)))
    guides = [folder / "AGENTS.md" for folder in folders]
    paths = [guide.relative_to(root).as_posix() for guide in guides if guide.is_file()]
    return [path for path in paths if path not in named]


def test_every_module_with_a_guide_names_it_as_its_expert() -> None:
    assert _unnamed_guides(maintainers.default_root()) == [], (
        'add module_expert = "AGENTS.md" under [maintainers] in the module.toml beside each guide'
    )


@pytest.mark.parametrize("table", ["", '\n[maintainers]\nexperts = ["experts/view.md"]\n'])
def test_a_guide_its_module_does_not_name_is_found(tmp_path: Path, table: str) -> None:
    root = _repo(tmp_path)
    assert _unnamed_guides(root) == []
    (root / "src" / "pkg" / "tui" / "module.toml").write_text(f'[module]\nname = "pkg.tui"\n{table}')
    assert _unnamed_guides(root) == ["src/pkg/tui/AGENTS.md"]


# -- the delivery's engine is started with the experts ---------------------------


class _ReachedError(Exception):
    """Raised by the step after the engine, so the attempt stops once the brief is read."""


class _Engine:
    """An engine double that commits one file and records the mandate it was given."""

    def __init__(self, workspace: Path) -> None:
        self.workspace = workspace
        self.mandate = ""

    def deliver_issue(
        self, *, task: Task, attempt: Attempt, mandate: str, budget: str, workspace: str
    ) -> str:
        del task, attempt, budget, workspace
        self.mandate = mandate
        (self.workspace / "src" / "pkg" / "tui" / "app.py").write_text("changed = True\n")
        _git(self.workspace, "add", ".")
        _git(self.workspace, "commit", "-m", "feat: Change the view")
        return _git(self.workspace, "rev-parse", "HEAD").strip()


def _git(where: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=where, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stderr
    return done.stdout


def _mandate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, files: list[str]) -> str:
    """The mandate a delivery gives its engine for an issue whose expected files are ``files``."""
    root = _repo(tmp_path)
    for setting in (["init", "-b", "main"], ["config", "user.email", "t@x"], ["config", "user.name", "t"]):
        _git(root, *setting)
    _git(root, "add", ".")
    _git(root, "commit", "-m", "init")
    _git(root, "checkout", "-b", "devorg-t-GH-7-x")
    body = "## Why\n\nx\n\n## Expected files\n\n" + "".join(f"- {name}\n" for name in files)
    issue: dict[str, object] = {"title": "t", "body": body, "labels": ["ready"]}
    engine = _Engine(root)
    runner = DeliveryRunner(workspace=root, gateway=cast("Any", object()), engine=cast("Any", engine))
    monkeypatch.setattr(rebase, "rebase_onto_main", lambda *_, **__: None)
    for name in ("_record_checks_time_reserve", "_record_session_usage"):
        monkeypatch.setattr(runner, name, lambda **_: None)
    monkeypatch.setattr(runner, "_engine_work_budget_s", lambda: 30)
    monkeypatch.setattr(runner, "_read_engine_report", lambda: None)

    def reached(_branch: str) -> None:
        raise _ReachedError

    monkeypatch.setattr(runner, "_retrail", reached)
    task = Task(id="t-GH-7", organization_id="o", project_id="p", external_id="GH-7", title="t")
    run_attempt = vars(AttemptMixin)["_run_attempt"]
    with pytest.raises(_ReachedError):
        run_attempt(
            runner,
            external_id="GH-7",
            title="t",
            issue=issue,
            task=task,
            attempt=Attempt(id="a-1", task_id=task.id),
            branch="devorg-t-GH-7-x",
        )
    return engine.mandate


def test_a_delivery_on_one_module_gives_its_engine_that_modules_experts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mandate = _mandate(tmp_path, monkeypatch, ["src/pkg/tui/app.py"])
    assert "src/pkg/tui/AGENTS.md" in mandate
    assert "src/pkg/agents/AGENTS.md" not in mandate
    assert "experts/view.md, experts/tests.md" in mandate
    assert "Load these skills, each once: tui-keys, arch, verify." in mandate


def test_a_delivery_on_two_modules_names_both_experts_and_each_skill_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mandate = _mandate(tmp_path, monkeypatch, ["src/pkg/tui/app.py", "src/pkg/agents/b.py"])
    assert "src/pkg/tui/AGENTS.md" in mandate
    assert "src/pkg/agents/AGENTS.md" in mandate
    assert mandate.count("experts/tests.md") == 1
    assert "Load these skills, each once: verify, arch, tui-keys." in mandate


def test_the_pick_event_names_the_experts_of_the_terminal_view() -> None:
    picked = maintainers.pick(["src/dev_org/entries/tui/app.py"], maintainers.default_root()).as_payload()
    assert picked["module_experts"] == ["src/dev_org/entries/tui/AGENTS.md"]
    assert "experts/terminal-usability.md" in picked["domain_experts"]
    assert len(picked["skills"]) == len(set(picked["skills"]))
