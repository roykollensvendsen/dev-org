"""The script that lists a change's tests answers right on a made-up graph of three modules (issue #5593).

The made-up checkout has a bottom module `app.base`, a module `app.mid` that
uses it, and a module `app.top` that uses `app.mid`. Each names one test in
its `module.toml`; the uses come from a saved `dev-org modules --json` graph.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "scripts" / "module_test_scope.py"
NAMES = ("base", "mid", "top")
GRAPH = {
    "schema": "dev-org.modules.v1",
    "modules": [{"name": f"app.{name}", "provides": [], "uses_declared": True} for name in NAMES],
    "edges": [
        {"from": "app.mid", "to": "app.base", "contract": None, "version": None},
        {"from": "app.top", "to": "app.mid", "contract": None, "version": None},
    ],
}


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    """A checkout with the three modules' declarations and the saved graph."""
    for name in NAMES:
        folder = tmp_path / "src" / "app" / name
        folder.mkdir(parents=True)
        declaration = f'[module]\nname = "app.{name}"\ntests = ["tests/test_{name}.py"]\n'
        (folder / "module.toml").write_text(declaration, encoding="utf-8")
    (tmp_path / "graph.json").write_text(json.dumps(GRAPH), encoding="utf-8")
    return tmp_path


def run_scope(checkout: Path, *changed: str) -> list[str]:
    """The lines the script prints for these changed files."""
    command = [sys.executable, str(SCRIPT), "--graph", str(checkout / "graph.json"), "--root", str(checkout)]
    done = subprocess.run(command, input="\n".join(changed), capture_output=True, text=True, check=True)
    return done.stdout.splitlines()


def test_a_change_inside_modules_runs_their_tests_and_their_users_tests(checkout: Path) -> None:
    assert run_scope(checkout, "src/app/mid/logic.py") == ["tests/test_mid.py", "tests/test_top.py"]
    assert run_scope(checkout, "src/app/base/core.py") == [
        "tests/test_base.py",
        "tests/test_mid.py",
        "tests/test_top.py",
    ]
    assert run_scope(checkout, "tests/test_top.py") == ["tests/test_top.py"]


@pytest.mark.parametrize(
    "changed",
    [
        "src/app/other.py",
        "docs/readme.md",
        "pyproject.toml",
        "uv.lock",
        "tests/conftest.py",
        ".github/workflows/checks.yml",
        "src/app/top/module.toml",
    ],
)
def test_a_change_outside_modules_or_to_a_shared_file_runs_everything(checkout: Path, changed: str) -> None:
    assert run_scope(checkout, "src/app/top/view.py", changed) == ["all"]
