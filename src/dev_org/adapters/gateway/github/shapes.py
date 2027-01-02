"""Turn GitHub's loosely typed pull request answers into dev-org's own values (issue #2217).

Every function here is pure: it takes one answer GitHub gave, already read
as JSON, and returns the value the adapter hands on. Asking GitHub stays in
the mixins (``pulls.py``, ``conflicts.py``); a bug in how an answer is read
is fixed here, and tested on a recorded answer, without reading the request.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from dev_org.adapters.gateway.github.client import JSON

#: Check-run conclusions that mean the run failed and the PR cannot merge on it.
FAILED_CONCLUSIONS = frozenset({"failure", "timed_out", "cancelled", "action_required", "startup_failure"})

#: GitHub lists at most this many files in one comparison; a longer one is
#: treated as unreadable, so no path is dropped from a conflict by mistake.
COMPARE_FILE_CAP = 300


def _part(raw: JSON, key: str) -> dict[str, object]:
    """One nested object of an answer, or an empty one when it is missing or not an object."""
    value = raw.get(key)
    return value if isinstance(value, dict) else {}


def _text(raw: dict[str, object], key: str) -> str:
    """One field as text, empty when GitHub gave nothing."""
    return str(raw.get(key) or "")


def _reported_state(raw: JSON) -> str:
    """``merged`` when the PR has a merge time, its own state otherwise, ``unknown`` when neither."""
    if raw.get("merged_at"):
        return "merged"
    return _text(raw, "state") or "unknown"


def shape_pull_request_v1(raw: JSON) -> dict[str, object]:
    """One pull request row as ``dev-org.pull-request.v1``; a missing field is null, never invented."""
    head = _part(raw, "head")
    draft = raw.get("draft")
    return {
        "schema": "dev-org.pull-request.v1",
        "number": raw.get("number") or None,
        "title": raw.get("title") or None,
        "branch": head.get("ref") or None,
        "author": _part(raw, "user").get("login") or None,
        "state": _reported_state(raw),
        "draft": draft,
        "head_sha": head.get("sha") or None,
        "merged_at": raw.get("merged_at") or None,
        "merged_by": _part(raw, "merged_by").get("login") or None,
    }


def label_names(raw: JSON) -> list[str]:
    """The names of the labels on one pull request row."""
    labels = raw.get("labels")
    if not isinstance(labels, list):
        return []
    return [_text(label, "name") for label in labels if isinstance(label, dict)]


def shape_open_pr(raw: JSON) -> dict[str, object]:
    """One open pull request row, shaped for the merge decision."""
    head = _part(raw, "head")
    return {
        "number": _text(raw, "number"),
        "title": _text(raw, "title"),
        "body": _text(raw, "body"),
        "branch": _text(head, "ref"),
        "author": _text(_part(raw, "user"), "login"),
        "draft": bool(raw.get("draft")),
        "labels": label_names(raw),
        "auto_merge_armed": raw.get("auto_merge") is not None,
        "head_sha": _text(head, "sha"),
        "updated_at": _text(raw, "updated_at"),
        "merged": False,
    }


def _login(raw: JSON) -> object:
    """The login of the user who wrote a review or a comment, or None."""
    return _part(raw, "user").get("login")


def line_comments(comments: list[JSON], author: object, review: object = None) -> list[dict[str, object]]:
    """The line comments one author made, each with its path, line and text, in GitHub's order.

    With ``review`` named, only the comments that review made count, so the
    lines of the author's earlier review never reach the next attempt (GIT-R28, issue #6820).
    """
    return [
        {
            "path": _text(comment, "path"),
            "line": comment.get("line") or comment.get("original_line"),
            "body": _text(comment, "body"),
        }
        for comment in comments
        if _belongs(comment, author, review)
    ]


def _belongs(comment: JSON, author: object, review: object) -> bool:
    """Whether a line comment is the author's, and the named review's when one is named."""
    if _login(comment) != author:
        return False
    return review is None or comment.get("pull_request_review_id") == review


def shape_review(raw: JSON, comments: list[JSON]) -> dict[str, object]:
    """One review with its author's line comments; ``status_only`` marks a look that decides nothing."""
    state = _text(raw, "state").upper()
    author = _login(raw)
    blocking = state == "CHANGES_REQUESTED" or bool(raw.get("blocking"))
    return {
        "user": str(author) if author is not None else None,
        "state": state,
        "body": _text(raw, "body"),
        "submitted_at": raw.get("submitted_at") or None,
        "commit_id": _text(raw, "commit_id"),
        "blocking": blocking,
        "status_only": state in {"COMMENTED", "PENDING", ""},
        "line_comments": line_comments(comments, author, raw.get("id")),
    }


