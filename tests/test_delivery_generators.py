"""A delivery rewrites the generated blocks before its checks (issue #2164).

The module list and the layer diagram are drawn on main instead, and a
delivery leaves them alone (issue #4315). The rewrite itself is still proved
here by handing it those two scripts by name.
"""

from __future__ import annotations

import argparse
import importlib.util
import pathlib
import shutil
import subprocess
import sys
from typing import TYPE_CHECKING

from dev_org.core.delivery.attempts.delivery_upkeep.generators import DRAWN_ON_MAIN, GENERATORS
from dev_org.core.delivery.steps.delivery.generators import GENERATED_SUBJECT, rewrite_generated
from dev_org.core.observe.quality.quality import diagram
from dev_org.entries.commands import check
from dev_org.service.journal import quality_reading

if TYPE_CHECKING:
    from collections.abc import Callable

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = "scripts/sync_documented_output.py"
DIAGRAM_SCRIPT = "scripts/layer_diagram.py"


def _git_in(repo: pathlib.Path) -> Callable[..., str]:
    def git(*args: str) -> str:
        done = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True)
        return done.stdout

    return git


def _module_map_sync(page: pathlib.Path, source: pathlib.Path) -> None:
    """Bring ``page``'s module list up to date with ``source``'s module.toml files (issue #4447)."""
    spec = importlib.util.spec_from_file_location("_sync_documented_output", ROOT / SCRIPT)
    if spec is None or spec.loader is None:
        raise FileNotFoundError(ROOT / SCRIPT)
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    script.sync(page=page, source=source)


def _project(tmp_path: pathlib.Path, source: pathlib.Path = ROOT) -> pathlib.Path:
    """A small copy of this project: the script, the note and every module.toml.

    The module list is drawn from the copy's own module.toml files, never from
    the live checkout's page, so a page on main that lags an in-flight use
    cannot turn the copy red (issue #4447).
    """
    repo = tmp_path / "repo"
    files = [
        source / SCRIPT,
        source / "docs/design/module-map.md",
        *source.glob("src/dev_org/**/module.toml"),
    ]
    for path in files:
        target = repo / path.relative_to(source)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(path, target)
    _module_map_sync(repo / "docs/design/module-map.md", repo / "src" / "dev_org")
    git = _git_in(repo)
    git("init", "-q")
    git("-c", "user.name=t", "-c", "user.email=t@example.com", "add", ".")
    git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "start")
    git("config", "user.name", "t")
    git("config", "user.email", "t@example.com")
    return repo


def _new_use(tmp_path: pathlib.Path) -> tuple[pathlib.Path, Callable[..., str]]:
    """A project copy whose delivery module gains a use, committed with the module list left stale."""
    repo = _project(tmp_path)
    toml = repo / "src/dev_org/core/delivery/steps/delivery/module.toml"
    before = toml.read_text()
    toml.write_text(
        before.replace(
            '"dev_org.foundation.state",\n]',
            '"dev_org.foundation.state",\n    "dev_org.adapters.gateway",\n]',
        )
    )
    assert toml.read_text() != before, "the sample use was not added"
    git = _git_in(repo)
    git("commit", "-qam", "feat: use the gateway")
    return repo, git


def test_a_delivery_that_adds_a_use_leaves_both_printed_pages_alone(tmp_path, monkeypatch):
    """Criterion 1 of issue #4315: the delivery's rewrite step and its checks skip the drawn pages."""
    repo, git = _new_use(tmp_path)
    monkeypatch.setenv("VIRTUAL_ENV", str(pathlib.Path(sys.executable).parent.parent))
    head = git("rev-parse", "HEAD")

    assert rewrite_generated(repo, git) == []
    assert git("rev-parse", "HEAD") == head
    drawn = {generator.script for generator in DRAWN_ON_MAIN}
    assert drawn == {SCRIPT, DIAGRAM_SCRIPT, "scripts/sync_help_copies.py"}
    assert not drawn & {generator.script for generator in GENERATORS}
    assert not [gate for gate in check.GENERATOR_GATES if SCRIPT in gate or DIAGRAM_SCRIPT in gate]


