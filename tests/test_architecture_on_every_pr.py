"""The architecture and manifest tests run on every pull request (issue #1373).

PR #1369 passed its own run, yet main's run on the merged commit failed the
declared-imports rule. These tests pin a CI job that runs those rules on every
event with no group split, and that the aggregate gate turns red when it does
not pass. Its one filter is GEN-R51's: a pull request that changes only text
skips it (issue #5901).
"""

from __future__ import annotations

import pathlib
import re

from tests.test_architecture import undeclared_imports

ROOT = pathlib.Path(__file__).parent.parent
WORKFLOW = ROOT / ".github" / "workflows" / "checks.yml"


def _job(text: str, name: str) -> str:
    """The lines of one top-level job in the workflow, up to the next job."""
    pattern = rf"^  {re.escape(name)}:\n(.*?)(?=^  [a-z][a-z-]*:\n|\Z)"
    match = re.search(pattern, text, re.MULTILINE | re.DOTALL)
    assert match, f"no job named {name} in {WORKFLOW.name}"
    return match.group(1)


def test_every_pr_runs_the_architecture_and_manifest_tests_unfiltered() -> None:
    job = _job(WORKFLOW.read_text(), "architecture")
    assert "tests/test_architecture.py" in job
    assert "tests/test_architecture_adapter_imports.py" in job
    assert "tests/test_manifest.py" in job
    # No share of a group split, and no condition on what changed but the one
    # GEN-R51 allows: a text-only pull request runs only the text checks
    # (issue #5901), and every other change runs this job.
    conditions = re.findall(r"^    if: (.*)$", job, re.MULTILINE)
    assert conditions in ([], ["needs.changes.outputs.text != 'true'"]), "the job must run on any code change"
    assert "--splits" not in job
    assert "DEVORG_TEST_GROUP" not in job


def test_the_aggregate_gate_waits_on_the_architecture_job() -> None:
    gate = _job(WORKFLOW.read_text(), "checks-final")
    assert re.search(r"needs: \[[^\]]*\barchitecture\b", gate)
    assert "(needs.architecture.result != 'success' && needs.changes.outputs.text != 'true')" in gate


def test_a_pr_adding_an_undeclared_import_fails_the_rule(tmp_path: pathlib.Path) -> None:
    folder = tmp_path / "view"
    folder.mkdir()
    (folder / "module.toml").write_text('[module]\nname = "dev_org.view"\nuses = ["dev_org.state.forms"]\n')
    imports = "from dev_org.state import forms\nfrom dev_org.settings import load_limits\n"
    (folder / "app.py").write_text(imports)
    assert undeclared_imports(folder) == [
        "dev_org.view (app.py) imports dev_org.settings.load_limits, which it does not declare"
    ]
