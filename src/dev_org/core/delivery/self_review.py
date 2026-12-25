"""A delivery looks back at its own code before its pull request opens (issue #4282).

The tests say the code works and ``pr_review`` reads the pull request's text.
This round asks the engine three questions about the code itself: could it
be simpler, could it reuse what the repository or a ready library has, and
could it be less coupled. The engine reads the diff and the measured facts
(lines added and removed, new imports between modules, the change in system
propagation cost) and ends the round one of three ways: nothing to do, a
small fix inside the issue's expected files, or one proposed cleanup issue.

A round has a time limit and never stops the delivery: a failed, late or
unreadable answer is written down as ``failed`` and the pull request opens.
Each round writes ``delivery.self_review`` to the trace.
"""

from __future__ import annotations

import concurrent.futures
import contextlib
import json
import re
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from dev_org.core.delivery.pr_review import cut_diff

if TYPE_CHECKING:
    import pathlib
    from collections.abc import Callable, Iterable, Mapping

    from dev_org.core.delivery.pr_review import ReviewEngine

EVENT = "delivery.self_review"
#: The seconds one round may take before the delivery goes on without it.
TIME_LIMIT_S = 180.0
#: The outcomes a round can end in, in the order the stats show them.
OUTCOMES = ("nothing", "fix", "fix_dropped", "cleanup", "cleanup_covered", "failed")
#: The days the stats look back over.
WINDOW_DAYS = 14

_IMPORT = re.compile(r"^\+\s*(?:from|import)\s+(dev_org(?:\.\w+)*)")
#: What a failed round may raise; each is written down as ``failed``.
_ROUND_FAILURES = (RuntimeError, OSError, ValueError, TimeoutError, KeyError, TypeError)
_FILE = re.compile(r"^diff --git a/(\S+) b/")


@dataclass(frozen=True)
class Facts:
    """What dev-org measured about the change before the engine looks at it."""

    added: int = 0
    removed: int = 0
    new_imports: tuple[str, ...] = ()
    cost_change: float | None = None


@dataclass(frozen=True)
class SelfReviewInput:
    """What the round reads: the diff, its facts, the issue's expected files and the folder."""

    diff: str
    facts: Facts
    expected: tuple[str, ...]
    cwd: str = "."
    limit: float = TIME_LIMIT_S


@dataclass(frozen=True)
class FixHooks:
    """How the round checks and keeps or drops a fix; the caller wires them to git and the tests."""

    changed: Callable[[], list[str]]
    run_tests: Callable[[list[str]], bool]
    keep: Callable[[list[str], str], None]
    drop: Callable[[list[str]], None]
    open_titles: Callable[[], list[str]] = list


@dataclass
class Round:
    """How one round ended, as the trace records it."""

    outcome: str
    seconds: float = 0.0
    tokens: int | None = None
    detail: dict[str, object] = field(default_factory=dict)


def module_of(path: str) -> str:
    """The dotted module a source path under ``src/`` names, or the path itself."""
    if not path.startswith("src/") or not path.endswith(".py"):
        return path
    return path.removeprefix("src/").removesuffix(".py").removesuffix("/__init__").replace("/", ".")


def facts_of(diff: str, cost_change: float | None = None) -> Facts:
    """The lines added and removed and the new imports between modules, read from ``diff``."""
    added = removed = 0
    imports: list[str] = []
    current = ""
    for line in diff.splitlines():
        if found := _FILE.match(line):
            current = module_of(found.group(1))
        elif line.startswith(("+++", "---")):
            continue
        elif line.startswith("+"):
            added += 1
            imports += _new_import(current, line)
        elif line.startswith("-"):
            removed += 1
    return Facts(added, removed, tuple(dict.fromkeys(imports)), cost_change)


def _new_import(current: str, line: str) -> list[str]:
    """``current -> imported`` when the added line imports another dev_org module."""
    found = _IMPORT.match(line)
    if not found:
        return []
    target = found.group(1)
    package = current.rsplit(".", 1)[0]
    return [] if target.startswith(package) else [f"{current} -> {target}"]