def test_a_changed_module_toml_ends_with_the_module_list_rewritten(tmp_path, monkeypatch):
    repo, git = _new_use(tmp_path)
    monkeypatch.setenv("VIRTUAL_ENV", str(pathlib.Path(sys.executable).parent.parent))
    gate = [sys.executable, SCRIPT, "--check"]
    assert subprocess.run(gate, cwd=repo, capture_output=True, check=False).returncode

    written = rewrite_generated(repo, git, DRAWN_ON_MAIN)

    assert written == ["docs/design/module-map.md"]
    assert git("log", "-1", "--format=%s").strip() == GENERATED_SUBJECT
    assert not git("status", "--porcelain").strip()
    assert subprocess.run(gate, cwd=repo, capture_output=True, check=False).returncode == 0


def test_nothing_is_committed_when_the_blocks_are_current(tmp_path, monkeypatch):
    repo = _project(tmp_path)
    monkeypatch.setenv("VIRTUAL_ENV", str(pathlib.Path(sys.executable).parent.parent))
    git = _git_in(repo)
    head = git("rev-parse", "HEAD")

    assert rewrite_generated(repo, git, DRAWN_ON_MAIN) == []
    assert git("rev-parse", "HEAD") == head


def test_a_copy_stays_current_when_its_source_page_lags_a_new_use(tmp_path, monkeypatch) -> None:
    """A copy drawn from its own module.toml is not turned red by a stale page in its source (issue #4447).

    The source is a checkout whose module list lags a new use, as main does
    between a delivery and its upkeep redraw. The copy must still commit
    nothing under the drawn-on-main generators.
    """
    live, _ = _new_use(tmp_path / "live")
    repo = _project(tmp_path / "work", source=live)
    monkeypatch.setenv("VIRTUAL_ENV", str(pathlib.Path(sys.executable).parent.parent))
    git = _git_in(repo)
    head = git("rev-parse", "HEAD")

    assert rewrite_generated(repo, git, DRAWN_ON_MAIN) == []
    assert git("rev-parse", "HEAD") == head


def test_a_project_without_the_generator_is_left_alone(tmp_path):
    repo = tmp_path / "plain"
    repo.mkdir()
    git = _git_in(repo)
    git("init", "-q")

    assert rewrite_generated(repo, git, DRAWN_ON_MAIN) == []


def test_dev_org_check_runs_every_generators_check():
    assert tuple(generator.check for generator in GENERATORS) == check.GENERATOR_GATES


def _diagram_project(tmp_path: pathlib.Path) -> tuple[pathlib.Path, Callable[..., str]]:
    """A delivery clone with an ``origin/main``, the diagram script, a tiny source and a current page."""
    seed = tmp_path / "seed"
    (seed / "src" / "dev_org").mkdir(parents=True)
    (seed / "src" / "dev_org" / "base.py").write_text("X = 1\n")
    page = seed / "docs" / "architecture" / "layers-and-imports.md"
    page.parent.mkdir(parents=True)
    page.write_text(quality_reading.layer_diagram(seed / "src" / "dev_org", diagram.STAMP))
    target = seed / DIAGRAM_SCRIPT
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(ROOT / DIAGRAM_SCRIPT, target)
    git = _git_in(seed)
    git("init", "-q")
    git("-c", "user.name=t", "-c", "user.email=t@example.com", "add", ".")
    git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "start")
    git("config", "user.name", "t")
    git("config", "user.email", "t@example.com")
    subprocess.run(["git", "clone", "-q", "--bare", str(seed), str(tmp_path / "origin")], check=True)
    repo = tmp_path / "repo"
    subprocess.run(["git", "clone", "-q", str(tmp_path / "origin"), str(repo)], check=True)
    git = _git_in(repo)
    git("config", "user.name", "t")
    git("config", "user.email", "t@example.com")
    return repo, git


def test_the_diagram_rewrite_commits_a_redrawn_diagram(tmp_path, monkeypatch):
    repo, git = _diagram_project(tmp_path)
    monkeypatch.setenv("VIRTUAL_ENV", str(pathlib.Path(sys.executable).parent.parent))
    (repo / "src" / "dev_org" / "use.py").write_text("from dev_org import base as use\n")
    git("add", ".")
    git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "feat: use the base")
    gate = [sys.executable, DIAGRAM_SCRIPT, "--check"]
    assert subprocess.run(gate, cwd=repo, capture_output=True, check=False).returncode

    assert rewrite_generated(repo, git) == [], "a delivery leaves the diagram to main (issue #4315)"
    written = rewrite_generated(repo, git, DRAWN_ON_MAIN)

    assert "docs/architecture/layers-and-imports.md" in written
    assert git("log", "-1", "--format=%s").strip() == GENERATED_SUBJECT
    assert not git("status", "--porcelain").strip()
    assert subprocess.run(gate, cwd=repo, capture_output=True, check=False).returncode == 0


