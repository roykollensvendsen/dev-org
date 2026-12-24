"""Main keeps the coverage of each module, and a pull request is compared with it (issue #2722)."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import runpy
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import TYPE_CHECKING, Any

import coverage
import pytest

if TYPE_CHECKING:
    from types import ModuleType

ROOT = Path(__file__).parent.parent
WORKFLOW = (ROOT / ".github/workflows/checks.yml").read_text()

#: Stands in for GitHub's command line: names one kept run, and downloads the file the test put in ``kept``.
FAKE_GH = """#!/bin/sh
echo "$@" >> gh-calls.txt
case "$1" in
  api) [ -e kept ] && echo 4711; exit 0 ;;
  run) mkdir -p main-coverage && cp kept main-coverage/module-coverage.json ;;
esac
"""
#: Stands in for `uv run python`: the test's own interpreter answers.
FAKE_UV = f'#!/bin/sh\nshift 2\nexec "{sys.executable}" "$@"\n'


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


def _run_step(name: str, folder: Path) -> str:
    """Run one pull request step of the workflow in ``folder``, as the job does; gives its log."""
    step = _step(name)
    assert "github.event_name == 'pull_request'" in step
    command = textwrap.dedent(step.split("run: ", 1)[1].removeprefix("|\n"))
    env = {
        **os.environ,
        "PATH": f"{folder / 'bin'}:{os.environ['PATH']}",
        "GITHUB_REPOSITORY": "owner/repo",
        "GITHUB_STEP_SUMMARY": str(folder / "summary.md"),
    }
    done = subprocess.run(
        ["bash", "-e", "-c", command], cwd=folder, env=env, capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stderr
    return done.stdout


def _compare_with_main(folder: Path, kept: str | None, own: dict[str, float | None]) -> tuple[str, str]:
    """Run the fetch step and the compare step; gives the summary page and the log."""
    (folder / "bin").mkdir()
    for name, text in (("gh", FAKE_GH), ("uv", FAKE_UV)):
        (folder / "bin" / name).write_text(text)
        (folder / "bin" / name).chmod(0o755)
    (folder / "scripts").symlink_to(ROOT / "scripts")
    if kept is not None:
        (folder / "kept").write_text(kept)
    (folder / "module-coverage.json").write_text(json.dumps({"commit": "new", "modules": own}))
    log = _run_step("Fetch the newest figures main kept", folder)
    log += _run_step("Show which modules lost coverage since main", folder)
    return (folder / "summary.md").read_text(), log


def test_a_pull_request_lists_and_warns_about_each_module_that_fell(tmp_path: Path) -> None:
    kept = {"big": 90.0, "small": 80.1, "edge": 90.1, "better": 50.0, "gone": 70.0, "unmeasured": None}
    page, log = _compare_with_main(
        tmp_path,
        json.dumps({"commit": "0123456789abcdef", "modules": kept}),
        {"big": 60.5, "small": 79.0, "edge": 89.1, "better": 55.0, "added": 10.0, "unmeasured": 0.0},
    )
    rows = re.findall(r"^\| `.*$", page, re.MULTILINE)
    assert rows == ["| `big` | 90.0% | 60.5% |", "| `small` | 80.1% | 79.0% |"]
    assert "commit `0123456789ab`" in page
    warnings = re.findall(r"^::warning.*::(.*)$", log, re.MULTILINE)
    assert warnings == ["these modules lost test coverage: big, small"]
    calls = (tmp_path / "gh-calls.txt").read_text()
    assert "run download 4711 --repo owner/repo --name module-coverage" in calls


def test_no_fall_is_said_without_a_warning(tmp_path: Path) -> None:
    kept = json.dumps({"commit": "abc", "modules": {"steady": 90.0}})
    page, log = _compare_with_main(tmp_path, kept, {"steady": 89.0})
    assert "No module fell by more than 1 percentage point" in page
    assert "::warning" not in log


@pytest.mark.parametrize(
    ("kept", "said"),
    [
        (None, "Main's figures are missing"),
        ("not json", "Main's figures cannot be read"),
        ("[]", "Main's figures cannot be read"),
        ('{"commit": "abc", "modules": {"a": "high"}}', "Main's figures cannot be read"),
        ('{"commit": "abc", "modules": 3}', "Main's figures cannot be read"),
    ],
)
def test_figures_that_cannot_be_used_are_said_and_the_job_passes(
    tmp_path: Path, kept: str | None, said: str
) -> None:
    page, log = _compare_with_main(tmp_path, kept, {"a": 10.0})
    assert said in page
    assert "nothing was compared" in page
    assert "::warning" not in log
    assert "continue-on-error: true" in _step("Fetch the newest figures main kept")
