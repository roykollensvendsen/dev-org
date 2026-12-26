"""The ``dev-org.pull-request.v1`` object that ``show --json`` carries (GIT-R26).

When the operator asks ``dev-org show <issue> --json``, the issue's
``dev-org.issue.v1`` object must carry the issue's pull request as a
``pull_request`` member of the shape ``dev-org.pull-request.v1`` (the commits
and pull requests page, "For programs"). A program never reads meaning from a
sentence; it reads only the fixed keys and values this module emits.

The object draws on two owners, and the boundary between them is the rule
(GIT-R26): ``author``, ``draft``, ``labels``, ``checks`` and ``merge`` are
read from GitHub, because a person may change them there; the rest is
dev-org's own record. A value dev-org could not read is ``null`` or
``unknown`` — never ``0``, ``false``, or an empty list — so a program can tell
"not known" from "no".

The two owners are two frozen objects: :class:`PullRequestGitHub` holds the
facts GitHub owns and :class:`PullRequestRecord` holds dev-org's own record,
so the signature shows which fact each owner supplies. The core knows only the
normalised values this module is given; the adapter that reads GitHub and the
caller that holds dev-org's own record decide which source fills each field
(ADR-DEV-011/012). This module is the contract for that object, so the CLI, a
scheduled watch and a test double all produce the same shape.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping

#: The schema name of the pull-request object (GIT-R26).
PULL_REQUEST_SCHEMA = "dev-org.pull-request.v1"

#: The maker/dev-org outcome words a program may read.
MAKER_DEVORG = "dev-org"
MAKER_OTHER = "other"
_LAST_LINE_MARKERS = {"closes": None, "stays_open": None}


@dataclass(frozen=True)
class PullRequestRecord:
    """The pull-request facts dev-org records itself (GIT-R26).

    Every field defaults to its not-known value: ``null`` where dev-org could
    not decide it, ``""`` for the two free-text fields a program may not read.
    ``number``, ``issue`` and ``read_at`` are always known, so they carry no
    default.
    """

    number: int | str
    issue: int | str
    read_at: str
    maker: str = MAKER_OTHER
    opened_at: str | None = None
    title: str = ""
    branch: str = ""
    protected: list[str] | None = None
    outcome: str | None = None
    last_line: str | None = None
    needs_you: dict[str, object] | None = None
    criteria: list[Mapping[str, object]] | None = None
    local_checks: Mapping[str, object] | None = None
    commits: list[Mapping[str, object]] | None = None


@dataclass(frozen=True)
class PullRequestGitHub:
    """The pull-request facts GitHub owns (GIT-R26).

    GitHub-read fields default to their not-known value — ``null``, or
    ``unknown`` for a state — and ``status`` to ``"unreachable"``, so an
    object built without any GitHub facts tells a program "not known" from
    "no" exactly as today.
    """

    status: str = "unreachable"
    author: str | None = None
    draft: bool | None = None
    labels: list[str] | None = None
    checks: Mapping[str, object] | None = None
    merge: Mapping[str, object] | None = None


def pull_request_object(
    *,
    record: PullRequestRecord,
    github: PullRequestGitHub | None = None,
) -> dict[str, object]:
    """Build one ``dev-org.pull-request.v1`` object (GIT-E16/E17, GIT-R26).

    ``record`` carries dev-org's own facts and ``github`` the facts GitHub
    owns. Every fact the caller does not supply overrides to its not-known
    value: ``null`` for a value GitHub alone reads, ``unknown`` for a state
    dev-org could not decide, and ``"unreachable"`` for the GitHub status when
    no GitHub facts stand. The caller (the adapter or the command) decides each
    field's owner: GitHub-read fields fall back to their not-known value when
    GitHub is unreachable, while dev-org's own record stays known.
    """
    github = github or PullRequestGitHub()
    return {
        "schema": PULL_REQUEST_SCHEMA,
        "read_at": record.read_at,
        "github": github.status,
        "number": int(record.number),
        "issue": int(record.issue),
        "opened_at": record.opened_at,
        "title": record.title,
        "branch": record.branch,
        "maker": record.maker,
        "author": github.author,
        "protected": _protected_value(record.protected),
        "outcome": record.outcome,
        "draft": github.draft,
        "labels": github.labels,
        "last_line": _last_line_value(record.last_line),
        "needs_you": record.needs_you,
        "criteria": _criteria(record.criteria),
        "local_checks": _state_object(record.local_checks, "passed"),
        "checks": _checks(github.checks),
        "merge": _merge(github.merge),
        "commits": _commits(record.commits),
    }


def merge_object(  # noqa: PLR0913 - the merge object carries every merge fact it may know
    *,
    state: str,
    at: str | None = None,
    by: str | None = None,
    method: str | None = None,
    rule: str | None = None,
    approved_by: str | None = None,
) -> dict[str, object]:
    """The ``merge`` object, with ``null`` for the values only a merge knows."""
    return {
        "state": state,
        "at": at,
        "by": by,
        "method": method,
        "rule": rule,
        "approved_by": approved_by,
    }


def check_object(
    *,
    state: str,
    passed: int | None,
    total: int | None,
    duration_s: int | None,
    failed: list[str] | None,
) -> dict[str, object]:
    """The ``checks`` object, ``unknown`` state with ``null`` counts when unknown."""
    return {
        "state": state,
        "passed": passed,
        "total": total,
        "duration_s": duration_s,
        "failed": failed,
    }


def _protected_value(value: list[str] | None) -> list[str] | None:
    """The protected classes; ``null`` until dev-org read the changed files."""
    return value if value is not None else None


def _last_line_value(value: str | None) -> str | None:
    """A last-line marker, bounded by the two forms a program reads."""
    if value in _LAST_LINE_MARKERS:
        return value
    return None


def _criteria(rows: list[Mapping[str, object]] | None) -> list[dict[str, object]]:
    """The criteria, each with ``state`` ``unknown`` when nothing is known."""
    if rows is None:
        return []
    out: list[dict[str, object]] = []
    for index, row in enumerate(rows, start=1):
        out.append(
            {
                "number": _as_int(row.get("number"), index),
                "state": str(row.get("state") or "unknown"),
                "evidence": row.get("evidence"),
            }
        )
    return out


def _state_object(value: Mapping[str, object] | None, key: str) -> dict[str, object]:
    """A passed/failed/not_run state object; ``unknown`` state when absent."""
    if value is None:
        return {"state": "unknown", key: None}
    return {"state": str(value.get("state") or "unknown"), key: value.get(key)}


def _checks(value: Mapping[str, object] | None) -> dict[str, object]:
    """The checks object with its known-passed counts; unknown counts on unknown."""
    if value is None:
        return {"state": "unknown", "passed": None, "total": None, "duration_s": None, "failed": None}
    return {
        "state": str(value.get("state") or "unknown"),
        "passed": value.get("passed"),
        "total": value.get("total"),
        "duration_s": value.get("duration_s"),
        "failed": value.get("failed"),
    }


def _merge(value: Mapping[str, object] | None) -> dict[str, object]:
    """The merge object; ``unknown`` state when dev-org has not decided it."""
    if value is None:
        return {"state": "unknown", "at": None, "by": None, "method": None, "rule": None, "approved_by": None}
    return {
        "state": str(value.get("state") or "unknown"),
        "at": value.get("at"),
        "by": value.get("by"),
        "method": value.get("method"),
        "rule": value.get("rule"),
        "approved_by": value.get("approved_by"),
    }


def _commits(rows: list[Mapping[str, object]] | None) -> list[dict[str, object]]:
    """The commits, with ``main_sha`` ``null`` until the branch has merged."""
    if rows is None:
        return []
    out: list[dict[str, object]] = []
    for index, row in enumerate(rows, start=1):
        out.append(
            {
                "attempt": _as_int(row.get("attempt"), index),
                "main_sha": row.get("main_sha"),
                "subject": str(row.get("subject") or ""),
            }
        )
    return out


def _as_int(value: object, default: int) -> int:
    """An integer value, or ``default`` when it is not one."""
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    try:
        return int(str(value))
    except TypeError, ValueError:
        return default


__all__ = [
    "MAKER_DEVORG",
    "MAKER_OTHER",
    "PULL_REQUEST_SCHEMA",
    "PullRequestGitHub",
    "PullRequestRecord",
    "check_object",
    "merge_object",
    "pull_request_object",
]