def test_a_delivery_that_changes_no_import_gets_no_diagram_commit(tmp_path, monkeypatch):
    repo, git = _diagram_project(tmp_path)
    monkeypatch.setenv("VIRTUAL_ENV", str(pathlib.Path(sys.executable).parent.parent))
    head = git("rev-parse", "HEAD")
    (repo / "src" / "dev_org" / "base.py").write_text("X = 2\n")
    git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qam", "refactor: edit the value")
    changed = git("rev-parse", "HEAD")

    written = rewrite_generated(repo, git, DRAWN_ON_MAIN)

    assert written == []
    assert git("rev-parse", "HEAD") == changed
    assert git("rev-parse", "HEAD") != head
    assert not git("status", "--porcelain").strip()


#: A script whose ``--check`` is a plain flag rewrites its page when run without it.
_REWRITE_MODE = 'add_argument("--check", action="store_true"'


def test_every_script_with_a_check_flag_is_a_generator():
    """A script whose plain ``--check`` flag guards a rewrite is listed among the generators."""
    with_rewrite = {
        str(path.relative_to(ROOT)) for path in ROOT.glob("scripts/*.py") if _REWRITE_MODE in path.read_text()
    }
    listed = {generator.script for generator in (*GENERATORS, *DRAWN_ON_MAIN)}
    assert DIAGRAM_SCRIPT in with_rewrite
    assert with_rewrite <= listed, f"add these to GENERATORS: {sorted(with_rewrite - listed)}"


def test_the_layer_diagram_is_drawn_on_main_and_not_checked_in_a_delivery():
    scripts = {generator.script: generator for generator in DRAWN_ON_MAIN}
    assert DIAGRAM_SCRIPT in scripts
    assert scripts[DIAGRAM_SCRIPT].check == f"uv run python {DIAGRAM_SCRIPT} --check"
    assert scripts[DIAGRAM_SCRIPT].check not in check.GENERATOR_GATES


def test_a_delivery_is_still_refused_a_broken_layer_rule_or_module_toml(monkeypatch):
    """Criterion 1 of issue #4315: the printed pages leave the gates, the real guards stay."""
    gates: list[str] = []
    monkeypatch.delenv("PYTEST_CURRENT_TEST")
    monkeypatch.setattr(check.board_wiring, "install_hooks", lambda: None)
    monkeypatch.setattr(check, "_run_gate", lambda gate, _env: gates.append(gate))
    assert check.check(argparse.Namespace()) == 0
    assert check.CONTRACT_GATE in gates
    assert any(gate.startswith("uv run pytest") or " pytest" in gate for gate in gates)
    for generator in DRAWN_ON_MAIN:
        assert generator.check not in gates
    guards = (ROOT / "tests/test_architecture.py").read_text()
    assert "def test_the_module_graph_has_no_import_cycles" in guards
    assert (ROOT / "tests/test_module_contract_checks.py").exists()


def test_the_rule_that_a_delivery_rewrites_the_module_list_is_withdrawn():
    """Criterion 3 of issue #4315: the guides and the generator list no longer ask a delivery to redraw."""
    guide = (ROOT / "AGENTS.md").read_text()
    assert "A changed `module.toml` rewrites the printed module list" not in guide
    assert "redrawn on main, never by a delivery" in guide
    skill = (ROOT / "skills" / "dev-org-narrow-contract" / "SKILL.md").read_text()
    assert "never `docs/design/module-map.md`" in skill
    assert "redrawn on main by the upkeep" in (ROOT / "docs" / "design" / "module-map.md").read_text()
    assert SCRIPT not in {generator.script for generator in GENERATORS}
    assert SCRIPT in {generator.script for generator in DRAWN_ON_MAIN}


def test_every_script_naming_its_rewrite_command_is_a_generator():
    """A script naming its own rewrite runs in a delivery or on main, or its page goes stale (issue #4220)."""
    listed = {generator.script for generator in (*GENERATORS, *DRAWN_ON_MAIN)}
    rewriters = {
        f"scripts/{path.name}"
        for path in (ROOT / "scripts").glob("*.py")
        if f'REWRITE = "uv run python scripts/{path.name}"' in path.read_text()
    }
    assert "scripts/layer_diagram.py" in rewriters
    assert rewriters <= listed
