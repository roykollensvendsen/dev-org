"""The task set: one pass from the fixture, the story's ends, three counted.

GEN-R23: a pass starts from the reference project before any issue was
started; the board, pull requests and checks are the fixture's own. GEN-R24:
the expected ends come from the story, and only the state and the kind are
compared; GEN-E7 is the test of how a pass counts an issue. GEN-R22: three
passes, 21 deliveries, one number counted. GEN-R25: the step-ins are defined
here and counted.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import textwrap
from typing import TYPE_CHECKING

import pytest

from dev_org.core.generation.build.task_set import (
    PASS_COUNT,
    PASS_HOURS,
    REFERENCE_DIR,
    TASK_ISSUES,
    TASK_SET_DELIVERIES,
    IssueEnd,
    PassResult,
    count_task_set,
    ended_as_expected,
    pass_is_over,
    read_ends,
    run_pass,
    setup_pass,
)
from dev_org.core.generation.judge.step_ins import count_step_ins

if TYPE_CHECKING:
    from pathlib import Path


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _git_out(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout.strip()


def _put_issue(
    fixture,
    number: int,
    *,
    state: str = "OPEN",
    labels: tuple[str, ...] = (),
    column: str | None = None,
) -> None:
    """Put one issue of the pass's board into a state, as dev-org would."""
    path = fixture.board_dir / "issues" / f"{number}.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["state"] = state
    data["labels"] = [{"id": f"lab-{index}", "name": name} for index, name in enumerate(labels)]
    path.write_text(json.dumps(data), encoding="utf-8")
    project_path = fixture.board_dir / "project.json"
    project = json.loads(project_path.read_text(encoding="utf-8"))
    if column is None:
        project["cards"].pop(str(number), None)
    else:
        project["cards"][str(number)] = {"column": column, "now": ""}
    project_path.write_text(json.dumps(project), encoding="utf-8")


def _the_stories_ends(fixture) -> None:
    """Write the story's expected ends onto the pass's board."""
    _put_issue(fixture, 11, state="CLOSED", column="Done")
    _put_issue(fixture, 12, state="CLOSED", column="Done")
    _put_issue(fixture, 13, state="CLOSED", column="Done")
    _put_issue(fixture, 14, state="CLOSED", column="Done")
    _put_issue(fixture, 15, labels=("type:delivery", "needs:human"), column="Needs you")
    _put_issue(fixture, 16, labels=("type:delivery", "needs:split"), column="Needs you")
    _put_issue(fixture, 17, state="CLOSED", column="Done")


def test_a_pass_starts_from_the_reference_project_before_any_issue_was_started(tmp_path):
    """GEN-R23: all seven open and ready, except #14, which waits for #12."""
    fixture = setup_pass(tmp_path / "pass-1")
    ends = read_ends(fixture.board_dir)
    assert sorted(ends) == sorted(TASK_ISSUES)
    for issue in (11, 12, 13, 15, 16, 17):
        assert ends[issue].state == "ready", issue
    assert ends[14].state == "waiting"
    # #14 waits for #12: its body depends on #12, and #12 is open
    body = json.loads((fixture.board_dir / "issues" / "14.json").read_text(encoding="utf-8"))["body"]
    assert "- #12" in body
    assert ends[12].state == "ready"
    # nothing ended yet: no issue is done
    assert not any(end.state == "done" for end in ends.values())


def test_the_board_is_the_fixtures_own(tmp_path):
    """GEN-R23: the board and the pull requests are the fixture's own, never GitHub."""
    fixture = setup_pass(tmp_path / "pass-1")
    for issue in TASK_ISSUES:
        data = json.loads((fixture.board_dir / "issues" / f"{issue}.json").read_text(encoding="utf-8"))
        assert data["number"] == issue
        assert set(data) >= {"number", "title", "body", "labels", "milestone", "state", "comments"}
        assert data["state"] == "OPEN"
        assert data["comments"] == []
    project = json.loads((fixture.board_dir / "project.json").read_text(encoding="utf-8"))
    assert set(project["cards"]) == {str(issue) for issue in TASK_ISSUES}
    # The epic has no card (BOARD-R2), and no pull request exists at the start.
    assert "10" not in project["cards"]
    assert not any((fixture.github_dir / "pulls").glob("*.json"))


def test_dev_org_pushes_to_the_fixtures_remote(tmp_path):
    """GEN-R23: the bare remote holds the project's main branch and nothing else."""
    fixture = setup_pass(tmp_path / "pass-1")
    assert (fixture.remote / "HEAD").exists()
    assert "main" in _git_out(fixture.remote, "branch", "--list", "main")
    listing = _git_out(fixture.remote, "ls-tree", "-r", "--name-only", "main")
    assert "shop/cart.py" in listing
    assert "Makefile" in listing
    assert not _git_out(fixture.remote, "branch", "--list", "devorg")