def expected_files(issue: str) -> tuple[str, ...]:
    """The paths under the issue's ``## Expected files`` heading."""
    rows = issue.splitlines()
    if "## Expected files" not in rows:
        return ()
    start = rows.index("## Expected files") + 1
    paths: list[str] = []
    for row in rows[start:]:
        if row.startswith("## "):
            break
        if row.strip().startswith("- "):
            paths.append(row.strip()[2:].strip().strip("`"))
    return tuple(paths)


def self_review_prompt(given: SelfReviewInput) -> str:
    """The prompt for the round: the three questions, the facts, the diff and the answer's shape."""
    facts = given.facts
    imports = "\n".join(f"- {edge}" for edge in facts.new_imports) or "none"
    expected = "\n".join(f"- {path}" for path in given.expected) or "none named"
    return (
        "Look back at the code this delivery wrote and ask three questions. Could it be simpler? "
        "Could it reuse something the repository or a ready library already has? Could it be less "
        "coupled? This is no limit on lines: new features may grow the code.\n\n"
        f"## Measured facts\nLines added: {facts.added}\nLines removed: {facts.removed}\n"
        f"Change in system propagation cost: {facts.cost_change}\nNew imports between modules:\n{imports}\n\n"
        f"## Files you may change for a fix\n{expected}\n\n## The diff\n{cut_diff(given.diff)}\n\n"
        'Answer with one JSON object only: {"outcome": "nothing" | "fix" | "cleanup", '
        '"reason": "...", "message": "<commit message for a fix>", '
        '"title": "<cleanup issue title>", "body": "<cleanup issue text>"}. '
        "For a fix, edit only the files listed above, and keep it small."
    )


class SelfReviewLateError(TimeoutError):
    """The round took longer than its time limit."""

    def __init__(self, limit: float) -> None:
        """Say how long the round was allowed."""
        super().__init__(f"the self-review took longer than {limit:.0f} s")


class SelfReviewAnswerError(ValueError):
    """The round answered with no JSON object naming an outcome."""

    def __init__(self) -> None:
        """Say what was missing from the answer."""
        super().__init__("the self-review answer names no outcome")


def ask(engine: ReviewEngine, prompt: str, cwd: str, limit: float) -> str:
    """The engine's answer within ``limit`` seconds; ``TimeoutError`` when it is late."""
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
    try:
        return pool.submit(engine.review_text, prompt, cwd).result(timeout=limit)
    except concurrent.futures.TimeoutError as exc:
        raise SelfReviewLateError(limit) from exc
    finally:
        pool.shutdown(wait=False, cancel_futures=True)


def _parse(answer: str) -> dict[str, object]:
    start, end = answer.find("{"), answer.rfind("}")
    parsed = json.loads(answer[start : end + 1]) if 0 <= start < end else None
    if not isinstance(parsed, dict) or parsed.get("outcome") not in {"nothing", "fix", "cleanup"}:
        raise SelfReviewAnswerError
    return parsed


def run_self_review(
    engine: ReviewEngine,
    given: SelfReviewInput,
    hooks: FixHooks,
    *,
    emit: Callable[[dict[str, object]], None],
    where: Mapping[str, str],
) -> Round:
    """Run one round, settle its outcome, and write ``delivery.self_review``; never raises."""
    started = time.monotonic()
    try:
        answer = _parse(ask(engine, self_review_prompt(given), given.cwd, given.limit))
        result = _settle(answer, given, hooks)
    except _ROUND_FAILURES as exc:  # a failed round never stops the delivery
        _drop_quietly(hooks)
        result = Round("failed", detail={"error": str(exc) or type(exc).__name__})
    result.seconds = round(time.monotonic() - started, 1)
    result.tokens = _tokens(engine)
    _emit(emit, where, result, given.facts)
    return result


def _settle(answer: dict[str, object], given: SelfReviewInput, hooks: FixHooks) -> Round:
    """The round's outcome once a fix is tested or a cleanup checked against the open issues."""
    reason = str(answer.get("reason", ""))
    if answer["outcome"] == "fix":
        return _settle_fix(str(answer.get("message", "")), given, hooks, reason)
    if answer["outcome"] == "cleanup":
        return _settle_cleanup(answer, hooks, reason)
    _drop_quietly(hooks)  # "nothing" keeps no stray edit either
    return Round("nothing", detail={"reason": reason})


