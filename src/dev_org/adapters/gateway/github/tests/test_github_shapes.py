"""Each shaping step of the GitHub adapter, on a recorded answer (issue #2217)."""

from __future__ import annotations

from dev_org.adapters.gateway.github.shapes import (
    base_ref,
    compared_files,
    failed_checks,
    head_sha,
    is_dirty,
    merge_base,
    required_check_names,
    shape_open_pr,
    shape_pull_request_v1,
    shape_review,
    tree_files,
    unfinished_checks,
)

# Trimmed from real GitHub REST answers; only the fields the shapes read.
PULL = {
    "number": 2217,
    "title": "refactor: shape answers apart",
    "body": "## Intent",
    "state": "open",
    "draft": False,
    "user": {"login": "dev-org[bot]"},
    "head": {"ref": "devorg/2217-the-github-adapter-shapes", "sha": "abc123"},
    "base": {"ref": "main"},
    "labels": [{"name": "type:refactor"}, "not-a-label"],
    "auto_merge": None,
    "updated_at": "2026-12-20T10:00:00Z",
    "merged_at": None,
    "merged_by": None,
    "mergeable": False,
    "mergeable_state": "dirty",
}


def test_a_pull_request_row_shapes_into_the_v1_object() -> None:
    shaped = shape_pull_request_v1(PULL)
    assert shaped["state"] == "open"
    assert shaped["branch"] == "devorg/2217-the-github-adapter-shapes"
    assert shaped["author"] == "dev-org[bot]"
    assert shaped["merged_by"] is None
    assert shape_pull_request_v1({**PULL, "merged_at": "2026-12-20T11:00:00Z"})["state"] == "merged"
    assert shape_pull_request_v1({"number": 1})["state"] == "unknown"


def test_an_open_pull_request_shapes_for_the_merge_decision() -> None:
    shaped = shape_open_pr(PULL)
    assert shaped["number"] == "2217"
    assert shaped["labels"] == ["type:refactor"]
    assert shaped["auto_merge_armed"] is False
    assert shaped["head_sha"] == "abc123"
    assert shape_open_pr({"head": "broken"})["branch"] == ""


def test_a_review_carries_only_its_authors_line_comments() -> None:
    review = {"user": {"login": "ann"}, "state": "changes_requested", "body": "fix", "commit_id": "abc"}
    comments = [
        {"user": {"login": "ann"}, "path": "a.py", "original_line": 3, "body": "here"},
        {"user": {"login": "bob"}, "path": "b.py", "line": 1, "body": "not mine"},
    ]
    shaped = shape_review(review, comments)
    assert shaped["state"] == "CHANGES_REQUESTED"
    assert shaped["blocking"] is True
    assert shaped["status_only"] is False
    assert shaped["line_comments"] == [{"path": "a.py", "line": 3, "body": "here"}]


def test_only_the_newest_failed_run_of_a_required_check_counts() -> None:
    runs = {
        "check_runs": [
            {"name": "tests", "started_at": "2026-12-20T09:00:00Z", "conclusion": "failure"},
            {"name": "tests", "started_at": "2026-12-20T10:00:00Z", "conclusion": "success"},
            {"name": "lint", "started_at": "2026-12-20T10:00:00Z", "conclusion": "failure"},
            {"name": "extra", "started_at": "2026-12-20T10:00:00Z", "conclusion": "timed_out"},
        ]
    }
    assert failed_checks(runs, frozenset({"tests", "lint"})) == ["lint"]
    assert failed_checks(runs, frozenset()) == ["extra", "lint"]


def test_a_required_check_that_runs_or_never_started_is_unfinished() -> None:
    """An optional check never counts, and an answer that leaves runs out tells nothing."""
    runs = [
        {"name": "lint", "status": "completed", "conclusion": "success"},
        {"name": "tests", "status": "in_progress"},
        {"name": "extra", "status": "queued"},
    ]
    required = frozenset({"docs", "lint", "tests"})
    assert unfinished_checks({"check_runs": runs, "total_count": 3}, required) == ["docs", "tests"]
    assert unfinished_checks({"check_runs": runs}, frozenset({"lint"})) == []
    assert unfinished_checks({"check_runs": runs, "total_count": 101}, required) is None
    assert unfinished_checks({"check_runs": runs}, frozenset()) is None
    assert unfinished_checks({}, required) is None


def test_the_required_checks_come_from_both_protection_lists() -> None:
    protection = {"required_status_checks": {"contexts": ["lint", ""], "checks": [{"context": "tests"}]}}
    assert required_check_names(protection) == frozenset({"lint", "tests"})
    assert required_check_names({}) == frozenset()


def test_a_conflicting_pull_request_and_its_comparison_are_read() -> None:
    assert is_dirty(PULL)
    assert not is_dirty({**PULL, "mergeable": None})
    assert head_sha(PULL) == "abc123"
    assert base_ref({}) == "main"
    assert merge_base({"merge_base_commit": {"sha": "base1"}}) == "base1"
    compare = {"files": [{"filename": "new.py", "previous_filename": "old.py"}, {"filename": "x.py"}]}
    assert compared_files(compare) == frozenset({"new.py", "old.py", "x.py", ""})
    assert compared_files({"files": [{}] * 300}) is None


def test_a_tree_answer_names_only_its_files() -> None:
    tree = {"tree": [{"path": "a.py", "type": "blob"}, {"path": "src", "type": "tree"}, "junk"]}
    assert tree_files(tree) == frozenset({"a.py"})
