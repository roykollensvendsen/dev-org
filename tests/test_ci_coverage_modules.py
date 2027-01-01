"""The final coverage step shows the figure of each module, not only the total (issue #2678).

Every test runs the script's own ``main`` on a small sample project, with two
groups' coverage files, the way the final job of the checks runs it.
"""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

import coverage
import pytest

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import measure as quality

ROOT = Path(__file__).parent.parent

_spec = importlib.util.spec_from_file_location(  # scripts/ is not a package
    "ci_coverage_modules", ROOT / "scripts" / "ci_coverage.py"
)
assert _spec is not None
assert _spec.loader is not None
_ci_coverage = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_ci_coverage)

#: ``half`` has a branch each group takes one way; ``low`` is mostly never run.
SOURCES = {
    "__init__.py": "",
    "full.py": "ONE = 1\n",
    "half.py": "def pick(x):\n    if x:\n        return 1\n    return 2\n\n\ndef idle():\n    return 3\n",
    "low.py": "def a(x):\n    if x:\n        return 1\n    return 2\n",
    "never.py": "TWO = 2\n",
}


def _run_group(root: Path, data_file: Path, *, choice: bool) -> None:
    """Run the sample modules under coverage, like one group's share of the suite."""
    data_file.parent.mkdir(parents=True)
    cov = coverage.Coverage(data_file=str(data_file), config_file=False, branch=True, include=[f"{root}/*"])
    with cov.collect():
        for name in ("full", "half", "low"):
            spec = importlib.util.spec_from_file_location(f"sample_{name}", root / f"{name}.py")
            assert spec is not None
            assert spec.loader is not None
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            if name == "half":
                module.pick(choice)
    cov.save()


@pytest.fixture
def sample(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A checkout with a tiny source tree and two groups' coverage files, as the job finds them."""
    root = tmp_path / "src" / "dev_org"
    root.mkdir(parents=True)
    for name, text in SOURCES.items():
        (root / name).write_text(text)
    for number, choice in enumerate((True, False), start=1):
        _run_group(root, tmp_path / "artifacts" / f"coverage-{number}" / ".coverage", choice=choice)
    monkeypatch.setattr(_ci_coverage, "_ROOT", tmp_path)
    monkeypatch.setenv("CI_COVERAGE_ARTIFACTS_DIR", str(tmp_path / "artifacts"))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary.md"))
    return tmp_path


def _rows(text: str) -> list[tuple[str, str]]:
    return re.findall(r"^\| `(\S+)` \| (.+) \|$", text, re.MULTILINE)


def test_the_table_goes_to_the_summary_page_lowest_first(
    sample: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    summary = sample / "summary.md"
    summary.write_text("An earlier step wrote this.\n")
    assert _ci_coverage.main() == 0
    page = summary.read_text()
    assert page.startswith("An earlier step wrote this.\n")
    names = [name for name, _ in _rows(page)]
    assert names == ["low", "half", "full", "__init__", "never"]
    assert _rows(capsys.readouterr().out) == []


def test_the_table_goes_to_the_log_without_a_summary_page(
    sample: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("GITHUB_STEP_SUMMARY")
    assert _ci_coverage.main() == 0
    assert [name for name, _ in _rows(capsys.readouterr().out)][:3] == ["low", "half", "full"]
    assert not (sample / "summary.md").exists()


def test_each_figure_is_the_one_the_quality_measure_gives(sample: Path) -> None:
    """The expected figures come from coverage's own JSON report, made apart from the script."""
    assert _ci_coverage.main() == 0
    cov = coverage.Coverage(data_file=str(sample / ".coverage"), config_file=False, branch=True)
    cov.load()
    cov.json_report(outfile=str(sample / "coverage.json"))
    files = json.loads((sample / "coverage.json").read_text())["files"]
    doc = quality.measure(sample / "src" / "dev_org", files, adapter=PythonAdapter())
    expected = {m["module"]: m["coverage"] for m in doc["modules"]}

    shown = dict(_rows((sample / "summary.md").read_text()))
    assert shown.keys() == expected.keys()
    assert shown.pop("never") == shown.pop("__init__") == "not measured"
    assert expected.pop("never") is expected.pop("__init__") is None
    assert shown == {name: f"{figure:.1f}%" for name, figure in expected.items()}
    assert 0 < expected["low"] < expected["half"] < expected["full"] == 100.0


def test_a_failed_table_warns_and_the_total_still_prints(
    sample: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A source file the measure cannot read stops the table, not the job."""
    (sample / "src" / "dev_org" / "never.py").write_text("def broken(:\n")
    assert _ci_coverage.main() == 0
    out = capsys.readouterr().out
    assert re.search(r"^TOTAL\s.*\d+%$", out, re.MULTILINE)
    assert re.search(r"^::notice::whole-suite coverage \d+\.\d%$", out, re.MULTILINE)
    assert "::warning::no coverage table per module: SyntaxError" in out
    assert not (sample / "summary.md").exists()
