"""A review step that mends a delivery's text before its pull request opens (issue #1443).

dev-org's checks only refuse a text that breaks a rule. This step reads the
finished text as a reader would: a short engine session gets the issue, the
diff, the commit messages and the drafted body, and returns a rewritten
Intent, What changed and What a reviewer should push on, plus new wording
for any commit message the message checks flag. The core knows only the
contract (``ReviewEngine``); which engine answers is the caller's choice.

A failed review never stops the delivery: the drafted body opens with the
``review:missing`` label, and the placeholder lines a missing engine report
leaves are replaced by dev-org's own facts, so none of them is ever opened.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Callable

REVIEW_MISSING_LABEL = "review:missing"
PLACEHOLDERS = ("The engine left no report", "The engine named no weak point")
INTENT, CHANGED, PUSH_ON = "## Intent", "## What changed", "## What a reviewer should push on"

OWNER_CHECKLIST = (
    "The Intent says in plain words what the change is for and where things stood before.",
    "A change to a screen shows pictures before and after.",
    "A change to speed shows a table of times before and after.",
    "How the change was checked is said in words.",
    "The pull request links its issues, and links the specification at the requirement it rests on.",
)


#: How many characters of the diff the reviewing session reads at most, so a
#: huge change cannot use up the review's time (issue #3036).
DIFF_LIMIT = 60_000


def cut_diff(diff: str) -> str:
    """The diff, cut after its last whole line within ``DIFF_LIMIT``, with a line saying what is left out."""
    if len(diff) <= DIFF_LIMIT:
        return diff
    end = diff.rfind("\n", 0, DIFF_LIMIT)
    end = DIFF_LIMIT if end < 0 else end
    left_out = len(diff) - end
    return f"{diff[:end]}\n[The diff is cut here: {left_out} of its {len(diff)} characters are left out.]"


class ReviewEngine(Protocol):
    """What the review step needs from an engine: one short session, text in, text out."""

    def review_text(self, prompt: str, cwd: str) -> str:
        """Run one session on ``prompt`` in ``cwd`` and return its answer text."""
        ...


@dataclass(frozen=True)
class ReviewInput:
    """Everything the reviewing session reads."""

    issue: str
    diff: str
    commits: dict[str, str]
    body: str
    cwd: str = "."


@dataclass
class ReviewOutcome:
    """What the delivery opens with after the review step."""

    body: str
    labels: list[str] = field(default_factory=list)
    comment: str = ""
    reworded: dict[str, str] = field(default_factory=dict)
    changed_parts: list[str] = field(default_factory=list)
    missing: bool = False
    seconds: float = 0.0


def review_prompt(given: ReviewInput, flagged: dict[str, list[str]]) -> str:
    """The prompt for the reviewing session: the material, the owner's list, the answer's shape."""
    commits = "\n\n".join(f"commit {sha}\n{msg}" for sha, msg in given.commits.items())
    flags = "\n".join(f"{sha}: {'; '.join(found)}" for sha, found in flagged.items()) or "none"
    checklist = "\n".join(f"- {line}" for line in OWNER_CHECKLIST)
    return (
        "Review this pull request's text as its reader would, and mend it within the "
        "write-commit rules: intent first, plain English, sentences under 30 words.\n"
        f"Check each point of the owner's list:\n{checklist}\n\n"
        f"## The issue\n{given.issue}\n\n## The commits\n{commits}\n\n"
        f"## Commit messages the checks flagged\n{flags}\n\n"
        f"## The drafted body\n{given.body}\n\n## The diff\n{cut_diff(given.diff)}\n\n"
        'Answer with one JSON object only: {"intent": [...], "changed": [...], '
        '"push_on": [...], "findings": [...], "commits": {"<sha>": "<new message>"}}. '
        "Each list holds plain sentences; reword only the flagged commits."
    )


def replace_part(body: str, heading: str, lines: list[str]) -> str:
    """The body with the part under ``heading`` replaced by ``lines``, up to the next heading."""
    rows = body.split("\n")
    if heading not in rows:
        return body
    start = rows.index(heading) + 1
    end = next((i for i in range(start, len(rows)) if rows[i].startswith("## ")), len(rows))
    return "\n".join([*rows[:start], *lines, "", *rows[end:]])


def has_placeholder(body: str) -> bool:
    """Whether the body still carries a line a missing engine report leaves."""
    return any(text in body for text in PLACEHOLDERS)


def _sentences(raw: object) -> list[str]:
    if not isinstance(raw, list):
        return []
    return [str(item).strip() for item in raw if str(item).strip()]


def _parse(answer: str) -> dict[str, object]:
    start, end = answer.find("{"), answer.rfind("}")
    parsed = json.loads(answer[start : end + 1]) if 0 <= start < end else None
    if not isinstance(parsed, dict):
        raise ReviewAnswerError
    return parsed


class ReviewAnswerError(ValueError):
    """The reviewing session answered with no JSON object."""

    def __init__(self) -> None:
        """Say what was missing from the answer."""
        super().__init__("the review answer holds no JSON object")


def _factual_body(given: ReviewInput) -> str:
    """The drafted body with every placeholder line replaced by dev-org's own facts."""
    body = given.body
    subjects = [msg.split("\n", 1)[0] for msg in given.commits.values()]
    if PLACEHOLDERS[0] in body:
        title = given.issue.split("\n", 1)[0].strip() or "the issue"
        body = replace_part(body, INTENT, [f"This delivery answers the issue: {title}."])
        body = replace_part(body, CHANGED, [f"- {s}" for s in subjects] or ["See the commits below."])
    if PLACEHOLDERS[1] in body:
        body = replace_part(body, PUSH_ON, ["No review ran, so read the whole diff before approving."])
    return body


