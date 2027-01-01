"""The ready check refuses an issue that asks to grow a full expert (issue #2525).

Before, issue #2510 was marked ready with a criterion that added lines to
``src/dev_org/entries/tui/AGENTS.md`` while that file already held 60 lines, so its
delivery could only fail the expert line limit.
"""

from __future__ import annotations

import json
import pathlib
from typing import TYPE_CHECKING, Any

from dev_org.adapters.agents.quality_python import PythonAdapter
from dev_org.core.observe.quality.quality import measure as quality
from dev_org.entries.commands import ready_check as ready_check_module
from dev_org.foundation.support import gh_token
from dev_org.model.board.board import BoardIssue, slice_reasons
from dev_org.model.board.board_files import EXPERT_LIMIT
from dev_org.model.slices.expert_names import named_experts

if TYPE_CHECKING:
    import pytest

EXPERT = "src/dev_org/entries/tui/AGENTS.md"
BODY = (
    "## Why\n\nNeeded.\n\n## Acceptance criteria\n\n"
    "- [ ] 1. The view answers within 0.2 s.\n"
    f"- [ ] 2. The measured time and the commit are written into `{EXPERT}`.\n\n"
    "## Expected files\n\n- src/dev_org/entries/tui/app.py\n\n## Depends on\n\n- nothing\n"
)


def _result(returncode: int, stdout: str) -> object:
    return type("R", (), {"returncode": returncode, "stdout": stdout, "stderr": ""})()


def _read_issue(monkeypatch: pytest.MonkeyPatch, expert_size: int) -> BoardIssue:
    """Issue #2510 as ``ready-check`` reads it, against an expert of ``expert_size`` lines on main."""
    view = {"number": 2510, "title": "timings", "labels": [], "body": BODY, "state": "OPEN"}
    answers = {
        "contents": _result(0, "line\n" * expert_size),
        "view": _result(0, json.dumps(view)),
        "list": _result(0, json.dumps([{"number": 2510}])),
    }

    def fake_run(cmd: list[str], **kwargs: object) -> object:
        del kwargs
        if "pr" in cmd:
            return _result(0, "")
        key = next((word for word in answers if any(word in part for part in cmd)), "")
        return answers.get(key, _result(0, "[]"))

    monkeypatch.setattr(ready_check_module, "_gh", lambda: "gh")
    monkeypatch.setattr(vars(gh_token)["subprocess"], "run", fake_run)
    issue = vars(ready_check_module)["_read_one_issue"]("owner/repo", "2510")
    assert issue is not None
    return BoardIssue(
        external_id=issue.external_id,
        title=issue.title,
        labels=frozenset({"type:delivery", "prio:1", "ready"}),
        body=issue.body,
        dependencies=issue.dependencies,
        expert_lines=issue.expert_lines,
    )


def test_an_issue_naming_a_full_expert_is_refused_with_the_file_and_its_size(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    issue = _read_issue(monkeypatch, EXPERT_LIMIT)
    reasons = " ".join(slice_reasons(issue, [issue]))
    assert f"{EXPERT} already holds 60 lines" in reasons


def test_the_same_issue_against_a_50_line_expert_is_ready(monkeypatch: pytest.MonkeyPatch) -> None:
    issue = _read_issue(monkeypatch, 50)
    assert issue.expert_lines == {EXPERT: 50}
    assert slice_reasons(issue, [issue]) == []


def test_the_reason_tells_the_author_where_the_detail_goes(monkeypatch: pytest.MonkeyPatch) -> None:
    issue = _read_issue(monkeypatch, 69)
    (reason,) = slice_reasons(issue, [issue])
    assert "put the detail in the pull request or a design note" in reason
    assert "at most one line in the expert pointing to it" in reason


def test_the_ready_check_names_the_same_open_dependency(monkeypatch: pytest.MonkeyPatch) -> None:
    """An issue waiting on an open issue is refused with the loop's words (issue #3531)."""
    body = BODY.replace("## Depends on\n\n- nothing\n", "## Depends on\n\n- #2400\n")
    view = {"number": 2510, "title": "timings", "labels": [], "body": body, "state": "OPEN"}
    answers = {
        "view": _result(0, json.dumps(view)),
        "list": _result(0, json.dumps([{"number": 2510}, {"number": 2400}])),
    }

    def fake_run(cmd: list[str], **kwargs: object) -> object:
        del kwargs
        if "pr" in cmd:
            return _result(0, "")
        key = next((word for word in answers if word in cmd), "")
        return answers.get(key, _result(1, ""))

    monkeypatch.setattr(ready_check_module, "_gh", lambda: "gh")
    monkeypatch.setattr(vars(gh_token)["subprocess"], "run", fake_run)
    issue = vars(ready_check_module)["_read_one_issue"]("owner/repo", "2510")
    assert issue is not None
    assert issue.dependencies == {"2400": "open"}
    labelled = BoardIssue(
        external_id=issue.external_id,
        title=issue.title,
        labels=frozenset({"type:delivery", "prio:1", "ready"}),
        body=issue.body,
        dependencies=issue.dependencies,
        expert_lines=issue.expert_lines,
    )
    assert slice_reasons(labelled, [labelled]) == ["waits for #2400 to merge"]


OLD_READY_CHECK_IMPORTS = (
    "from dev_org.adapters.gateway import dependency_reads\n"
    "from dev_org.adapters.gateway.board_read.expert_reads import expert_lines\n"
)


def _measure_beside_the_adapters(tmp_path: pathlib.Path, command: str) -> dict[str, Any]:
    """Measure one ready check text in a small tree that holds the two adapters it used to import."""
    root = tmp_path / "src" / "dev_org"
    files = {
        "entries/__init__.py": "",
        "entries/commands/__init__.py": "",
        "entries/commands/ready_check.py": command,
        "adapters/__init__.py": "",
        "adapters/gateway/__init__.py": "",
        "adapters/gateway/dependency_reads.py": "",
        "adapters/gateway/board_read/__init__.py": "",
        "adapters/gateway/board_read/expert_reads.py": "",
        "core/__init__.py": "",
        "core/board/__init__.py": "",
        "core/board/issues/__init__.py": "",
        "core/board/issues/status_door.py": "",
        "service/__init__.py": "",
    }
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    return quality.measure(root, None, adapter=PythonAdapter())


def test_the_quality_report_finds_no_shortcut_in_the_ready_check(tmp_path: pathlib.Path) -> None:
    """The real command beside the two adapters it used to import holds no shortcut (issue #3531)."""
    real = pathlib.Path(ready_check_module.__file__).read_text(encoding="utf-8")
    doc = _measure_beside_the_adapters(tmp_path, real)
    mods = {m["module"]: m for m in doc["modules"]}
    assert mods["entries.commands.ready_check"]["shortcut_lines"] == []
    assert doc["system"]["shortcuts"] == 0


def test_the_system_shortcut_count_falls_by_two(tmp_path: pathlib.Path) -> None:
    """The two old adapter imports counted 2 shortcuts; the real command counts none (issue #3531)."""
    real = pathlib.Path(ready_check_module.__file__).read_text(encoding="utf-8")
    before = _measure_beside_the_adapters(tmp_path / "before", OLD_READY_CHECK_IMPORTS)
    after = _measure_beside_the_adapters(tmp_path / "after", real)
    assert before["system"]["shortcuts"] - after["system"]["shortcuts"] == 2


def test_only_the_criteria_name_experts() -> None:
    body = BODY.replace("## Why\n\nNeeded.", "## Why\n\nSee experts/testing.md.")
    assert named_experts(body) == (EXPERT,)
