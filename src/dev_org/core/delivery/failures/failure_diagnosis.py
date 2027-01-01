"""Every unexplained failure is diagnosed once, and its cause fixed (t-GH-1982).

The repeat guard (t-GH-1957) stops a step after the third identical failure,
but the issue it files names no cause, and until then the step is retried
blind. This module answers the first failure instead: when a delivery or loop
step fails for a reason that is not a known passing cause (a network timeout,
a GitHub 5xx, a rate limit), it starts one diagnosis session.

The session gets the failure, its subject and the trace around it, and must
give refutable hypotheses, the cheapest check for each, and the cause that
remains. It ends with a pull request that fixes the cause with a test that
failed before, or with an issue that states the cause, its evidence and
acceptance criteria. ``failure.diagnosed`` records which, and the cause.

At most one session runs per step, subject, outcome and state, and at most
a configured number per day. Only the policy lives here; the engine that
runs the session is the caller's choice (ADR-DEV-012).
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import re
import tomllib
from typing import TYPE_CHECKING, Protocol

from dev_org.core.board.loop.repeat_guard import Attempt, attempt_from_record
from dev_org.model.board.board_files import expected_files
from dev_org.model.names.branches import is_own_branch

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
    from contextlib import AbstractContextManager

#: The trace event that records a finished diagnosis.
DIAGNOSED = "failure.diagnosed"

#: The trace event that records a diagnosis left out for the day's cap.
CAPPED = "failure.diagnosis_capped"

#: The trace event that records a fix on a branch the merge pass passes over.
UNMERGEABLE = "diagnosis.pr_unmergeable"

#: The trace event that records a filed issue the loop's ready check refuses (issue #2133).
NOT_READY = "diagnosis.issue_not_ready"

#: The trace event that records a diagnosis that left the fix to a delivery already under way (issue #4237).
DEFERRED = "diagnosis.deferred"

#: The branch a diagnosis pushes its fix to, so the merge pass takes it (issue #2084).
BRANCH = "devorg/diagnosis-<issue>-<short cause>"

#: Diagnosis sessions allowed per day unless ``[flow] diagnoses_per_day`` sets another (issue #4828).
DAILY_LIMIT = 30

#: Records before the failure that the session sees as its trace.
CONTEXT = 20

#: Outcomes that pass on their own, so a retry without a diagnosis is right.
PASSING = re.compile(
    r"timed? ?out|timeout|connection (reset|refused|aborted)|temporar(y|ily)"
    r"|name resolution|\b50[0234]\b|bad gateway|service unavailable"
    r"|rate.?limit|secondary rate|\b429\b|too many requests",
    re.IGNORECASE,
)

#: The line the session ends on, read back as its result.
RESULT = re.compile(r"^DIAGNOSIS:\s*(\{.*\})\s*$", re.MULTILINE)


class DiagnosisEngine(Protocol):
    """What the diagnosis needs from an engine, and nothing of how it runs."""

    def diagnose(self, prompt: str) -> str:
        """Run one session on the prompt; return its final text."""
        ...


@dataclasses.dataclass(frozen=True)
class Diagnosed:
    """How one diagnosis ended: a fix (``pr``), an issue, a ``comment`` on a delivered issue, or none.

    ``commented`` means it commented on an open issue that already carried the cause (issue #5508).
    """

    step: str
    subject: str
    outcome: str
    state: str
    result: str
    ref: str
    cause: str


def passing(outcome: str) -> bool:
    """Whether an outcome is a known passing cause that needs no diagnosis."""
    return bool(PASSING.search(outcome))


def issue_of(record: Mapping[str, object]) -> str:
    """The bare number of the issue a failure record names; empty when it names none."""
    raw = record.get("payload")
    payload: Mapping[str, object] = raw if isinstance(raw, dict) else {}
    issue = str(payload.get("issue") or "").removeprefix("GH-").removeprefix("#")
    return issue if issue.isdigit() else ""


#: The payload keys a failure record names its failing tests under (issue #5470).
TEST_KEYS = ("failing_tests", "tests", "test")


def failing_tests_of(record: Mapping[str, object]) -> tuple[str, ...]:
    """The failing tests a red-main or failed-delivery record names, as given (issue #5470)."""
    raw = record.get("payload")
    payload: Mapping[str, object] = raw if isinstance(raw, dict) else {}
    names: list[str] = []
    for key in TEST_KEYS:
        value = payload.get(key)
        items = value if isinstance(value, list | tuple) else [value]
        names.extend(str(item) for item in items if isinstance(item, str) and item)
    return tuple(dict.fromkeys(names))


#: A file path a failure's tests or check logs name, such as ``tests/test_x.py`` (issue #5508).
PATH = re.compile(r"[\w.-]+(?:/[\w.-]+)*\.(?:py|md|toml|ya?ml|json|lock)\b")

#: An issue a pull request's body or comment links, as ``#5486`` or ``/issues/5486`` (issue #5508).
LINK = re.compile(r"(?:#|/issues/)(\d+)\b")

#: The payload keys whose text names the files a red pull request's failure is in (issue #5508).
FILE_KEYS = (*TEST_KEYS, "failing", "reasons", "reason", "error")


def _texts(value: object) -> list[str]:
    """The strings a payload value holds: itself, or those in its list or mapping, nested."""
    if isinstance(value, str):
        return [value]
    items = value.values() if isinstance(value, dict) else value if isinstance(value, list | tuple) else ()
    return [text for item in items for text in _texts(item)]


def files_of(record: Mapping[str, object]) -> tuple[str, ...]:
    """The files a failure record's tests, failed checks and their log lines name (issue #5508)."""
    raw = record.get("payload")
    payload: Mapping[str, object] = raw if isinstance(raw, dict) else {}
    texts = _texts([payload.get(key) for key in FILE_KEYS])
    return tuple(dict.fromkeys(found.group(0) for text in texts for found in PATH.finditer(text)))


def linked_issues(texts: Iterable[str], skip: Collection[str] = ()) -> tuple[str, ...]:
    """The numbers the texts link, in order, without those in ``skip``."""
    found = (link.group(1) for text in texts for link in LINK.finditer(text))
    return tuple(number for number in dict.fromkeys(found) if number not in skip)


def _same_file(expected: str, file: str) -> bool:
    """Whether two names are one file, one perhaps given without its folders."""
    return expected == file or expected.endswith(f"/{file}") or file.endswith(f"/{expected}")


def covers(expected: Iterable[str], files: Sequence[str]) -> bool:
    """Whether an issue's expected files hold one the failure names; a folder entry holds none."""
    return any(_same_file(entry, file) for entry in expected if not entry.endswith("/") for file in files)


def _covering(issues: Sequence[Mapping[str, object]], files: Sequence[str]) -> list[str]:
    """The numbers of the issues whose expected files hold one of ``files``."""
    bodies = {str(issue.get("external_id")): str(issue.get("body") or "") for issue in issues}
    return [number for number, body in bodies.items() if covers(expected_files(body), files)]


def known_issue(
    files: Sequence[str],
    linked: Sequence[str],
    issues: Sequence[Mapping[str, object]],
    skip: Collection[str] = (),
) -> str:
    """The open issue that already carries a failure's cause, or empty (issue #5508).

    ``issues`` are the open issues, each with ``external_id`` and ``body``. One
    whose expected files hold a file the failure names carries the cause; an
    issue the red pull request links comes before the rest.
    """
    covering = [number for number in _covering(issues, files) if number not in skip]
    first = [number for number in linked if number in covering] or covering
    return first[0] if first else ""


def commented_prompt(attempt: Attempt, trace: Sequence[Mapping[str, object]], issue: str) -> str:
    """The instructions when open issue ``issue`` already carries the cause: comment there, file nothing.

    On 28.12 a diagnosis of the red PR #5484 filed issue #5488 for a cause
    issue #5486 had carried for seven minutes, and both were closed (issue #5508).
    """
    head = prompt(attempt, trace).split("\nThen end in exactly one way:")[0]
    return "\n".join(
        [
            head,
            f"Open issue #{issue} already carries a failure in the same files, and may be this cause.",
            "Do not file an issue, do not open a pull request, and do not push a branch.",
            f"Instead comment the cause and its evidence on issue #{issue}, with `gh issue comment {issue}`.",
            "",
            "Finish with one line, and nothing after it:",
            f'DIAGNOSIS: {{"result": "commented", "ref": "{issue}", "cause": "<one sentence>"}}',
        ]
    )


def settled(found: tuple[str, str, str], known: str) -> tuple[str, str, str]:
    """The result a session ended on; a comment on the known issue reads ``commented`` there (issue #5508)."""
    result, ref, cause = found
    if known and result in {"comment", "commented"}:
        return "commented", known, cause
    return result, ref, cause


def deferred_prompt(attempt: Attempt, trace: Sequence[Mapping[str, object]], issue: str, holder: str) -> str:
    """The instructions when issue ``issue`` already has a delivery: find the cause, comment it, open no PR.

    On 25.12 a diagnosis and a delivery each added the same test for issue #4220;
    each pull request was green alone and together they turned main red (issue #4237).
    """
    head = prompt(attempt, trace).split("\nThen end in exactly one way:")[0]
    return "\n".join(
        [
            head,
            f"Issue #{issue} is already being delivered by {holder}.",
            "Do not open a pull request, do not push a branch, and do not file an issue.",
            f"Instead comment the cause and its evidence on issue #{issue}, with `gh issue comment {issue}`,",
            "so the delivery under way can take it.",
            "",
            "Finish with one line, and nothing after it:",
            f'DIAGNOSIS: {{"result": "comment", "ref": "{issue}", "cause": "<one sentence>"}}',
        ]
    )


def prompt(attempt: Attempt, trace: Sequence[Mapping[str, object]]) -> str:
    """The instructions for the session: the failure, the subject, the trace."""
    lines = "\n".join(json.dumps(record, sort_keys=True, default=str) for record in trace)
    return "\n".join(
        [
            f"A dev-org step failed: `{attempt.step}` on {attempt.subject}.",
            f"Outcome: {attempt.outcome or '(no outcome given)'}",
            f"State of the subject: {attempt.state or '(unknown)'}",
            "",
            "The trace before and at the failure:",
            "",
            lines,
            "",
            "Work only in the worktree you are given, or in a folder inside it,",
            "and never add a worktree in `/tmp`: a clean checkout there fills the disk.",
            "",
            "Find the root cause before anything is retried:",
            "1. List refutable hypotheses for the cause.",
            "2. For each, name and run the cheapest check that could refute it.",
            "3. State the cause that remains, with its evidence.",
            "",
            "Then end in exactly one way:",
            "- open a pull request that fixes the cause, with a test that failed before; or",
            "- file an issue that states the cause, its evidence and acceptance criteria.",
            "",
            "File an issue with the labels `type:delivery`, `prio:N` (N is its priority) and `ready`,",
            "so the loop can pick it, and run `dev-org ready-check <number>` on it before you end.",
            "Fix every reason it gives until it says the issue is ready.",
            "",
            f"Push a fix to the branch `{BRANCH}`, with the number of the issue it",
            "fixes and a few words for the cause, such as `devorg/diagnosis-2051-tag-collision`.",
            "Do not use any other branch: dev-org merges only branches that start with `devorg`.",
            "",
            "Finish with one line, and nothing after it:",
            (
                'DIAGNOSIS: {"result": "pr" or "issue", "ref": "<number>", "branch": "<branch of the pr>",'
                ' "cause": "<one sentence>"}'
            ),
        ]
    )


def read_branch(text: str) -> str:
    """The branch the session says its pull request is on; empty if it names none."""
    found = RESULT.findall(text)
    if not found:
        return ""
    try:
        data = json.loads(found[-1])
    except json.JSONDecodeError:
        return ""
    return str(data.get("branch", "")) if isinstance(data, dict) else ""


def mergeable_branch(branch: str) -> bool:
    """Whether the merge pass would take a pull request on this branch as dev-org's own (GIT-R22)."""
    return is_own_branch(branch)


def read_result(text: str) -> tuple[str, str, str]:
    """The result, reference and cause the session ended on; ``none`` if unreadable."""
    found = RESULT.findall(text)
    if not found:
        return "none", "", ""
    try:
        data = json.loads(found[-1])
    except json.JSONDecodeError:
        return "none", "", ""
    if not isinstance(data, dict):
        return "none", "", ""
    result = str(data.get("result", "")).lower()
    if result not in {"pr", "issue", "comment", "commented"}:
        result = "none"
    return result, str(data.get("ref", "")), str(data.get("cause", ""))


def parse_daily_limit(text: str) -> int:
    """Read ``diagnoses_per_day`` from the settings' ``[flow]`` table; absent keeps 30 (issue #4828).

    A value that is not a whole number of at least zero raises ``ValueError``.
    """
    flow = tomllib.loads(text).get("flow")
    value = flow.get("diagnoses_per_day", DAILY_LIMIT) if isinstance(flow, dict) else DAILY_LIMIT
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        message = f"[flow] diagnoses_per_day must be a whole number of at least 0, not {value!r}"
        raise ValueError(message)
    return value


def _day(record: Mapping[str, object]) -> str:
    return str(record.get("occurred_at", ""))[:10]


class FailureDiagnosis:
    """Start one diagnosis per unexplained failure, within a daily limit."""

    #: Holds an issue, by its number, while a session works on it, so the loop
    #: starts nothing on its files meanwhile (issue #5438). The caller chooses
    #: how the hold is kept; None holds nothing.
    hold: Callable[[str], AbstractContextManager[object]] | None = None

    #: Names the diagnosis pull request, open or just merged, that already
    #: names one of the failing tests given, or is empty when none does, so a
    #: second session on the same test is not started (issue #5470). The
    #: caller chooses how pull requests are read; None finds none.
    fixing: Callable[[Sequence[str]], str] | None = None

    #: Names the open issue that already carries a red pull request's cause,
    #: given the pull request's number and the files its failure names, or is
    #: empty when none does, so the session comments there instead of filing
    #: a second issue (issue #5508). The caller chooses how issues are read.
    known: Callable[[str, Sequence[str]], str] | None = None

    def __init__(
        self,
        engine: DiagnosisEngine,
        on_event: Callable[[str, dict[str, object]], None],
        daily_limit: int = DAILY_LIMIT,
        readiness: Callable[[str], Sequence[str]] | None = None,
        delivering: Callable[[str], str] | None = None,
    ) -> None:
        """Hold the engine the caller chose, the event sink and the daily limit.

        ``readiness`` gives the reasons an issue is not ready for the loop, by
        its number; the caller chooses how the board is read (ADR-DEV-012).
        ``delivering`` names the open delivery pull request or live claim that
        already holds an issue, by its number, and is empty when none does.
        """
        self.engine = engine
        self.on_event = on_event
        self.daily_limit = daily_limit
        self.readiness = readiness
        self.delivering = delivering
        self._seen: set[tuple[str, str, str, str]] = set()
        self._per_day: dict[str, int] = {}

    def remember(self, records: Iterable[Mapping[str, object]]) -> None:
        """Take earlier ``failure.diagnosed`` events, so a restart diagnoses nothing twice."""
        for record in records:
            if record.get("event_type") != DIAGNOSED:
                continue
            raw = record.get("payload")
            payload: Mapping[str, object] = raw if isinstance(raw, dict) else {}
            key = tuple(str(payload.get(name, "")) for name in ("step", "subject", "outcome", "state"))
            self._seen.add((key[0], key[1], key[2], key[3]))
            day = _day(record)
            self._per_day[day] = self._per_day.get(day, 0) + 1

    def consider(
        self, record: Mapping[str, object], trace: Sequence[Mapping[str, object]] = ()
    ) -> Diagnosed | None:
        """Diagnose the failure a record tells of, unless it passes or was seen."""
        attempt = attempt_from_record(record)
        if attempt is None or passing(attempt.outcome):
            return None
        key = (attempt.step, attempt.subject, attempt.outcome, attempt.state)
        if key in self._seen or self._fixed_elsewhere(attempt, record):
            return None
        day = _day(record)
        if self._per_day.get(day, 0) >= self.daily_limit:
            self.on_event(CAPPED, {"step": attempt.step, "subject": attempt.subject, "day": day})
            return None
        self._seen.add(key)
        self._per_day[day] = self._per_day.get(day, 0) + 1
        with self._holding(issue_of(record)):
            text, known = self._session(attempt, record, [*trace[-CONTEXT:], record])
        result, ref, cause = settled(read_result(text), known)
        diagnosed = Diagnosed(*key, result=result, ref=ref, cause=cause)
        self.on_event(DIAGNOSED, dataclasses.asdict(diagnosed))
        branch = read_branch(text)
        if result == "pr" and not mergeable_branch(branch):
            # A fix the merge pass would pass over every round shows in the trace (issue #2084).
            self.on_event(UNMERGEABLE, {"pr": ref, "branch": branch, "step": attempt.step})
        if result == "issue":
            self._check_ready(ref, attempt.step)
        return diagnosed

    def _fixed_elsewhere(self, attempt: Attempt, record: Mapping[str, object]) -> bool:
        """Journal and say so when a diagnosis PR already names this failure's test (issue #5470).

        On 28.12 two diagnoses wrote the same fix for one test, and the second PR was closed as a duplicate.
        """
        tests = failing_tests_of(record)
        if self.fixing is None or not tests:
            return False
        pr = self.fixing(tests)
        if not pr:
            return False
        payload = {"issue": issue_of(record), "pr": pr, "deferred_to": f"PR #{pr}", "tests": list(tests)}
        self.on_event(DEFERRED, {**payload, "step": attempt.step})
        return True

    def _holding(self, issue: str) -> AbstractContextManager[object]:
        """The hold on ``issue`` for the length of one session; nothing when no issue or no hold."""
        if self.hold is None or not issue:
            return contextlib.nullcontext()
        return self.hold(issue)

    def _session(
        self, attempt: Attempt, record: Mapping[str, object], trace: Sequence[Mapping[str, object]]
    ) -> tuple[str, str]:
        """Run one session; its final text, and the known issue it was told to comment on, or empty."""
        known = self._known(record)
        if known:
            return self.engine.diagnose(commented_prompt(attempt, trace, known)), known
        return self.engine.diagnose(self._prompt(attempt, record, trace)), ""

    def _known(self, record: Mapping[str, object]) -> str:
        """The open issue that already carries this red pull request's cause, or empty (issue #5508)."""
        raw = record.get("payload")
        pr = str(raw.get("pr") or "") if isinstance(raw, dict) else ""
        files = files_of(record)
        if self.known is None or not pr or not files:
            return ""
        return self.known(pr, files)

    def _prompt(
        self, attempt: Attempt, record: Mapping[str, object], trace: Sequence[Mapping[str, object]]
    ) -> str:
        """The session's prompt; one that opens no PR when the issue already has a delivery (issue #4237)."""
        issue = issue_of(record)
        holder = self.delivering(issue) if self.delivering is not None and issue else ""
        if not holder:
            return prompt(attempt, trace)
        self.on_event(DEFERRED, {"issue": issue, "deferred_to": holder, "step": attempt.step})
        return deferred_prompt(attempt, trace, issue, holder)

    def _check_ready(self, issue: str, step: str) -> None:
        """Journal a filed issue the loop would never pick, with the reasons (issue #2133)."""
        if self.readiness is None or not issue:
            return
        reasons = list(self.readiness(issue))
        if reasons:
            self.on_event(NOT_READY, {"issue": issue, "reasons": reasons, "step": step})

    def watching(
        self, forward: Callable[[str, dict[str, object]], None], today: Callable[[], str]
    ) -> Callable[[str, dict[str, object]], None]:
        """An event sink that passes each event on, then diagnoses the failures among them.

        The loop journals through one ``on_event`` sink; wrapping it here lets
        every failure it journals reach the diagnosis with the events before it.
        """
        trace: list[Mapping[str, object]] = []

        def sink(name: str, payload: dict[str, object]) -> None:
            forward(name, payload)
            record = {"event_type": name, "occurred_at": today(), "payload": payload}
            if name not in {DIAGNOSED, CAPPED, UNMERGEABLE, NOT_READY, DEFERRED}:
                self.consider(record, trace)
            trace.append(record)
            del trace[:-CONTEXT]

        return sink

    def replay(self, records: Sequence[Mapping[str, object]]) -> list[Diagnosed]:
        """Feed trace records in order; the diagnoses started, in order."""
        self.remember(records)
        done: list[Diagnosed] = []
        for index, record in enumerate(records):
            diagnosed = self.consider(record, records[max(0, index - CONTEXT) : index])
            if diagnosed is not None:
                done.append(diagnosed)
        return done