class GitRunner(Protocol):
    """One Git command in the delivery's working copy; its stripped stdout, or it raises."""

    def __call__(self, *args: str, env: dict[str, str] | None = None) -> str:
        """Run ``git`` with ``args`` and, when given, the whole environment ``env``."""
        ...


def reword_commits(git: GitRunner, *, base: str, branch: str, messages: dict[str, str]) -> dict[str, str]:
    """Rewrite the messages of the named commits on ``branch`` above ``base``; trees stay identical.

    Each commit is rebuilt with ``git commit-tree`` on its own tree, author and
    committer, so only the message changes. Returns old sha to new sha for
    every rebuilt commit; a history with a merge commit is left untouched.
    """
    if not messages:
        return {}
    shas = git("rev-list", "--reverse", f"{base}..{branch}").split()
    one_parent = 2  # the commit's own sha plus a single parent
    if any(len(git("rev-list", "--parents", "-n1", sha).split()) != one_parent for sha in shas):
        return {}
    parent, mapping, rewriting = git("rev-parse", base), {}, False
    for sha in shas:
        rewriting = rewriting or sha in messages
        if not rewriting:
            parent = sha
            continue
        fmt = git("show", "-s", "--format=%an%x00%ae%x00%aI%x00%cn%x00%ce%x00%cI%x00%B", sha).split("\0")
        env = dict(os.environ)
        keys = (
            "AUTHOR_NAME",
            "AUTHOR_EMAIL",
            "AUTHOR_DATE",
            "COMMITTER_NAME",
            "COMMITTER_EMAIL",
            "COMMITTER_DATE",
        )
        env.update({f"GIT_{key}": value for key, value in zip(keys, fmt[:6], strict=True)})
        message = messages.get(sha, fmt[6])
        new = git("commit-tree", f"{sha}^{{tree}}", "-p", parent, "-m", message, env=env)
        mapping[sha], parent = new, new
    git("update-ref", f"refs/heads/{branch}", parent)
    return mapping