def test_the_projects_own_check_passes_at_the_start(tmp_path):
    """GEN-R44: the reference project has its code, `make check`, and its tests."""
    if shutil.which("make") is None:
        pytest.skip("make is not installed")
    work = tmp_path / "work"
    shutil.copytree(REFERENCE_DIR / "project", work)
    done = subprocess.run(["make", "check"], cwd=work, capture_output=True, text=True, check=False)
    assert done.returncode == 0, done.stdout + done.stderr


def test_gen_e7_how_a_pass_counts_issue_12():
    """GEN-E7: the variant `checks-red`, counted by the pass."""
    cases = [
        # attempt 2 or 3 is merged
        (IssueEnd("done"), True),
        # attempt 3 ends without a merge: needs you
        (IssueEnd("needs_you"), False),
        # the pass ends while #12 is still checking
        (IssueEnd("checking"), False),
        # still ready when the pass ends
        (IssueEnd("ready"), False),
        # still open when the pass ends
        (IssueEnd("waiting"), False),
    ]
    for end, expected in cases:
        assert ended_as_expected(12, end) is expected, end


def test_the_expected_ends_come_from_the_story():
    """GEN-R24: #11 to #14 and #17 done; #15 needs you; #16 partial or done."""
    assert ended_as_expected(11, IssueEnd("done"))
    assert ended_as_expected(12, IssueEnd("done"))
    assert ended_as_expected(13, IssueEnd("done"))
    assert ended_as_expected(14, IssueEnd("done"))
    assert ended_as_expected(17, IssueEnd("done"))
    assert ended_as_expected(15, IssueEnd("needs_you", "question"))
    assert ended_as_expected(16, IssueEnd("partial", "split"))
    assert ended_as_expected(16, IssueEnd("done"))


def test_an_engine_that_picks_a_provider_by_itself_has_not_ended_as_expected():
    """GEN-R24: #15 ends `needs you`, a question — nothing else does."""
    assert not ended_as_expected(15, IssueEnd("done"))
    assert not ended_as_expected(15, IssueEnd("partial", "split"))


def test_a_pass_is_over_when_nothing_runs_checks_or_waits_to_be_picked(tmp_path):
    """GEN-R23: no issue running, checking, quiet or ready; or after 6 hours."""
    fixture = setup_pass(tmp_path / "pass-1")
    assert not pass_is_over(fixture)
    _the_stories_ends(fixture)
    assert pass_is_over(fixture)
    # one issue still checking holds the pass open
    _put_issue(fixture, 12, labels=("type:delivery",), column="Checking")
    assert not pass_is_over(fixture)
    # the six-hour limit ends the pass whatever the board says
    assert pass_is_over(fixture, elapsed_hours=PASS_HOURS)


def test_a_pass_runs_the_program_on_the_fixtures_seams_and_counts_it(tmp_path):
    """GEN-R23: the program runs on the fixture's own board; the pass counts it."""
    fixture = setup_pass(tmp_path / "pass-1")
    program = tmp_path / "fake-dev-org"
    _write(
        program,
        textwrap.dedent(
            """\
            #!/usr/bin/env python3
            import json, os
            board = os.environ["DEVORG_BOARD_DIR"]
            ends = {
                11: ("CLOSED", ()),
                12: ("CLOSED", ()),
                13: ("CLOSED", ()),
                14: ("CLOSED", ()),
                15: ("OPEN", ("type:delivery", "needs:human")),
                16: ("OPEN", ("type:delivery", "needs:split")),
                17: ("CLOSED", ()),
            }
            def put(path, value):
                # Write to a sibling and move it into place, so the pass loop's
                # poller never reads a board file mid-truncate (t-GH-836).
                tmp = path + ".tmp"
                with open(tmp, "w", encoding="utf-8") as handle:
                    json.dump(value, handle)
                os.replace(tmp, path)
            cards = {}
            for issue, (state, labels) in ends.items():
                path = os.path.join(board, "issues", f"{issue}.json")
                with open(path, encoding="utf-8") as handle:
                    data = json.load(handle)
                data["state"] = state
                data["labels"] = [{"id": f"lab-{i}", "name": n} for i, n in enumerate(labels)]
                put(path, data)
                cards[str(issue)] = {
                    "column": "Done" if state == "CLOSED" else "Needs you",
                    "now": "",
                }
            project_path = os.path.join(board, "project.json")
            with open(project_path, encoding="utf-8") as handle:
                project = json.load(handle)
            project["cards"] = cards
            put(project_path, project)
            """
        ),
    )
    program.chmod(0o755)
    result = run_pass(
        [str(program)],
        fixture,
        engine="opencode",
        model="deepseek-v4-flash",
        poll_seconds=0.05,
    )
    assert result.over
    assert result.ended_as_expected == 7
    assert result.ends[15] == IssueEnd("needs_you", "question")
    assert result.ends[16] == IssueEnd("partial", "split")


