"""The synthetic scenario and its reset, run against a stand-in board (issue #1347)."""

from __future__ import annotations

import argparse
import pathlib
import re

import pytest

from dev_org.adapters.agents.scripted_engine import scripted_mode
from dev_org.adapters.gateway.scenario.board import GhScenarioBoard
from dev_org.cli import build_parser
from dev_org.core.generation.scenarios import scenario as core
from dev_org.entries.commands import scenario as scenario_cmd
from dev_org.model.slices.slice_parser import TITLE_MAX, parse_body, parse_issue

ROOT = pathlib.Path(__file__).parent.parent
SCENARIO_FILE = ROOT / "example" / "scenario" / "scenario.toml"
SCENARIO_PAGE = ROOT / "docs" / "development" / "synthetic-scenario.md"


class StandInBoard:
    """An in-memory test project: issues, pull requests, branches and labels."""

    def __init__(self, solutions: tuple[str, ...] = ()) -> None:
        self.issues: dict[str, dict[str, object]] = {
            "1": {"title": "old one", "state": "open", "labels": ()},
            "2": {"title": "old two", "state": "open", "labels": ()},
            "3": {"title": "long gone", "state": "closed", "labels": ()},
        }
        self.prs: dict[str, str] = {"4": "open", "5": "open", "6": "merged"}
        self.branch_names = ["main", "devorg/1-old-one", "devorg/2-old-two", "keep-me", *solutions]
        self.labels: set[str] = {"ready"}
        self._next = 7

    def open_pull_requests(self) -> list[str]:
        return [n for n, state in self.prs.items() if state == "open"]

    def close_pull_request(self, number: str) -> None:
        self.prs[number] = "closed"

    def open_issues(self) -> list[str]:
        return [n for n, issue in self.issues.items() if issue["state"] == "open"]

    def close_issue(self, number: str) -> None:
        self.issues[number]["state"] = "closed"

    def branches(self) -> list[str]:
        return list(self.branch_names)

    def delete_branch(self, name: str) -> None:
        self.branch_names.remove(name)

    def ensure_label(self, name: str) -> None:
        self.labels.add(name)

    def file_issue(self, *, title: str, body: str, labels: tuple[str, ...]) -> str:
        missing = set(labels) - self.labels
        assert not missing, f"label {missing} does not exist on the board"
        number = str(self._next)
        self._next += 1
        self.issues[number] = {"title": title, "body": body, "state": "open", "labels": labels}
        return number


@pytest.fixture
def loaded() -> core.Scenario:
    return core.load_scenario(SCENARIO_FILE)


def _solutions(scenario: core.Scenario) -> tuple[str, ...]:
    """The prepared branches a complete test project holds for the scenario."""
    merging = [case.key for case in scenario.cases if case.outcome.startswith("merged")]
    return (*(f"solutions/{key}" for key in merging), "solutions/red-first-broken")


def test_reset_refuses_without_the_broken_change_of_the_red_first_case(loaded):
    solutions = tuple(name for name in _solutions(loaded) if name != "solutions/red-first-broken")
    board = StandInBoard(solutions)

    with pytest.raises(core.MissingSolutionsError) as refused:
        core.reset(board, loaded)

    assert str(refused.value).endswith("missing prepared branches: solutions/red-first-broken")
    assert board.open_issues() == ["1", "2"]


def test_scenario_file_holds_every_fault_class(loaded):
    keys = {case.key for case in loaded.cases}
    assert len(loaded.cases) >= 8
    assert {
        "plain",
        "same-file-a",
        "same-file-b",
        "chain-first",
        "chain-second",
        "too-many-criteria",
        "missing-section",
        "long-title",
        "ci-only-test",
        "first-attempt-fails",
        "never-succeeds",
    } <= keys
    outcomes = {case.outcome for case in loaded.cases}
    assert outcomes == {"merged", "split", "refused", "merged-after-retry", "stopped"}
    for case in loaded.cases:
        assert case.labels
        assert case.body.strip()


def test_scenario_cases_carry_the_fault_they_name(loaded):
    by_key = {case.key: case for case in loaded.cases}
    assert len(by_key["long-title"].title) == TITLE_MAX + 1
    assert by_key["missing-section"].reason == "no list of files"
    assert "no_files" in {fault.code for fault in parse_body(by_key["missing-section"].body).faults}
    assert len(parse_body(by_key["too-many-criteria"].body).criteria) > 3
    assert "{issue:chain-first}" in by_key["chain-second"].body
    files_a = parse_body(by_key["same-file-a"].body).expected_files
    files_b = parse_body(by_key["same-file-b"].body).expected_files
    assert set(files_a) & set(files_b)


REFUSED_CASES = [
    ("missing-why", "does not say why"),
    ("missing-criteria", "no acceptance criteria"),
    ("missing-depends", "no Depends on list"),
]


@pytest.mark.parametrize(("key", "reason"), REFUSED_CASES)
def test_scenario_file_expects_the_refusal_by_its_reason(loaded, key, reason):
    case = next(case for case in loaded.cases if case.key == key)
    assert (case.outcome, case.reason) == ("refused", reason)


@pytest.mark.parametrize(("key", "reason"), REFUSED_CASES)
def test_refused_case_has_exactly_the_one_fault_its_reason_names(loaded, key, reason):
    case = next(case for case in loaded.cases if case.key == key)
    read = parse_issue(case.body, title=case.title, labels=case.labels)
    assert [fault.words for fault in read.faults] == [reason]
    assert [note.code for note in read.notes] == ["no_rule"]