def review_delivery(
    engine: ReviewEngine,
    given: ReviewInput,
    *,
    flags: Callable[[str], list[str]],
    emit: Callable[[dict[str, object]], None],
    where: dict[str, str],
) -> ReviewOutcome:
    """Run the review step and say what the delivery opens with.

    ``flags`` is the message check (``check_message`` plus ``readable``) as
    the caller wires it. A reworded message is kept only when ``flags``
    passes it. The step writes ``pr.reviewed`` to the trace either way, with
    the seconds the session took.
    """
    flagged = _flagged_commits(given.commits, flags)
    started = time.monotonic()
    try:
        answer = _parse(engine.review_text(review_prompt(given, flagged), given.cwd))
    except (RuntimeError, OSError, ValueError, TimeoutError) as exc:  # a failed session opens the draft
        seconds, error = _seconds_since(started), str(exc) or type(exc).__name__
        return _missing_review(given, error, seconds=seconds, emit=emit, where=where)
    seconds = _seconds_since(started)
    body, parts = _mended_body(given.body, answer)
    reworded = _accepted_rewordings(answer.get("commits"), flagged, flags)
    findings = _sentences(answer.get("findings"))
    outcome = ReviewOutcome(body=_factual_body(ReviewInput(given.issue, given.diff, given.commits, body)))
    outcome.reworded, outcome.changed_parts, outcome.seconds = reworded, parts, seconds
    outcome.comment = review_comment(findings, parts, sorted(reworded))
    _emit_reviewed(emit, where, outcome, findings=findings)
    return outcome


def _seconds_since(started: float) -> float:
    """The seconds since ``started`` on the monotonic clock, to one decimal."""
    return round(time.monotonic() - started, 1)


def _flagged_commits(commits: dict[str, str], flags: Callable[[str], list[str]]) -> dict[str, list[str]]:
    """The commits whose message the message check refuses, with what it found."""
    return {sha: found for sha, msg in commits.items() if (found := flags(msg))}


def _missing_review(
    given: ReviewInput,
    error: str,
    *,
    seconds: float,
    emit: Callable[[dict[str, object]], None],
    where: dict[str, str],
) -> ReviewOutcome:
    """The outcome when the review session failed: the factual body, marked missing."""
    outcome = ReviewOutcome(body=_factual_body(given), labels=[REVIEW_MISSING_LABEL], missing=True)
    outcome.seconds = seconds
    _emit_reviewed(emit, where, outcome, error=error)
    return outcome


def _mended_body(body: str, answer: dict[str, object]) -> tuple[str, list[str]]:
    """The body with the review's rewritten parts, and the names of the parts it changed."""
    parts: list[str] = []
    for heading, key in ((INTENT, "intent"), (CHANGED, "changed"), (PUSH_ON, "push_on")):
        lines = _sentences(answer.get(key))
        if not lines:
            continue
        shaped = [f"- {line}" for line in lines] if key == "push_on" else lines
        mended = replace_part(body, heading, shaped)
        if mended != body:
            body, parts = mended, [*parts, heading.removeprefix("## ")]
    return body, parts


def _accepted_rewordings(
    raw: object, flagged: dict[str, list[str]], flags: Callable[[str], list[str]]
) -> dict[str, str]:
    """The reworded messages kept: only for a flagged commit, and only when the check passes them."""
    offered = raw if isinstance(raw, dict) else {}
    return {sha: str(msg) for sha, msg in offered.items() if sha in flagged and _passes(msg, flags)}


def _passes(msg: object, flags: Callable[[str], list[str]]) -> bool:
    """Whether an offered message is a non-empty text the message check passes."""
    if not isinstance(msg, str):
        return False
    return bool(msg.strip()) and not flags(msg)


def review_comment(findings: list[str], parts: list[str], reworded: list[str]) -> str:
    """The one comment the review leaves on the pull request."""
    lines = ["**Review before opening** (issue #1443)", ""]
    lines += [f"- {item}" for item in findings] or ["- The review found nothing to add."]
    if parts:
        lines += ["", f"Rewritten parts: {', '.join(parts)}."]
    if reworded:
        lines += [f"Reworded commits: {', '.join(sha[:12] for sha in reworded)}."]
    return "\n".join(lines)


def _emit_reviewed(
    emit: Callable[[dict[str, object]], None],
    where: dict[str, str],
    outcome: ReviewOutcome,
    *,
    findings: list[str] | None = None,
    error: str = "",
) -> None:
    payload: dict[str, object] = {
        "changed_parts": list(outcome.changed_parts),
        "reworded": sorted(outcome.reworded),
        "findings": list(findings or []),
        "missing": outcome.missing,
        "seconds": outcome.seconds,
    }
    if error:
        payload["error"] = error
    emit(
        {
            "event_type": "pr.reviewed",
            **{key: where[key] for key in ("task_id", "attempt_id", "external_id") if key in where},
            "source": "dev-org",
            "occurred_at": datetime.now(UTC).isoformat(),
            "payload": payload,
        }
    )