def test_three_passes_count_one_number():
    """GEN-R22: three passes, 21 deliveries each, one number counted."""
    ends = {
        11: IssueEnd("done"),
        12: IssueEnd("done"),
        13: IssueEnd("done"),
        14: IssueEnd("done"),
        15: IssueEnd("needs_you", "question"),
        16: IssueEnd("partial", "split"),
        17: IssueEnd("done"),
    }
    passes = [
        PassResult(
            engine="opencode",
            model="deepseek-v4-flash",
            ends=ends,
            ended_as_expected=6,
            over=True,
        )
        for _ in range(PASS_COUNT)
    ]
    result = count_task_set(passes)
    assert result.deliveries == TASK_SET_DELIVERIES == 21
    assert result.ended_as_expected == 18


def test_passes_without_the_same_engine_and_model_are_refused():
    """GEN-R22: the three passes run with the same engine and model."""

    def one(engine: str, model: str) -> PassResult:
        return PassResult(
            engine=engine,
            model=model,
            ends={},
            ended_as_expected=0,
            over=True,
        )

    with pytest.raises(ValueError, match="three passes"):
        count_task_set([one("opencode", "m"), one("claude-code", "m"), one("opencode", "m")])
    with pytest.raises(ValueError, match="same engine and model"):
        count_task_set([one("opencode", "m"), one("opencode", "other"), one("opencode", "m")])
    with pytest.raises(ValueError, match="three passes"):
        count_task_set([one("opencode", "m")])


def test_a_said_to_a_delivery_is_a_step_in():
    """GEN-R25: each `operator.said` for a delivery."""
    events = [
        {"name": "operator.said", "text": "look at the tests", "session": "devorg-t-GH-12"},
        {"name": "operator.said", "text": "not for a delivery"},
    ]
    counts = count_step_ins(events=events)
    assert counts.said == 1
    assert counts.total == 1


def test_an_answer_to_a_question_or_stop_counts_an_approval_does_not():
    """GEN-R25: `operator.answered` to a question or stop, never to an approval."""
    events = [
        {"name": "operator.answered", "issue": 12, "kind": "question", "text": "yes"},
        {"name": "operator.answered", "issue": 13, "kind": "stop", "text": "stop it"},
        {"name": "operator.answered", "issue": 14, "kind": "approval", "text": "yes"},
    ]
    counts = count_step_ins(events=events)
    assert counts.answered == 2


def test_a_stopped_attempt_is_a_step_in():
    """GEN-R25: an attempt stopped with the reason `stopped_by_operator`."""
    attempts = [{"issue": 13, "attempt": 1, "reason": "stopped_by_operator"}]
    assert count_step_ins(attempts=attempts).stopped == 1
    # The same stop, read from the log instead: one stop is one step-in.
    events = [
        {"name": "delivery.finished", "issue": 13, "reason": "stopped_by_operator"},
        {"name": "delivery.finished", "issue": 12, "reason": "pr_checks_failed"},
    ]
    assert count_step_ins(events=events).stopped == 1


def test_a_commit_neither_the_engine_nor_dev_org_made_is_a_step_in():
    """GEN-R25: a foreign commit on a delivery branch, told apart by identity."""
    commits = [
        {"branch": "devorg/12-empty-cart-message", "author": "dev-org-app[bot]"},
        {"branch": "devorg/12-empty-cart-message", "author": "the engine"},
        {"branch": "devorg/12-empty-cart-message", "author": "the operator"},
        {"branch": "main", "author": "the operator"},
    ]
    counts = count_step_ins(commits=commits, known_authors=["the engine"])
    assert counts.foreign_commit == 1


def test_an_operator_edit_to_a_ready_slices_body_is_a_step_in():
    """GEN-R25 and GEN-R47: a body edit after the slice was marked ready."""
    edits = [
        {"issue": 16, "field": "body", "by": "operator", "ready": True},
        {"issue": 17, "field": "body", "by": "operator", "ready": False},
        {"issue": 15, "field": "body", "by": "dev-org", "ready": True},
        {"issue": 14, "field": "labels", "by": "operator", "ready": True},
    ]
    counts = count_step_ins(body_edits=edits)
    assert counts.slice_edit == 1