def _table_keys(page: str) -> set[str]:
    """The case keys in the first column of the page's table of cases."""
    section = page.split("\n## The cases\n", 1)[1].split("\n## ", 1)[0]
    first_cells = [line.split("|")[1] for line in section.splitlines() if line.startswith("|")]
    return {key for cell in first_cells for key in re.findall(r"`([^`]+)`", cell)}


def test_document_table_lists_every_case_in_the_scenario_file(loaded):
    listed = _table_keys(SCENARIO_PAGE.read_text(encoding="utf-8"))
    missing = [case.key for case in loaded.cases if case.key not in listed]
    assert not missing, f"add these cases to the table in {SCENARIO_PAGE.name}: {missing}"


def test_reset_files_issues_with_labels_and_clears_old_work(loaded):
    solutions = _solutions(loaded)
    board = StandInBoard(solutions)

    report = core.reset(board, loaded)

    assert sorted(report.closed_prs) == ["4", "5"]
    assert all(state != "open" for state in board.prs.values())
    assert sorted(report.closed_issues) == ["1", "2"]
    assert board.branch_names == ["main", "keep-me", *solutions]
    assert sorted(report.deleted_branches) == ["devorg/1-old-one", "devorg/2-old-two"]
    open_now = [board.issues[n] for n in board.open_issues()]
    assert [issue["title"] for issue in open_now] == [case.title for case in loaded.cases]
    for issue, case in zip(open_now, loaded.cases, strict=True):
        assert issue["labels"] == case.labels
    chain_second = board.issues[report.filed["chain-second"]]
    assert f"- #{report.filed['chain-first']}" in str(chain_second["body"])
    assert "{issue:" not in str(chain_second["body"])


def test_reset_asks_for_no_prepared_change_for_the_case_that_never_succeeds(loaded):
    case = next(case for case in loaded.cases if case.key == "never-succeeds")
    assert case.outcome == "stopped"
    assert scripted_mode(case.body) == "never"
    assert not parse_body(case.body).faults

    with pytest.raises(core.MissingSolutionsError) as refused:
        core.reset(StandInBoard(), loaded)
    assert "solutions/plain" in str(refused.value)
    assert "never-succeeds" not in str(refused.value)

    report = core.reset(StandInBoard(_solutions(loaded)), loaded)
    assert "never-succeeds" in report.filed


def test_reset_command_runs_through_the_cli(monkeypatch, capsys, loaded):
    board = StandInBoard(_solutions(loaded))
    seen: list[str] = []

    def factory(repo: str) -> StandInBoard:
        seen.append(repo)
        return board

    monkeypatch.setattr(scenario_cmd, "BOARD_FACTORY", factory)
    args = build_parser().parse_args(
        ["scenario", "reset", "--repo", "owner/test-project", "--file", str(SCENARIO_FILE)]
    )

    assert scenario_cmd.scenario(args) == 0
    assert seen == ["owner/test-project"]
    out = capsys.readouterr().out
    assert "closed pull requests: 4, 5" in out
    assert "expect refused (no list of files)" in out
    assert len(board.open_issues()) == len(core.load_scenario(SCENARIO_FILE).cases)


def _gh_board(monkeypatch, fail_on: str = "") -> tuple[GhScenarioBoard, list[tuple[str, ...]]]:
    """The gh adapter with its gh calls recorded instead of run."""
    monkeypatch.setattr("dev_org.adapters.gateway.scenario.board.shutil.which", lambda _name: "/usr/bin/gh")
    board = GhScenarioBoard("owner/test-project")
    calls: list[tuple[str, ...]] = []

    def fake_run(*args: str) -> str:
        calls.append(args)
        if fail_on and any(fail_on in arg for arg in args):
            msg = "gh api failed"
            raise RuntimeError(msg)
        return "abc123\n"

    monkeypatch.setattr(board, "_run", fake_run)
    return board, calls


def test_gh_board_keeps_a_branch_head_before_deleting_it(monkeypatch):
    board, calls = _gh_board(monkeypatch)

    board.delete_branch("devorg/1-old-one")

    kept, deleted = calls[1], calls[2]
    assert "POST" in kept
    assert any(arg.startswith("ref=refs/tags/replaced/devorg/1-old-one/") for arg in kept)
    assert "sha=abc123" in kept
    assert "DELETE" in deleted


def test_gh_board_refuses_to_delete_a_branch_it_cannot_keep(monkeypatch):
    board, calls = _gh_board(monkeypatch, fail_on="ref=refs/tags/")

    with pytest.raises(RuntimeError):
        board.delete_branch("devorg/1-old-one")

    assert not any("DELETE" in call for call in calls)


def test_reset_command_refuses_without_a_named_repo(capsys):
    args = argparse.Namespace(action="reset", scenario_repo=None, file=str(SCENARIO_FILE))
    assert scenario_cmd.scenario(args) == 2
    assert "--repo" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("case", "words"),
    [
        ({"key": "x", "title": "t", "body": "b", "outcome": "lost"}, "is not one of"),
        ({"key": "x", "title": "t", "body": "b", "outcome": "refused"}, "must name its reason"),
        ({"key": "x", "title": "t", "body": "{issue:later}", "outcome": "merged"}, "not an earlier case"),
        ({"key": "x", "title": "t", "outcome": "merged"}, "body is missing"),
    ],
)
def test_bad_scenario_is_refused_by_name(case, words):
    with pytest.raises(core.ScenarioError, match=words):
        core.parse_scenario({"case": [case]})
