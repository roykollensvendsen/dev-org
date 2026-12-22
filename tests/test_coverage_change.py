"""Main keeps the coverage of each module, and a pull request is compared with it (issue #2722)."""

from __future__ import annotations

import importlib.util
import json
import re
import runpy
from pathlib import Path
from typing import TYPE_CHECKING, Any

import coverage

if TYPE_CHECKING:
    from types import ModuleType

    import pytest

ROOT = Path(__file__).parent.parent
WORKFLOW = (ROOT / ".github/workflows/checks.yml").read_text()


def _script(name: str) -> ModuleType:
    """Load one script; scripts/ is not a package."""
    spec = importlib.util.spec_from_file_location(f"{name}_change", ROOT / "scripts" / f"{name}.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _step(name: str) -> str:
    """One named step of the checks workflow, up to the next step or comment above it."""
    match = re.search(
        rf"^      - name: {re.escape(name)}\n(.*?)(?=^      [-#]|\Z)", WORKFLOW, re.MULTILINE | re.DOTALL
    )
    assert match, f"no step named {name!r} in checks.yml"
    return match.group(1)


def test_main_keeps_each_modules_coverage_with_its_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "src" / "dev_org"
    root.mkdir(parents=True)
    (root / "full.py").write_text("ONE = 1\n")
    data_file = tmp_path / "artifacts" / "coverage-1" / ".coverage"
    data_file.parent.mkdir(parents=True)
    cov = coverage.Coverage(data_file=str(data_file), config_file=False, branch=True, include=[f"{root}/*"])
    with cov.collect():
        runpy.run_path(str(root / "full.py"))
    cov.save()

    combine = _script("ci_coverage")
    monkeypatch.setattr(combine, "_ROOT", tmp_path)
    monkeypatch.setenv("CI_COVERAGE_ARTIFACTS_DIR", str(tmp_path / "artifacts"))
    monkeypatch.setenv("CI_COVERAGE_FIGURES", str(tmp_path / "module-coverage.json"))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary.md"))
    monkeypatch.setenv("GITHUB_SHA", "abc123")
    assert combine.main() == 0
    kept: dict[str, Any] = json.loads((tmp_path / "module-coverage.json").read_text())
    assert kept == {"commit": "abc123", "modules": {"full": 100.0}}

    assert "CI_COVERAGE_FIGURES: module-coverage.json" in _step(
        "Combine the groups into one whole-suite coverage total"
    )
    upload = _step("Keep main's coverage of each module for later runs")
    assert "github.event_name == 'push'" in upload
    assert "uses: actions/upload-artifact@" in upload
    assert "name: module-coverage\n" in upload
    assert "path: module-coverage.json\n" in upload
