"""A delivery rewrites the generated blocks before its checks (issue #2164)."""

from __future__ import annotations

import pathlib
import shutil
import subprocess
import sys
from typing import TYPE_CHECKING

from dev_org.commands import check
from dev_org.core.delivery.generators import GENERATED_SUBJECT, GENERATORS, rewrite_generated

if TYPE_CHECKING:
    from collections.abc import Callable

ROOT = pathlib.Path(__file__).resolve().parent.parent
SCRIPT = "scripts/sync_documented_output.py"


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


def test_the_layer_diagram_is_redrawn_by_a_delivery_and_checked_by_dev_org_check():
    """A branch that changes imports must not reach CI with a stale layer diagram (issue #4211)."""
    assert "uv run python scripts/layer_diagram.py" in {generator.rewrite for generator in GENERATORS}
    assert "uv run python scripts/layer_diagram.py --check" in check.GENERATOR_GATES
