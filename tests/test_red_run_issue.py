"""A red scheduled run of the real-engine tests opens one issue, and only one (issue #5580).

The script runs as the workflow runs it, in its own process, with a stand-in
``gh`` first on the PATH. The stand-in keeps the issues it was given in a
JSON file, so a second run sees the issue the first one opened.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
SCRIPT = ROOT / "scripts" / "red_run_issue.py"
RUN_URL = "https://github.com/owner/repo/actions/runs/42"

#: A stand-in ``gh`` that answers ``issue list``, ``issue create`` and ``issue comment``.
STAND_IN_GH = """#!{python}
import json, os, sys
state = os.environ["STAND_IN_GH_STATE"]
board = json.load(open(state)) if os.path.exists(state) else {{"issues": [], "comments": []}}
kind, verb, rest = sys.argv[1], sys.argv[2], sys.argv[3:]
if (kind, verb) == ("issue", "list"):
    print(json.dumps(board["issues"]))
elif (kind, verb) == ("issue", "create"):
    title, body = rest[rest.index("--title") + 1], rest[rest.index("--body") + 1]
    board["issues"].append({{"number": 7 + len(board["issues"]), "title": title, "body": body}})
elif (kind, verb) == ("issue", "comment"):
    board["comments"].append({{"number": int(rest[0]), "body": rest[rest.index("--body") + 1]}})
else:
    sys.exit("stand-in gh: unexpected call " + " ".join(sys.argv[1:]))
json.dump(board, open(state, "w"))
"""

RED_JUNIT = """<?xml version="1.0"?>
<testsuites><testsuite name="pytest">
<testcase classname="tests.test_engine_contract" name="test_engine_answers">
<failure message="AssertionError: the engine said nothing">trace</failure></testcase>
<testcase classname="tests.test_engine_contract" name="test_engine_starts"/>
</testsuite></testsuites>
"""

GREEN_JUNIT = """<?xml version="1.0"?>
<testsuites><testsuite name="pytest">
<testcase classname="tests.test_engine_contract" name="test_engine_answers"/>
</testsuite></testsuites>
"""


def _run(tmp_path: Path, junit: str) -> dict[str, list[dict[str, object]]]:
    """Run the script once against ``junit`` with the stand-in ``gh``; return the board after."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    gh = bin_dir / "gh"
    gh.write_text(STAND_IN_GH.format(python=sys.executable))
    gh.chmod(0o755)
    report = tmp_path / "report.xml"
    report.write_text(junit)
    state = tmp_path / "board.json"
    path = f"{bin_dir}{os.pathsep}{os.environ['PATH']}"
    env = {**os.environ, "PATH": path, "STAND_IN_GH_STATE": str(state)}
    subprocess.run(
        [sys.executable, str(SCRIPT), "--junit", str(report), "--run-url", RUN_URL],
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=60,
    )
    return json.loads(state.read_text()) if state.exists() else {"issues": [], "comments": []}


def test_a_first_red_run_opens_one_issue_naming_the_failing_test_and_the_run(tmp_path: Path) -> None:
    board = _run(tmp_path, RED_JUNIT)
    assert len(board["issues"]) == 1
    assert board["comments"] == []
    body = str(board["issues"][0]["body"])
    assert "tests/test_engine_contract.py::test_engine_answers" in body
    assert "test_engine_starts" not in body
    assert RUN_URL in body


def test_a_second_red_run_comments_on_the_open_issue_instead_of_opening_another(tmp_path: Path) -> None:
    _run(tmp_path, RED_JUNIT)
    board = _run(tmp_path, RED_JUNIT)
    assert len(board["issues"]) == 1
    assert len(board["comments"]) == 1
    assert board["comments"][0]["number"] == board["issues"][0]["number"]
    assert "tests/test_engine_contract.py::test_engine_answers" in str(board["comments"][0]["body"])


def test_a_green_run_touches_nothing(tmp_path: Path) -> None:
    board = _run(tmp_path, GREEN_JUNIT)
    assert board == {"issues": [], "comments": []}


def test_a_run_that_wrote_no_report_counts_as_red(tmp_path: Path) -> None:
    board = _run(tmp_path, "")
    assert len(board["issues"]) == 1
    assert "No test report was written" in str(board["issues"][0]["body"])