def _settle_fix(message: str, given: SelfReviewInput, hooks: FixHooks, reason: str) -> Round:
    """Keep the fix only when it stays in the expected files and the tests pass again."""
    files = hooks.changed()
    outside = [path for path in files if path not in given.expected]
    if not files or outside or not hooks.run_tests(files):
        hooks.drop(files)
        return Round("fix_dropped", detail={"reason": reason, "files": files, "outside": outside})
    hooks.keep(files, message or "refactor: simplify the code this delivery wrote")
    return Round("fix", detail={"reason": reason, "files": files})


def _settle_cleanup(answer: dict[str, object], hooks: FixHooks, reason: str) -> Round:
    """One proposed cleanup issue, unless an open issue already carries its title."""
    _drop_quietly(hooks)
    title = str(answer.get("title", "")).strip()
    covered = title.casefold() in {open_title.casefold() for open_title in hooks.open_titles()}
    proposal: dict[str, object] = {"reason": reason, "title": title, "body": str(answer.get("body", ""))}
    return Round("cleanup_covered" if covered or not title else "cleanup", detail=proposal)


def _drop_quietly(hooks: FixHooks) -> None:
    """Undo whatever the engine left in the working copy; a failure here is not the delivery's."""
    with contextlib.suppress(RuntimeError, OSError, ValueError):
        files = hooks.changed()
        if files:
            hooks.drop(files)


def _tokens(engine: object) -> int | None:
    """The tokens the engine says its last session used, when it says."""
    used = getattr(engine, "last_tokens", None)
    return used if isinstance(used, int) else None


def _emit(
    emit: Callable[[dict[str, object]], None], where: Mapping[str, str], result: Round, facts: Facts
) -> None:
    emit(
        {
            "event_type": EVENT,
            **{key: where[key] for key in ("task_id", "attempt_id", "external_id") if key in where},
            "source": "dev-org",
            "occurred_at": datetime.now(UTC).isoformat(),
            "payload": {
                "outcome": result.outcome,
                "seconds": result.seconds,
                "tokens": result.tokens,
                "cost_change": facts.cost_change,
                "added": facts.added,
                "removed": facts.removed,
                "new_imports": list(facts.new_imports),
                **result.detail,
            },
        }
    )


def outcome_counts(
    events: Iterable[Mapping[str, object]], now: datetime, days: int = WINDOW_DAYS
) -> dict[str, int]:
    """How often each outcome occurred in the ``delivery.self_review`` events of the last ``days``."""
    since = now - timedelta(days=days)
    counts = dict.fromkeys(OUTCOMES, 0)
    for event in events:
        if event.get("event_type") != EVENT or _when(event) < since:
            continue
        payload = event.get("payload")
        outcome = str(payload.get("outcome")) if isinstance(payload, dict) else ""
        counts[outcome] = counts.get(outcome, 0) + 1
    return counts


def read_rounds(trace: pathlib.Path) -> list[dict[str, object]]:
    """The trace's ``delivery.self_review`` events; none when the trace cannot be read."""
    try:
        handle = trace.open("rb")
    except OSError:
        return []
    with handle:
        return [event for event in (_record(line) for line in handle if EVENT.encode() in line) if event]


def _record(line: bytes) -> dict[str, object] | None:
    try:
        record = json.loads(line)
    except ValueError:
        return None
    return record if isinstance(record, dict) else None


def outcome_line(events: Iterable[Mapping[str, object]], now: datetime) -> str:
    """``self-review 14d  nothing 3  fix 1 ...``: each outcome's count, as ``dev-org quality`` prints it."""
    shown = "  ".join(f"{outcome} {count}" for outcome, count in outcome_counts(events, now).items())
    return f"self-review {WINDOW_DAYS}d  {shown}"


def _when(event: Mapping[str, object]) -> datetime:
    try:
        return datetime.fromisoformat(str(event.get("occurred_at")))
    except ValueError:
        return datetime.min.replace(tzinfo=UTC)
