"""A lane's engine takes only the issues its written rule allows (issue #4472)."""

from __future__ import annotations

import json
import pathlib
import re
from typing import TYPE_CHECKING

from dev_org.entries.commands.work import engine_lanes_wiring, rented_lanes
from dev_org.entries.commands.work.engine_lanes_wiring import Assignments
from dev_org.model.board.board import BoardIssue
from dev_org.service import settings
from dev_org.service.delivery import delivery_wiring, engine_facts

if TYPE_CHECKING:
    from collections.abc import Mapping

    import pytest

    from dev_org.core.board.loop.board_loop.engine_lanes import EngineLanes

Events = list[tuple[str, dict[str, object]]]

ROOT = pathlib.Path(__file__).resolve().parent.parent
OPENCODE_RULES = {"opencode": {"highest_priority": 2, "max_expected_files": 3}}


def _issue(number: str, priority: int, files: int) -> BoardIssue:
    body = (
        "## Expected files\n\n" + "".join(f"- src/f{n}.py\n" for n in range(files)) if files else "No list."
    )
    return BoardIssue(
        external_id=number, title=f"issue {number}", labels=frozenset({f"prio:{priority}"}), body=body
    )


def _lanes(
    tmp_path: pathlib.Path,
    rules: Mapping[str, object],
    events: Events | None = None,
    attempts: list[dict[str, str]] | None = None,
) -> EngineLanes:
    ledger = tmp_path / "engine-attempts.jsonl"
    ledger.write_text("".join(json.dumps(entry) + "\n" for entry in attempts or []), encoding="utf-8")
    sink = events if events is not None else []
    built = engine_lanes_wiring.build_engine_lanes(
        {"lanes": {"opencode": 1, "claude-code": 1}},
        None,
        Assignments(),
        engine_lanes_wiring.lane_rules(rules, ledger, lambda kind, payload: sink.append((kind, payload))),
    )
    assert built is not None
    return built


def test_without_limits_any_engine_takes_any_issue(tmp_path: pathlib.Path) -> None:
    """AC1: no ``[lane_rules]`` keeps today's order, the first engine with a free lane."""
    lanes = _lanes(tmp_path, {})
    assert lanes.lane_for(_issue("1", 0, 9), []) == "opencode"
    assert lanes.lane_for(_issue("2", 0, 0), ["opencode"]) == "claude-code"


def test_an_issue_outside_the_limits_waits_for_another_engine(tmp_path: pathlib.Path) -> None:
    """AC1: too important, too large or of unknown size goes to Claude Code, or waits for it."""
    lanes = _lanes(tmp_path, OPENCODE_RULES)
    assert lanes.lane_for(_issue("1", 2, 3), []) == "opencode"
    for issue in (_issue("2", 1, 1), _issue("3", 3, 4), _issue("4", 3, 0)):
        assert lanes.lane_for(issue, []) == "claude-code"
        assert lanes.lane_for(issue, ["claude-code"]) is None


def test_the_settings_keep_only_whole_limits() -> None:
    """AC1: a limit that is not a whole number of at least zero is left out."""
    table = {"opencode": {"highest_priority": 2, "max_expected_files": "3"}, "x": {"highest_priority": -1}}
    assert engine_facts.lane_limits(table) == {"opencode": {"highest_priority": 2}}


def test_an_engine_whose_own_attempt_failed_does_not_get_the_issue_again(tmp_path: pathlib.Path) -> None:
    """AC2: a failed or partial attempt counts; a shared fault does not."""
    attempts = [
        {"issue": "1", "engine": "opencode", "outcome": "failed"},
        {"issue": "2", "engine": "opencode", "outcome": "partial"},
        {"issue": "3", "engine": "opencode", "outcome": "fault"},
    ]
    lanes = _lanes(tmp_path, {}, attempts=attempts)
    assert lanes.lane_for(_issue("1", 3, 1), []) == "claude-code"
    assert lanes.lane_for(_issue("2", 3, 1), ["claude-code"]) is None
    assert lanes.lane_for(_issue("3", 3, 1), []) == "opencode"


def test_a_failed_engine_keeps_the_issue_when_no_other_engine_is_left(tmp_path: pathlib.Path) -> None:
    """AC2: when every engine with lanes has failed the issue, the rule refuses none."""
    attempts = [
        {"issue": "1", "engine": "opencode", "outcome": "failed"},
        {"issue": "1", "engine": "claude-code", "outcome": "failed"},
    ]
    lanes = _lanes(tmp_path, {}, attempts=attempts)
    assert lanes.lane_for(_issue("1", 3, 1), []) == "opencode"


def test_the_trace_names_the_rule_that_refused_or_chose_the_engine(tmp_path: pathlib.Path) -> None:
    """AC3: ``loop.engine_refused`` once per rule, and ``loop.engine_rule`` on the chosen engine."""
    events: Events = []
    lanes = _lanes(tmp_path, OPENCODE_RULES, events)
    issue = _issue("7", 1, 2)
    lanes.lane_for(issue, [])
    assert lanes.assign(issue, []) == "claude-code"
    refused = [payload for kind, payload in events if kind == "loop.engine_refused"]
    assert len(refused) == 1
    assert refused[0]["engine"] == "opencode"
    assert "highest_priority of 2" in str(refused[0]["why"])
    chosen = [payload for kind, payload in events if kind == "loop.engine_rule"]
    assert chosen == [
        {"external_id": "7", "engine": "claude-code", "why": "claude-code has no lane_rules limits"}
    ]


def test_the_loop_reads_the_rules_from_the_project_settings(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """AC1, AC2: the wiring the loop starts from reads ``[lane_rules]`` and the attempts ledger."""
    tables = {"lanes": {"opencode": 1, "claude-code": 1}, "lane_rules": OPENCODE_RULES}
    monkeypatch.setattr(settings, "settings_table", lambda name: tables.get(name, {}))
    ledger = tmp_path / "engine-attempts.jsonl"
    ledger.write_text(
        json.dumps({"issue": "5", "engine": "opencode", "outcome": "failed"}) + "\n", encoding="utf-8"
    )
    monkeypatch.setattr(engine_facts, "engine_attempts_ledger", lambda: ledger)
    monkeypatch.setattr(rented_lanes, "from_settings", lambda *_args: None)
    wired = engine_lanes_wiring.from_settings(lambda *_: None, tmp_path / "follow.jsonl", delivery_wiring)
    assert wired.lanes is not None
    assert wired.lanes.assign(_issue("4", 1, 1), []) == "claude-code"
    assert wired.lanes.assign(_issue("5", 3, 1), []) == "claude-code"
    assert wired.lanes.assign(_issue("6", 3, 1), []) == "opencode"


def test_the_engines_page_gives_this_projects_limits_for_opencode() -> None:
    """AC3: ``docs/engines.md`` names priority 2 and lower and at most 3 expected files for opencode."""
    page = (ROOT / "docs" / "engines.md").read_text(encoding="utf-8")
    block = re.search(r"\[lane_rules\.opencode\]\n(.*?)\n```", page, re.DOTALL)
    assert block is not None
    assert "highest_priority = 2" in block.group(1)
    assert "max_expected_files = 3" in block.group(1)