def head_sha(raw: JSON) -> str:
    """The head commit of one pull request answer, empty when unreadable."""
    return _text(_part(raw, "head"), "sha")


def latest_runs(answer: JSON) -> dict[str, dict[str, object]]:
    """The newest run of each check name in a check-runs answer."""
    runs = answer.get("check_runs")
    latest: dict[str, dict[str, object]] = {}
    for run in runs if isinstance(runs, list) else []:
        if not isinstance(run, dict):
            continue
        name = _text(run, "name")
        seen = latest.get(name)
        if seen is None or _text(run, "started_at") > _text(seen, "started_at"):
            latest[name] = run
    return latest


def failed_checks(answer: JSON, required: frozenset[str]) -> list[str]:
    """The checks whose newest run failed, sorted; only required ones when any are required."""
    return [
        name
        for name, run in sorted(latest_runs(answer).items())
        if (not required or name in required) and _text(run, "conclusion") in FAILED_CONCLUSIONS
    ]


def unfinished_checks(answer: JSON, required: frozenset[str]) -> list[str] | None:
    """The required checks that still run or never started, sorted; None when that cannot be told.

    It cannot be told when no required name is known, or when the answer
    leaves out some of the runs: a check on a later page would look unstarted.
    """
    runs, total = answer.get("check_runs"), answer.get("total_count")
    if not required or not isinstance(runs, list):
        return None
    if isinstance(total, int) and total > len(runs):
        return None
    done = {name for name, run in latest_runs(answer).items() if _finished(run)}
    return sorted(required - done)


def _finished(run: dict[str, object]) -> bool:
    """Whether a check run has finished: completed, or already carrying its conclusion.

    GitHub can leave a run's status at ``in_progress`` after it concluded:
    PR #3390's ``commits`` run passed in ten seconds and stayed so (issue #3525).
    """
    return _text(run, "status") == "completed" or bool(_text(run, "conclusion"))


def required_check_names(protection: JSON) -> frozenset[str]:
    """The required check names in a branch-protection answer; empty when it names none."""
    checks = protection.get("required_status_checks")
    if not isinstance(checks, dict):
        return frozenset()
    contexts = checks.get("contexts")
    named = checks.get("checks")
    names = {str(name) for name in contexts if name} if isinstance(contexts, list) else set()
    if isinstance(named, list):
        names |= {_text(item, "context") for item in named if isinstance(item, dict)}
    return frozenset(name for name in names if name)


def is_dirty(raw: JSON) -> bool:
    """Whether a pull request answer says it conflicts with its base."""
    return raw.get("mergeable") is False and "dirty" in _text(raw, "mergeable_state").lower()


def base_ref(raw: JSON) -> str:
    """The branch a pull request answer targets, ``main`` when unreadable."""
    return _text(_part(raw, "base"), "ref") or "main"


def merge_base(compare: JSON) -> str:
    """The merge base commit of a compare answer, empty when unreadable."""
    return _text(_part(compare, "merge_base_commit"), "sha")


def compared_files(compare: JSON) -> frozenset[str] | None:
    """Every path a compare answer lists, old names included; None when unlisted or too long."""
    files = compare.get("files")
    if not isinstance(files, list) or len(files) >= COMPARE_FILE_CAP:
        return None
    changed: set[str] = set()
    for item in files:
        if isinstance(item, dict):
            changed.update((_text(item, "filename"), _text(item, "previous_filename")))
    return frozenset(changed)


def tree_files(tree: JSON) -> frozenset[str]:
    """Every file path in a recursive git tree answer."""
    entries = tree.get("tree")
    if not isinstance(entries, list):
        return frozenset()
    return frozenset(
        str(entry["path"])
        for entry in entries
        if isinstance(entry, dict) and entry.get("path") and entry.get("type") == "blob"
    )
