"""A delivery rewrites the generated blocks before its checks (issue #2164)."""

from __future__ import annotations

import pathlib
import shutil
import subprocess
import sys
from typing import TYPE_CHECKING

from dev_org import quality_reading
from dev_org.commands import check
from dev_org.core.delivery.generators import GENERATED_SUBJECT, GENERATORS, rewrite_generated
from dev_org.core.quality import diagram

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


def _project(tmp_path: pathlib.Path) -> pathlib.Path:
    """A small copy of this project: the script, the note and every module.toml."""
    repo = tmp_path / "repo"
    for path in [ROOT / SCRIPT, ROOT / "docs/design/module-map.md", *ROOT.glob("src/dev_org/**/module.toml")]:
        target = repo / path.relative_to(ROOT)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(path, target)
    git = _git_in(repo)
    git("init", "-q")
    git("-c", "user.name=t", "-c", "user.email=t@example.com", "add", ".")
    git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "start")
    git("config", "user.name", "t")
    git("config", "user.email", "t@example.com")
    return repo


def test_a_changed_module_toml_ends_with_the_module_list_rewritten(tmp_path, monkeypatch):
    repo = _project(tmp_path)
    monkeypatch.setenv("VIRTUAL_ENV", str(pathlib.Path(sys.executable).parent.parent))
    toml = repo / "src/dev_org/core/delivery/module.toml"
    toml.write_text(
        toml.read_text().replace('"dev_org.state",\n]', '"dev_org.state",\n    "dev_org.gateway",\n]')
    )
    git = _git_in(repo)
    git("commit", "-qam", "feat: use the gateway")
    gate = [sys.executable, SCRIPT, "--check"]
    assert subprocess.run(gate, cwd=repo, capture_output=True, check=False).returncode

    written = rewrite_generated(repo, git)

    assert written == ["docs/design/module-map.md"]
    assert git("log", "-1", "--format=%s").strip() == GENERATED_SUBJECT
    assert not git("status", "--porcelain").strip()
    assert subprocess.run(gate, cwd=repo, capture_output=True, check=False).returncode == 0


def test_nothing_is_committed_when_the_blocks_are_current(tmp_path, monkeypatch):
    repo = _project(tmp_path)
    monkeypatch.setenv("VIRTUAL_ENV", str(pathlib.Path(sys.executable).parent.parent))
    git = _git_in(repo)
    head = git("rev-parse", "HEAD")

    assert rewrite_generated(repo, git) == []
    assert git("rev-parse", "HEAD") == head


def test_a_project_without_the_generator_is_left_alone(tmp_path):
    repo = tmp_path / "plain"
    repo.mkdir()
    git = _git_in(repo)
    git("init", "-q")

    assert rewrite_generated(repo, git) == []


def test_dev_org_check_runs_every_generators_check():
    assert tuple(generator.check for generator in GENERATORS) == check.GENERATOR_GATES
    assert f"uv run python {SCRIPT} --check" in check.GENERATOR_GATES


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


def test_a_delivery_that_changes_imports_commits_a_redrawn_diagram(tmp_path, monkeypatch):
    repo, git = _diagram_project(tmp_path)
    monkeypatch.setenv("VIRTUAL_ENV", str(pathlib.Path(sys.executable).parent.parent))
    (repo / "src" / "dev_org" / "use.py").write_text("from dev_org import base as use\n")
    git("add", ".")
    git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "feat: use the base")
    gate = [sys.executable, DIAGRAM_SCRIPT, "--check"]
    assert subprocess.run(gate, cwd=repo, capture_output=True, check=False).returncode

    written = rewrite_generated(repo, git)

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

    written = rewrite_generated(repo, git)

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
    listed = {generator.script for generator in GENERATORS}
    assert DIAGRAM_SCRIPT in with_rewrite
    assert with_rewrite <= listed, f"add these to GENERATORS: {sorted(with_rewrite - listed)}"


def test_the_layer_diagram_is_a_generator_and_runs_its_check():
    scripts = {generator.script: generator for generator in GENERATORS}
    assert DIAGRAM_SCRIPT in scripts
    assert scripts[DIAGRAM_SCRIPT].check == f"uv run python {DIAGRAM_SCRIPT} --check"
    assert scripts[DIAGRAM_SCRIPT].check in check.GENERATOR_GATES


def test_every_script_naming_its_rewrite_command_is_a_generator():
    """A script that names its own rewrite is run by a delivery, or its page goes stale (issue #4220)."""
    listed = {generator.script for generator in GENERATORS}
    rewriters = {
        f"scripts/{path.name}"
        for path in (ROOT / "scripts").glob("*.py")
        if f'REWRITE = "uv run python scripts/{path.name}"' in path.read_text()
    }
    assert "scripts/layer_diagram.py" in rewriters
    assert rewriters <= listed
