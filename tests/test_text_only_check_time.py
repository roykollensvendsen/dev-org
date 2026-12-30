"""How long a text-only change's required checks take, from a recorded list (issue #5885)."""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys
from typing import TYPE_CHECKING

sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / "scripts"))

import text_only_check_time

if TYPE_CHECKING:
    from pathlib import Path

_SCRIPT = pathlib.Path(__file__).parent.parent / "scripts" / "text_only_check_time.py"


def _run(name: str, start: str, end: str, conclusion: str = "success") -> dict[str, str]:
    """One recorded check run."""
    return {"name": name, "started_at": start, "completed_at": end, "conclusion": conclusion}


def _pr(number: int, *paths: str) -> dict[str, object]:
    """One recorded merged pull request whose head commit is named after it."""
    return {"number": number, "headRefOid": f"sha{number}", "files": [{"path": path} for path in paths]}


#: Three text-only pull requests (one slow, one fast, one slow through a long
#: extra job) and two that touch code or the workflow, which are left out.
_RECORDED = {
    "required": ["commits", "checks (3.14)"],
    "prs": [
        _pr(10, "docs/a.md"),
        _pr(11, "src/dev_org/x.py", "docs/b.md"),
        _pr(12, "skills/s/SKILL.md", "decisions/ADR-1.md"),
        _pr(13, ".github/workflows/checks.yml"),
        _pr(14, "README.md"),
    ],
    "runs": {
        "sha10": [
            _run("commits", "2026-12-30T01:00:00Z", "2026-12-30T01:00:20Z"),
            _run("checks (3.14)", "2026-12-30T01:00:50Z", "2026-12-30T01:02:30Z"),
            _run("groups", "2026-12-30T01:00:10Z", "2026-12-30T01:00:10Z", "skipped"),
        ],
        "sha11": [_run("checks (3.14)", "2026-12-30T01:00:00Z", "2026-12-30T01:20:00Z")],
        "sha12": [
            _run("commits", "2026-12-30T02:00:00Z", "2026-12-30T02:00:15Z"),
            _run("checks (3.14)", "2026-12-30T02:00:05Z", "2026-12-30T02:00:40Z"),
        ],
        "sha13": [_run("checks (3.14)", "2026-12-30T01:00:00Z", "2026-12-30T01:30:00Z")],
        "sha14": [
            _run("commits", "2026-12-30T03:00:00Z", "2026-12-30T03:00:10Z"),
            _run("checks (3.14)", "2026-12-30T03:00:00Z", "2026-12-30T03:01:10Z"),
            _run("architecture", "2026-12-30T03:00:00Z", "2026-12-30T03:01:30Z"),
        ],
    },
}


def test_the_script_prints_the_median_slowest_and_each_slow_pull_request(tmp_path: Path) -> None:
    """Run on a recorded list, the script pins the median, the slowest and each one over a minute."""
    recorded = tmp_path / "recorded.json"
    recorded.write_text(json.dumps(_RECORDED), encoding="utf-8")
    done = subprocess.run(
        [sys.executable, str(_SCRIPT), "--recorded", str(recorded)],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    assert done.stdout.splitlines() == [
        "text-only pull requests: 3 of 5 merged; required checks: commits, checks (3.14)",
        "median 70 s, slowest 150 s (PR #10)",
        "over one minute: 2",
        "PR #10: 150 s, longest job checks (3.14) (100 s)",
        "PR #14: 70 s, longest job architecture (90 s)",
    ]


def test_a_change_to_code_tests_settings_or_the_workflow_is_not_text_only() -> None:
    """Only a change that touches none of the code paths counts as text-only."""
    assert text_only_check_time.is_text_only(["docs/a.md", "skills/x/SKILL.md"])
    for path in ("src/a.py", "tests/test_a.py", "pyproject.toml", "uv.lock", ".github/workflows/c.yml"):
        assert not text_only_check_time.is_text_only(["docs/a.md", path])


def test_no_text_only_pull_request_prints_only_the_count() -> None:
    """With nothing to measure, the report says so in its one line."""
    assert text_only_check_time.report([], 4, ("commits",)) == [
        "text-only pull requests: 0 of 4 merged; required checks: commits"
    ]
